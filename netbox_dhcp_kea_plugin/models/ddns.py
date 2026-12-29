"""DDNS: TSIG keys, D2 daemons, DDNS domains, server overrides and policies."""

import posixpath
import re

from django.core.exceptions import ValidationError
from django.db import models
from django.urls import reverse
from ipam.models import IPAddress
from netbox.models import NetBoxModel

from .common import StoredSecretsMixin, secret_file_name_problem, validate_tsig_key_name, validate_user_context
from .defaults import get_default_secret_backend
from .hooks import hooks_to_load
from .loggers import KeaLoggersModel
from .servers import DHCPServer

TSIG_ALGORITHM_CHOICES = (
    ("HMAC-MD5", "HMAC-MD5"),
    ("HMAC-SHA1", "HMAC-SHA1"),
    ("HMAC-SHA224", "HMAC-SHA224"),
    ("HMAC-SHA256", "HMAC-SHA256"),
    ("HMAC-SHA384", "HMAC-SHA384"),
    ("HMAC-SHA512", "HMAC-SHA512"),
)

TSIG_SECRET_BACKEND_CHOICES = (
    ("plaintext", "Plaintext (stored in NetBox DB)"),
    ("vault", "OpenBao / Vault (by reference)"),
)

# KEA documents TCP as a value but supports only UDP, in D2 and in the DHCP
# servers' dhcp-ddns block alike.
NCR_PROTOCOL_CHOICES = (("UDP", "UDP"),)

NCR_FORMAT_CHOICES = (("JSON", "JSON"),)

DDNS_REPLACE_CLIENT_NAME_CHOICES = (
    ("never", "never"),
    ("always", "always"),
    ("when-present", "when-present"),
    ("when-not-present", "when-not-present"),
)

# Kea 3.0+ — ddns-conflict-resolution-mode replaces the deprecated
# boolean ddns-use-conflict-resolution. Do not emit the deprecated alias.
DDNS_CONFLICT_RESOLUTION_MODE_CHOICES = (
    ("check-with-dhcid", "check-with-dhcid"),
    ("no-check-with-dhcid", "no-check-with-dhcid"),
    ("check-exists-with-dhcid", "check-exists-with-dhcid"),
    ("no-check-without-dhcid", "no-check-without-dhcid"),
)


class TSIGKey(StoredSecretsMixin, NetBoxModel):
    """RFC 2845 TSIG key used to authenticate DNS UPDATE messages sent by D2.

    Secret storage is delegated to a pluggable backend (see
    ``secret_backends.py``) so the v1 plaintext model can be replaced later
    by Vault / external secret retrieval without any schema change.
    """

    secret_fields = ("secret_plaintext",)

    name = models.CharField(
        max_length=255,
        unique=True,
        validators=[validate_tsig_key_name],
        help_text="TSIG key name as it appears in Kea (e.g. 'd2.example.com.')",
    )
    description = models.CharField(max_length=200, blank=True)
    algorithm = models.CharField(
        max_length=20,
        choices=TSIG_ALGORITHM_CHOICES,
        default="HMAC-SHA256",
        help_text="TSIG HMAC algorithm",
    )
    digest_bits = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Truncated digest length in bits (optional; default is full length)",
    )
    secret_backend = models.CharField(
        max_length=20,
        choices=TSIG_SECRET_BACKEND_CHOICES,
        default=get_default_secret_backend,
        help_text="Where the raw secret is sourced from at config-emission time",
    )
    secret_plaintext = models.CharField(
        max_length=512,
        blank=True,
        default="",
        help_text=(
            "Base64-encoded TSIG secret (used when backend is 'plaintext'). "
            "Paste the secret or the key statement tsig-keygen prints, or leave it "
            "empty to generate a random secret for the selected algorithm."
        ),
    )
    secret_ref = models.CharField(
        max_length=512,
        blank=True,
        default="",
        help_text="External reference (e.g. Vault path) — used when backend is non-plaintext",
    )

    class Meta:
        ordering = ("name",)
        verbose_name = "TSIG Key"
        verbose_name_plural = "TSIG Keys"
        permissions = [
            ("view_secret_tsigkey", "Can view TSIG key plaintext secret"),
        ]

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("plugins:netbox_dhcp_kea_plugin:tsigkey", args=[self.pk])

    _ALGORITHM_BYTE_LEN = {
        "HMAC-MD5": 16,
        "HMAC-SHA1": 20,
        "HMAC-SHA224": 28,
        "HMAC-SHA256": 32,
        "HMAC-SHA384": 48,
        "HMAC-SHA512": 64,
    }

    def _generate_secret(self):
        import base64 as _base64
        import secrets as _secrets

        nbytes = self._ALGORITHM_BYTE_LEN.get(self.algorithm, 32)
        return _base64.b64encode(_secrets.token_bytes(nbytes)).decode()

    def _generate_secret_if_empty(self):
        """Give a plaintext key without a secret a random one of the algorithm's length."""
        if self.secret_backend == "plaintext" and not self.secret_plaintext:
            self.secret_plaintext = self._generate_secret()

    # The key statement tsig-keygen prints, on one line once pasted into the form:
    #   key "name" { algorithm hmac-sha256; secret "base64=="; };
    _KEY_STATEMENT_SECRET = re.compile(r'\bsecret\s+"([^"]*)"\s*;')
    _KEY_STATEMENT_ALGORITHM = re.compile(r'\balgorithm\s+"?([A-Za-z0-9-]+)')

    def _take_pasted_secret(self):
        """Keep the secret of a pasted key statement, or the secret as typed; why it can't be used, or None.

        A secret the DNS server doesn't have fails every update with BADSIG, so nothing is replaced:
        a value that isn't base64 is refused. Its length isn't checked, as Kea accepts any.
        """
        import base64 as _base64
        import binascii as _binascii

        value = self.secret_plaintext.strip()
        statement = self._KEY_STATEMENT_SECRET.search(value)
        if statement:
            algorithm = self._KEY_STATEMENT_ALGORITHM.search(value)
            if algorithm and algorithm.group(1).upper() != self.algorithm:
                return (
                    f"The pasted key uses {algorithm.group(1)}, and this key {self.algorithm}. "
                    "Choose the same algorithm as the DNS server."
                )
            value = statement.group(1)
        try:
            _base64.b64decode(value, validate=True)
        except (_binascii.Error, ValueError):
            return (
                "Not a base64 TSIG secret. Paste the secret or the key statement tsig-keygen prints, "
                "or leave it empty to generate one."
            )
        self.secret_plaintext = value
        return None

    def save(self, *args, **kwargs):
        self._generate_secret_if_empty()
        return super().save(*args, **kwargs)

    @staticmethod
    def secret_ref_problem(ref):
        """Why a vault reference does not match the configured format, or None.

        The format is the ``ddns_secret_reference_pattern`` plugin setting, a
        regular expression the whole reference must match. Its default is what
        the deployment substitutes: ``<path>#<field>`` relative to the KV mount.
        An empty setting turns the check off.
        """
        from netbox.plugins.utils import get_plugin_config

        from netbox_dhcp_kea_plugin import DEFAULT_SECRET_REFERENCE_PATTERN

        pattern = get_plugin_config("netbox_dhcp_kea_plugin", "ddns_secret_reference_pattern")
        if not pattern or re.fullmatch(pattern, ref):
            return None
        if pattern == DEFAULT_SECRET_REFERENCE_PATTERN:
            return (
                f"'{ref}' is not a reference the deployment can substitute. Use <path>#<field> relative "
                "to the KV mount, without 'kv/', e.g. dhcp/site-a/tsig-key#key — letters, digits, "
                "'.', '_' and '-' only, with exactly one '#'."
            )
        return (
            f"'{ref}' does not match the reference format this NetBox requires "
            f"(ddns_secret_reference_pattern: {pattern})."
        )

    def clean(self):
        super().clean()
        self._secrets_follow_main_in_a_branch()
        errors = {}

        if self.secret_backend == "plaintext":
            problem = self._take_pasted_secret() if self.secret_plaintext else None
            if problem:
                errors["secret_plaintext"] = problem
            self._generate_secret_if_empty()
        else:
            if not self.secret_ref:
                errors["secret_ref"] = f"Backend '{self.secret_backend}' requires a reference."
            elif self.secret_backend == "vault":
                problem = self.secret_ref_problem(self.secret_ref)
                if problem:
                    errors["secret_ref"] = problem

        # Digest-bits must be a positive multiple of 8 when set, and never
        # exceed the underlying algorithm's natural output.
        if self.digest_bits is not None:
            if self.digest_bits <= 0 or self.digest_bits % 8:
                errors["digest_bits"] = "digest_bits must be a positive multiple of 8."
            max_bits = {
                "HMAC-MD5": 128,
                "HMAC-SHA1": 160,
                "HMAC-SHA224": 224,
                "HMAC-SHA256": 256,
                "HMAC-SHA384": 384,
                "HMAC-SHA512": 512,
            }.get(self.algorithm)
            if max_bits and self.digest_bits > max_bits:
                errors["digest_bits"] = f"digest_bits ({self.digest_bits}) exceeds algorithm output size ({max_bits})."

        problem = secret_file_name_problem(self, "TSIG key")
        if problem:
            errors["name"] = problem

        if errors:
            raise ValidationError(errors)

    def get_secret(self):
        """Resolve the raw (base64) secret via the configured backend."""
        from netbox_dhcp_kea_plugin.secret_backends import resolve_secret

        return resolve_secret(self)

    @property
    def holds_secret(self):
        """Whether this key renders a real secret, as opposed to a reference to one."""
        from netbox_dhcp_kea_plugin.secret_backends import backend_name_for, is_reference_backend

        return not is_reference_backend(backend_name_for(self))

    def to_kea_dict(self):
        """Emit the Kea tsig-keys entry for this key.

        The secret is a file the deployment writes (``secret_files``), never the
        configuration's own text: Kea 3.2 refuses a clear-text ``secret``.
        """
        from netbox_dhcp_kea_plugin.secret_files import tsig_key_path

        entry = {
            "name": self.name,
            "algorithm": self.algorithm.lower(),
            "secret-file": tsig_key_path(self),
        }
        if self.digest_bits:
            entry["digest-bits"] = self.digest_bits
        return entry


class LocalD2DaemonError(Exception):
    """A local D2 daemon has one configuration per DHCP host, not one of its own."""


class D2Daemon(KeaLoggersModel, NetBoxModel):
    """Settings for kea-dhcp-ddns (D2): listener, control socket, NCR transport.

    The domains are not listed here. They are derived from the DHCP servers
    that use the daemon (see ``netbox_dhcp_kea_plugin.ddns``):

    - **local** — every server runs its own D2 on 127.0.0.1, configured with
      only the domains that server needs. Render it per server
      (``DHCPServer.d2_kea_dict``); there is no single configuration.
    - **remote** — one shared D2 at the IPAM address, configured with the
      domains of every server that uses it.
    """

    KEA_LOGGER_NAME = "kea-dhcp-ddns"

    LISTENER_MODE_LOCAL = "local"
    LISTENER_MODE_REMOTE = "remote"
    LISTENER_MODE_CHOICES = (
        (LISTENER_MODE_LOCAL, "Local (127.0.0.1, deployed per peer)"),
        (LISTENER_MODE_REMOTE, "Remote (single shared instance)"),
    )

    name = models.CharField(max_length=100, unique=True)
    description = models.CharField(max_length=200, blank=True)
    listener_mode = models.CharField(
        max_length=10,
        choices=LISTENER_MODE_CHOICES,
        default=LISTENER_MODE_LOCAL,
        help_text=(
            "'Local' runs D2 on 127.0.0.1 on every DHCP host that uses this row, each with only "
            "its own server's domains. 'Remote' is one shared D2 at the IPAM-tracked address, "
            "serving the domains of every server that uses it."
        ),
    )
    ip_address = models.ForeignKey(
        IPAddress,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="d2_daemons",
        help_text="IP address the D2 daemon listens on (required only when listener_mode is 'remote')",
    )
    port = models.PositiveIntegerField(
        default=53001,
        help_text="Port the D2 daemon listens on (default: 53001)",
    )
    dns_server_timeout = models.PositiveIntegerField(
        null=True,
        blank=True,
        verbose_name="DNS server timeout (ms)",
        help_text=(
            "Milliseconds D2 waits for a DNS server to answer a single update before giving "
            "up on it. Leave blank for KEA's default of 500."
        ),
    )
    control_socket_path = models.CharField(
        max_length=512,
        blank=True,
        default="",
        help_text="Unix domain socket path for D2 control channel (optional)",
    )
    ncr_protocol = models.CharField(
        max_length=3,
        choices=NCR_PROTOCOL_CHOICES,
        default="UDP",
        help_text="NameChangeRequest transport protocol",
    )
    ncr_format = models.CharField(
        max_length=4,
        choices=NCR_FORMAT_CHOICES,
        default="JSON",
        help_text="NameChangeRequest wire format",
    )

    class Meta:
        ordering = ("name",)
        verbose_name = "D2 Daemon"
        verbose_name_plural = "D2 Daemons"

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("plugins:netbox_dhcp_kea_plugin:d2daemon", args=[self.pk])

    # World-writable directories KEA 3.0 refuses to create control sockets in.
    # The directory it does accept is fixed at build time ([prefix]/var/run/kea,
    # or KEA_CONTROL_SOCKET_DIR), so it cannot be checked here.
    _UNSAFE_SOCKET_DIRS = ("/tmp", "/var/tmp")

    def config_problems(self):
        """Field → reason for every value KEA 3.0 would refuse to load.

        Shared by clean() and configuration_errors(), so rows saved before a
        check existed are still reported.
        """
        problems = {}

        if self.ncr_protocol != "UDP":
            problems["ncr_protocol"] = (
                f"NCR protocol {self.ncr_protocol} is not supported. KEA accepts only UDP, and refuses "
                "to load any other value in both kea-dhcp-ddns and the DHCP servers' dhcp-ddns block."
            )

        if self.port is not None and not 1 <= self.port <= 65535:
            problems["port"] = "Port must be between 1 and 65535."

        if self.dns_server_timeout is not None and self.dns_server_timeout < 1:
            problems["dns_server_timeout"] = "KEA requires a DNS server timeout greater than 0."

        if self.control_socket_path:
            directory = posixpath.dirname(posixpath.normpath(self.control_socket_path))
            if any(directory == d or directory.startswith(f"{d}/") for d in self._UNSAFE_SOCKET_DIRS):
                problems["control_socket_path"] = (
                    f"KEA 3.0 refuses to start with a control socket in {directory}: sockets may only "
                    "live in KEA's run directory (usually /var/run/kea, or KEA_CONTROL_SOCKET_DIR)."
                )

        return problems

    def clean(self):
        super().clean()
        errors = self.config_problems()
        errors.update(self.logging_problems())
        if self.listener_mode == self.LISTENER_MODE_REMOTE and self.ip_address is None:
            errors["ip_address"] = "Required when listener mode is 'remote'."
        if errors:
            raise ValidationError(errors)

    def configuration_errors(self):
        """Why the emitted kea-dhcp-ddns.conf would not load, for the detail page."""
        _domains, domain_errors = self.derived_domains()
        return list(self.config_problems().values()) + domain_errors + self.hook_errors()

    def hook_errors(self):
        """Each hook library kea-dhcp-ddns is given for this daemon and would not load, and why."""
        errors = []
        if self.pk is None:
            # No hook groups yet
            return errors
        for hook, _hook_group in hooks_to_load(self.hook_groups.all(), "kea-dhcp-ddns"):
            message = hook.load_problem()
            if message:
                errors.append(f"Hook {hook.name}: {message}")
        return errors

    @property
    def listener_ip(self):
        if self.listener_mode == self.LISTENER_MODE_LOCAL:
            return "127.0.0.1"
        if self.ip_address is None:
            return None
        return str(self.ip_address.address.ip)

    @property
    def is_local(self):
        return self.listener_mode == self.LISTENER_MODE_LOCAL

    def servers_using(self):
        """DHCP servers whose effective D2 daemon is this one.

        A member of an HA relationship takes the relationship's, so one that has
        stored this daemon itself is not counted here.
        """
        if self.pk is None:
            return DHCPServer.objects.none()
        return (
            DHCPServer.objects.filter(
                models.Q(ha_relationship__d2_daemon=self) | models.Q(d2_daemon=self, ha_relationship__isnull=True)
            )
            .select_related("ha_relationship")
            .order_by("name")
        )

    def derived_domains(self):
        """The domains this daemon serves, across every server that uses it.

        Returns ``(domains, errors)``. For a remote daemon this is its
        configuration. For a local one it is the union of what its hosts
        receive individually, used only to describe the daemon.
        """
        from netbox_dhcp_kea_plugin.ddns import merge_for_daemon

        return merge_for_daemon(self, [(server, server.derived_ddns()) for server in self.servers_using()])

    def tsig_keys(self, domains=None):
        """Every TSIG key the domains name, once each, in first-use order."""
        if domains is None:
            domains, _errors = self.derived_domains()
        load_server_overrides(domains)
        keys = {}
        for domain in domains:
            for key in domain.referenced_tsig_keys():
                keys.setdefault(key.name, key)
        return list(keys.values())

    def get_hooks_libraries(self):
        """hooks-libraries entries for kea-dhcp-ddns, deduplicated by library path."""
        return [
            hook.to_kea_dict(hook_group.library_path)
            for hook, hook_group in hooks_to_load(self.hook_groups.all(), "kea-dhcp-ddns")
        ]

    def to_kea_dict(self):
        """Emit the shared ``kea-dhcp-ddns.conf`` of a remote daemon.

        A local daemon has no single configuration — each host gets its own —
        so asking for one raises ``LocalD2DaemonError``; render it with
        ``DHCPServer.d2_kea_dict`` instead.
        """
        if self.is_local:
            raise LocalD2DaemonError(self.local_config_message())
        domains, _errors = self.derived_domains()
        return self.render(domains)

    def local_config_message(self):
        return (
            f"D2 daemon '{self}' is local: each DHCP server that uses it runs its own D2 with only "
            "its own domains. Fetch the server's configuration (dhcp-servers/<id>/kea-config/) instead."
        )

    def render(self, domains):
        """Emit a ``kea-dhcp-ddns.conf`` dictionary serving ``domains``.

        Domains are partitioned into forward/reverse based on the zone name
        (``.in-addr.arpa`` or ``.ip6.arpa`` ⇒ reverse). TSIG secrets are files
        (``secret_files``), so the result holds no secret.
        """
        forward_domains = []
        reverse_domains = []

        load_server_overrides(domains)
        for domain in domains:
            domain_dict = domain.to_kea_dict()
            if domain.is_reverse:
                reverse_domains.append(domain_dict)
            else:
                forward_domains.append(domain_dict)

        dhcp_ddns = {
            "ip-address": self.listener_ip,
            "port": self.port,
            "ncr-protocol": self.ncr_protocol,
            "ncr-format": self.ncr_format,
        }
        if self.dns_server_timeout is not None:
            dhcp_ddns["dns-server-timeout"] = self.dns_server_timeout
        if self.control_socket_path:
            # KEA 3.0 takes a list; the singular control-socket is deprecated
            # and gone from KEA's newer grammar.
            dhcp_ddns["control-sockets"] = [
                {
                    "socket-type": "unix",
                    "socket-name": self.control_socket_path,
                }
            ]
        loggers = self.kea_loggers()
        if loggers:
            dhcp_ddns["loggers"] = loggers
        tsig_keys = self.tsig_keys(domains)
        if tsig_keys:
            dhcp_ddns["tsig-keys"] = [key.to_kea_dict() for key in tsig_keys]
        dhcp_ddns["forward-ddns"] = {"ddns-domains": forward_domains}
        dhcp_ddns["reverse-ddns"] = {"ddns-domains": reverse_domains}
        hooks_libraries = self.get_hooks_libraries()
        if hooks_libraries:
            dhcp_ddns["hooks-libraries"] = hooks_libraries

        return {"DhcpDdns": dhcp_ddns}

    def secret_files(self, domains=None):
        """The TSIG key files this daemon's configuration names."""
        from netbox_dhcp_kea_plugin import secret_files

        if domains is None:
            domains, _errors = self.derived_domains()
        return secret_files.files_for_d2(self, domains)


def load_server_overrides(domains):
    """Load the per-server overrides of these domains together, for rendering them.

    Each domain reads its own otherwise, for its entry and again for its keys.
    Domains that have them loaded are left alone.
    """
    models.prefetch_related_objects(
        [domain for domain in domains if domain.pk],
        models.Prefetch("server_overrides", queryset=DDNSServerOverride.objects.select_related("tsig_key")),
    )


class DDNSDomain(NetBoxModel):
    """How D2 updates one zone: its TSIG key and DNS server settings.

    A domain is not attached to a D2 daemon. Each DHCP server's D2
    configuration is derived from what the server hands out — the qualifying
    suffixes of its DDNS policies pick forward domains, its subnet prefixes
    pick reverse ones — so a host only ever receives the domains, and the
    keys, it uses.

    The scope says which servers the entry applies to: one server, every
    member of one HA relationship, or (neither set) every server. When more
    than one applies to a server for the same zone, the narrowest wins:
    server, then HA relationship, then global. That is how two sites update
    one zone with different keys.

    Direction (forward vs reverse) is **derived** from the linked netbox-dns
    Zone's name — a zone ending in ``.in-addr.arpa`` or ``.ip6.arpa`` is
    reverse. This avoids the footgun of the direction field drifting out of
    sync with the zone.
    """

    dhcp_server = models.ForeignKey(
        "DHCPServer",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="ddns_domains",
        verbose_name="DHCP server",
        help_text="Limit this entry to one DHCP server. Leave blank, with no HA relationship, for every server.",
    )
    ha_relationship = models.ForeignKey(
        "DHCPHARelationship",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="ddns_domains",
        verbose_name="HA relationship",
        help_text="Limit this entry to the members of one HA relationship.",
    )
    always_include = models.BooleanField(
        default=False,
        help_text=(
            "Serve this zone even when no DDNS policy suffix or subnet points at it — for example "
            "client-supplied names kept with ddns-replace-client-name 'never'. Only for an entry "
            "limited to a server or HA relationship."
        ),
    )
    user_context = models.JSONField(
        null=True,
        blank=True,
        help_text='Arbitrary JSON object attached to this ddns-domain entry as "user-context".',
    )
    # Zone and NameServer are FK'd through django's string-form model
    # references with db_constraint=False so the plugin still migrates
    # cleanly when netbox_dns isn't installed. Startup gating in
    # __init__.py blocks enable_ddns=True without netbox_dns, so these
    # columns are only ever populated when netbox_dns is present.
    zone = models.ForeignKey(
        "netbox_dns.Zone",
        on_delete=models.PROTECT,
        related_name="+",
        db_constraint=False,
        help_text="Forward or reverse zone that this domain serves",
    )
    tsig_key = models.ForeignKey(
        "TSIGKey",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="domains",
        help_text="TSIG key for authenticating updates (optional)",
    )

    class Meta:
        ordering = ("zone", "pk")
        verbose_name = "DDNS Domain"
        verbose_name_plural = "DDNS Domains"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(dhcp_server__isnull=True) | models.Q(ha_relationship__isnull=True),
                name="netbox_dhcp_kea_plugin_ddnsdomain_one_scope",
                violation_error_message="Limit a DDNS domain to a DHCP server or an HA relationship, not both.",
            ),
            models.UniqueConstraint(
                fields=("zone",),
                condition=models.Q(dhcp_server__isnull=True, ha_relationship__isnull=True),
                name="netbox_dhcp_kea_plugin_ddnsdomain_unique_global_zone",
                violation_error_message="This zone already has a DDNS domain for every server.",
            ),
            models.UniqueConstraint(
                fields=("zone", "dhcp_server"),
                condition=models.Q(dhcp_server__isnull=False),
                name="netbox_dhcp_kea_plugin_ddnsdomain_unique_server_zone",
                violation_error_message="This zone already has a DDNS domain for this DHCP server.",
            ),
            models.UniqueConstraint(
                fields=("zone", "ha_relationship"),
                condition=models.Q(ha_relationship__isnull=False),
                name="netbox_dhcp_kea_plugin_ddnsdomain_unique_ha_zone",
                violation_error_message="This zone already has a DDNS domain for this HA relationship.",
            ),
        ]

    SCOPE_SERVER = "server"
    SCOPE_HA = "ha_relationship"
    SCOPE_GLOBAL = "global"
    SCOPE_CHOICES = (
        (SCOPE_GLOBAL, "All servers"),
        (SCOPE_HA, "HA relationship"),
        (SCOPE_SERVER, "DHCP server"),
    )

    # Lower wins when several entries for one zone apply to a server.
    _SCOPE_RANK = {SCOPE_SERVER: 0, SCOPE_HA: 1, SCOPE_GLOBAL: 2}

    def __str__(self):
        return f"{self.zone} ({self.scope_label})"

    @property
    def scope(self):
        if self.dhcp_server_id:
            return self.SCOPE_SERVER
        if self.ha_relationship_id:
            return self.SCOPE_HA
        return self.SCOPE_GLOBAL

    @property
    def scope_rank(self):
        return self._SCOPE_RANK[self.scope]

    @property
    def scope_object(self):
        """The server or HA relationship this entry is limited to, or None."""
        if self.dhcp_server_id:
            return self.dhcp_server
        if self.ha_relationship_id:
            return self.ha_relationship
        return None

    @property
    def scope_label(self):
        scope_object = self.scope_object
        return str(scope_object) if scope_object is not None else "all servers"

    @property
    def zone_name(self):
        """The zone's name, lowercased and without the trailing dot."""
        return (self.zone.name or "").rstrip(".").lower()

    def get_absolute_url(self):
        return reverse("plugins:netbox_dhcp_kea_plugin:ddnsdomain", args=[self.pk])

    @property
    def direction(self):
        return "Reverse" if self.is_reverse else "Forward"

    @property
    def is_reverse(self):
        if self.zone_id is None:
            return False
        name = (self.zone.name or "").rstrip(".").lower()
        return (
            name.endswith(".in-addr.arpa")
            or name.endswith(".ip6.arpa")
            or name
            in (
                "in-addr.arpa",
                "ip6.arpa",
            )
        )

    @staticmethod
    def _resolve_nameserver_ips(ns_name):
        """Resolve a nameserver FQDN to its A/AAAA IPs via netbox_dns.

        Returns a list of IP strings (may be empty if no records exist or
        netbox_dns isn't installed).
        """
        try:
            from netbox_dns.models import Record as DNSRecord
        except ImportError:
            return []

        fqdn = ns_name if ns_name.endswith(".") else f"{ns_name}."
        ips = []
        for rec in DNSRecord.objects.filter(fqdn=fqdn, type__in=("A", "AAAA")):
            value = rec.value
            if value and value not in ips:
                ips.append(value)
        return ips

    DEFAULT_DNS_PORT = 53

    def _server_overrides_by_nameserver(self):
        if self.pk is None:
            return {}
        # Loaded for all the domains of a configuration when it renders: see load_server_overrides()
        overrides = getattr(self, "_prefetched_objects_cache", {}).get("server_overrides")
        if overrides is None:
            overrides = self.server_overrides.select_related("tsig_key")
        return {o.nameserver_id: o for o in overrides}

    def nameserver_entries(self):
        """Each zone nameserver with its resolved IPs and override, in zone order.

        Returns ``(nameserver, ips, override)`` tuples; ``override`` is None for a
        nameserver that takes the domain's key on port 53.
        """
        overrides = self._server_overrides_by_nameserver()
        return [(ns, self._resolve_nameserver_ips(ns.name), overrides.get(ns.pk)) for ns in self.zone.nameservers.all()]

    def referenced_tsig_keys(self):
        """Every TSIG key this entry names: the domain's own and any per-server key."""
        keys = [self.tsig_key] if self.tsig_key_id else []
        keys.extend(o.tsig_key for o in self._server_overrides_by_nameserver().values() if o.tsig_key_id)
        return keys

    def to_kea_dict(self):
        """Emit a single ddns-domains entry.

        ``dns-servers`` is derived from ``zone.nameservers`` — for each
        NameServer the linked A/AAAA records in netbox_dns are resolved to
        IPs. Nameservers with no resolvable IPs are silently skipped (Kea
        requires IPs, not hostnames). A ``DDNSServerOverride`` sets the port
        and key-name of one nameserver's entries.
        """
        zone_name = self.zone.name
        if not zone_name.endswith("."):
            zone_name = zone_name + "."

        dns_servers = []
        for _ns, ips, override in self.nameserver_entries():
            port = override.port if override and override.port else self.DEFAULT_DNS_PORT
            for ip in ips:
                server = {"ip-address": ip, "port": port}
                if override and override.tsig_key_id:
                    server["key-name"] = override.tsig_key.name
                dns_servers.append(server)

        entry = {
            "name": zone_name,
            "dns-servers": dns_servers,
        }
        if self.tsig_key_id:
            entry["key-name"] = self.tsig_key.name
        if self.user_context:
            entry["user-context"] = self.user_context
        return entry

    def resolvable_nameserver_ips(self):
        """Every nameserver IP this domain would emit, flattened."""
        ips = []
        for ns in self.zone.nameservers.all():
            ips.extend(self._resolve_nameserver_ips(ns.name))
        return ips

    def clean(self):
        """Refuse a domain that would render an empty dns-servers list.

        KEA requires one or more servers per ddns-domain and rejects the whole
        configuration otherwise — so a zone whose nameservers resolve to nothing
        produces a config that looks fine here and fails on the server.
        """
        super().clean()
        validate_user_context(self.user_context)
        errors = {}

        if self.dhcp_server_id and self.ha_relationship_id:
            errors["ha_relationship"] = "Limit a DDNS domain to a DHCP server or an HA relationship, not both."

        # Global and always-included would push the zone, and its key, onto every
        # server — the reverse of what deriving the configuration is for.
        if self.always_include and not (self.dhcp_server_id or self.ha_relationship_id):
            errors["always_include"] = (
                "Only an entry limited to a DHCP server or an HA relationship can be always included. "
                "On a global entry it would put this zone and its key on every server."
            )

        if self.zone_id and not self.resolvable_nameserver_ips():
            errors["zone"] = (
                f"Zone '{self.zone}' has no nameserver with a resolvable A/AAAA record in "
                "NetBox. KEA needs at least one DNS server per DDNS domain and refuses a "
                "configuration with an empty list, so this would render an unusable config."
            )

        if errors:
            raise ValidationError(errors)


class DDNSServerOverride(NetBoxModel):
    """Port and TSIG key for one nameserver's entries in a DDNS domain.

    A domain's ``dns-servers`` are derived from its zone's nameservers, so there
    is no row of their own to carry per-server settings. KEA accepts both on
    each entry: ``port``, and ``key-name``, which replaces the domain's key for
    updates sent to that server.
    """

    ddns_domain = models.ForeignKey(
        "DDNSDomain",
        on_delete=models.CASCADE,
        related_name="server_overrides",
        help_text="The DDNS domain whose DNS server entries this adjusts",
    )
    # Same string reference and db_constraint=False as DDNSDomain.zone.
    nameserver = models.ForeignKey(
        "netbox_dns.NameServer",
        on_delete=models.CASCADE,
        related_name="+",
        db_constraint=False,
        help_text="The zone nameserver these settings apply to",
    )
    port = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Port D2 sends updates to on this server. Leave blank for 53.",
    )
    tsig_key = models.ForeignKey(
        "TSIGKey",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="server_overrides",
        help_text="TSIG key for updates sent to this server, replacing the domain's key. Leave blank to keep it.",
    )
    description = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ("ddns_domain", "nameserver")
        verbose_name = "DDNS Server Override"
        verbose_name_plural = "DDNS Server Overrides"
        unique_together = (("ddns_domain", "nameserver"),)

    def __str__(self):
        return f"{self.nameserver} ({self.ddns_domain})"

    def get_absolute_url(self):
        return reverse("plugins:netbox_dhcp_kea_plugin:ddnsserveroverride", args=[self.pk])

    def clean(self):
        super().clean()
        errors = {}

        if self.ddns_domain_id and self.nameserver_id:
            zone = self.ddns_domain.zone
            if not zone.nameservers.filter(pk=self.nameserver_id).exists():
                errors["nameserver"] = (
                    f"'{self.nameserver}' is not a nameserver of zone '{zone}', so D2 never sends it "
                    "updates for this domain."
                )

        if self.port is not None and not 1 <= self.port <= 65535:
            errors["port"] = "Port must be between 1 and 65535."

        if self.port is None and not self.tsig_key_id:
            errors["__all__"] = "Set a port, a TSIG key or both. An override with neither changes nothing."

        if errors:
            raise ValidationError(errors)


class DDNSPolicy(NetBoxModel):
    """A reusable set of ``ddns-*`` override keys.

    Attachable at any of server / subnet / pool — the scopes KEA's grammar
    accepts these keys at (shared networks aside, which the plugin does not
    model; client classes accept none of them). Only non-null
    fields are emitted at config-generation time — the Kea resolver itself
    walks the override chain when processing packets. The plugin does
    **not** merge layers in Python.
    """

    name = models.CharField(max_length=100, unique=True)
    description = models.CharField(max_length=200, blank=True)

    # Field name → Kea key mapping is done by to_kea_overrides() below.
    ddns_send_updates = models.BooleanField(null=True, blank=True)
    ddns_override_no_update = models.BooleanField(null=True, blank=True)
    ddns_override_client_update = models.BooleanField(null=True, blank=True)
    ddns_replace_client_name = models.CharField(
        max_length=20,
        choices=DDNS_REPLACE_CLIENT_NAME_CHOICES,
        blank=True,
        default="",
        help_text="When Kea should replace the client-supplied FQDN",
    )
    ddns_generated_prefix = models.CharField(max_length=255, blank=True, default="")
    ddns_qualifying_suffix = models.CharField(max_length=255, blank=True, default="")
    hostname_char_set = models.CharField(max_length=255, blank=True, default="")
    hostname_char_replacement = models.CharField(max_length=255, blank=True, default="")
    ddns_update_on_renew = models.BooleanField(null=True, blank=True)
    ddns_conflict_resolution_mode = models.CharField(
        max_length=32,
        choices=DDNS_CONFLICT_RESOLUTION_MODE_CHOICES,
        blank=True,
        default="",
        help_text="Kea 3.0+ conflict resolution mode (replaces ddns-use-conflict-resolution)",
    )
    ddns_ttl_percent = models.DecimalField(
        max_digits=6,
        decimal_places=4,
        null=True,
        blank=True,
        help_text="TTL as a fraction of lease lifetime (e.g. 0.3333 → 33%)",
    )
    ddns_ttl = models.PositiveIntegerField(null=True, blank=True)
    ddns_ttl_min = models.PositiveIntegerField(null=True, blank=True)
    ddns_ttl_max = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        ordering = ("name",)
        verbose_name = "DDNS Policy"
        verbose_name_plural = "DDNS Policies"

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("plugins:netbox_dhcp_kea_plugin:ddnspolicy", args=[self.pk])

    # Kea key names are the kebab-cased Django field names — list the
    # mapping explicitly for any that don't map trivially.
    _KEA_FIELD_MAP = (
        ("ddns_send_updates", "ddns-send-updates"),
        ("ddns_override_no_update", "ddns-override-no-update"),
        ("ddns_override_client_update", "ddns-override-client-update"),
        ("ddns_replace_client_name", "ddns-replace-client-name"),
        ("ddns_generated_prefix", "ddns-generated-prefix"),
        ("ddns_qualifying_suffix", "ddns-qualifying-suffix"),
        ("hostname_char_set", "hostname-char-set"),
        ("hostname_char_replacement", "hostname-char-replacement"),
        ("ddns_update_on_renew", "ddns-update-on-renew"),
        ("ddns_conflict_resolution_mode", "ddns-conflict-resolution-mode"),
        ("ddns_ttl_percent", "ddns-ttl-percent"),
        ("ddns_ttl", "ddns-ttl"),
        ("ddns_ttl_min", "ddns-ttl-min"),
        ("ddns_ttl_max", "ddns-ttl-max"),
    )

    def clean(self):
        """Reject TTL combinations KEA refuses to load.

        ddns-ttl is mutually exclusive with ddns-ttl-percent, ddns-ttl-min and
        ddns-ttl-max — an absolute TTL and a computed one cannot both apply, and
        KEA rejects the whole configuration rather than picking one.
        """
        super().clean()

        if self.ddns_ttl is None:
            return
        conflicting = [
            name
            for name, value in (
                ("ddns_ttl_percent", self.ddns_ttl_percent),
                ("ddns_ttl_min", self.ddns_ttl_min),
                ("ddns_ttl_max", self.ddns_ttl_max),
            )
            if value is not None
        ]
        if conflicting:
            raise ValidationError(
                dict.fromkeys(
                    ["ddns_ttl", *conflicting],
                    "Cannot be combined with an absolute DDNS TTL — KEA treats ddns-ttl as "
                    "mutually exclusive with ddns-ttl-percent, ddns-ttl-min and ddns-ttl-max, "
                    "and refuses to load a configuration setting both.",
                )
            )

    def servers_using(self):
        """DHCP servers whose DDNS policy in effect is this one.

        A member of an HA relationship takes the relationship's, so one that has
        stored this policy itself is not counted here.
        """
        if self.pk is None:
            return DHCPServer.objects.none()
        return DHCPServer.objects.filter(
            models.Q(ha_relationship__ddns_policy=self) | models.Q(ddns_policy=self, ha_relationship__isnull=True)
        ).order_by("name")

    def to_kea_overrides(self):
        """Return only the non-null/non-blank keys, kebab-cased for Kea.

        String fields use ``""`` to mean "not set" (so they can round-trip
        through CharField without null=True quirks). Decimals are emitted
        as floats to match Kea's JSON schema.
        """
        result = {}
        for field_name, kea_key in self._KEA_FIELD_MAP:
            value = getattr(self, field_name)
            if value is None:
                continue
            if isinstance(value, str) and value == "":
                continue
            if field_name == "ddns_ttl_percent":
                value = float(value)
            result[kea_key] = value
        return result
