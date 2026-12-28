"""Object detail panels, one per model, in the style of NetBox's own ``<app>/ui/panels.py``."""

from django.urls import reverse
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _
from netbox.ui import attrs, panels
from netbox.ui.actions import CopyContent, PanelAction

from netbox_dhcp_kea_plugin.models.reservation_profiles import PICKERS
from netbox_dhcp_kea_plugin.ui.attrs import (
    DefaultedAttr,
    DefaultedChoiceAttr,
    FromPrimaryAttr,
    InheritedBooleanAttr,
    InheritedFromHAAttr,
    JSONAttr,
    MatchingHostsAttr,
    MethodListAttr,
    PKIFQDNAttr,
    SecondsAttr,
    SecretSetAttr,
    ValidityAttr,
    ViewableSecretAttr,
    hinted,
)


class ConditionalTemplatePanel(panels.TemplatePanel):
    """A template panel shown only when ``condition(object)`` is true."""

    def __init__(self, template_name, condition, **kwargs):
        super().__init__(template_name, **kwargs)
        self.condition = condition

    def should_render(self, context):
        return bool(self.condition(context.get("object")))


def ddns_enabled(_obj=None):
    """Read per request, so a changed setting shows without a restart."""
    from netbox.plugins.utils import get_plugin_config

    return bool(get_plugin_config("netbox_dhcp_kea_plugin", "enable_ddns"))


def stork_enabled(_obj=None):
    from netbox.plugins.utils import get_plugin_config

    return bool(get_plugin_config("netbox_dhcp_kea_plugin", "enable_stork"))


# Words kept upper-case in labels derived from field names.
_ACRONYMS = {
    "ha",
    "ip",
    "kea",
    "ddns",
    "d2",
    "pki",
    "fqdn",
    "http",
    "id",
    "ascii",
    "csv",
    "url",
    "vrf",
    "tsig",
    "ncr",
    "ttl",
}


class AttributesPanel(panels.ObjectAttributesPanel):
    """The plugin's attribute panel: Title Case labels, and rows that can hide.

    ``hide_when`` maps an attribute name to ``callable(object)``; the row is
    left out when it returns true, e.g. a port that only matters once a proxy
    is on.
    """

    hide_when = {}

    @staticmethod
    def _name_to_label(name):
        words = name.split("_")
        return " ".join(word.upper() if word in _ACRONYMS else word.capitalize() for word in words)

    def get_context(self, context):
        ctx = super().get_context(context)
        obj = ctx["object"]
        hidden = {
            str(self._attrs[name].label or self._name_to_label(name))
            for name, condition in self.hide_when.items()
            if name in self._attrs and condition(obj)
        }
        if hidden:
            ctx["attrs"] = [attr for attr in ctx["attrs"] if str(attr["label"]) not in hidden]
        return ctx


class CopyJSON(PanelAction):
    """Copy button for a JSON panel, carrying the JSON text itself.

    The panel shows a foldable tree, whose text would leave out the folded parts, so the
    button copies the formatted JSON from ``data-clipboard-text`` instead of an element.
    """

    template_name = "netbox_dhcp_kea_plugin/actions/copy_json.html"

    def __init__(self, **kwargs):
        kwargs.setdefault("label", _("Copy"))
        kwargs.setdefault("button_icon", "content-copy")
        super().__init__(**kwargs)

    def get_context(self, context):
        # Rendered in the panel's context, so the panel's text is there
        return {**super().get_context(context), "text": context.get("copy_text", "")}


class FoldJSON(PanelAction):
    """Unfold or fold every level of a JSON panel's tree."""

    template_name = "netbox_dhcp_kea_plugin/actions/fold_json.html"

    def __init__(self, unfold, **kwargs):
        kwargs.setdefault("label", _("Expand all") if unfold else _("Collapse all"))
        kwargs.setdefault("button_icon", "unfold-more-horizontal" if unfold else "unfold-less-horizontal")
        kwargs.setdefault("button_class", "secondary")
        super().__init__(**kwargs)
        self.unfold = unfold

    def get_context(self, context):
        return {
            **super().get_context(context),
            "unfold": self.unfold,
            "tree_id": f"{context.get('element_id', '')}-tree",
        }


class KeaJSONPanel(panels.ObjectPanel):
    """Kea JSON computed from the object, as a foldable tree with a copy button.

    Parameters:
        data (callable): ``data(object, context)`` returning the JSON-able value, or None
        intro (str | callable): text shown above the JSON; a callable gets the object
        empty_message (str): shown instead when ``data`` returns None
        element_id (str): DOM id of the JSON block
        open_depth (int): start folded from this depth on (0 is the outermost object), and
            add Expand all / Collapse all buttons; None opens everything, without the buttons
    """

    template_name = "netbox_dhcp_kea_plugin/panels/kea_json.html"

    def __init__(
        self,
        data,
        intro=None,
        empty_message="",
        element_id="kea-json",
        title_icons=None,
        condition=None,
        as_text=False,
        open_depth=None,
        **kwargs,
    ):
        super().__init__(**kwargs)
        # Render ``data`` verbatim (e.g. an .env file) instead of as JSON.
        self.as_text = as_text
        self.data = data
        self.intro = intro
        self.empty_message = empty_message
        self.element_id = element_id
        # ``title_icons(context)`` returns HTML placed after the title, e.g. tooltip icons.
        self.title_icons = title_icons
        # ``condition(object, context)``: render only when true.
        self.condition = condition
        self.open_depth = open_depth
        if as_text:
            self.actions.append(CopyContent(element_id))
        else:
            if open_depth is not None:
                self.actions += [FoldJSON(unfold=True), FoldJSON(unfold=False)]
            self.actions.append(CopyJSON())

    def get_context(self, context):
        from utilities.templatetags.builtins.filters import render_json

        from netbox_dhcp_kea_plugin.ui.json_tree import json_tree

        ctx = super().get_context(context)
        obj = ctx["object"]
        intro = self.intro(obj) if callable(self.intro) else self.intro
        title = ctx["title"]
        if self.title_icons is not None:
            title = format_html("{} {}", title, self.title_icons(context))
        data = self.data(obj, context)
        as_json = data is not None and not self.as_text
        return {
            **ctx,
            "title": title,
            "show": self.condition is None or self.condition(obj, context),
            "data": data,
            "tree": json_tree(data, self.open_depth) if as_json else None,
            # What Copy puts on the clipboard: the JSON as NetBox's json filter formats it
            "copy_text": render_json(data) if as_json else "",
            "intro": intro,
            "empty_message": self.empty_message,
            "element_id": self.element_id,
            "as_text": self.as_text,
        }

    def should_render(self, context):
        return context["show"]


class ExportAction(PanelAction):
    """A Download button for the view's ``?export=<name>`` response."""

    template_name = "ui/actions/link.html"

    def __init__(self, export_name, **kwargs):
        kwargs.setdefault("label", _("Download"))
        kwargs.setdefault("button_icon", "download")
        super().__init__(**kwargs)
        self.export_name = export_name

    def get_context(self, context):
        return {**super().get_context(context), "url": f"?export={self.export_name}"}


class ChangePrimaryAction(PanelAction):
    """A button to the HA relationship's change-primary page, shown when there is a primary to change."""

    template_name = "ui/actions/link.html"

    def __init__(self, **kwargs):
        kwargs.setdefault("label", _("Change primary"))
        kwargs.setdefault("button_icon", "swap-horizontal")
        kwargs.setdefault(
            "permissions",
            [
                "netbox_dhcp_kea_plugin.change_dhcpharelationship",
                "netbox_dhcp_kea_plugin.change_dhcpserver",
            ],
        )
        super().__init__(**kwargs)

    def get_context(self, context):
        url = reverse(
            "plugins:netbox_dhcp_kea_plugin:dhcpharelationship_change_primary",
            kwargs={"pk": context["object"].pk},
        )
        return {**super().get_context(context), "url": url}

    def render(self, context):
        if not context["object"].primary_candidates().exists():
            return ""
        return super().render(context)


class HookPanel(AttributesPanel):
    title = _("Hook Library")

    name = attrs.TextAttr("name")
    library_name = attrs.TextAttr("library_name", style="font-monospace")
    description = attrs.TextAttr("description")
    is_standard = attrs.BooleanAttr("is_standard", label=_("Standard Hook"))
    allowed_processes = attrs.ArrayAttr("allowed_processes")


class HookGroupPanel(AttributesPanel):
    title = _("Hook Group")
    hide_when = {"d2_daemons": lambda obj: not ddns_enabled()}

    name = attrs.TextAttr("name")
    description = attrs.TextAttr("description")
    library_path = attrs.TextAttr("library_path", style="font-monospace")
    d2_daemons = attrs.RelatedObjectListAttr("d2_daemons", linkify=True, label=_("D2 Daemons"))


class VendorOptionSpacePanel(AttributesPanel):
    title = _("Vendor Option Space")

    name = attrs.TextAttr("name")
    enterprise_id = attrs.NumericAttr("enterprise_id", label=_("Enterprise ID"))
    manufacturer = attrs.RelatedObjectAttr("manufacturer", linkify=True)
    description = attrs.TextAttr("description")


class OptionDefinitionPanel(AttributesPanel):
    title = _("Option Definition")
    hide_when = {
        "encapsulate": lambda definition: not definition.encapsulate,
        "record_types": lambda definition: not definition.record_types,
    }

    name = attrs.TextAttr("name")
    code = attrs.NumericAttr("code")
    option_type = attrs.ChoiceAttr("option_type", label=_("Type"))
    option_space = attrs.ChoiceAttr("option_space")
    vendor_option_space = attrs.RelatedObjectAttr("vendor_option_space", linkify=True)
    is_array = attrs.BooleanAttr("is_array", label=_("Array"))
    is_standard = attrs.BooleanAttr("is_standard", label=_("Standard Option (RFC)"))
    encapsulate = attrs.TextAttr("encapsulate", label=_("Encapsulates"))
    record_types = attrs.TextAttr("record_types", style="font-monospace")
    description = attrs.TextAttr("description")


class OptionDataPanel(AttributesPanel):
    title = _("Option Data")
    # The ASCII rendering only means something for hex (non-CSV) data.
    hide_when = {"ascii_data": lambda option: option.csv_format}

    distinctive_name = attrs.TextAttr("distinctive_name")
    definition = attrs.RelatedObjectAttr("definition", linkify=True)
    vendor_option_space = attrs.RelatedObjectAttr("vendor_option_space", linkify=True)
    delivery_type = attrs.ChoiceAttr("delivery_type")
    data = attrs.TextAttr("data", style="font-monospace")
    ascii_data = attrs.TextAttr("ascii_data", label=_("ASCII Data"))
    always_send = attrs.BooleanAttr("always_send")
    csv_format = attrs.BooleanAttr("csv_format", label=_("CSV Format"))
    description = attrs.TextAttr("description")


class OptionIPSourcesPanel(panels.ObjectPanel):
    """The IP sources an option's data is resolved from, when it has any."""

    template_name = "netbox_dhcp_kea_plugin/panels/option_ip_sources.html"
    title = _("IP Sources")

    def get_context(self, context):
        from netbox_dhcp_kea_plugin.models import OptionData

        ctx = super().get_context(context)
        sources = list(ctx["object"].ip_sources.order_by("ordinal"))
        for source in sources:
            source.resolved_ip = OptionData._resolve_ip(source.ip_source)
        return {**ctx, "ip_sources": sources}

    def should_render(self, context):
        return bool(context["ip_sources"])


# A boot field's row shows only when it is set
BOOT_ROWS_HIDDEN = {
    "next_server_address": lambda obj: not obj.next_server_address_id,
    "next_server": lambda obj: not obj.next_server,
    "server_hostname": lambda obj: not obj.server_hostname,
    "boot_file_name": lambda obj: not obj.boot_file_name,
}


def next_server_address_attr():
    return attrs.RelatedObjectAttr("next_server_address", linkify=True, label=_("Next Server (IPAM)"))


class ClientClassPanel(AttributesPanel):
    title = _("Client Class")
    hide_when = BOOT_ROWS_HIDDEN

    name = attrs.TextAttr("name")
    test_expression = attrs.TextAttr("test_expression", style="font-monospace")
    template_test = attrs.BooleanAttr(
        "template_test",
        label=hinted(
            _("Template Class"),
            _(
                "Rendered as template-test. KEA spawns a subclass named SPAWN_<class>_<value> per distinct "
                "result, so one class definition yields one class per client."
            ),
        ),
    )
    valid_lifetime = SecondsAttr("valid_lifetime")
    user_context = JSONAttr(
        "user_context",
        label=hinted(
            _("User Context"),
            _(
                "Passed through to KEA as user-context. Hook libraries read their configuration from "
                "here — libdhcp_limits.so takes its limits from it."
            ),
        ),
    )
    only_in_additional_list = attrs.BooleanAttr("only_in_additional_list")
    description = attrs.TextAttr("description")
    next_server_address = next_server_address_attr()
    next_server = attrs.TextAttr("next_server")
    server_hostname = attrs.TextAttr("server_hostname")
    boot_file_name = attrs.TextAttr("boot_file_name")


class ClientClassKeaPanel(panels.ObjectPanel):
    """The class's KEA entry, switchable between hex and ASCII option data."""

    template_name = "netbox_dhcp_kea_plugin/panels/client_class_kea.html"
    title = _("KEA Configuration Preview")

    def get_context(self, context):
        ctx = super().get_context(context)
        client_class = ctx["object"]
        # Both previews read the same options
        client_class.load_option_data()
        return {
            **ctx,
            "kea_config_hex": client_class.to_kea_json(ascii_format=False, indent=4),
            "kea_config_ascii": client_class.to_kea_json(ascii_format=True, indent=4),
        }


class SubnetPanel(AttributesPanel):
    title = _("Prefix DHCP Configuration")
    hide_when = {"ddns_policy": lambda obj: not ddns_enabled(), **BOOT_ROWS_HIDDEN}

    prefix = attrs.RelatedObjectAttr("prefix", linkify=True)
    vrf = attrs.RelatedObjectAttr("prefix.vrf", linkify=True, label=_("VRF"))
    server = attrs.RelatedObjectAttr("server", linkify=True)
    valid_lifetime = SecondsAttr("valid_lifetime")
    max_lifetime = SecondsAttr("max_lifetime")
    min_valid_lifetime = SecondsAttr("min_valid_lifetime", label=_("Min Valid Lifetime"))
    allocator = DefaultedChoiceAttr("allocator", default_label=_("Inherited"))
    adaptive_lease_time_threshold = DefaultedAttr(
        "adaptive_lease_time_threshold",
        default_label=_("Inherited"),
        label=hinted(
            _("Adaptive Lease Time Threshold"),
            _("Above this share of pool addresses in use, new clients get the min valid lifetime."),
        ),
    )
    renew_timer = SecondsAttr("renew_timer", label=_("Renew Timer (T1)"))
    rebind_timer = SecondsAttr("rebind_timer", label=_("Rebind Timer (T2)"))
    user_context = JSONAttr(
        "user_context",
        label=hinted(
            _("User Context"),
            _(
                "Passed through to KEA as user-context. Hook libraries read their configuration from "
                "here — libdhcp_limits.so takes per-subnet limits from it."
            ),
        ),
    )
    routers_option_offset = attrs.TemplatedAttr(
        "routers_option_offset",
        template_name="netbox_dhcp_kea_plugin/attrs/router_offset.html",
        label=_("Router Option Offset"),
    )
    next_server_address = next_server_address_attr()
    next_server = attrs.TextAttr("next_server")
    server_hostname = attrs.TextAttr("server_hostname")
    boot_file_name = attrs.TextAttr("boot_file_name")
    ddns_policy = attrs.RelatedObjectAttr("ddns_policy", linkify=True, label=_("DDNS Policy"))


class SubnetReservationModePanel(AttributesPanel):
    title = _("Reservation Mode")

    reservations_global = InheritedBooleanAttr("reservations_global", "effective_reservations_global")
    reservations_in_subnet = InheritedBooleanAttr(
        "reservations_in_subnet", "effective_reservations_in_subnet", label=_("Reservations In-Subnet")
    )
    reservations_out_of_pool = InheritedBooleanAttr(
        "reservations_out_of_pool", "effective_reservations_out_of_pool", label=_("Reservations Out-of-Pool")
    )
    reservations_only = attrs.BooleanAttr(
        "reservations_only",
        label=hinted(_("Reservations Only"), _("No dynamic pools — only reserved hosts get addresses.")),
    )
    auto_reservations = attrs.BooleanAttr(
        "auto_reservations",
        label=hinted(
            _("Auto Reservations"),
            _("Reserve the primary and OOB addresses of devices and VMs in the prefix. Off: static reservations only."),
        ),
    )


class SubnetClientClassesPanel(AttributesPanel):
    title = _("Client Classes")

    client_class = attrs.RelatedObjectAttr(
        "client_class",
        linkify=True,
        label=hinted(_("Restricting Class"), _("Only clients matching this class can use this subnet.")),
    )
    evaluate_additional_classes = attrs.RelatedObjectListAttr("evaluate_additional_classes", linkify=True)


class RedundantEvaluationClassesPanel(panels.ObjectPanel):
    """Additional classes KEA evaluates globally anyway, when there are any."""

    template_name = "netbox_dhcp_kea_plugin/panels/redundant_eval_classes.html"
    title = _("Redundant Evaluate-Additional-Classes")

    def get_context(self, context):
        ctx = super().get_context(context)
        redundant = list(
            ctx["object"]
            .evaluate_additional_classes.filter(only_in_additional_list=False)
            .prefetch_related("option_data")
        )
        return {**ctx, "redundant_eval_classes": redundant}

    def should_render(self, context):
        return bool(context["redundant_eval_classes"])


class SubnetPoolPanel(AttributesPanel):
    title = _("Subnet Pool Configuration")
    hide_when = {"ddns_policy": lambda obj: not ddns_enabled()}

    subnet = attrs.RelatedObjectAttr("subnet", linkify=True)
    ip_range = attrs.RelatedObjectAttr("ip_range", linkify=True, label=_("IP Range"))
    pool_range = attrs.TextAttr("pool_range", style="font-monospace")
    client_class = attrs.RelatedObjectAttr(
        "client_class",
        linkify=True,
        label=hinted(_("Client Class"), _("Restricts which clients can use this pool.")),
    )
    evaluate_additional_classes = attrs.RelatedObjectListAttr(
        "evaluate_additional_classes",
        linkify=True,
        label=hinted(
            _("Evaluate Additional Classes"),
            _("Evaluated additionally for clients in this pool (KEA evaluate-additional-classes)."),
        ),
    )
    ddns_policy = attrs.RelatedObjectAttr("ddns_policy", linkify=True, label=_("DDNS Policy"))
    description = attrs.TextAttr("description")


class StaticReservationPanel(AttributesPanel):
    title = _("Static Reservation")

    subnet = attrs.RelatedObjectAttr("subnet", linkify=True)
    ip_address = attrs.RelatedObjectAttr("ip_address", linkify=True, label=_("IP Address"))
    mac_address = attrs.RelatedObjectAttr("mac_address", linkify=True, label=_("MAC Address"))
    hostname = attrs.TextAttr("hostname")
    profiles = attrs.RelatedObjectListAttr("profiles", linkify=True, label=_("Reservation Profiles"))
    description = attrs.TextAttr("description")


class StaticReservationSourcePanel(AttributesPanel):
    title = _("Source")

    source = attrs.TextAttr("source")
    external_id = attrs.TextAttr("external_id", label=_("External ID"))
    last_synced = attrs.DateTimeAttr("last_synced")


class ReservationProfilePanel(AttributesPanel):
    title = _("Reservation Profile")

    name = attrs.TextAttr("name")
    weight = attrs.NumericAttr(
        "weight",
        label=hinted(_("Weight"), _("Where several profiles match a host, the one with the higher weight wins.")),
    )
    description = attrs.TextAttr("description")


def _nothing_picked(picker):
    return lambda profile: not getattr(profile, picker).all()


class ReservationProfileHostsPanel(AttributesPanel):
    """The pickers that have a value, and how many hosts have one of the values in each of them."""

    title = _("Hosts")
    hide_when = {picker.name: _nothing_picked(picker.name) for picker in PICKERS}

    manufacturers = attrs.RelatedObjectListAttr("manufacturers", linkify=True)
    device_types = attrs.RelatedObjectListAttr("device_types", linkify=True)
    roles = attrs.RelatedObjectListAttr("roles", linkify=True)
    platforms = attrs.RelatedObjectListAttr("platforms", linkify=True)
    sites = attrs.RelatedObjectListAttr("sites", linkify=True)
    tenants = attrs.RelatedObjectListAttr("tenants", linkify=True)
    host_tags = attrs.RelatedObjectListAttr("host_tags", linkify=True, label=_("Tags of Hosts"))
    devices = MatchingHostsAttr(
        "dcim.device",
        _("None: the profile applies to the static reservations it is attached to"),
        label=_("Matching Devices"),
    )
    virtual_machines = MatchingHostsAttr(
        "virtualization.virtualmachine",
        _("None"),
        label=_("Matching Virtual Machines"),
    )


class ReservationProfileSettingsPanel(AttributesPanel):
    """What the reservations of the profile's hosts get."""

    title = _("Reservation Settings")
    hide_when = BOOT_ROWS_HIDDEN

    next_server_address = next_server_address_attr()
    next_server = attrs.TextAttr("next_server")
    server_hostname = attrs.TextAttr("server_hostname")
    boot_file_name = attrs.TextAttr(
        "boot_file_name",
        style="font-monospace",
        label=hinted(
            _("Boot File Name"),
            _("A Jinja2 template, rendered for each reservation. A subnet's Reservations tab shows the result."),
        ),
    )
    client_classes = attrs.RelatedObjectListAttr("client_classes", linkify=True)


class HARelationshipPanel(AttributesPanel):
    title = _("HA Relationship")

    name = attrs.TextAttr("name")
    mode = attrs.ChoiceAttr("mode")
    kea_version = attrs.TemplatedAttr(
        "effective_kea_version",
        template_name="netbox_dhcp_kea_plugin/attrs/kea_version.html",
        label=_("Kea Version"),
    )
    description = attrs.TextAttr("description")
    valid = ValidityAttr(label=_("Valid Configuration"))


class HATimingPanel(AttributesPanel):
    title = _("Timing Parameters")

    heartbeat_delay = attrs.TextAttr("heartbeat_delay", format_string="{} ms")
    max_response_delay = attrs.TextAttr("max_response_delay", format_string="{} ms")
    max_ack_delay = attrs.TextAttr("max_ack_delay", format_string="{} ms", label=_("Max ACK Delay"))
    max_unacked_clients = attrs.NumericAttr("max_unacked_clients")
    max_rejected_lease_updates = attrs.NumericAttr("max_rejected_lease_updates")


class HAProxyPanel(AttributesPanel):
    title = _("Reverse Proxy")
    # The shared port only matters once the proxy is on.
    hide_when = {"proxy_path_port": lambda relationship: not relationship.ha_proxy_enabled}

    ha_proxy_enabled = attrs.BooleanAttr(
        "ha_proxy_enabled",
        label=hinted(
            _("HA Reverse Proxy"),
            _(
                "All or nothing for the relationship: every member routes HA traffic through its own local "
                "proxy, and KEA speaks plain HTTP over loopback in both directions."
            ),
        ),
    )
    proxy_path_port = attrs.NumericAttr(
        "proxy_path_port",
        label=hinted(
            _("Shared Proxy Port"),
            _(
                "Each member's proxy serves the control socket and the Stork exporter on this port, each "
                "under its path. Blank publishes each on its own port."
            ),
        ),
    )


class HAAuthenticationPanel(AttributesPanel):
    title = hinted(
        _("HA Authentication"),
        _("Shared by every member: each one's HA listener requires these credentials and presents them to its peers."),
    )

    ha_basic_auth_user = attrs.TextAttr("ha_basic_auth_user", label=_("Basic Auth User"))
    ha_basic_auth_password_backend = attrs.ChoiceAttr("ha_basic_auth_password_backend", label=_("Password Backend"))
    ha_basic_auth_password = SecretSetAttr("ha_basic_auth_password", label=_("Basic Auth Password"))
    ha_basic_auth_password_ref = attrs.TextAttr(
        "ha_basic_auth_password_ref", label=_("Password Reference"), style="font-monospace"
    )

    hide_when = {
        "ha_basic_auth_password": lambda ha: ha.password_by_reference,
        "ha_basic_auth_password_ref": lambda ha: not ha.password_by_reference,
    }


class HADDNSPanel(AttributesPanel):
    title = _("DDNS")

    d2_daemon = attrs.RelatedObjectAttr("d2_daemon", linkify=True, label=_("D2 Daemon"))
    ddns_enable_updates = attrs.BooleanAttr("ddns_enable_updates", label=_("Updates Enabled"))
    ddns_policy = attrs.RelatedObjectAttr("ddns_policy", linkify=True, label=_("DDNS Policy"))


class HAMultiThreadingPanel(AttributesPanel):
    title = _("Multi-Threading Settings")

    enable_multi_threading = attrs.BooleanAttr("enable_multi_threading")
    http_dedicated_listener = attrs.BooleanAttr("http_dedicated_listener", label=_("HTTP Dedicated Listener"))
    restrict_commands = attrs.BooleanAttr("restrict_commands", label=_("Restrict Commands"))
    http_listener_threads = attrs.NumericAttr("http_listener_threads", label=_("HTTP Listener Threads"))
    http_client_threads = attrs.NumericAttr("http_client_threads", label=_("HTTP Client Threads"))


class ConditionalPanel(panels.Panel):
    """Render ``panel`` only when ``condition(object)`` is true."""

    def __init__(self, panel, condition):
        super().__init__()
        self.panel = panel
        self.condition = condition

    def render(self, context):
        if not self.condition(context.get("object")):
            return ""
        return self.panel.render(context)


class ContextAlertsPanel(panels.Panel):
    """Bootstrap alerts for the strings in a context list, if there are any."""

    template_name = "netbox_dhcp_kea_plugin/panels/alerts.html"

    def __init__(self, context_key, level="warning"):
        super().__init__()
        self.context_key = context_key
        self.level = level

    def get_context(self, context):
        return {**super().get_context(context), "alerts": context.get(self.context_key), "level": self.level}

    def should_render(self, context):
        return bool(context["alerts"])


def _in_ha(server):
    return bool(server.ha_relationship_id)


class FromPrimaryPanel(AttributesPanel):
    """Settings the primary sets for every member of an HA relationship (PRIMARY_SETTINGS).

    Shows the values in effect, and on another member's page whose they are.
    """

    accessor = "object.settings_source"

    def get_context(self, context):
        ctx = super().get_context(context)
        server, source = context.get("object"), ctx["object"]
        if server is not None and source is not None and source.pk != server.pk:
            ctx["title"] = format_html(
                '{} <small class="ms-2 fw-normal text-secondary">from primary <a href="{}">{}</a></small>',
                self.title,
                source.get_absolute_url(),
                source,
            )
        return ctx


class DHCPServerPanel(AttributesPanel):
    title = _("DHCP Server")
    hide_when = {
        "stork_agent_group": lambda server: not stork_enabled(),
        "stork_server": lambda server: not stork_enabled(),
        "ha_url": lambda server: not server.ha_relationship_id,
        "ha_auto_failover": lambda server: not server.ha_relationship_id,
        "http_socket": lambda server: not server.ctrl_socket_http_enabled,
        "ctrl_socket_auth_user": lambda server: not server.ctrl_socket_http_enabled,
        "ctrl_socket_auth_password": lambda server: (
            not server.ctrl_socket_auth_rendered or server.ctrl_socket_auth_password_by_reference
        ),
        "ctrl_socket_auth_password_ref": lambda server: (
            not server.ctrl_socket_auth_rendered or not server.ctrl_socket_auth_password_by_reference
        ),
        "ctrl_socket_unix_path": lambda server: not server.ctrl_socket_unix_enabled,
    }

    name = attrs.TextAttr("name")
    description = attrs.TextAttr("description")
    ip_address = attrs.TemplatedAttr(
        "ip_address", template_name="netbox_dhcp_kea_plugin/attrs/server_ip.html", label=_("IP Address")
    )
    status = attrs.ChoiceAttr("status")
    kea_version = attrs.TemplatedAttr(
        "effective_kea_version",
        template_name="netbox_dhcp_kea_plugin/attrs/kea_version.html",
        label=_("Kea Version"),
    )
    service = attrs.TemplatedAttr(
        "pk", template_name="netbox_dhcp_kea_plugin/attrs/server_service.html", label=_("Application Service")
    )
    ha_relationship = attrs.RelatedObjectAttr("ha_relationship", linkify=True, label=_("HA Relationship"))
    ha_role = attrs.ChoiceAttr("ha_role", label=_("HA Role"))
    ha_url = attrs.TextAttr("ha_url", label=_("HA URL"))
    ha_auto_failover = attrs.BooleanAttr("ha_auto_failover", label=_("HA Auto Failover"))
    pki_fqdn = PKIFQDNAttr("pki_fqdn", dns_integration=lambda: _pki_dns_integration(), label=_("PKI FQDN"))
    hook_groups = attrs.RelatedObjectListAttr("hook_groups", linkify=True)
    stork_agent_group = attrs.RelatedObjectAttr("stork_agent_group", linkify=True)
    stork_server = attrs.TemplatedAttr(
        "stork_agent_group.stork_server", template_name="netbox_dhcp_kea_plugin/attrs/stork_server.html"
    )
    ctrl_socket_type = attrs.ChoiceAttr("ctrl_socket_type", label=_("Control Socket"))
    http_socket = attrs.TemplatedAttr(
        "pk", template_name="netbox_dhcp_kea_plugin/attrs/http_socket.html", label=_("HTTP Socket")
    )
    ctrl_socket_auth_user = DefaultedAttr(
        "ctrl_socket_auth_user", label=_("HTTP Socket User"), default_label=_("No authentication")
    )
    ctrl_socket_auth_password = SecretSetAttr("ctrl_socket_auth_password", label=_("HTTP Socket Password"))
    ctrl_socket_auth_password_ref = attrs.TextAttr(
        "ctrl_socket_auth_password_ref", label=_("HTTP Socket Password Reference"), style="font-monospace"
    )
    ctrl_socket_unix_path = attrs.TextAttr("ctrl_socket_unix_path", label=_("Unix Socket"))


def _pki_dns_integration():
    from netbox_dhcp_kea_plugin.views.servers import _pki_dns_integration_active

    return _pki_dns_integration_active()


class DHCPServerProxyPanel(AttributesPanel):
    # The egress port only matters once the proxy is on.
    hide_when = {
        "ha_egress_base_port": lambda server: not server.ha_proxy_enabled,
        "exporter_proxied": lambda server: not (stork_enabled() and server.stork_agent_group_id),
        "shared_proxy_port": lambda server: not server.proxy_routes,
        "ctrl_socket_proxy_path": lambda server: not (server.shared_proxy_port and server.ctrl_socket_proxied),
        "exporter_proxy_path": lambda server: not (server.shared_proxy_port and server.exporter_proxied),
    }

    title = hinted(
        _("Reverse Proxy"),
        _(
            "Each of these moves one listener to loopback so a local proxy can bind the public address on its "
            "port. They are independent: a host may front its HA channel without fronting its control API. With "
            "a shared port, the control socket and the Stork exporter are served there, each under its path."
        ),
    )

    ha_proxy_enabled = attrs.TemplatedAttr(
        "ha_proxy_enabled",
        template_name="netbox_dhcp_kea_plugin/attrs/ha_proxy.html",
        label=hinted(
            _("HA Reverse Proxy"),
            _("Owned by the HA relationship, not this server — it is all or nothing for the cluster."),
        ),
    )
    ha_egress_base_port = attrs.NumericAttr("ha_egress_base_port", label=_("HA Egress Base Port"))
    ctrl_socket_proxy_enabled = attrs.BooleanAttr("ctrl_socket_proxy_enabled", label=_("Control Socket Proxy"))
    exporter_proxied = attrs.BooleanAttr(
        "exporter_proxied",
        label=hinted(
            _("Stork Exporter Proxy"),
            _(
                "Set on the Stork agent group, for all its servers, and in effect on a host with the HA "
                "reverse proxy. The Prometheus exporter then binds 127.0.0.1 instead of the group's address, "
                "leaving the public address on that port free for the proxy."
            ),
        ),
    )
    shared_proxy_port = attrs.NumericAttr(
        "shared_proxy_port", label=hinted(_("Shared Proxy Port"), _("Set on the HA relationship."))
    )
    ctrl_socket_proxy_path = attrs.TextAttr("ctrl_socket_proxy_path", label=_("Control Socket Path"))
    exporter_proxy_path = attrs.TextAttr(
        "stork_agent_group.prometheus_exporter_proxy_path",
        label=hinted(_("Stork Exporter Path"), _("Set on the Stork agent group.")),
    )


class DHCPServerReservationDefaultsPanel(FromPrimaryPanel):
    title = _("Reservation Mode Defaults")

    reservations_global = attrs.BooleanAttr("reservations_global")
    reservations_in_subnet = attrs.BooleanAttr("reservations_in_subnet", label=_("Reservations In-Subnet"))
    reservations_out_of_pool = attrs.BooleanAttr("reservations_out_of_pool", label=_("Reservations Out-of-Pool"))


class DHCPServerBootPanel(AttributesPanel):
    """The global next server, server hostname and boot file name."""

    title = _("Boot Options")
    hide_when = BOOT_ROWS_HIDDEN

    next_server_address = next_server_address_attr()
    next_server = attrs.TextAttr("next_server")
    server_hostname = attrs.TextAttr("server_hostname")
    boot_file_name = attrs.TextAttr("boot_file_name")


class DHCPServerLeasePanel(FromPrimaryPanel):
    title = _("Lease Handling")

    valid_lifetime = SecondsAttr("valid_lifetime")
    max_valid_lifetime = SecondsAttr("max_valid_lifetime")
    min_valid_lifetime = SecondsAttr(
        "min_valid_lifetime", label=_("Min Valid Lifetime"), inherited_label=_("Valid lifetime (KEA default)")
    )
    allocator = DefaultedChoiceAttr("allocator", default_label=_("Iterative (KEA default)"))
    adaptive_lease_time_threshold = DefaultedAttr(
        "adaptive_lease_time_threshold",
        default_label=_("Off"),
        label=hinted(
            _("Adaptive Lease Time Threshold"),
            _("Above this share of a subnet's pool addresses in use, new clients get the min valid lifetime."),
        ),
    )
    renew_timer = SecondsAttr(
        "renew_timer", label=_("Renew Timer (T1)"), inherited_label=_("Not sent (client chooses)")
    )
    rebind_timer = SecondsAttr(
        "rebind_timer", label=_("Rebind Timer (T2)"), inherited_label=_("Not sent (client chooses)")
    )
    decline_probation_period = SecondsAttr(
        "decline_probation_period",
        inherited_label=_("86400 seconds (KEA default)"),
        label=hinted(
            _("Decline Probation Period"),
            _(
                "How long an address stays unavailable after a client DECLINEs it. Global only — KEA has no "
                "per-subnet form of this setting."
            ),
        ),
    )


class DHCPServerDDNSPanel(AttributesPanel):
    title = _("DDNS")

    # The relationship's for a member, the primary's for the last two: each row says so
    effective_d2_daemon = InheritedFromHAAttr("effective_d2_daemon", inherited=_in_ha, label=_("D2 Daemon"))
    effective_ddns_enable_updates = InheritedFromHAAttr(
        "effective_ddns_enable_updates", inherited=_in_ha, is_boolean=True, label=_("Updates Enabled")
    )
    effective_ddns_policy = InheritedFromHAAttr("effective_ddns_policy", inherited=_in_ha, label=_("DDNS Policy"))
    ddns_max_queue_size = FromPrimaryAttr(
        DefaultedAttr("ddns_max_queue_size", default_label=_("1024 (KEA default)")), label=_("Max Queue Size")
    )
    ddns_user_context = FromPrimaryAttr(JSONAttr("ddns_user_context"), label=_("User Context"))


def secret_files_panel():
    """The secret files a configuration names, from ``secret_files`` in the view's context."""
    from netbox.ui.panels import TemplatePanel

    return TemplatePanel("netbox_dhcp_kea_plugin/panels/secret_files.html", title=_("Secret Files"))


def secret_files_context(list_files):
    """``secret_files``, ``secret_files_error`` and ``secret_dir`` for the secret files panel."""
    from netbox_dhcp_kea_plugin import secret_files

    try:
        return {"secret_files": list_files(), "secret_dir": secret_files.secret_dir()}
    except secret_files.SecretFileError as exc:
        return {"secret_files": [], "secret_files_error": str(exc), "secret_dir": secret_files.secret_dir()}


class ConfigProblemsPanel(panels.Panel):
    """What rendering found Kea would refuse or not do as set, from ``config_problems`` in the context."""

    template_name = "netbox_dhcp_kea_plugin/panels/config_problems.html"

    def __init__(self, **kwargs):
        kwargs.setdefault("title", _("Configuration problems"))
        super().__init__(**kwargs)

    def get_context(self, context):
        return {**super().get_context(context), "config_problems": context.get("config_problems")}

    def should_render(self, context):
        return bool(context["config_problems"])


def rendered_or_error(render):
    """``render()``, or None and the reason when a name gives a secret file no name.

    Such a name was saved before the plugin checked it; the page says so instead of failing.
    """
    from netbox_dhcp_kea_plugin import secret_files

    try:
        return render(), None
    except secret_files.SecretFileError as exc:
        return None, str(exc)


# Shown in place of a configuration that rendered_or_error() could not render
CONFIG_NOT_RENDERED = _("Not rendered: a name here gives no secret file name. Rename it; see Secret Files.")


def kea_config_panel(element_id, title=None, **kwargs):
    """A D2 configuration rendered by the view as ``d2_config``."""
    kwargs.setdefault("empty_message", CONFIG_NOT_RENDERED)
    return KeaJSONPanel(
        lambda _obj, ctx: ctx.get("d2_config"),
        title=title or _("kea-dhcp-ddns.conf"),
        element_id=element_id,
        **kwargs,
    )


class ErrorListPanel(panels.Panel):
    """One danger alert listing the strings in a context list, if there are any."""

    template_name = "netbox_dhcp_kea_plugin/panels/error_list.html"

    def __init__(self, context_key, heading):
        super().__init__()
        self.context_key = context_key
        self.heading = heading

    def get_context(self, context):
        return {**super().get_context(context), "errors": context.get(self.context_key), "heading": self.heading}

    def should_render(self, context):
        return bool(context["errors"])


class TSIGKeyPanel(AttributesPanel):
    title = _("TSIG Key")

    name = attrs.TextAttr("name", style="font-monospace")
    description = attrs.TextAttr("description")
    algorithm = attrs.ChoiceAttr("algorithm")
    digest_bits = attrs.NumericAttr("digest_bits")


class TSIGSecretPanel(AttributesPanel):
    title = _("Secret")

    secret_backend = attrs.ChoiceAttr("secret_backend", label=_("Backend"))
    secret = ViewableSecretAttr("pk", template_name="netbox_dhcp_kea_plugin/attrs/tsig_secret.html")


class D2DaemonPanel(AttributesPanel):
    title = _("D2 Daemon")

    name = attrs.TextAttr("name")
    description = attrs.TextAttr("description")
    listener_mode = attrs.ChoiceAttr("listener_mode")
    listener_address = attrs.TemplatedAttr("pk", template_name="netbox_dhcp_kea_plugin/attrs/d2_listener.html")
    port = attrs.NumericAttr("port")


class D2NCRPanel(AttributesPanel):
    title = _("NCR Settings")

    control_socket_path = attrs.TextAttr("control_socket_path", style="font-monospace")
    ncr_protocol = attrs.ChoiceAttr("ncr_protocol", label=_("NCR Protocol"))
    ncr_format = attrs.ChoiceAttr("ncr_format", label=_("NCR Format"))
    dns_server_timeout = DefaultedAttr(
        "dns_server_timeout",
        format_string="{} ms",
        default_label=_("500 ms (KEA default)"),
        label=_("DNS Server Timeout"),
    )
    servers = MethodListAttr("servers_using", linkify=True)
    hook_groups = attrs.RelatedObjectListAttr("hook_groups", linkify=True)


class LoggingPanel(AttributesPanel):
    """How a DHCP server or D2 daemon logs: the rendered ``loggers`` section."""

    title = _("Logging")
    hide_when = {
        "log_severity": lambda obj: not obj.logs_rendered,
        "log_debuglevel": lambda obj: not obj.logs_rendered or obj.log_severity != "DEBUG",
    }

    log_file = DefaultedAttr("log_file", label=_("Log File"), default_label=_("Off"), style="font-monospace")
    log_to_stdout = attrs.BooleanAttr("log_to_stdout", label=_("Log to Stdout"))
    log_severity = attrs.ChoiceAttr("log_severity", label=_("Severity"))
    log_debuglevel = attrs.NumericAttr("log_debuglevel", label=_("Debug Level"))


class DDNSDomainPanel(AttributesPanel):
    title = _("DDNS Domain")

    zone = attrs.RelatedObjectAttr("zone", linkify=True)
    scope = attrs.TemplatedAttr("pk", template_name="netbox_dhcp_kea_plugin/attrs/ddns_scope.html")
    always_include = attrs.BooleanAttr("always_include", label=_("Always Included"))
    direction = attrs.TextAttr("direction")
    tsig_key = attrs.RelatedObjectAttr("tsig_key", linkify=True, label=_("TSIG Key"))
    user_context = JSONAttr("user_context")


class DDNSServerOverridePanel(AttributesPanel):
    title = _("DDNS Server Override")

    ddns_domain = attrs.RelatedObjectAttr("ddns_domain", linkify=True, label=_("DDNS Domain"))
    nameserver = attrs.RelatedObjectAttr("nameserver", linkify=True)
    port = DefaultedAttr("port", default_label=_("53 (default)"))
    tsig_key = attrs.TemplatedAttr(
        "pk", template_name="netbox_dhcp_kea_plugin/attrs/override_tsig_key.html", label=_("TSIG Key")
    )
    description = attrs.TextAttr("description")


class DDNSPolicyPanel(AttributesPanel):
    title = _("DDNS Policy")

    name = attrs.TextAttr("name")
    description = attrs.TextAttr("description")


class DDNSPolicyFlagsPanel(AttributesPanel):
    title = _("Override Flags")

    ddns_send_updates = attrs.BooleanAttr("ddns_send_updates", label=_("Send Updates"))
    ddns_override_no_update = attrs.BooleanAttr("ddns_override_no_update", label=_("Override No Update"))
    ddns_override_client_update = attrs.BooleanAttr("ddns_override_client_update", label=_("Override Client Update"))
    ddns_update_on_renew = attrs.BooleanAttr("ddns_update_on_renew", label=_("Update on Renew"))
    ddns_replace_client_name = attrs.ChoiceAttr("ddns_replace_client_name", label=_("Replace Client Name"))


class DDNSPolicyHostnamePanel(AttributesPanel):
    title = _("Hostname")

    ddns_generated_prefix = attrs.TextAttr("ddns_generated_prefix", label=_("Generated Prefix"))
    ddns_qualifying_suffix = attrs.TextAttr("ddns_qualifying_suffix", label=_("Qualifying Suffix"))
    hostname_char_set = attrs.TextAttr("hostname_char_set", style="font-monospace")
    hostname_char_replacement = attrs.TextAttr("hostname_char_replacement", style="font-monospace")


class DDNSPolicyConflictPanel(AttributesPanel):
    title = _("Conflict Resolution")

    ddns_conflict_resolution_mode = attrs.ChoiceAttr("ddns_conflict_resolution_mode", label=_("Mode"))


class DDNSPolicyTTLPanel(AttributesPanel):
    title = _("TTL")

    ddns_ttl_percent = attrs.TextAttr("ddns_ttl_percent", label=_("TTL Percent"))
    ddns_ttl = attrs.NumericAttr("ddns_ttl", label=_("TTL"))
    ddns_ttl_min = attrs.NumericAttr("ddns_ttl_min", label=_("TTL Min"))
    ddns_ttl_max = attrs.NumericAttr("ddns_ttl_max", label=_("TTL Max"))


class StorkServerPanel(AttributesPanel):
    title = _("Stork Server")

    name = attrs.TextAttr("name")
    description = attrs.TextAttr("description")
    status = attrs.ChoiceAttr("status")
    ip_address = attrs.TemplatedAttr(
        "ip_address", template_name="netbox_dhcp_kea_plugin/attrs/server_ip.html", label=_("IP Address")
    )
    url = attrs.TemplatedAttr(
        "url", template_name="netbox_dhcp_kea_plugin/attrs/external_link.html", label=_("Stork URL")
    )
    stork_version = attrs.TextAttr("stork_version", label=_("Version"))
    log_level = attrs.ChoiceAttr("log_level")


class StorkRESTPanel(AttributesPanel):
    title = _("REST API Settings")

    rest_port = attrs.NumericAttr("rest_port", label=_("REST Port"))
    rest_base_url = attrs.TextAttr("rest_base_url", label=_("Base URL"), style="font-monospace")
    use_tls = attrs.BooleanAttr("use_tls", label=_("TLS Enabled"))
    endpoint = attrs.TemplatedAttr(
        "endpoint_host", template_name="netbox_dhcp_kea_plugin/attrs/stork_endpoint.html", label=_("Agent Endpoint")
    )
    enable_metrics = attrs.BooleanAttr("enable_metrics", label=_("Metrics Endpoint"))


class StorkDatabasePanel(AttributesPanel):
    title = _("Database Connection")

    db_host = attrs.TextAttr("db_host", label=_("DB Host"))
    db_port = attrs.NumericAttr("db_port", label=_("DB Port"))
    db_name = attrs.TextAttr("db_name", label=_("DB Name"))
    db_user = attrs.TextAttr("db_user", label=_("DB User"))
    db_ssl_mode = attrs.ChoiceAttr("db_ssl_mode", label=_("DB SSL Mode"))


class StorkIntegrationPanel(AttributesPanel):
    title = _("Integration")

    default_agent_registration = attrs.ChoiceAttr("default_agent_registration", label=_("Agent Registration"))
    grafana_url = attrs.TemplatedAttr(
        "grafana_url", template_name="netbox_dhcp_kea_plugin/attrs/external_link.html", label=_("Grafana URL")
    )


class StorkAgentGroupPanel(AttributesPanel):
    title = _("Stork Agent Group")

    name = attrs.TextAttr("name")
    description = attrs.TextAttr("description")
    operating_mode = attrs.ChoiceAttr("operating_mode")
    stork_server = DefaultedAttr("stork_server", default_label=_("None (Prometheus-only mode)"))
    log_level = attrs.ChoiceAttr("log_level")


class StorkAgentGRPCPanel(AttributesPanel):
    title = _("Agent gRPC Settings")

    agent_port = attrs.NumericAttr("agent_port")
    tls_cert_verification = attrs.TemplatedAttr(
        "skip_tls_cert_verification",
        template_name="netbox_dhcp_kea_plugin/attrs/negated_boolean.html",
        label=_("TLS Cert Verification"),
    )


class StorkPrometheusPanel(AttributesPanel):
    title = _("Prometheus Exporter")
    # The path only matters once the exporter is behind the proxy.
    hide_when = {"prometheus_exporter_proxy_path": lambda group: not group.prometheus_exporter_proxy_enabled}

    prometheus_exporter_address = attrs.TextAttr("prometheus_exporter_address", label=_("Listen Address"))
    prometheus_exporter_port = attrs.NumericAttr("prometheus_exporter_port", label=_("Port"))
    prometheus_per_subnet_stats = attrs.BooleanAttr("prometheus_per_subnet_stats", label=_("Per-Subnet Stats"))
    prometheus_exporter_proxy_enabled = attrs.BooleanAttr(
        "prometheus_exporter_proxy_enabled",
        label=hinted(
            _("Exporter Reverse Proxy"),
            _(
                "In effect on the hosts that have the reverse proxy: the members of an HA relationship with "
                "the HA reverse proxy on. Elsewhere the exporter keeps the listen address."
            ),
        ),
    )
    prometheus_exporter_proxy_path = attrs.TextAttr("prometheus_exporter_proxy_path", label=_("Exporter Path"))
