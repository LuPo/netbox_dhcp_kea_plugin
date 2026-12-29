"""DHCP servers."""

import ipaddress as ipaddress_module

from dcim.choices import DeviceStatusChoices
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.core.validators import RegexValidator
from django.db import models, router, transaction
from django.db.models import Prefetch, prefetch_related_objects
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from ipam.models import IPAddress, Service, ServiceTemplate
from netbox.models import NetBoxModel
from netbox.plugins import get_plugin_config

from netbox_dhcp_kea_plugin.compat import find_service_for_template, port_fields_from

from .boot import BootFieldsModel
from .common import (
    MEMBER_REFERENCE,
    StoredSecretsMixin,
    binding_problem,
    credential_problems,
    ddns_enabled,
    in_zone,
    is_kea_builtin_class,
    normalize_fqdn,
    pki_allowed_zone_suffixes,
    proxy_path_validator,
    secret_file_name_problem,
    validate_lease_timers,
    validate_user_context,
)
from .defaults import (
    get_default_decline_probation_period,
    get_default_reservations_global,
    get_default_reservations_in_subnet,
    get_default_reservations_out_of_pool,
    get_default_server_max_valid_lifetime,
    get_default_server_valid_lifetime,
)
from .hooks import HA_LIBRARY, hooks_to_load, join_library_path
from .leases import (
    ALLOCATOR_CHOICES,
    THRESHOLD_VALIDATORS,
    lifetime_problems,
    render_lease_keys,
    threshold_problem,
)
from .loggers import KeaLoggersModel
from .problems import ERROR, WARNING, ConfigProblem, duplicate_mac_problem, one_per_mac

# ha_tls renders https:// peer URLs, but the plugin sets none of the files Kea's HA TLS needs,
# and Kea refuses the URLs: "https scheme is not supported for server kea-a where TLS is disabled".
HA_TLS_UNSUPPORTED = (
    "HA TLS is not supported yet: Kea needs a trust anchor, certificate and key for it, which the plugin "
    "doesn't set, so Kea refuses the https:// peer URLs. Leave it off, and enable the HA reverse proxy on "
    "the relationship for TLS."
)


# A release train ("3.0") or a full version ("3.2.1")
KEA_VERSION_PATTERN = r"^[0-9]+\.[0-9]+(\.[0-9]+)?$"
kea_version_validator = RegexValidator(
    KEA_VERSION_PATTERN, "Enter a release train such as 3.0, or a full version such as 3.2.1."
)


def kea_version_tuple(version):
    """A Kea version as numbers to compare: "3.2" → (3, 2), "3.0.5" → (3, 0, 5).

    A value the field refuses gives (), which compares below every version:
    clean() still runs after the field's own validation has failed.
    """
    try:
        return tuple(int(part) for part in version.split("."))
    except ValueError:
        return ()


def default_kea_version():
    """The Kea version a server with a blank kea_version runs."""
    return get_plugin_config("netbox_dhcp_kea_plugin", "default_kea_version")


# What the members of an HA relationship have to agree on, beyond the subnets, client classes
# and global options. Each has one owner: see DHCPServer.setting_owner().
# These the primary sets, for every member:
PRIMARY_SETTINGS = (
    "valid_lifetime",
    "max_valid_lifetime",
    "min_valid_lifetime",
    "allocator",
    "adaptive_lease_time_threshold",
    "renew_timer",
    "rebind_timer",
    "decline_probation_period",
    "reservations_global",
    "reservations_in_subnet",
    "reservations_out_of_pool",
    "ddns_max_queue_size",
    "ddns_user_context",
)
# And these the relationship:
RELATIONSHIP_SETTINGS = ("d2_daemon", "ddns_enable_updates", "ddns_policy")


def order_client_classes(classes):
    """Client classes in the order a server's configuration lists them.

    Kea evaluates classes in that order, and refuses a test that uses
    member('X') when class X comes later ("Not defined client class"). So each
    class comes after the classes its test refers to; apart from that, by name.
    A class referred to but not among ``classes`` is left to Kea to report.
    """
    by_name = {cc.name: cc for cc in classes}
    ordered = []
    placed = set()
    # A reference cycle, which Kea refuses anyway, must not recurse forever
    visiting = set()

    def place(cc):
        if cc.name in placed or cc.name in visiting:
            return
        visiting.add(cc.name)
        for name in sorted(set(MEMBER_REFERENCE.findall(cc.test_expression or ""))):
            if name in by_name:
                place(by_name[name])
        visiting.discard(cc.name)
        placed.add(cc.name)
        ordered.append(cc)

    for name in sorted(by_name):
        place(by_name[name])
    return ordered


class DHCPServer(StoredSecretsMixin, KeaLoggersModel, BootFieldsModel, NetBoxModel):
    """ISC KEA DHCP Server instance"""

    KEA_LOGGER_NAME = "kea-dhcp4"
    secret_fields = ("ctrl_socket_auth_password",)

    HA_ROLE_CHOICES = (
        ("primary", "Primary"),
        ("secondary", "Secondary"),
        ("standby", "Standby"),
        ("backup", "Backup"),
    )

    name = models.CharField(max_length=100, unique=True)
    description = models.CharField(max_length=200, blank=True)
    kea_version = models.CharField(
        max_length=20,
        blank=True,
        default="",
        validators=[kea_version_validator],
        verbose_name="Kea version",
        help_text=(
            "Release train (3.0) or full version (3.2.1) this server runs. Blank follows its HA "
            "relationship, or else the plugin's default."
        ),
    )
    ip_address = models.ForeignKey(
        IPAddress,
        on_delete=models.PROTECT,
        related_name="dhcp_servers",
        help_text="IP address of the DHCP server (from NetBox IPAM)",
    )
    status = models.CharField(
        verbose_name=_("status"),
        max_length=50,
        choices=DeviceStatusChoices,
        default=DeviceStatusChoices.STATUS_ACTIVE,
        help_text="Operational status of this DHCP server",
    )
    service_template = models.ForeignKey(
        ServiceTemplate,
        on_delete=models.PROTECT,
        related_name="dhcp_servers",
        help_text="Application service template to create a service on the assigned object",
    )
    option_data = models.ManyToManyField(
        "OptionData",
        blank=True,
        related_name="dhcp_servers",
        help_text="Global option data for this DHCP server",
    )
    service = models.ForeignKey(
        Service,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="dhcp_servers",
        help_text="Auto-created Application Service (managed automatically)",
    )

    # Global KEA reservation mode defaults (subnets can override per-subnet)
    reservations_global = models.BooleanField(
        default=get_default_reservations_global,
        verbose_name="Reservations Global",
        help_text="Default: look for host reservations in the global scope (subnets can override)",
    )
    reservations_in_subnet = models.BooleanField(
        default=get_default_reservations_in_subnet,
        verbose_name="Reservations In-Subnet",
        help_text="Default: look for host reservations within subnets (subnets can override)",
    )
    reservations_out_of_pool = models.BooleanField(
        default=get_default_reservations_out_of_pool,
        verbose_name="Reservations Out-of-Pool",
        help_text="Default: exclude reserved addresses from dynamic pool allocation (subnets can override)",
    )

    # HA-related fields (optional - only set if server is part of an HA relationship)
    ha_relationship = models.ForeignKey(
        "DHCPHARelationship",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="servers",
        help_text="The HA relationship this server belongs to",
    )
    ha_role = models.CharField(
        max_length=20,
        choices=HA_ROLE_CHOICES,
        blank=True,
        help_text="Role in the HA relationship",
    )
    ha_address = models.CharField(
        max_length=255,
        blank=True,
        default="",
        verbose_name="HA Address",
        help_text="IP address for HA communication (e.g., 192.168.1.1)",
    )
    ha_port = models.PositiveIntegerField(
        default=8080,
        null=True,
        blank=True,
        verbose_name="HA Port",
        help_text="Port for HA communication (default: 8080)",
    )
    ha_tls = models.BooleanField(
        default=False,
        verbose_name="HA TLS",
        help_text="Not supported yet: leave it off, and enable the HA reverse proxy on the relationship for TLS",
    )
    ha_auto_failover = models.BooleanField(default=True, help_text="Enable automatic failover for this server in HA")
    # PKI identity.
    #
    # pki_record_id is a *soft* reference to a netbox_dns.Record — deliberately
    # not a ForeignKey. A string FK to an app that is not in INSTALLED_APPS is a
    # fields.E300/E307 system-check error, which aborts migrate and runserver, so
    # a real FK would make netbox-plugin-dns mandatory for everyone. Holding the
    # pk instead keeps the DNS plugin optional, and signals.py supplies the
    # integrity a FK would have given: the record cannot be deleted while bound,
    # deleting the server deletes the record, and renaming the record re-derives
    # pki_fqdn. Those signals are only connected when netbox_dns is importable.
    #
    # Named to read like Django's FK attname on purpose — it holds exactly that —
    # but do not add a `pki_record` ForeignKey beside it without renaming this.
    pki_record_id = models.PositiveIntegerField(
        null=True,
        blank=True,
        verbose_name="PKI DNS record",
        help_text="The netbox-plugin-dns record this identity is bound to, when that plugin is installed.",
    )
    pki_fqdn = models.CharField(
        max_length=253,
        blank=True,
        verbose_name="PKI FQDN",
        help_text=(
            "Resolved from the PKI DNS record when one is set. This is the certificate CN, "
            "the SAN peers pin, and the TLS SNI — one string, all three places."
        ),
    )
    ha_egress_base_port = models.PositiveIntegerField(
        default=18080,
        null=True,
        blank=True,
        verbose_name="HA egress base port",
        help_text=(
            "First loopback port used for outbound HA connections when the reverse proxy is "
            "enabled; one consecutive port per peer, ordered by peer name."
        ),
    )
    ctrl_socket_proxy_enabled = models.BooleanField(
        default=False,
        verbose_name="Control socket reverse proxy",
        help_text=(
            "Expose the HTTP control socket through the local reverse proxy. The socket itself "
            "must be bound to 127.0.0.1."
        ),
    )
    ctrl_socket_proxy_path = models.CharField(
        max_length=255,
        default="/control",
        validators=[proxy_path_validator],
        verbose_name="Control socket path",
        help_text=(
            "Path of the control socket on the shared proxy port, which the HA relationship sets. "
            "Not used without that port."
        ),
    )
    valid_lifetime = models.PositiveIntegerField(
        default=get_default_server_valid_lifetime,
        verbose_name="Valid lifetime",
        help_text="Default lease lifetime in seconds, applied where no subnet or class overrides it.",
    )
    max_valid_lifetime = models.PositiveIntegerField(
        default=get_default_server_max_valid_lifetime,
        verbose_name="Max valid lifetime",
        help_text="Upper bound KEA will honour when a client requests a specific lease time.",
    )
    min_valid_lifetime = models.PositiveIntegerField(
        null=True,
        blank=True,
        verbose_name="Min valid lifetime",
        help_text=(
            "Lower bound for a client that asks for a shorter lease, and the lease a new client of a busy "
            "pool gets with adaptive lease times. Leave blank for KEA's default, the valid lifetime."
        ),
    )
    allocator = models.CharField(
        max_length=20,
        blank=True,
        choices=ALLOCATOR_CHOICES,
        verbose_name="Allocator",
        help_text=(
            "How KEA picks a free address. Leave blank for KEA's default, iterative. Adaptive lease "
            "times need the free lease queue (flq)."
        ),
    )
    adaptive_lease_time_threshold = models.DecimalField(
        max_digits=3,
        decimal_places=2,
        null=True,
        blank=True,
        validators=THRESHOLD_VALIDATORS,
        verbose_name="Adaptive lease time threshold",
        help_text=(
            "Share of a subnet's pool addresses in use, above 0 up to 1, above which new clients get the "
            "min valid lifetime. Needs KEA 3.1.1 or later and the flq allocator. Leave blank for off."
        ),
    )
    renew_timer = models.PositiveIntegerField(
        null=True,
        blank=True,
        verbose_name="Renew timer (T1)",
        help_text="Seconds before the client begins renewing (T1). KEA sends it as option 58, and only when it is below the rebind timer. Leave blank to send nothing and let the client pick its own T1.",
    )
    rebind_timer = models.PositiveIntegerField(
        null=True,
        blank=True,
        verbose_name="Rebind timer (T2)",
        help_text="Seconds before the client begins rebinding (T2). KEA sends it as option 59, and only when it is below the valid lifetime. Leave blank to send nothing.",
    )
    ddns_max_queue_size = models.PositiveIntegerField(
        null=True,
        blank=True,
        verbose_name="DDNS max queue size",
        help_text=(
            "Maximum number of queued name-change requests before KEA starts dropping them. "
            "Leave blank for KEA's default of 1024."
        ),
    )
    ddns_user_context = models.JSONField(
        null=True,
        blank=True,
        verbose_name="DDNS user context",
        help_text='Arbitrary JSON object attached to the dhcp-ddns block as "user-context".',
    )
    decline_probation_period = models.PositiveIntegerField(
        null=True,
        blank=True,
        default=get_default_decline_probation_period,
        verbose_name="Decline probation period",
        help_text=(
            "Seconds an address stays unavailable after a client DECLINEs it. Leave blank "
            "for KEA's default of 86400 — a full day per declined address, which a client "
            "stuck in a decline loop will drain a pool with. Global only; KEA has no "
            "per-subnet form of this setting."
        ),
    )
    stork_agent_group = models.ForeignKey(
        "StorkAgentGroup",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="servers",
        help_text="Stork agent group configuration for this DHCP server",
    )
    d2_daemon = models.ForeignKey(
        "D2Daemon",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="servers",
        verbose_name="D2 daemon",
        help_text=(
            "D2 daemon this server forwards NCRs to. Not used while the server is in an HA "
            "relationship, which sets the daemon of its members."
        ),
    )
    ddns_enable_updates = models.BooleanField(
        default=True,
        verbose_name="DDNS updates",
        help_text=(
            "Globally enable DDNS updates on this DHCP server (dhcp-ddns.enable-updates). Not used while "
            "the server is in an HA relationship, which sets it for its members."
        ),
    )
    ddns_policy = models.ForeignKey(
        "DDNSPolicy",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="servers",
        verbose_name="DDNS policy",
        help_text=(
            "Server-level DDNS policy (ddns-* tunables). Not used while the server is in an HA "
            "relationship, which sets the policy of its members."
        ),
    )

    # Control Socket
    CTRL_SOCKET_TYPE_CHOICES = (
        ("", "Disabled"),
        ("http", "HTTP"),
        ("unix", "Unix"),
        ("both", "HTTP + Unix"),
    )

    ctrl_socket_type = models.CharField(
        max_length=10,
        choices=CTRL_SOCKET_TYPE_CHOICES,
        blank=True,
        default="",
        verbose_name="Control socket type",
        help_text="Type of control socket to enable for this KEA server",
    )
    ctrl_socket_http_address = models.CharField(
        max_length=255,
        default="127.0.0.1",
        blank=True,
        verbose_name="HTTP socket address",
        help_text="IP address for the HTTP control socket (e.g., 127.0.0.1)",
    )
    ctrl_socket_http_port = models.PositiveIntegerField(
        default=8000,
        null=True,
        blank=True,
        verbose_name="HTTP socket port",
        help_text="Port number for the HTTP control socket (e.g., 8000)",
    )
    ctrl_socket_unix_path = models.CharField(
        max_length=255,
        default="/var/run/kea/kea-dhcp4-socket",
        blank=True,
        verbose_name="Unix socket path",
        help_text="File path for the Unix domain socket (e.g., /var/run/kea/kea-dhcp4-socket)",
    )
    # HTTP basic authentication on the HTTP control socket. Kea 3.2 refuses an
    # HTTP socket with neither TLS nor authentication, and a user or password
    # written into the configuration: both come from files the deployment
    # writes (secret_files.py). Separate from the HA credentials.
    ctrl_socket_auth_user = models.CharField(
        max_length=100,
        blank=True,
        verbose_name="Control socket user",
        help_text=(
            "User the HTTP control socket requires. Stork's agent picks a user starting with 'stork'. "
            "Leave blank for no authentication, which Kea 3.2 and later refuse."
        ),
    )
    ctrl_socket_auth_password = models.CharField(
        max_length=100,
        blank=True,
        verbose_name="Control socket password",
        help_text="Password for the control socket user. Leave blank to generate a random one.",
    )
    ctrl_socket_auth_password_backend = models.CharField(
        max_length=20,
        choices=(
            ("plaintext", "Plaintext (stored in NetBox DB)"),
            ("vault", "OpenBao / Vault (by reference)"),
        ),
        default="plaintext",
        verbose_name="Control socket password backend",
        help_text="Where the password comes from. 'Vault' gives the deployment a reference, so it never enters NetBox.",
    )
    ctrl_socket_auth_password_ref = models.CharField(
        max_length=512,
        blank=True,
        verbose_name="Control socket password reference",
        help_text="OpenBao reference, <path>#<field>, e.g. dhcp/site-a/kea-a-control#password. Used with the vault backend.",
    )

    @property
    def ctrl_socket_http_enabled(self):
        """Return True if HTTP control socket is enabled."""
        return self.ctrl_socket_type in ("http", "both")

    @property
    def ctrl_socket_unix_enabled(self):
        """Return True if Unix control socket is enabled."""
        return self.ctrl_socket_type in ("unix", "both")

    @property
    def ctrl_socket_auth_password_by_reference(self):
        return self.ctrl_socket_auth_password_backend == "vault"

    @property
    def ctrl_socket_auth_rendered(self):
        """Whether the configuration has an HTTP control socket with authentication."""
        return self.ctrl_socket_http_enabled and bool(self.ctrl_socket_auth_user)

    def _generate_ctrl_socket_password_if_empty(self):
        """Give a control socket user with a stored, empty password a random one.

        Nobody types it: Kea and Stork's agent read it from the file the
        deployment writes.
        """
        import secrets as _secrets

        if (
            self.ctrl_socket_auth_user
            and not self.ctrl_socket_auth_password_by_reference
            and not self.ctrl_socket_auth_password
        ):
            self.ctrl_socket_auth_password = _secrets.token_urlsafe(32)

    class Meta:
        ordering = ("name",)
        verbose_name = "DHCP Server"
        verbose_name_plural = "DHCP Servers"
        permissions = [
            ("view_secret_dhcpserver", "Can view the control socket password"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["ip_address", "service_template"],
                name="unique_ip_address_service_template",
            )
        ]

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("plugins:netbox_dhcp_kea_plugin:dhcpserver", args=[self.pk])

    def get_status_color(self):
        """Return the color associated with the current status for badge display."""
        return DeviceStatusChoices.colors.get(self.status, "secondary")

    def pki_record(self):
        """Resolve the bound netbox_dns record, or None.

        Returns None when nothing is bound, when netbox_dns is not installed, or
        when the row has gone missing — callers treat all three the same way.
        """
        if not self.pki_record_id:
            return None
        try:
            from netbox_dns.models import Record as DNSRecord
        except ImportError:
            return None
        return DNSRecord.objects.filter(pk=self.pki_record_id).first()

    @staticmethod
    def normalize_pki_fqdn(value):
        """Normalise a PKI identity. See :func:`normalize_fqdn`."""
        return normalize_fqdn(value)

    def save(self, *args, **kwargs):
        self._generate_ctrl_socket_password_if_empty()
        # A bound record is the authority; otherwise normalise whatever was typed.
        bound = self.pki_record()
        if bound is not None:
            self.pki_fqdn = self.normalize_pki_fqdn(bound.fqdn)
        else:
            self.pki_fqdn = self.normalize_pki_fqdn(self.pki_fqdn)

        # Check if this is a new instance or service_template changed
        creating = self.pk is None
        old_template = None
        if not creating:
            old_instance = DHCPServer.objects.filter(pk=self.pk).first()
            if old_instance:
                old_template = old_instance.service_template

        with transaction.atomic(using=router.db_for_write(DHCPServer)):
            # Reconcile the auto-created Application Service whenever a template is
            # set. This covers three cases: a fresh server, a template change, and
            # recovery when the back-reference was nulled (Service deleted with
            # on_delete=SET_NULL) but the template is still present. Before the
            # server's own save, so that its change log entry holds the link:
            # NetBox Branching merges a server by that entry, without this save().
            if self.service_template and (self.service_template != old_template or self.service_id is None):
                self._link_service_from_template()
            super().save(*args, **kwargs)

    def _link_service_from_template(self):
        """Point ``self.service`` at the Application Service for this server's
        IP parent object, creating it from the template if needed. The caller
        saves the server.

        Idempotent: links an existing matching Service rather than duplicating
        it, and sets the FK whenever a template is set and the IP has a parent
        object.
        """
        if not self.ip_address or not self.ip_address.assigned_object:
            return  # IP not assigned to anything

        # Get the parent object (device or VM) via the interface's parent_object
        parent_object = self.ip_address.assigned_object.parent_object

        if not parent_object:
            return

        # Link the matching Service if it already exists; otherwise create it.
        service = find_service_for_template(parent_object, self.service_template)
        if service is None:
            service = Service.objects.create(
                parent_object_type=ContentType.objects.get_for_model(parent_object),
                parent_object_id=parent_object.pk,
                name=self.service_template.name,
                description=self.service_template.description or f"DHCP Server: {self.name}",
                **port_fields_from(self.service_template),
            )
        if self.ip_address not in service.ipaddresses.all():
            service.ipaddresses.add(self.ip_address)
        self.service = service

    def delete(self, *args, **kwargs):
        """Delete the auto-created Application Service when DHCPServer is deleted."""
        service_to_delete = self.service
        result = super().delete(*args, **kwargs)
        if service_to_delete:
            service_to_delete.delete()
        return result

    @property
    def ha_url(self):
        """Reconstruct the full HA URL from address, port, and TLS fields.

        Returns:
            str: Full URL like 'http://192.168.1.1:8080/' or empty string if no address set.
        """
        if not self.ha_address:
            return ""
        scheme = "https" if self.ha_tls else "http"
        port = self.ha_port or 8080
        return f"{scheme}://{self.ha_address}:{port}/"

    def ha_peers(self):
        """Return the other servers in this HA relationship, ordered by name.

        The order defines the egress port assignment, so it must be stable and
        identical wherever it is computed.
        """
        if not self.ha_relationship_id:
            return []
        return sorted(
            (server for server in self.ha_relationship.servers.all() if server.pk != self.pk),
            key=lambda server: server.name,
        )

    def ha_egress_port(self, peer):
        """Return the loopback port KEA dials to reach *peer* through the proxy."""
        base = self.ha_egress_base_port or 18080
        for index, other in enumerate(self.ha_peers()):
            if other.pk == peer.pk:
                return base + index
        return None

    @property
    def ha_proxy_enabled(self):
        """Whether this server's HA traffic goes through a local reverse proxy.

        Owned by the relationship, not the member: a cluster with the proxy on
        some members and off others cannot work in either direction, so the flag
        is read here rather than stored per server.
        """
        if not self.ha_relationship_id:
            return False
        return self.ha_relationship.ha_proxy_enabled

    @property
    def ctrl_socket_proxied(self):
        """Whether the reverse proxy publishes the HTTP control socket."""
        return self.ctrl_socket_proxy_enabled and self.ctrl_socket_http_enabled

    @property
    def exporter_proxied(self):
        """Whether the reverse proxy publishes the Stork agent's Prometheus exporter on this host.

        The agent group turns that on for all its servers, and it applies where a host has
        the reverse proxy; elsewhere the exporter keeps the group's address.
        """
        if not self.stork_agent_group_id:
            return False
        return self.stork_agent_group.exporter_proxied_on(self)

    @property
    def shared_proxy_port(self):
        """The port the control socket and the Stork exporter share, each under a path, or None.

        The HA relationship sets it, and it counts while the relationship's reverse proxy is on.
        """
        if not self.ha_proxy_enabled:
            return None
        return self.ha_relationship.proxy_path_port

    @property
    def proxy_routes(self):
        """The services published under a path on the shared proxy port.

        Empty without a shared port. Kea's control socket answers on any path, and the
        exporter on /metrics only, so each route names the path to ask the service for.
        """
        if not self.shared_proxy_port:
            return []
        routes = []
        if self.ctrl_socket_proxied:
            routes.append(
                {
                    "name": "control",
                    "path": self.ctrl_socket_proxy_path,
                    "upstream_port": self.ctrl_socket_http_port,
                    "upstream_path": "/",
                }
            )
        if self.exporter_proxied:
            routes.append(
                {
                    "name": "exporter",
                    "path": self.stork_agent_group.prometheus_exporter_proxy_path,
                    "upstream_port": self.stork_agent_group.prometheus_exporter_port,
                    "upstream_path": "/metrics",
                }
            )
        return routes

    @property
    def ha_proxy(self):
        """Return the reverse-proxy plan for this server.

        Consumed by Ansible (through the dynamic inventory) to build the Envoy
        listeners. Both the KEA configuration and the proxy configuration are
        derived from this one place so the two cannot disagree.
        """
        if not self.ha_proxy_enabled:
            return {"enabled": False}

        # On a shared port each service is a route, and has no public port of its own.
        routes = self.proxy_routes

        ctrl_port = None
        if self.ctrl_socket_proxied and not routes:
            ctrl_port = self.ctrl_socket_http_port

        # The exporter moves to loopback when proxied, so the proxy has to know
        # which port to bind publicly and forward — same contract as ctrl_port.
        exporter_port = None
        if self.exporter_proxied and not routes:
            exporter_port = self.stork_agent_group.prometheus_exporter_port

        return {
            "enabled": True,
            "public_address": self.ha_address,
            "public_port": self.ha_port or 8080,
            "internal_address": "127.0.0.1",
            "internal_port": self.ha_port or 8080,
            "ctrl_port": ctrl_port,
            "exporter_port": exporter_port,
            "paths": {"port": self.shared_proxy_port, "routes": routes} if routes else None,
            "peers": [
                {
                    "name": peer.name,
                    "egress_port": self.ha_egress_port(peer),
                    "upstream_address": peer.ha_address,
                    "upstream_port": peer.ha_port or 8080,
                    # The peer's PKI identity: the egress cluster address, the
                    # TLS SNI, and the exact SAN matcher are all this one string.
                    # An address cannot serve here — SNI cannot carry one at all
                    # (RFC 6066) — which is why sni is no longer ha_address.
                    "fqdn": peer.pki_fqdn,
                    "sni": peer.pki_fqdn,
                }
                for peer in self.ha_peers()
            ],
        }

    @property
    def relay_targets(self):
        """DHCP relay target IPs (ip helper-address values) for this server.

        For an HA member, returns every peer's IP so relays can target the
        whole relationship; for a standalone server, just its own IP.
        """
        targets = []
        if self.ha_relationship_id:
            for peer in self.ha_relationship.servers.all():
                if peer.ip_address:
                    targets.append(str(peer.ip_address.address.ip))
        elif self.ip_address:
            targets.append(str(self.ip_address.address.ip))
        return targets

    def clean(self):
        """Validate HA and control socket configuration."""
        super().clean()
        self._secrets_follow_main_in_a_branch()

        # The control socket's credentials go into a directory named after the server
        problem = secret_file_name_problem(self, "DHCP server")
        if problem:
            raise ValidationError({"name": problem})

        # If ha_relationship is set, ha_role and ha_address are required
        if self.ha_relationship:
            if not self.ha_role:
                raise ValidationError({"ha_role": "HA role is required when server is part of an HA relationship."})
            if not self.ha_address:
                raise ValidationError(
                    {"ha_address": "HA address is required when server is part of an HA relationship."}
                )
            if not self.ha_port:
                raise ValidationError({"ha_port": "HA port is required when server is part of an HA relationship."})

        # Validate ha_address is a valid IP address (when provided)
        if self.ha_address:
            try:
                ipaddress_module.ip_address(self.ha_address)
            except ValueError:
                raise ValidationError(
                    {"ha_address": "HA address must be a valid IP address (e.g., 192.168.1.1)."}
                ) from None

        # Validate control socket configuration
        if self.ctrl_socket_http_enabled:
            if not self.ctrl_socket_http_address:
                raise ValidationError(
                    {"ctrl_socket_http_address": "HTTP socket address is required when HTTP control socket is enabled."}
                )
            if not self.ctrl_socket_http_port:
                raise ValidationError(
                    {"ctrl_socket_http_port": "HTTP socket port is required when HTTP control socket is enabled."}
                )

        # Validate ctrl_socket_http_address is a valid IP address (when provided)
        if self.ctrl_socket_http_address:
            try:
                ipaddress_module.ip_address(self.ctrl_socket_http_address)
            except ValueError:
                raise ValidationError(
                    {"ctrl_socket_http_address": "HTTP socket address must be a valid IP address (e.g., 127.0.0.1)."}
                ) from None

        # Validate HA port and HTTP socket port are different (when both are actively in use)
        if (
            self.ctrl_socket_http_enabled
            and self.ha_port
            and self.ctrl_socket_http_port
            and self.ha_port == self.ctrl_socket_http_port
        ):
            raise ValidationError(
                {
                    "ha_port": "HA port must be different from the HTTP control socket port.",
                    "ctrl_socket_http_port": "HTTP control socket port must be different from the HA port.",
                }
            )

        if self.ctrl_socket_unix_enabled:
            if not self.ctrl_socket_unix_path:
                raise ValidationError(
                    {"ctrl_socket_unix_path": "Unix socket path is required when Unix control socket is enabled."}
                )

        self._validate_ctrl_socket_auth()

        logging_problems = self.logging_problems()
        if logging_problems:
            raise ValidationError(logging_problems)

        self._validate_settings_set_elsewhere()
        # What its primary sets for this server is checked there. What the server has stored
        # of it is not used, and it could not correct it: a change is refused above. A server
        # that is added brings its own along, and only now has the fields to correct them.
        sets_its_own = self.settings_source is self
        checks_its_own = sets_its_own or self.pk is None
        if checks_its_own:
            validate_lease_timers(self.renew_timer, self.rebind_timer, self.valid_lifetime)
        lease_problems = self.lease_problems()
        if checks_its_own and not sets_its_own:
            lease_problems = {**self._brought_lease_problems(), **lease_problems}
        if lease_problems:
            raise ValidationError(lease_problems)
        self._validate_boot_fields()
        if checks_its_own:
            validate_user_context(self.ddns_user_context, "ddns_user_context")

        # Validate the PKI identity
        self._validate_pki_identity()

        if self.ha_tls:
            raise ValidationError({"ha_tls": HA_TLS_UNSUPPORTED})

        # Validate this server against the relationship's reverse-proxy setting
        if self.ha_proxy_enabled:
            errors = self.proxy_problems()
            if errors:
                raise ValidationError(errors)

        if self.ctrl_socket_proxy_enabled:
            errors = {}
            if not self.ctrl_socket_http_enabled:
                errors["ctrl_socket_proxy_enabled"] = (
                    "The control socket reverse proxy requires the HTTP control socket to be enabled."
                )
            elif self.ctrl_socket_http_address not in ("127.0.0.1", "::1"):
                errors["ctrl_socket_http_address"] = (
                    "The HTTP control socket must be bound to 127.0.0.1 when the reverse proxy is enabled — "
                    "the proxy binds the public address on the same port."
                )
            if errors:
                raise ValidationError(errors)

        # Validate no port conflicts between KEA daemon ports and Stork agent group ports
        if self.stork_agent_group:
            self._validate_stork_port_conflicts()
        self._validate_proxy_routes()

        self._validate_ha_change_keeps_objects_served()

    def rendering_servers(self):
        """The servers whose configuration has this server's settings and subnets.

        Itself, and for the primary of an HA relationship every other member too.
        """
        if not (self.ha_relationship_id and self.ha_role == "primary"):
            return [self]
        return [self, *(member for member in self.ha_relationship.servers.order_by("name") if member.pk != self.pk)]

    def lease_problems(self):
        """What KEA would refuse or ignore in the lifetimes and adaptive lease times, keyed by field.

        The settings are those in effect, which in an HA relationship are the primary's:
        what another member has stored of them is not checked, as nothing uses it. A
        problem this server cannot solve itself, being its primary's, has no field
        (NON_FIELD_ERRORS). Each member runs its own Kea version, so the primary's
        threshold is held against every member's.

        Covers the subnets this server serves too: a subnet takes the min valid
        lifetime and allocator in effect where its own are blank.
        """
        source = self.settings_source
        own = source is self
        servers = self.rendering_servers()

        def field(name):
            return name if own else NON_FIELD_ERRORS

        def threshold_problems(threshold, allocator):
            """(cause, server, message): "kea_version" for each server that refuses it, "allocator" once."""
            for server in servers:
                problem = threshold_problem(threshold, allocator, server.effective_kea_version)
                if problem:
                    yield problem[0], server, problem[1]
                    if problem[0] == "allocator":
                        return

        errors = {}
        for name, message in lifetime_problems(
            source.min_valid_lifetime, source.valid_lifetime, source.max_valid_lifetime
        ).items():
            errors.setdefault(field(name), message if own else f"Primary {source}: {message}")

        for cause, server, message in threshold_problems(source.adaptive_lease_time_threshold, source.allocator):
            if own:
                # Its own threshold, which another member's Kea may refuse too
                name = "adaptive_lease_time_threshold"
                message = message if server is self else f"Server {server}: {message}"
            else:
                # Its primary's threshold leaves it its Kea version to change
                name = "kea_version" if cause == "kea_version" else NON_FIELD_ERRORS
                message = f"Primary {source} sets an adaptive lease time threshold. {message}"
            errors.setdefault(name, message)
        if self.pk is None and own:
            # It has no subnets yet. A member that is added gets its primary's.
            return errors

        for subnet in self.get_effective_subnet_items():
            if (
                subnet.min_valid_lifetime is None
                and source.min_valid_lifetime is not None
                and source.min_valid_lifetime > subnet.valid_lifetime
            ):
                errors.setdefault(
                    field("min_valid_lifetime"),
                    f"Subnet {subnet} has a valid lifetime of {subnet.valid_lifetime}, below "
                    f"{'this minimum' if own else f'the minimum of primary {source}'}, "
                    "which it takes as it sets none of its own. KEA would refuse the configuration.",
                )
            for cause, server, message in threshold_problems(
                subnet.adaptive_lease_time_threshold, subnet.allocator or source.allocator
            ):
                if server is not self:
                    name, message = NON_FIELD_ERRORS, f"Server {server}: {message}"
                elif cause == "kea_version":
                    name = "kea_version"
                else:
                    name = field("allocator")
                errors.setdefault(name, f"Subnet {subnet}: {message}")
        return errors

    def _brought_lease_problems(self):
        """What is wrong with the lease settings a server brings into an HA relationship, keyed by field.

        Its primary's are in effect, so these are stored for the day it leaves, and are
        held to what a server of its own is held to.
        """
        errors = lifetime_problems(self.min_valid_lifetime, self.valid_lifetime, self.max_valid_lifetime)
        problem = threshold_problem(self.adaptive_lease_time_threshold, self.allocator, self.effective_kea_version)
        if problem:
            errors["adaptive_lease_time_threshold"] = problem[1]
        return errors

    def set_elsewhere_message(self, name, owner):
        """Why this server cannot change `name`, which `owner` sets for it."""
        label = self._meta.get_field(name).verbose_name
        label = label[:1].upper() + label[1:]
        if owner is self.ha_relationship:
            return f"{label} is set on HA relationship '{owner}', for all its members. Change it there."
        return f"{label} comes from {owner}, the primary of HA relationship '{self.ha_relationship}'. Change it there."

    def _validate_settings_set_elsewhere(self):
        """Refuse a change to a setting another object sets for this server.

        The value would be stored and never used. What the server has stored stays as
        it is, and counts again when it leaves its HA relationship. A server that is
        added is not checked: it has nothing stored yet.
        """
        if not self.pk:
            return
        elsewhere = self.settings_set_elsewhere()
        if not elsewhere:
            return
        stored = DHCPServer.objects.filter(pk=self.pk).first()
        if stored is None:
            return
        errors = {}
        for name, owner in elsewhere.items():
            model_field = self._meta.get_field(name)
            if getattr(self, model_field.attname) != getattr(stored, model_field.attname):
                errors[name] = self.set_elsewhere_message(name, owner)
        if errors:
            raise ValidationError(errors)

    def _validate_ctrl_socket_auth(self):
        """Validate the control socket credentials, and require them where Kea does.

        Kea 3.2 and later refuse an HTTP control socket with neither TLS nor
        authentication, and the plugin renders no TLS on it.
        """
        from .ddns import TSIGKey

        self._generate_ctrl_socket_password_if_empty()
        by_reference = self.ctrl_socket_auth_password_by_reference
        errors = credential_problems(
            self.ctrl_socket_auth_user,
            "" if by_reference else self.ctrl_socket_auth_password,
            "ctrl_socket_auth_user",
            "ctrl_socket_auth_password",
            "control socket",
        )
        if by_reference:
            if self.ctrl_socket_auth_password:
                errors["ctrl_socket_auth_password"] = (
                    "Clear the stored password when the password comes from OpenBao, so NetBox no longer holds it."
                )
            if self.ctrl_socket_auth_user and not self.ctrl_socket_auth_password_ref:
                errors["ctrl_socket_auth_password_ref"] = "A password reference is required when a user is set."
            elif self.ctrl_socket_auth_password_ref:
                problem = TSIGKey.secret_ref_problem(self.ctrl_socket_auth_password_ref)
                if problem:
                    errors["ctrl_socket_auth_password_ref"] = problem
        elif self.ctrl_socket_auth_password and not self.ctrl_socket_auth_user:
            errors["ctrl_socket_auth_user"] = "A user is required when a control socket password is set."
        if (
            self.ctrl_socket_http_enabled
            and not self.ctrl_socket_auth_user
            and kea_version_tuple(self.effective_kea_version) >= (3, 2)
        ):
            errors["ctrl_socket_auth_user"] = (
                f"This server runs Kea {self.effective_kea_version}, which refuses an HTTP control socket "
                "without authentication. Set a user, e.g. stork-api."
            )
        if errors:
            raise ValidationError(errors)

    def _validate_boot_fields(self):
        """The boot fields' own rules, and none on a member configured from its HA primary.

        The members render the primary's, as they do its global options, so a
        failover doesn't change where clients boot from. Not tied to one field:
        the edit form has none of them for such a member.
        """
        problems = self.boot_problems()
        if problems:
            raise ValidationError(problems)
        if self.has_boot_fields and not self.configures_itself():
            raise ValidationError(
                f"Server '{self.name}' is configured from the primary of HA relationship "
                f"'{self.ha_relationship}', whose next server, server hostname and boot file name "
                "go to every member. Leave them blank here and set them on the primary."
            )

    def _held_objects_summary(self):
        """What this server holds itself, as text for a message; empty when it holds nothing."""
        subnet_count = self.subnet_items.count()
        class_count = self.client_classes.count()
        option_count = self.option_data.count()
        if not (subnet_count or class_count or option_count or self.has_boot_fields):
            return ""
        if self.has_boot_fields:
            return (
                f"{subnet_count} Subnet(s), {class_count} client class(es), {option_count} option data and boot fields"
            )
        return f"{subnet_count} Subnet(s), {class_count} client class(es), and {option_count} option data"

    def _validate_ha_change_keeps_objects_served(self):
        """Refuse an HA change that would stop a server's own objects from being served.

        The members of a relationship that has a primary are all configured from the
        primary's subnets, client classes and global options; whatever another member
        holds itself is left out of every configuration. Without a primary, each member
        is configured from what it holds. Three changes can therefore drop objects:

        1. a primary giving up its role while it holds any;
        2. a server that holds any joining a relationship that has a primary, as
           anything but primary;
        3. a server becoming primary while the member configurations are built from
           someone else's objects: the current primary's, or, when there is none, every
           other member's.
        """
        old_server = DHCPServer.objects.filter(pk=self.pk).first() if self.pk else None
        was_primary = old_server is not None and old_server.ha_role == "primary"
        was_in_this_relationship = old_server is not None and old_server.ha_relationship_id == self.ha_relationship_id

        current_primary = None
        if self.ha_relationship_id:
            current_primary = self.ha_relationship.servers.filter(ha_role="primary").exclude(pk=self.pk).first()

        # 1 and 2: this server's own objects
        demoted = was_primary and self.ha_role != "primary"
        joins_under_a_primary = (
            bool(self.ha_relationship_id)
            and not was_in_this_relationship
            and self.ha_role != "primary"
            and current_primary is not None
        )
        if self.pk and (demoted or joins_under_a_primary):
            held = self._held_objects_summary()
            if held and demoted:
                raise ValidationError(
                    f"Cannot change role from Primary: server '{self.name}' has {held} assigned. "
                    "Use 'Change primary' on the HA relationship, which moves these to the new primary "
                    "and swaps the two roles."
                )
            if held:
                raise ValidationError(
                    f"Cannot join HA relationship '{self.ha_relationship}' as {self.get_ha_role_display()}: "
                    f"server '{self.name}' has {held} assigned, and a non-primary member is configured from "
                    f"the primary's instead of its own. Assign them to the primary '{current_primary.name}' first."
                )

        # 3: the other members' objects
        becomes_primary = (
            bool(self.ha_relationship_id)
            and self.ha_role == "primary"
            and not (was_in_this_relationship and was_primary)
        )
        if not becomes_primary:
            return

        if current_primary is not None:
            held = current_primary._held_objects_summary()
            if held:
                if was_in_this_relationship:
                    remedy = "Use 'Change primary' on the HA relationship"
                else:
                    remedy = f"Add '{self.name}' in another role, then use 'Change primary' on the HA relationship"
                raise ValidationError(
                    f"Cannot make '{self.name}' the primary of HA relationship '{self.ha_relationship}': "
                    f"'{current_primary.name}' is its primary and has {held} assigned. "
                    f"{remedy}, which moves these and swaps the two roles."
                )
            return

        holders = []
        for member in self.ha_relationship.servers.exclude(pk=self.pk).order_by("name"):
            held = member._held_objects_summary()
            if held:
                holders.append(f"'{member.name}' ({held})")
        if holders:
            if self.pk:
                remedy = f"Assign these to '{self.name}' first."
            else:
                remedy = f"Add '{self.name}' in another role, assign these to it, then make it primary."
            raise ValidationError(
                f"Cannot make '{self.name}' the primary of HA relationship '{self.ha_relationship}': "
                "it has no primary yet, so each member is configured from what it holds itself, and "
                f"{', '.join(holders)} would no longer be. {remedy}"
            )

    def _validate_stork_port_conflicts(self):
        """Check for port conflicts between KEA daemon ports and Stork agent group ports."""
        group = self.stork_agent_group
        errors = {}

        # Collect active stork agent ports
        stork_ports = {}
        stork_ports[group.agent_port] = "Stork agent port"
        if group.operating_mode in ("both", "prometheus-only") and group.prometheus_exporter_port:
            stork_ports[group.prometheus_exporter_port] = "Stork Prometheus exporter port"

        # Check HTTP control socket port conflicts
        if self.ctrl_socket_http_enabled and self.ctrl_socket_http_port:
            if self.ctrl_socket_http_port in stork_ports:
                conflicting = stork_ports[self.ctrl_socket_http_port]
                errors["ctrl_socket_http_port"] = (
                    f"HTTP control socket port ({self.ctrl_socket_http_port}) conflicts with "
                    f"{conflicting} in Stork agent group '{group.name}'."
                )

        # Check HA port conflicts
        if self.ha_relationship and self.ha_port:
            if self.ha_port in stork_ports:
                conflicting = stork_ports[self.ha_port]
                errors["ha_port"] = (
                    f"HA port ({self.ha_port}) conflicts with {conflicting} in Stork agent group '{group.name}'."
                )

        # Check HA egress port conflicts — one loopback port per peer, so the
        # whole range has to stay clear of the Stork agent ports.
        if self.ha_proxy_enabled and self.ha_egress_base_port:
            peer_count = max(len(self.ha_peers()), 1)
            egress_ports = range(self.ha_egress_base_port, self.ha_egress_base_port + peer_count)
            clashes = [port for port in egress_ports if port in stork_ports]
            if clashes:
                errors["ha_egress_base_port"] = (
                    f"HA egress ports {list(egress_ports)} conflict with "
                    f"{stork_ports[clashes[0]]} in Stork agent group '{group.name}'."
                )

        if errors:
            raise ValidationError(errors)

    # The field of this server a problem with the shared proxy port is shown on, by kind
    PROXY_ROUTE_PROBLEM_FIELDS = {
        "ha_port": "ha_port",
        "ctrl_socket_http_port": "ctrl_socket_http_port",
        "agent_port": "stork_agent_group",
        "prometheus_exporter_port": "stork_agent_group",
        "paths": "ctrl_socket_proxy_path",
    }

    def proxy_route_problems(self):
        """What stands in the way of the shared proxy port on this server, as kind → reason.

        Nothing while nothing is published on the port. A kind is the listener that has
        the port already ("ha_port", "ctrl_socket_http_port", "agent_port",
        "prometheus_exporter_port"), or "paths" for two paths that overlap. The port is
        the HA relationship's and the exporter's path the Stork agent group's, so each of
        the three checks this when it is saved, and shows a problem on a field of its own.
        """
        routes = self.proxy_routes
        if not routes:
            return {}
        problems = {}

        # What else listens on the public address. A proxied service is on loopback, so its port is free.
        public = {self.ha_port or 8080: ("ha_port", "the HA port")}
        if self.ctrl_socket_http_enabled and self.ctrl_socket_http_address not in ("127.0.0.1", "::1"):
            public[self.ctrl_socket_http_port] = ("ctrl_socket_http_port", "the HTTP control socket")
        group = self.stork_agent_group if self.stork_agent_group_id else None
        if group is not None:
            if group.operating_mode != "prometheus-only":
                public[group.agent_port] = ("agent_port", "the Stork agent port")
            if group.runs_exporter and not self.exporter_proxied:
                public[group.prometheus_exporter_port] = (
                    "prometheus_exporter_port",
                    "the Stork agent's Prometheus exporter",
                )
        port = self.shared_proxy_port
        if port in public:
            kind, holder = public[port]
            problems[kind] = f"Shared proxy port {port} is taken by {holder}."

        if len(routes) == 2:
            control, exporter = (route["path"] for route in routes)
            if f"{control}/".startswith(f"{exporter}/") or f"{exporter}/".startswith(f"{control}/"):
                problems["paths"] = (
                    f"The control socket path ({control}) and the Stork exporter path ({exporter}) must "
                    "differ, and neither can lie under the other."
                )
        return problems

    def _validate_proxy_routes(self):
        """Check the shared proxy port and its paths, once something is published on it."""
        problems = self.proxy_route_problems()
        if problems:
            raise ValidationError({self.PROXY_ROUTE_PROBLEM_FIELDS[kind]: reason for kind, reason in problems.items()})

    def _validate_pki_identity(self):
        """Validate the PKI identity used to pin this host by SAN."""
        problem = binding_problem(self, "pki_record_id")
        if problem:
            raise ValidationError({"pki_record_id": problem})

        errors = {}
        # A bound record is the identity, as in save(): check the name it gives.
        bound = self.pki_record()
        fqdn = self.normalize_pki_fqdn(bound.fqdn if bound is not None else self.pki_fqdn)

        # An address can never be an identity: TLS SNI cannot carry one at all
        # (RFC 6066), and a SAN matcher built from it will never match.
        if fqdn:
            try:
                ipaddress_module.ip_address(fqdn)
            except ValueError:
                pass
            else:
                errors["pki_fqdn"] = (
                    f"'{fqdn}' is an IP address. The PKI identity must be a DNS name — TLS SNI "
                    "cannot carry an address (RFC 6066), so a certificate can never match one."
                )

        if errors:
            raise ValidationError(errors)

        if fqdn:
            self._check_pki_fqdn_against_dns(fqdn)

    def proxy_problems(self):
        """What this server lacks to sit behind an HA reverse proxy, by field.

        The server's clean() checks it when its relationship has the proxy on, and the
        relationship checks every member when it turns the proxy on.
        """
        problems = {}
        if not self.ha_address:
            problems["ha_address"] = "HA address is required when the HA reverse proxy is enabled."
        if not self.ha_egress_base_port:
            problems["ha_egress_base_port"] = "An egress base port is required when the HA reverse proxy is enabled."
        if self.ha_tls:
            problems["ha_tls"] = (
                "Leave HA TLS disabled: this server's HA relationship enables the reverse proxy, so KEA "
                "speaks plain HTTP to the proxy over loopback and the proxy owns the TLS connection."
            )
        # Without an identity the proxy cannot be configured at all, so fail here
        # rather than let the deployment render something that cannot handshake.
        if not self.normalize_pki_fqdn(self.pki_fqdn):
            problems["pki_fqdn"] = (
                "A PKI identity is required when the HA relationship enables the reverse proxy: "
                "peers pin each other by this exact name, and Envoy dials it as the SNI."
            )
        return problems

    def _check_pki_fqdn_against_dns(self, fqdn):
        """Enforce the configured issuable zones.

        Opt-in: ``pki_allowed_zone_suffixes`` is empty by default, which turns
        the check off. An operator who sets it is declaring which zones their CA
        will sign, so a name outside them is a save-time error rather than a log
        line nobody reads — the certificate request would fail later anyway, at
        a point much further from the person who typed the name.
        """
        suffixes = pki_allowed_zone_suffixes()
        if not suffixes:
            return

        if not any(in_zone(fqdn, suffix) for suffix in suffixes):
            listed = ", ".join(sorted(suffixes))
            raise ValidationError(
                {
                    "pki_fqdn": (
                        f"'{fqdn}' is outside the zones this PKI issues certificates for ({listed}). "
                        "Use a name in one of those zones, or add the new zone to the "
                        "pki_allowed_zone_suffixes plugin setting once the CA can sign it."
                    )
                }
            )

    def pki_identity_advisories(self):
        """Non-blocking observations about this host's PKI identity.

        Surfaced on the detail page rather than raised: a name can be perfectly
        valid while absent from NetBox's DNS records, because netbox_dns is
        optional and a deployment may manage those records elsewhere. Blocking
        on them would make the DNS plugin a de-facto requirement.
        """
        advisories = []
        fqdn = self.normalize_pki_fqdn(self.pki_fqdn)
        if not fqdn:
            return advisories

        try:
            from netbox_dns.models import Record as DNSRecord
        except ImportError:
            return advisories

        record = DNSRecord.objects.filter(fqdn__iexact=f"{fqdn}.", managed=False).first()
        if record is None:
            advisories.append(
                f"No unmanaged DNS record in NetBox matches the PKI FQDN '{fqdn}'. PKI onboarding "
                "resolves the name before minting a certificate and refuses one that does not resolve."
            )
        elif record.status != "active":
            advisories.append(f"The DNS record for PKI FQDN '{fqdn}' is {record.status}, not active.")
        return advisories

    def get_ha_config(self):
        """Generate HA configuration if this server is part of an HA relationship.

        Returns:
            dict: KEA high-availability configuration, or None if not in HA.
        """
        if not self.ha_relationship:
            return None

        return self.ha_relationship.to_kea_dict(this_server=self)

    def secret_files(self, derived=None):
        """The files this host's configurations read their secrets from."""
        from netbox_dhcp_kea_plugin import secret_files

        return secret_files.files_for_server(self, derived=derived)

    @property
    def effective_kea_version(self):
        """The Kea version this server runs.

        Its own while it has one, so that the members of an HA relationship can differ
        during an upgrade. Blank follows its HA relationship, and outside one the
        plugin's default_kea_version.
        """
        if self.kea_version:
            return self.kea_version
        if self.ha_relationship_id:
            return self.ha_relationship.effective_kea_version
        return default_kea_version()

    @property
    def settings_source(self):
        """The server whose PRIMARY_SETTINGS this one renders.

        In an HA relationship that is its primary, as for the subnets, client classes
        and global options (see config_source()), so that a failover changes no lease
        time. Outside HA, in a relationship without a primary, and for a member that is
        being made the primary, it is the server itself.
        """
        source = self.config_source()
        return self if self.ha_role == "primary" or source.pk == self.pk else source

    def setting_owner(self, name):
        """The object that sets ``name`` for this server: its HA relationship, its primary, or itself."""
        if name in RELATIONSHIP_SETTINGS and self.ha_relationship_id:
            return self.ha_relationship
        if name in PRIMARY_SETTINGS:
            return self.settings_source
        return self

    def setting_in_effect(self, name):
        """The value of ``name`` this server's configuration is rendered with."""
        return getattr(self.setting_owner(name), name)

    def settings_set_elsewhere(self):
        """The settings another object sets for this server, as {name: owner}.

        What the server has stored of them is not used: its form leaves them out,
        and clean() refuses a change to them.
        """
        if not self.ha_relationship_id:
            return {}
        owners = dict.fromkeys(RELATIONSHIP_SETTINGS, self.ha_relationship)
        source = self.settings_source
        if source is not self:
            owners.update(dict.fromkeys(PRIMARY_SETTINGS, source))
        return owners

    def unused_ddns_settings(self):
        """Why this member sends no DDNS updates, or none as its own settings say: a list of reasons.

        A member takes the D2 daemon and the DDNS policy from its HA relationship. One it
        has stored itself, in a relationship that sets none, is most likely what it used
        before the relationship became the only place for them.
        """
        if not self.ha_relationship_id:
            return []
        relationship = self.ha_relationship
        reasons = []
        if self.d2_daemon_id and not relationship.d2_daemon_id:
            reasons.append(
                f"The server's own D2 daemon ({self.d2_daemon}) is not used: the members of an HA relationship "
                f"take it from the relationship, and HA relationship '{relationship}' sets none, so this "
                "server sends no DDNS updates. Set the D2 daemon on the relationship."
            )
        if self.ddns_policy_id and not relationship.ddns_policy_id:
            reasons.append(
                f"The server's own DDNS policy ({self.ddns_policy}) is not used: the members of an HA "
                f"relationship take it from the relationship, and HA relationship '{relationship}' sets none. "
                "Set the DDNS policy on the relationship."
            )
        return reasons

    @property
    def effective_d2_daemon(self):
        """The D2 daemon this server sends its updates to: its HA relationship's, or outside HA its own."""
        return self.setting_in_effect("d2_daemon")

    @property
    def effective_ddns_policy(self):
        """The DDNS policy rendered at the Dhcp4 root: its HA relationship's, or outside HA its own."""
        return self.setting_in_effect("ddns_policy")

    @property
    def effective_ddns_enable_updates(self):
        """Whether the ``dhcp-ddns`` block enables updates: its HA relationship's value, or outside HA its own."""
        return self.setting_in_effect("ddns_enable_updates")

    def effective_ddns_block(self):
        """Build the ``dhcp-ddns`` block for kea-dhcp4/6, or None if not configured."""
        daemon = self.effective_d2_daemon
        if daemon is None:
            return None
        block = {
            "enable-updates": self.effective_ddns_enable_updates,
            "server-ip": daemon.listener_ip,
            "server-port": daemon.port,
            "ncr-protocol": daemon.ncr_protocol,
            "ncr-format": daemon.ncr_format,
        }
        source = self.settings_source
        if source.ddns_max_queue_size is not None:
            block["max-queue-size"] = source.ddns_max_queue_size
        if source.ddns_user_context:
            block["user-context"] = source.ddns_user_context
        return block

    def derived_ddns(self):
        """The DDNS domains this server's names and addresses fall in.

        See ``netbox_dhcp_kea_plugin.ddns.derive_for_server``.
        """
        from netbox_dhcp_kea_plugin.ddns import derive_for_server

        return derive_for_server(self)

    def runs_local_d2(self):
        """Whether this host runs its own D2, configured from this server."""
        daemon = self.effective_d2_daemon
        return daemon is not None and daemon.is_local and bool(self.effective_ddns_enable_updates)

    def d2_kea_dict(self, derived=None):
        """This host's ``kea-dhcp-ddns.conf``, or None when it runs no D2.

        Only a server using a local D2 daemon with updates enabled gets one; a
        remote daemon is configured as a whole (``D2Daemon.to_kea_dict``).
        """
        if not self.runs_local_d2():
            return None
        if derived is None:
            derived = self.derived_ddns()
        return self.effective_d2_daemon.render(derived.domain_list)

    def get_ha_primary(self):
        """Get the primary server in this server's HA relationship, if any.

        Returns:
            DHCPServer: The primary server, or None if not in HA or this is the primary.
        """
        source = self.config_source()
        return source if source.pk != self.pk else None

    def get_unconditional_classes(self):
        """The server's classes without a test that no subnet or pool has to list, for its checks.

        A class that a reservation profile gives is left out: its reservations assign it.
        """
        return self.client_classes.filter(
            test_expression="", only_in_additional_list=False, reservation_profiles__isnull=True
        )

    def get_unused_only_in_additional_list_classes(self):
        """Get client classes with only_in_additional_list=True that are not used in any subnet or pool.

        For HA standby/secondary servers, this always returns an empty list since they inherit
        Subnets from the primary server.

        Returns:
            list: List of ClientClass instances that have only_in_additional_list=True
                  but are not referenced in any subnet's client_class,
                  evaluate_additional_classes, or any pool's client_class /
                  evaluate_additional_classes.
        """
        # Skip a member that the primary's objects configure: its own are not rendered
        if not self.configures_itself():
            return []

        # Get all classes with only_in_additional_list=True assigned to this server.
        # One that a reservation profile gives is used: a reservation assigns a class
        # whatever lists it.
        only_in_list_classes = list(
            self.client_classes.filter(only_in_additional_list=True, reservation_profiles__isnull=True)
        )

        if not only_in_list_classes:
            return []

        # Get all classes referenced in subnets and pools (use effective subnets for HA).
        # Loaded for all the subnets at once: each subnet used to take four queries.
        subnets = (
            self.get_effective_subnet_items()
            .select_related("client_class")
            .prefetch_related(
                "evaluate_additional_classes",
                "subnet_pools__client_class",
                "subnet_pools__evaluate_additional_classes",
            )
        )
        used_class_ids = set()
        for subnet_item in subnets:
            # Subnet-level: restricting client_class + evaluate_additional_classes
            for cc in subnet_item.get_all_subnet_client_classes():
                used_class_ids.add(cc.id)
            # Also check pool-level client classes
            for cc in subnet_item.get_all_pool_client_classes():
                used_class_ids.add(cc.id)

        # Find classes that are not used
        unused_classes = [cc for cc in only_in_list_classes if cc.id not in used_class_ids]
        return unused_classes

    def get_unreachable_subnet_restrictions(self):
        """Get subnets whose restricting client_class has only_in_additional_list=True.

        KEA evaluates the subnet-level ``client-class`` restriction *after*
        global class evaluation.  Classes with ``only-in-additional-list``
        are skipped during global evaluation and there is no higher scope
        that could list them in ``evaluate-additional-classes``, so no
        client would ever match — making the subnet permanently unreachable.

        For HA standby/secondary servers this always returns an empty list
        since they inherit subnets from the primary server.

        Returns:
            list[Subnet]: Subnets with an unreachable restricting class.
        """
        if not self.configures_itself():
            return []

        unreachable = []
        for subnet in self.get_effective_subnet_items().select_related("client_class"):
            if subnet.client_class_id and subnet.client_class.only_in_additional_list:
                unreachable.append(subnet)
        return unreachable

    def get_unreachable_pool_restrictions(self):
        """Get subnet pools whose restricting client_class has
        only_in_additional_list=True and is NOT listed in the parent
        subnet's evaluate_additional_classes.

        At pool level, KEA checks the ``client-class`` restriction after
        evaluating the subnet's ``evaluate-additional-classes``.  An
        ``only-in-additional-list`` class used as a pool restriction is
        therefore valid *only* if the parent subnet explicitly lists it in
        ``evaluate_additional_classes`` (triggering its evaluation before
        pool selection).  Without that, KEA never evaluates the class and
        no client can obtain addresses from the pool.

        For HA standby/secondary servers this always returns an empty list
        since they inherit subnets from the primary server.

        Returns:
            list[SubnetPool]: Pools with an unreachable restricting class.
        """
        if not self.configures_itself():
            return []

        unreachable = []
        for subnet in self.get_effective_subnet_items().prefetch_related(
            "evaluate_additional_classes",
            "subnet_pools__client_class",
        ):
            # Pre-compute the set of class IDs the subnet evaluates additionally
            # From the prefetched classes: values_list() would query again for every subnet
            subnet_eval_ids = {cc.pk for cc in subnet.evaluate_additional_classes.all()}

            for pool in subnet.subnet_pools.all():
                if (
                    pool.client_class_id
                    and pool.client_class.only_in_additional_list
                    and pool.client_class_id not in subnet_eval_ids
                ):
                    unreachable.append(pool)
        return unreachable

    def is_ha_primary(self):
        """Check if this server is the primary in its HA relationship.

        Returns:
            bool: True if primary or not in HA, False if secondary/standby/backup.
        """
        if not self.ha_relationship:
            return True  # Not in HA, treat as primary
        return self.ha_role == "primary"

    def configures_itself(self):
        """Whether this server's own subnets, client classes and global options configure it.

        True outside HA and for the primary. In a relationship without a primary each
        member renders its own objects (see get_effective_subnet_items()), so it is true
        for every member then: its form keeps those fields and its checks run.
        """
        return self.ha_role == "primary" or self.config_source().pk == self.pk

    def config_source(self):
        """The server whose subnets, client classes and global options this one renders.

        In an HA relationship that is its primary, so all members serve the same.
        Outside HA, and in a relationship that has no primary, it is the server itself.
        The one place this rule is written: the get_effective_* methods, forms, views
        and filters all ask here.
        """
        if not self.ha_relationship_id:
            return self
        primary = self.ha_relationship.get_primary_server()
        # This object, not a second copy of its row: what is being saved is what is checked
        if primary is None or primary.pk == self.pk:
            return self
        return primary

    def get_effective_subnet_items(self):
        """The subnets this server serves: those of its config_source()."""
        return self.config_source().subnet_items.all()

    def get_effective_client_classes(self):
        """The client classes this server uses: those of its config_source()."""
        return self.config_source().client_classes.all()

    def get_effective_option_data(self):
        """The global option data this server uses: that of its config_source()."""
        return self.config_source().option_data.all()

    @staticmethod
    def _unknown_member_problems(classes):
        """An error for each member() of a class the configuration lacks: Kea refuses the test."""
        names = {cc.name for cc in classes}
        problems = []
        for cc in sorted(classes, key=lambda cc: cc.name):
            unknown = sorted(
                {
                    name
                    for name in MEMBER_REFERENCE.findall(cc.test_expression or "")
                    if name not in names and not is_kea_builtin_class(name)
                }
            )
            if unknown:
                listed = ", ".join(f"member('{name}')" for name in unknown)
                problems.append(
                    ConfigProblem(
                        ERROR,
                        f"The test uses {listed}, a class this server's configuration does not have, "
                        "and Kea refuses the configuration. Add the class to the server, or to a subnet or "
                        "pool of it.",
                        cc,
                    )
                )
        return problems

    def config_problems(self):
        """What Kea would refuse in this server's configuration, or not do as set, as ConfigProblems.

        What rendering finds (see to_kea_dict()), then the checks the server's page
        shows in its own panels, and those of its HA relationship and D2 daemon.
        """
        from netbox_dhcp_kea_plugin import secret_files

        problems = []
        try:
            self.to_kea_dict(problems)
        except secret_files.SecretFileError as exc:
            problems.append(ConfigProblem(ERROR, str(exc), self))

        for message in {**self.lease_problems(), **self.logging_problems()}.values():
            problems.append(ConfigProblem(ERROR, message, self))
        if self.ha_relationship_id:
            relationship = self.ha_relationship
            problems.extend(
                ConfigProblem(ERROR, message, relationship) for message in relationship.configuration_errors()
            )
        daemon = self.effective_d2_daemon if ddns_enabled() else None
        if daemon is not None:
            problems.extend(ConfigProblem(ERROR, message, daemon) for message in daemon.configuration_errors())
        if ddns_enabled():
            problems.extend(ConfigProblem(WARNING, message, self) for message in self.unused_ddns_settings())

        for subnet in self.get_unreachable_subnet_restrictions():
            problems.append(
                ConfigProblem(
                    WARNING,
                    f"The subnet's restricting class {subnet.client_class} is only in additional lists, and nothing "
                    "can list it for a subnet: no client matches, so the subnet is unreachable.",
                    subnet,
                )
            )
        for pool in self.get_unreachable_pool_restrictions():
            problems.append(
                ConfigProblem(
                    WARNING,
                    f"The pool's restricting class {pool.client_class} is only in additional lists, and its subnet "
                    "does not list it: no client matches, so the pool is unreachable.",
                    pool,
                )
            )
        for cc in self.get_unused_only_in_additional_list_classes():
            problems.append(
                ConfigProblem(
                    WARNING,
                    "The class is only in additional lists, and no subnet or pool lists it: it never matches.",
                    cc,
                )
            )
        if self.configures_itself():
            for cc in self.get_unconditional_classes():
                problems.append(
                    ConfigProblem(
                        WARNING, "The class has no test and is evaluated for every packet: it matches all.", cc
                    )
                )
        problems.extend(ConfigProblem(WARNING, message, self) for message in self.pki_identity_advisories())
        return problems

    def get_hooks_libraries(self, process="kea-dhcp4"):
        """Get all hooks-libraries entries for this server.

        Collects hooks from all associated hook groups, filtered by the
        specified process type, and deduplicates by library path.

        Args:
            process: KEA process identifier (default: 'kea-dhcp4')

        Returns:
            List of dictionaries suitable for KEA hooks-libraries configuration
        """
        return [
            hook.to_kea_dict(hook_group.library_path)
            for hook, hook_group in hooks_to_load(self.hook_groups.all(), process)
        ]

    def hook_problems(self):
        """A ConfigProblem for each hook library Kea would not load for this server, or is not given."""
        problems = []
        left_out = []
        for hook, _hook_group in hooks_to_load(self.hook_groups.all(), "kea-dhcp4", left_out):
            message = hook.load_problem(self.effective_kea_version)
            if message:
                problems.append(ConfigProblem(ERROR, message, hook))
        for hook in left_out:
            problems.append(
                ConfigProblem(
                    WARNING,
                    f"The hook is left out: the plugin gives Kea {HA_LIBRARY} itself, for the members of an HA "
                    "relationship. Delete the hook.",
                    hook,
                )
            )
        return problems

    def _resolve_ha_library_path(self, library_name):
        """The ``library`` of a hook the plugin adds for HA.

        When HA is enabled, the HA hook (``libdhcp_ha.so``) and its
        prerequisite (``libdhcp_lease_cmds.so``) must be added to the
        configuration. Their directory follows the hook groups assigned to
        this server:

        1. If one of the assigned hook groups already contains a ``Hook``
           whose ``library_name`` matches *library_name*, that group's
           ``library_path`` is used. This way, a hook that is explicitly
           managed through a group always uses that group's directory.
           Not for the HA library, which no hook names.
        2. Otherwise, if all the server's hook groups share one
           ``library_path``, that one is used.
        3. Otherwise (no hook groups, or groups with different directories)
           the bare file name is used, which Kea looks up in its own hooks
           directory.

        An empty ``library_path`` gives the bare file name too.

        Args:
            library_name: Library filename (e.g. ``libdhcp_ha.so``).

        Returns:
            str: The library path or file name for the Kea configuration.
        """
        hook_groups = list(self.hook_groups.prefetch_related("hooks").all())

        # 1. A group that lists the library decides its directory
        if library_name != HA_LIBRARY:
            for group in hook_groups:
                for hook in group.hooks.all():
                    if hook.library_name == library_name:
                        return hook.get_library_path(group.library_path)

        # 2. The one directory all the server's groups share; 3. else Kea's own
        distinct_paths = {group.library_path for group in hook_groups}
        directory = distinct_paths.pop() if len(distinct_paths) == 1 else ""
        return join_library_path(directory, library_name)

    def get_control_sockets(self):
        """Return the control-sockets list for KEA configuration.

        Returns a list of control socket dictionaries based on enabled socket types.
        Returns an empty list if no control sockets are enabled.
        """
        sockets = []
        if self.ctrl_socket_http_enabled:
            socket = {
                "socket-type": "http",
                "socket-address": self.ctrl_socket_http_address,
                "socket-port": self.ctrl_socket_http_port,
            }
            if self.ctrl_socket_auth_rendered:
                from netbox_dhcp_kea_plugin import secret_files

                # Kea 3.2 refuses a clear-text user or password here: both are files,
                # named relative to the directory.
                socket["authentication"] = {
                    "type": "basic",
                    "realm": "kea-control",
                    "directory": secret_files.control_dir(self),
                    "clients": [
                        {
                            "user-file": secret_files.CONTROL_USER_FILE,
                            "password-file": secret_files.CONTROL_PASSWORD_FILE,
                        }
                    ],
                }
            sockets.append(socket)
        if self.ctrl_socket_unix_enabled:
            sockets.append(
                {
                    "socket-type": "unix",
                    "socket-name": self.ctrl_socket_unix_path,
                }
            )
        return sockets

    def _config_sources(self):
        """The subnets, client classes and global options the configuration is built from, as lists,
        and what reservation profiles give the subnets' reservations.

        In HA they are the primary's. What rendering reads from each is loaded
        for all of them in a few queries; left to the loops in to_kea_dict, every
        subnet, class and option looked it up one query at a time.

        The classes are the server's, then the ones its reservations name through
        their profiles. Kea takes a reservation that names a class it has no definition
        of, and gives its host nothing for it: the definition holds the options. A class
        that is here for its reservations only comes without its test: see
        ClientClass.assigned_by_reservation().
        """
        from .options import OptionData
        from .subnets import (  # subnets imports this module
            load_reservation_addresses,
            load_reservation_profiles,
            prefetch_for_config,
        )

        subnets = list(self.get_effective_subnet_items())
        prefetch_for_config(subnets)
        # Only IPv4 prefixes are rendered, so only they need their reservations
        rendered_subnets = [subnet for subnet in subnets if subnet.prefix.prefix.version == 4]
        load_reservation_addresses(rendered_subnets)
        reservation_profiles = load_reservation_profiles(rendered_subnets)
        client_classes = list(self.get_effective_client_classes())
        own = {client_class.pk for client_class in client_classes}
        client_classes += sorted(
            (
                client_class.assigned_by_reservation()
                for client_class in reservation_profiles.classes_in_use()
                if client_class.pk not in own
            ),
            key=lambda client_class: client_class.name,
        )
        prefetch_related_objects(
            client_classes, Prefetch("option_data", queryset=OptionData.for_config()), "next_server_address"
        )
        global_option_data = list(self.get_effective_option_data())
        # As OptionData.for_config() loads them
        prefetch_related_objects(
            global_option_data,
            "vendor_option_space",
            "definition__vendor_option_space",
            "ip_sources__ip_source",
        )
        return subnets, client_classes, global_option_data, reservation_profiles

    def to_kea_dict(self, problems=None):
        """Return a complete KEA Dhcp4 configuration dictionary for this server.

        It carries no secret: the HA password and the control socket's
        credentials are files the deployment writes (``secret_files``).

        In HA mode, this method uses get_effective_* methods to pull configuration
        from the primary server, ensuring all HA peers have identical subnet configs.

        A reservation whose MAC address another one in the same list has is left
        out, since Kea refuses the configuration otherwise. ``problems``, a list,
        gets a ConfigProblem for each, and for what else Kea would refuse or not do
        as set: see config_problems().

        The keys are added in the order Kea's own examples have them, and the
        demo snapshots compare the text, so the order below is part of the output.
        """
        dhcp4 = self._kea_server_keys()
        # The primary's in HA, as the global options are
        self.config_source().render_boot_keys(dhcp4)

        # The effective items, which respect HA configuration
        subnet_items, client_classes, option_data, reservation_profiles = self._config_sources()
        used_options, vendor_spaces = self._options_in_use(subnet_items, client_classes, option_data)
        # All classes go in the global client-classes list: only-in-additional-list
        # tells Kea which of them not to evaluate for every packet.
        used_classes = self._classes_in_use(subnet_items, client_classes)

        global_option_data = [opt.to_kea_dict() for opt in option_data]
        if global_option_data:
            dhcp4["option-data"] = global_option_data

        option_defs = self._kea_option_defs(used_options, vendor_spaces, used_classes)
        if option_defs:
            dhcp4["option-def"] = option_defs

        if used_classes:
            dhcp4["client-classes"] = [cc.to_kea_dict() for cc in order_client_classes(used_classes)]
            if problems is not None:
                problems.extend(self._unknown_member_problems(used_classes))

        subnets, global_reservations = self._kea_subnets(subnet_items, problems)
        if subnets:
            dhcp4["subnet4"] = subnets
        if global_reservations:
            dhcp4["reservations"] = global_reservations
        if problems is not None:
            problems.extend(reservation_profiles.problems())

        hooks_libraries = self._kea_hooks_libraries()
        if hooks_libraries:
            dhcp4["hooks-libraries"] = hooks_libraries
        if problems is not None:
            problems.extend(self.hook_problems())

        # DDNS: emit connection block + server-level policy overrides.
        # Kea resolves the override chain at packet-processing time —
        # subnet- and pool-level overrides are emitted separately in
        # Subnet.to_kea_dict() / SubnetPool.apply_to_pool_dict().
        # With enable_ddns off nothing of it renders, nor does the D2 it would send to.
        if ddns_enabled():
            ddns_block = self.effective_ddns_block()
            if ddns_block is not None:
                dhcp4["dhcp-ddns"] = ddns_block
            eff_policy = self.effective_ddns_policy
            if eff_policy is not None:
                dhcp4.update(eff_policy.to_kea_overrides())

        return {"Dhcp4": dhcp4}

    def _kea_server_keys(self):
        """The Dhcp4 keys the server's fields give: lifetimes, reservation modes, sockets and loggers.

        The lifetimes and reservation modes are the primary's in HA (see settings_source);
        the sockets, the loggers and the Kea version are each member's own.
        """
        source = self.settings_source
        dhcp4 = {
            "interfaces-config": {
                "interfaces": ["*"],  # Placeholder - should be configured per deployment
            },
            "valid-lifetime": source.valid_lifetime,
            "max-valid-lifetime": source.max_valid_lifetime,
            # Global reservation mode defaults (subnets can override per-subnet)
            "reservations-global": source.reservations_global,
            "reservations-in-subnet": source.reservations_in_subnet,
            "reservations-out-of-pool": source.reservations_out_of_pool,
        }

        # Omitted rather than defaulted, so the rendered config does not assert a
        # value the operator never chose.
        render_lease_keys(
            dhcp4,
            source.min_valid_lifetime,
            source.allocator,
            source.adaptive_lease_time_threshold,
            self.effective_kea_version,
        )
        if source.decline_probation_period is not None:
            dhcp4["decline-probation-period"] = source.decline_probation_period
        if source.renew_timer is not None:
            dhcp4["renew-timer"] = source.renew_timer
        if source.rebind_timer is not None:
            dhcp4["rebind-timer"] = source.rebind_timer

        # Add control sockets if configured
        control_sockets = self.get_control_sockets()
        if control_sockets:
            dhcp4["control-sockets"] = control_sockets

        loggers = self.kea_loggers()
        if loggers:
            dhcp4["loggers"] = loggers
        return dhcp4

    @staticmethod
    def _options_in_use(subnet_items, client_classes, option_data):
        """Every option the configuration sets, wherever it is set, and the vendor option spaces they are in.

        On a subnet, on its pools, on a class of either, on a class of the server, or globally.
        """
        options = set()
        vendor_spaces = set()

        def use(found):
            for opt in found:
                options.add(opt)
                if opt.vendor_option_space:
                    vendor_spaces.add(opt.vendor_option_space)

        for subnet_item in subnet_items:
            use(subnet_item.option_data.all())
            # Subnet-level client classes (restricting + evaluate-additional)
            for cc in subnet_item.get_all_subnet_client_classes():
                use(cc.option_data.all())
            use(subnet_item.get_all_pool_option_data())
            for cc in subnet_item.get_all_pool_client_classes():
                use(cc.option_data.all())
        for cc in client_classes:
            use(cc.option_data.all())
        use(option_data)
        return options, vendor_spaces

    @staticmethod
    def _classes_in_use(subnet_items, client_classes):
        """Every client class the configuration names: on a subnet, on a pool, or assigned to the server."""
        classes = set()
        for subnet_item in subnet_items:
            # Subnet-level: restricting client_class + evaluate_additional_classes
            classes.update(subnet_item.get_all_subnet_client_classes())
            classes.update(subnet_item.get_all_pool_client_classes())
        classes.update(client_classes)
        return classes

    @staticmethod
    def _kea_option_defs(options, vendor_spaces, classes):
        """The option definitions the configuration needs, one per code and space, in a stable order."""
        option_defs = []
        seen = set()

        def define(entry):
            key = (entry.get("code"), entry.get("space"))
            if key not in seen:
                seen.add(key)
                option_defs.append(entry)

        # From vendor spaces, their definitions loaded for all of them: a query each otherwise
        vendor_spaces = list(vendor_spaces)
        prefetch_related_objects(vendor_spaces, "option_definitions")
        for vendor_space in vendor_spaces:
            for definition in vendor_space.option_definitions.all():
                define(definition.to_kea_dict())

        # From option data that uses custom (non-standard) definitions in dhcp4/dhcp6 space
        for opt in options:
            if opt.definition and not opt.definition.is_standard:
                define(opt.definition.to_kea_dict())

        # Options sent in option 125 (VIVSO), wherever they are set: Kea reads them from
        # the space vendor-<enterprise id>, and refuses one it finds no definition for there.
        for opt in options:
            vivso_definition = opt.vivso_definition()
            if vivso_definition is not None:
                define(vivso_definition)

        # From client classes - add their suboption definitions (Option 43 and VIVSO spaces).
        # The option 43 definition itself lives in the class: see ClientClass.get_kea_option43_def().
        for cc in classes:
            for entry in cc.get_kea_option_defs():
                define(entry)

        # The sets above iterate in an order that follows primary keys, so the same
        # objects could render in a different order after an unrelated change.
        # Kea doesn't mind the order of option-def; sorted, the output is stable.
        return sorted(option_defs, key=lambda d: (d.get("space", ""), d.get("code", 0), d.get("name", "")))

    def _kea_subnets(self, subnet_items, problems):
        """The subnet4 list, and the global reservations of the subnets that have theirs there.

        A subnet's reservations are global when its effective reservations_global
        is on, set on the subnet or inherited from the server.
        """
        subnets = []
        global_entries = []
        for subnet_item in subnet_items:
            # Only include IPv4 prefixes
            if subnet_item.prefix.prefix.version == 4:
                # For the Kea this server runs, which need not be that of the subnet's own server
                subnets.append(subnet_item.to_kea_dict(problems, kea_version=self.effective_kea_version))
                if subnet_item.effective_reservations_global:
                    global_entries.extend(subnet_item.global_reservation_entries())
            elif problems is not None:
                problems.append(
                    ConfigProblem(
                        WARNING,
                        "The subnet is on an IPv6 prefix, and the configuration is Dhcp4 only, so it is left out.",
                        subnet_item,
                    )
                )

        # Global reservations have no address, so one MAC address in two subnets is one host twice
        kept, left_out = one_per_mac(global_entries)
        if problems is not None:
            problems.extend(
                duplicate_mac_problem(entry, winner, "the global reservations", self) for entry, winner in left_out
            )
        global_reservations = [{k: v for k, v in kea.items() if k != "ip-address"} for kea, _metadata in kept]
        return subnets, global_reservations

    def _kea_hooks_libraries(self):
        """The hooks-libraries list: the server's hook groups, then what its HA relationship needs."""
        hooks_libraries = self.get_hooks_libraries("kea-dhcp4")

        ha_config = self.get_ha_config()
        if ha_config:
            # Track libraries already added from hook groups
            seen_libraries = {h.get("library") for h in hooks_libraries}

            # Add lease_cmds hook if not already present (required for HA)
            lease_cmds_lib = self._resolve_ha_library_path("libdhcp_lease_cmds.so")
            if lease_cmds_lib not in seen_libraries:
                hooks_libraries.append({"library": lease_cmds_lib})
                seen_libraries.add(lease_cmds_lib)

            # The HA hook with the relationship's configuration: no hook group gives this library
            hooks_libraries.append(
                {
                    "library": self._resolve_ha_library_path(HA_LIBRARY),
                    "parameters": {"high-availability": [ha_config]},
                }
            )
        return hooks_libraries
