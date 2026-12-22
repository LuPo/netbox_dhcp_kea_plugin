"""Reservation profiles: what the reservations of a group of hosts get besides address and name."""

import dataclasses
import functools

import netaddr
from django.core.exceptions import FieldDoesNotExist, ValidationError
from django.db import models
from django.db.models import prefetch_related_objects
from django.db.models.manager import BaseManager
from django.db.models.query import QuerySet, RawQuerySet
from django.urls import reverse
from django.utils.http import urlencode
from jinja2 import BaseLoader, StrictUndefined, TemplateError, nodes
from jinja2.sandbox import SandboxedEnvironment
from netbox.config import get_config
from netbox.models import NetBoxModel
from netbox.registry import registry
from utilities.jinja2 import DEFAULT_JINJA2_FILTERS, validate_jinja2_syntax

from .boot import BootFieldsModel
from .client_classes import ClientClass
from .problems import WARNING, ConfigProblem, describe

# A DHCP packet's file field holds 128 bytes, with a closing zero byte
BOOT_FILE_NAME_BYTES = 127

# What runs queries of a template's own making
_QUERIES = (BaseManager, QuerySet, RawQuerySet)


class HostSandbox(SandboxedEnvironment):
    """The sandbox NetBox renders its own templates in, without the way to the database.

    A template gets its host as an object, to read the host's fields and those of
    what the host points at: its site, its device type. A manager or a queryset,
    such as ``device.interfaces``, runs any query, raw SQL that writes included.
    So a template gets none, and can use none that a method returns.
    """

    def is_safe_attribute(self, obj, attr, value):
        if isinstance(obj, _QUERIES) or isinstance(value, _QUERIES):
            return False
        return super().is_safe_attribute(obj, attr, value)

    def is_safe_callable(self, obj):
        if isinstance(getattr(obj, "__self__", None), _QUERIES):
            return False
        return super().is_safe_callable(obj)


@dataclasses.dataclass(frozen=True)
class Picker:
    """One of a profile's pickers, and how the hosts with one of its values are found."""

    name: str
    # The lookup that finds the devices, and the virtual machines, with one of the values.
    # None: only a device has such a value, so the picker matches no virtual machine.
    device: str
    virtual_machine: str | None
    # The filter of NetBox's device and virtual machine lists for the same hosts
    list_filter: str
    # Roles and platforms are nested: a picked one stands for those under it too
    nested: bool = False

    def lookup(self, model):
        return self.device if model._meta.model_name == "device" else self.virtual_machine


PICKERS = (
    Picker("manufacturers", "device_type__manufacturer__in", None, "manufacturer_id"),
    Picker("device_types", "device_type__in", None, "device_type_id"),
    Picker("roles", "role__in", "role__in", "role_id", nested=True),
    Picker("platforms", "platform__in", "platform__in", "platform_id", nested=True),
    Picker("sites", "site__in", "site__in", "site_id"),
    Picker("tenants", "tenant__in", "tenant__in", "tenant_id"),
    # NetBox's tag filter wants all of several tags, and this one any of them
    Picker("host_tags", "tags__in", "tags__in", "tag_id__any"),
)


def _host_picker(to, help_text):
    """A profile's picker: the hosts it matches have one of these values."""
    return models.ManyToManyField(to, blank=True, related_name="+", help_text=help_text)


def _with_those_under(values):
    """Nested values and the ones under them, as a query: a picked role stands for its child roles."""
    under = models.Q()
    for value in values:
        under |= models.Q(path__descendant_or_equal=value.path)
    return type(values[0]).objects.filter(under)


class ReservationProfile(BootFieldsModel, NetBoxModel):
    """Boot fields and client classes for the reservations of the hosts the profile matches.

    A Kea reservation takes next-server, server-hostname, boot-file-name and
    client-classes next to its address. A profile says which hosts get them: a
    host matches when it has one of the picked values in every picker that has
    any, as a config context is assigned. Several profiles can match one host,
    and the one with the higher weight wins where two set the same.
    """

    name = models.CharField(max_length=100, unique=True)
    description = models.CharField(max_length=200, blank=True)
    weight = models.PositiveSmallIntegerField(
        default=1000,
        help_text="Where several profiles match a host, the one with the higher weight wins",
    )

    manufacturers = _host_picker("dcim.Manufacturer", "Devices of these manufacturers")
    device_types = _host_picker("dcim.DeviceType", "Devices of these types")
    roles = _host_picker("dcim.DeviceRole", "Devices and virtual machines with these roles")
    platforms = _host_picker("dcim.Platform", "Devices and virtual machines on these platforms")
    sites = _host_picker("dcim.Site", "Devices and virtual machines at these sites")
    tenants = _host_picker("tenancy.Tenant", "Devices and virtual machines of these tenants")
    host_tags = _host_picker("extras.Tag", "Devices and virtual machines with one of these tags")

    # Next server and server hostname: BootFieldsModel. The file name is a template here,
    # so it is longer than the 127 bytes the rendered name can have.
    boot_file_name = models.CharField(
        max_length=500,
        blank=True,
        help_text=(
            "Boot file name (file) as a Jinja2 template, rendered for each reservation, "
            "e.g. cfg/{{ mac.format() }}.cfg. The result can have at most 127 bytes."
        ),
    )
    client_classes = models.ManyToManyField(
        ClientClass,
        blank=True,
        related_name="reservation_profiles",
        help_text="Client classes the reservations name, which carry the options for these hosts",
    )

    class Meta:
        ordering = ("name",)
        verbose_name = "Reservation Profile"
        verbose_name_plural = "Reservation Profiles"

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("plugins:netbox_dhcp_kea_plugin:reservationprofile", args=[self.pk])

    def picked_for(self, model):
        """Picker → its values, for the pickers that have any. None when no host of ``model`` can match.

        That is a profile that picks nothing, which is for the reservations it is attached
        to, and for virtual machines a profile with a picker only a device has a value for.
        """
        picked = {}
        for picker in PICKERS:
            values = list(getattr(self, picker.name).all())
            if not values:
                continue
            if picker.lookup(model) is None:
                return None
            picked[picker] = values
        return picked or None

    def matching(self, model):
        """The devices or the virtual machines the profile matches.

        A host matches when it has one of the picked values in every picker that has any,
        as a config context is assigned: a picked role or platform stands for those under it.
        """
        picked = self.picked_for(model)
        if picked is None:
            return model.objects.none()
        lookups = {
            picker.lookup(model): _with_those_under(values) if picker.nested else values
            for picker, values in picked.items()
        }
        # A host with two of the picked tags is one host
        return model.objects.filter(**lookups).distinct()

    def host_list_query(self, model):
        """The query that makes NetBox's device or virtual machine list show the hosts the profile matches.

        None when it matches none: a list without a filter would show them all.
        """
        picked = self.picked_for(model)
        if picked is None:
            return None
        return urlencode([(picker.list_filter, value.pk) for picker, values in picked.items() for value in values])

    def clean(self):
        super().clean()
        problems = self.boot_problems()
        if problems:
            raise ValidationError(problems)
        if self.boot_file_name:
            try:
                validate_jinja2_syntax(self.boot_file_name)
            except ValidationError as exc:
                raise ValidationError({"boot_file_name": exc.messages}) from exc


def _keep_picked(collector, field, sub_objs, using):
    """PROTECT for a picker's link rows, with their profiles as what stands in the way.

    Django writes its own message, and NetBox lists what stands in the way: the profiles, which
    a user can open, and not the rows of a link table.
    """
    profiles = ReservationProfile.objects.using(using).filter(pk__in=sub_objs.values("reservationprofile"))
    raise models.ProtectedError("Reservation profiles pick their hosts by it.", set(profiles))


# A profile matches the hosts that have a picked value in every picker that has any. Deleting a
# picked object would empty its picker, and a profile of a device type and a tag would then match
# every device of the type, and give them all its boot file or its firmware. So a picked object
# cannot be deleted. A ManyToManyField has no on_delete to say that with: Django gives the
# foreign keys of its link table CASCADE, and they get here what a through model would declare.
# It is Django that reads on_delete, when it collects what a deletion takes along, so the
# database and the migration are the same. A pre_delete receiver would come too late: in a
# request NetBox's own receiver has released the links by then, to log the change.
for _picker in PICKERS:
    for _link in getattr(ReservationProfile, _picker.name).through._meta.local_fields:
        if _link.remote_field is not None and _link.name != "reservationprofile":
            _link.remote_field.on_delete = _keep_picked


def _netbox_filters():
    """The filters NetBox gives its own templates, from where it keeps them.

    Its own, those plugins register and the configuration's JINJA_FILTERS, the later over the
    earlier: the order of utilities.jinja2, which has the table in a private function only.
    """
    return {
        **DEFAULT_JINJA2_FILTERS,
        **registry["plugins"].get("jinja_filters", {}),
        **get_config().JINJA_FILTERS,
    }


def _followed(template):
    """Variable → the chains of attributes a parsed template reads from it.

    ``{{ device.site.slug }}`` gives ``{"device": {("site",), ("site", "slug")}}``.
    """
    chains = {}
    for node in template.find_all(nodes.Getattr):
        names = []
        while isinstance(node, nodes.Getattr):
            names.append(node.attr)
            node = node.node
        if isinstance(node, nodes.Name):
            chains.setdefault(node.name, set()).add(tuple(reversed(names)))
    return chains


def _relations(model, names):
    """The lookup that loads what a chain of attributes leads to from a model, or "".

    As far as each attribute is a foreign key of the model before it: ``site`` of
    ``("site", "slug")``. A list of related objects is nothing a template gets.
    """
    lookup = []
    for name in names:
        try:
            field = model._meta.get_field(name)
        except FieldDoesNotExist:
            break
        # get_field() also finds a foreign key by its column, site_id, which loads nothing
        if not (field.many_to_one or field.one_to_one) or not field.concrete or field.name != name:
            break
        lookup.append(name)
        model = field.related_model
    return "__".join(lookup)


def _eui(mac):
    """A MAC address as NetBox holds one, for a template: ``{{ mac }}`` and ``{{ mac.format() }}``."""
    from dcim.fields import mac_unix_expanded_uppercase

    return netaddr.EUI(str(mac), version=48, dialect=mac_unix_expanded_uppercase)


def _entry_key(entry):
    """What tells a reservation from the others of a render: its address, and the static reservation it is.

    The address is the IPAM object: a server can have 10.0.0.10 in two VRFs, for two hosts.
    """
    _kea, metadata = entry
    static = metadata.get("static_reservation")
    return metadata["ip"].pk, static.pk if static is not None else None


def _static_reservations(entries):
    return [metadata["static_reservation"] for _kea, metadata in entries if metadata.get("static_reservation")]


def _interface(metadata):
    """The interface a reservation's address is on, or None: a static reservation's address can be on none."""
    static = metadata.get("static_reservation")
    if static is None:
        return metadata.get("interface")
    assigned = static.ip_address.assigned_object
    # An FHRP group has addresses too, and is no host's interface
    return assigned if hasattr(assigned, "parent_object") else None


@dataclasses.dataclass(frozen=True)
class _Given:
    """What the profiles of a reservation give it, merged by weight."""

    next_server: str | None
    server_hostname: str
    # The profile whose boot file name is rendered, or None
    boot_profile: object
    class_names: tuple


class ProfileResolver:
    """What reservation profiles give each reservation, for one render.

    The profiles are loaded once with their pickers and classes, and each is
    matched against all the hosts of the render in a query for devices and one
    for virtual machines: left to each reservation, every host would ask for
    its profiles on its own.

    match() takes the reservations of the render, and apply() then adds to any
    list of them what their profiles give. A reservation is known by its IPAM
    address, so apply() works on entries built again from the same subnets.
    """

    def __init__(self):
        # Highest weight first, which is the order they win in
        self.profiles = list(
            ReservationProfile.objects.select_related("next_server_address").order_by("-weight", "name")
        )
        if self.profiles:
            prefetch_related_objects(self.profiles, *(picker.name for picker in PICKERS), "client_classes")
        # Reservation → its profiles, highest weight first, and → its host and interface
        self._matched = {}
        self._hosts = {}
        self._interfaces = {}
        self._ips = {}
        # Profiles → what they give together
        self._given = {}
        # (profile, reservation) → the boot file name rendered for it
        self._names = {}
        self._templates = {}
        # Profile → the reservations its boot file name failed for
        self._failures = {}
        # (Type, ID) of the interfaces with the primary address of a host whose reservation is for
        # another address. The type tells a device's interface from a virtual machine's with its ID.
        self._primary_interfaces = set()

    @classmethod
    def for_subnets(cls, subnets):
        """The resolver for these subnets' reservations."""
        resolver = cls()
        if resolver.profiles:
            entries = []
            for subnet in subnets:
                # For the subnet's get_reservations(), which would build the same again
                subnet._plain_reservations = subnet.plain_reservations()
                entries.extend(subnet._plain_reservations)
            resolver.match(entries)
        return resolver

    # --- Which profiles a reservation gets ---

    def match(self, entries):
        """Find the profiles of each of these reservations, and load what their templates follow to."""
        from dcim.models import Device
        from virtualization.models import VirtualMachine

        # Kea gets no reservation without a MAC address, so those need no profile
        entries = [entry for entry in entries if "hw-address" in entry[0]]
        if not self.profiles or not entries:
            return
        self._load_static_hosts(entries)
        attached = self._attached_profiles(entries)

        interfaces = {_entry_key(entry): _interface(entry[1]) for entry in entries}
        hosts = {key: getattr(interface, "parent_object", None) for key, interface in interfaces.items()}
        by_model = {
            Device: {host.pk for host in hosts.values() if isinstance(host, Device)},
            VirtualMachine: {host.pk for host in hosts.values() if isinstance(host, VirtualMachine)},
        }
        # Profile → the hosts it matches, of each model
        matching = {
            profile.pk: {
                model: self._matching_ids(profile, model, candidates) for model, candidates in by_model.items()
            }
            for profile in self.profiles
        }

        for entry in entries:
            key = _entry_key(entry)
            host = hosts[key]
            static = entry[1].get("static_reservation")
            own = attached.get(static.pk, ()) if static is not None else ()
            profiles = tuple(
                profile
                for profile in self.profiles
                if profile.pk in own or (host is not None and host.pk in matching[profile.pk][type(host)])
            )
            if profiles:
                self._matched[key] = profiles
                self._hosts[key] = host
                self._interfaces[key] = interfaces[key]
                self._ips[key] = entry[1]["ip"]
                self._note_primary_interface(host, entry[1]["ip"])
        self._load_what_templates_follow()

    @staticmethod
    def _load_static_hosts(entries):
        """Load the interface and host of each static reservation's address, for all of them at once."""
        from .subnets import _reservation_hosts  # subnets imports this module

        addresses = [static.ip_address for static in _static_reservations(entries)]
        if addresses:
            prefetch_related_objects(addresses, _reservation_hosts())

    @staticmethod
    def _attached_profiles(entries):
        """Static reservation → the profiles attached to it, in one query."""
        static_ids = [static.pk for static in _static_reservations(entries)]
        if not static_ids:
            return {}
        links = ReservationProfile.static_reservations.through.objects.filter(staticreservation_id__in=static_ids)
        attached = {}
        for static_id, profile_id in links.values_list("staticreservation_id", "reservationprofile_id"):
            attached.setdefault(static_id, set()).add(profile_id)
        return attached

    @staticmethod
    def _matching_ids(profile, model, candidate_ids):
        """The hosts of ``model`` among the candidates that the profile matches."""
        if not candidate_ids:
            return set()
        matched = profile.matching(model).filter(pk__in=candidate_ids).order_by()
        return set(matched.values_list("pk", flat=True))

    def _load_what_templates_follow(self):
        """Load the objects the boot file name templates follow to, for all their reservations at once.

        ``{{ device.site.slug }}`` reads the site of each device: a query for each
        reservation, left to the template. What a template names in so many words is
        found here. Anything else is still read where the template gets to it.
        """
        from dcim.models import Device
        from virtualization.models import VirtualMachine

        # The profile whose template a reservation gets → those reservations
        rendered = {}
        for key, profiles in self._matched.items():
            profile = self._given_by(profiles).boot_profile
            if profile is not None:
                rendered.setdefault(profile.pk, (profile, []))[1].append(key)
        for profile, keys in rendered.values():
            try:
                followed = _followed(self._environment.parse(profile.boot_file_name))
            except TemplateError:
                continue  # The render says so for each reservation
            variables = {
                "device": [host for key in keys if isinstance(host := self._hosts[key], Device)],
                "virtual_machine": [host for key in keys if isinstance(host := self._hosts[key], VirtualMachine)],
                "interface": [self._interfaces[key] for key in keys if self._interfaces[key] is not None],
                "ip": [self._ips[key] for key in keys],
            }
            for variable, chains in followed.items():
                # An interface is a device's or a virtual machine's, with relations of its own
                by_model = {}
                for obj in variables.get(variable, ()):
                    by_model.setdefault(type(obj), []).append(obj)
                for model, objects in by_model.items():
                    lookups = sorted({_relations(model, chain) for chain in chains} - {""})
                    if lookups:
                        prefetch_related_objects(objects, *lookups)

    def _note_primary_interface(self, host, ip):
        primary_ip = getattr(host, "primary_ip4", None)
        if primary_ip is None or primary_ip.pk == ip.pk or primary_ip.assigned_object_id is None:
            return
        self._primary_interfaces.add((primary_ip.assigned_object_type_id, primary_ip.assigned_object_id))

    def classes_in_use(self):
        """The client classes the reservations name, which the configuration defines for them."""
        used = {profile.pk: profile for profiles in self._matched.values() for profile in profiles}
        return {client_class for profile in used.values() for client_class in profile.client_classes.all()}

    # --- What they give it ---

    def apply(self, entries):
        """Add to each reservation what its profiles give it, and name them in its metadata."""
        for entry in entries:
            kea, metadata = entry
            profiles = self._matched.get(_entry_key(entry), ()) if "hw-address" in kea else ()
            metadata["profiles"] = list(profiles)
            if not profiles:
                continue
            given = self._given_by(profiles)
            if given.next_server:
                kea["next-server"] = given.next_server
            if given.server_hostname:
                kea["server-hostname"] = given.server_hostname
            if given.boot_profile is not None:
                name = self._boot_file_name(given.boot_profile, entry)
                if name:
                    kea["boot-file-name"] = name
            if given.class_names:
                kea["client-classes"] = list(given.class_names)

    def _given_by(self, profiles):
        key = tuple(profile.pk for profile in profiles)
        if key not in self._given:
            class_names = []
            for profile in profiles:
                for client_class in sorted(profile.client_classes.all(), key=lambda cc: cc.name):
                    if client_class.name not in class_names:
                        class_names.append(client_class.name)
            self._given[key] = _Given(
                next_server=next((p.next_server_ip for p in profiles if p.next_server_ip), None),
                server_hostname=next((p.server_hostname for p in profiles if p.server_hostname), ""),
                boot_profile=next((p for p in profiles if p.boot_file_name), None),
                class_names=tuple(class_names),
            )
        return self._given[key]

    # --- The boot file name ---

    def _boot_file_name(self, profile, entry):
        """The profile's boot file name for this reservation, rendered once however often it is asked for."""
        key = (profile.pk, _entry_key(entry))
        if key not in self._names:
            self._names[key] = self._render(profile, entry)
        return self._names[key]

    def _render(self, profile, entry):
        try:
            name = self._template(profile).render(self._context(entry)).strip()
            size = len(name.encode())
        except Exception as exc:
            # Whatever a template raises, or a name that is no text a packet can hold: the render
            # goes on, and this reservation gets no name
            # The problem's text ends the reason with a full stop of its own
            return self._fail(profile, entry, str(exc).rstrip(".") or type(exc).__name__)
        if size > BOOT_FILE_NAME_BYTES:
            return self._fail(
                profile, entry, f"the name has {size} bytes, and a packet's file field holds {BOOT_FILE_NAME_BYTES}"
            )
        return name

    def _fail(self, profile, entry, reason):
        failure = self._failures.setdefault(
            profile.pk, {"profile": profile, "count": 0, "first": describe(entry), "reason": reason}
        )
        failure["count"] += 1
        return ""

    def problems(self):
        """A ConfigProblem for each profile whose boot file name some reservations did not get."""
        return [
            ConfigProblem(
                WARNING,
                f"The boot file name could not be rendered for {failure['count']} "
                f"reservation{'s' if failure['count'] != 1 else ''}, {failure['first']} among them: "
                f"{failure['reason']}. They get no boot file name.",
                failure["profile"],
            )
            for failure in self._failures.values()
        ]

    def _template(self, profile):
        if profile.pk not in self._templates:
            self._templates[profile.pk] = self._environment.from_string(profile.boot_file_name)
        return self._templates[profile.pk]

    @functools.cached_property
    def _environment(self):
        """One environment for the render: making one for each reservation took most of the time."""
        environment = HostSandbox(loader=BaseLoader(), undefined=StrictUndefined)
        environment.filters.update(_netbox_filters())
        return environment

    def _context(self, entry):
        from dcim.models import Device
        from virtualization.models import VirtualMachine

        kea, metadata = entry
        key = _entry_key(entry)
        host = self._hosts.get(key)
        mac = _eui(kea["hw-address"])
        return {
            "mac": mac,
            "primary_mac": self._primary_mac(host, metadata["ip"], mac),
            "hostname": kea.get("hostname", ""),
            "ip": self._ips.get(key, metadata["ip"]),
            "interface": self._interfaces.get(key),
            "device": host if isinstance(host, Device) else None,
            "virtual_machine": host if isinstance(host, VirtualMachine) else None,
        }

    def _primary_mac(self, host, ip, mac):
        """The MAC address of the interface with the host's primary address: the reservation's own when that is this one."""
        primary_ip = getattr(host, "primary_ip4", None)
        if primary_ip is None or primary_ip.pk == ip.pk:
            return mac
        return self._primary_macs.get((primary_ip.assigned_object_type_id, primary_ip.assigned_object_id), mac)

    @functools.cached_property
    def _primary_macs(self):
        """(Type, ID) of an interface → its MAC address, loaded for all the hosts that need it at once.

        A primary address on something else, such as the outside of a NAT, has none here.
        """
        from dcim.models import Interface
        from django.contrib.contenttypes.models import ContentType
        from virtualization.models import VMInterface

        macs = {}
        for model in (Interface, VMInterface):
            type_id = ContentType.objects.get_for_model(model).pk
            ids = {object_id for noted_type, object_id in self._primary_interfaces if noted_type == type_id}
            if not ids:
                continue
            interfaces = model.objects.filter(pk__in=ids).select_related("primary_mac_address").order_by()
            for interface in interfaces:
                if interface.primary_mac_address:
                    macs[type_id, interface.pk] = _eui(interface.primary_mac_address.mac_address)
        return macs
