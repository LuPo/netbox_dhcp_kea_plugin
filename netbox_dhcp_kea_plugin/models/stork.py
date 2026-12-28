"""Stork servers and agent groups."""

from dcim.choices import DeviceStatusChoices
from django.core.exceptions import ValidationError
from django.db import models
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from ipam.models import IPAddress
from netbox.models import NetBoxModel

from .common import binding_problem, normalize_fqdn, proxy_path_validator, stork_env_value_validator

STORK_LOG_LEVEL_CHOICES = (
    ("DEBUG", "Debug"),
    ("INFO", "Info"),
    ("WARN", "Warning"),
    ("ERROR", "Error"),
)


class StorkServer(NetBoxModel):
    """ISC Stork Server instance for centralized monitoring and management of KEA DHCP servers.

    The Stork Server provides a web UI and REST API for monitoring KEA DHCP operations,
    viewing leases, managing configurations, and integrating with Prometheus/Grafana.
    Stork Agents running alongside KEA servers connect back to this server.
    """

    name = models.CharField(
        max_length=100,
        unique=True,
        help_text="Name of this Stork server instance",
    )
    description = models.CharField(
        max_length=200,
        blank=True,
    )
    status = models.CharField(
        verbose_name=_("status"),
        max_length=50,
        choices=DeviceStatusChoices,
        default=DeviceStatusChoices.STATUS_ACTIVE,
        help_text="Operational status of this Stork server",
    )

    # --- Network / Connectivity ---
    ip_address = models.ForeignKey(
        IPAddress,
        on_delete=models.PROTECT,
        related_name="stork_servers",
        help_text="IP address of the Stork server (from NetBox IPAM)",
    )
    rest_port = models.PositiveIntegerField(
        default=8080,
        help_text="Port for the Stork REST API and Web UI (default: 8080)",
    )
    rest_base_url = models.CharField(
        max_length=255,
        blank=True,
        default="/",
        validators=[stork_env_value_validator],
        help_text="Base URL path if Stork UI is served from a subdirectory (e.g., /stork/)",
    )
    use_tls = models.BooleanField(
        default=False,
        help_text="Whether the Stork server REST API uses TLS/SSL",
    )

    # How agents address this server. An implicit preference order cannot say
    # which of several correct names is the one on the certificate, and getting
    # it wrong fails registration outright — the Stork agent has no
    # skip-verification option for registration, only for its Kea connection.
    ENDPOINT_TYPE_CHOICES = (
        ("dns", "DNS name"),
        ("ip", "IP address"),
    )
    endpoint_type = models.CharField(
        max_length=10,
        choices=ENDPOINT_TYPE_CHOICES,
        default="dns",
        verbose_name="Agent endpoint",
        help_text=(
            "How agents address this server when registering. With TLS this must be a name: "
            "a certificate is issued for a name, and a client dialling an address has nothing "
            "to match it against."
        ),
    )
    # Soft reference to netbox_dns.Record, exactly as DHCPServer.pki_record_id —
    # a real FK would make netbox-plugin-dns mandatory. signals.py supplies the
    # integrity for both.
    endpoint_record_id = models.PositiveIntegerField(
        null=True,
        blank=True,
        verbose_name="Endpoint DNS record",
        help_text="The netbox-plugin-dns record agents dial, when that plugin is installed.",
    )
    endpoint_fqdn = models.CharField(
        max_length=253,
        blank=True,
        validators=[stork_env_value_validator],
        verbose_name="Endpoint FQDN",
        help_text=(
            "The name agents dial. This must match a subject alternative name on the "
            "server's certificate. Derived from the endpoint DNS record when one is bound."
        ),
    )

    # --- Database Connection (useful for Ansible deployment) ---
    db_host = models.CharField(
        max_length=255,
        default="localhost",
        validators=[stork_env_value_validator],
        help_text="PostgreSQL database host for Stork",
    )
    db_port = models.PositiveIntegerField(
        default=5432,
        help_text="PostgreSQL database port",
    )
    db_name = models.CharField(
        max_length=100,
        default="stork",
        validators=[stork_env_value_validator],
        help_text="PostgreSQL database name",
    )
    db_user = models.CharField(
        max_length=100,
        default="stork",
        validators=[stork_env_value_validator],
        help_text="PostgreSQL database user name",
    )
    DB_SSL_MODE_CHOICES = (
        ("disable", "Disable"),
        ("require", "Require"),
        ("verify-ca", "Verify CA"),
        ("verify-full", "Verify Full"),
    )
    db_ssl_mode = models.CharField(
        max_length=20,
        choices=DB_SSL_MODE_CHOICES,
        default="disable",
        help_text="SSL mode for the database connection",
    )

    # --- Prometheus / Metrics ---
    enable_metrics = models.BooleanField(
        default=False,
        help_text="Enable the Prometheus /metrics endpoint on the Stork server",
    )

    # --- Grafana Integration ---
    grafana_url = models.URLField(
        blank=True,
        help_text="URL of the Grafana instance integrated with this Stork server",
    )

    # --- Agent Registration ---
    AGENT_AUTH_CHOICES = (
        ("agent-token", "Agent Token (manual approval in UI)"),
        ("server-token", "Server Token (auto-approval)"),
    )
    default_agent_registration = models.CharField(
        max_length=20,
        choices=AGENT_AUTH_CHOICES,
        default="agent-token",
        help_text="Default method for registering new Stork agents",
    )

    # --- Versioning ---
    stork_version = models.CharField(
        max_length=20,
        default="stable",
        blank=True,
        help_text="Stork server version (e.g., 1.18.0 or 'stable')",
    )

    # --- Logging ---
    log_level = models.CharField(
        max_length=10,
        choices=STORK_LOG_LEVEL_CHOICES,
        default="INFO",
        help_text="Logging level for the Stork server (DEBUG, INFO, WARN, ERROR)",
    )

    class Meta:
        ordering = ("name",)
        verbose_name = "Stork Server"
        verbose_name_plural = "Stork Servers"

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("plugins:netbox_dhcp_kea_plugin:storkserver", args=[self.pk])

    def get_status_color(self):
        """Return the color associated with the current status for badge display."""
        return DeviceStatusChoices.colors.get(self.status, "secondary")

    def to_env_content(self):
        """Generate Stork Server environment variable file content.

        Produces the content for /etc/stork/server.env used by the
        stork-server systemd service.

        Returns:
            str: The environment file content.
        """
        lines = []
        ip = str(self.ip_address).split("/")[0]

        # --- Database settings ---
        lines.append("### database settings")
        lines.append("### the address of a PostgreSQL database")
        lines.append(f"STORK_DATABASE_HOST={self.db_host}")
        lines.append("### the port of a PostgreSQL database")
        lines.append(f"STORK_DATABASE_PORT={self.db_port}")
        lines.append("### the name of a database")
        lines.append(f"STORK_DATABASE_NAME={self.db_name}")
        lines.append("### the user name for connecting to the database")
        lines.append(f"STORK_DATABASE_USER_NAME={self.db_user}")
        lines.append("### the SSL mode for connecting to the database")
        lines.append(f"STORK_DATABASE_SSLMODE={self.db_ssl_mode}")
        lines.append("")

        # --- REST API settings ---
        lines.append("### REST API settings")
        lines.append("### the IP address on which the server listens")
        lines.append(f"STORK_REST_HOST={ip}")
        lines.append("### the port number on which the server listens")
        lines.append(f"STORK_REST_PORT={self.rest_port}")
        lines.append("### the directory with static files served in the UI")
        lines.append("STORK_REST_STATIC_FILES_DIR=/usr/share/stork/www")
        if self.base_path:
            lines.append("### the base URL of the UI and the REST API, with a slash at both ends")
            lines.append(f"STORK_REST_BASE_URL={self.base_path}/")
        lines.append("")

        # --- Metrics ---
        lines.append("### enable Prometheus /metrics HTTP endpoint for exporting metrics from")
        lines.append("### the server to Prometheus.")
        enable_metrics = "true" if self.enable_metrics else "false"
        lines.append(f"STORK_SERVER_ENABLE_METRICS={enable_metrics}")
        lines.append("")

        # --- Logging ---
        lines.append("### Logging parameters")
        lines.append("### Set logging level. Supported values are: DEBUG, INFO, WARN, ERROR")
        lines.append(f"STORK_LOG_LEVEL={self.log_level}")
        lines.append("")

        return "\n".join(lines)

    def endpoint_record(self):
        """Resolve the bound netbox_dns record, or None.

        None when nothing is bound, when netbox_dns is not installed, or when
        the row has gone — callers treat all three the same way.
        """
        if not self.endpoint_record_id:
            return None
        try:
            from netbox_dns.models import Record as DNSRecord
        except ImportError:
            return None
        return DNSRecord.objects.filter(pk=self.endpoint_record_id).first()

    @property
    def endpoint_host(self):
        """The host agents dial, chosen explicitly rather than guessed.

        IPAM's ``dns_name`` remains a fallback so nothing breaks for a
        deployment that never binds a record, but it is now the second choice.
        It records the *host*, which is not necessarily the *service* name the
        certificate was issued for — preferring it silently is how a URL that
        looks right fails verification.
        """
        if self.endpoint_type == "ip":
            return str(self.ip_address.address.ip)
        return self.endpoint_fqdn or normalize_fqdn(self.ip_address.dns_name)

    @property
    def base_path(self):
        """The base URL with a leading slash and no trailing one, or "" at the root."""
        base = self.rest_base_url.strip("/")
        return f"/{base}" if base else ""

    @property
    def url(self):
        """Construct the full Stork server URL."""
        scheme = "https" if self.use_tls else "http"
        return f"{scheme}://{self.endpoint_host}:{self.rest_port}{self.base_path}"

    def save(self, *args, **kwargs):
        # A bound record is the authority; otherwise normalise what was typed.
        bound = self.endpoint_record()
        if bound is not None:
            self.endpoint_fqdn = normalize_fqdn(bound.fqdn)
        else:
            self.endpoint_fqdn = normalize_fqdn(self.endpoint_fqdn)
        super().save(*args, **kwargs)

    def clean(self):
        """Reject only what cannot render a usable endpoint."""
        super().clean()

        problem = binding_problem(self, "endpoint_record_id")
        if problem:
            raise ValidationError({"endpoint_record_id": problem})

        if self.endpoint_type == "dns" and not self.endpoint_fqdn:
            # The record wins when bound, so consult it before giving up.
            bound = self.endpoint_record()
            fallback = normalize_fqdn(self.ip_address.dns_name) if self.ip_address_id else ""
            if bound is None and not fallback:
                raise ValidationError(
                    {
                        "endpoint_fqdn": (
                            "No name to give agents: bind an endpoint DNS record, enter the name "
                            "directly, or set a DNS name on the IP address. Choose the IP address "
                            "endpoint instead only if the certificate carries an IP SAN."
                        )
                    }
                )

    def tls_verification_warnings(self):
        """Non-blocking observations about how agents will verify this server.

        Dialling an address over TLS is unusual but not impossible — a
        certificate may carry an IP SAN — so this is surfaced rather than
        raised. Blocking it would refuse a valid configuration.
        """
        warnings = []
        if self.use_tls and self.endpoint_type == "ip":
            warnings.append(
                "Agents will dial this server by IP address over TLS. They cannot verify its "
                "certificate unless that certificate carries an IP subject alternative name, "
                "which most internal CAs will not issue."
            )
        return warnings


class StorkAgentGroup(NetBoxModel):
    """Configuration profile for Stork Agents running alongside KEA DHCP servers.

    Rather than creating individual agent records for each KEA server, this model
    defines a shared configuration profile (agent port, exporter settings, operating
    mode) that applies to all assigned DHCP servers. This follows the same pattern
    as HookGroup — a configuration group linked to many servers.

    The Stork Agent runs on the same machine as KEA and serves two roles:
    1. Communication with the Stork Server (gRPC) for monitoring/management
    2. Prometheus exporter that converts KEA statistics into Prometheus metrics

    These roles can be enabled independently via the operating_mode field.
    """

    OPERATING_MODE_CHOICES = (
        ("both", "Stork + Prometheus"),
        ("prometheus-only", "Prometheus Only"),
        ("stork-only", "Stork Only"),
    )

    name = models.CharField(
        max_length=100,
        unique=True,
        help_text="Name of this Stork agent configuration group",
    )
    description = models.TextField(
        blank=True,
        help_text="Description of this agent group configuration",
    )

    # --- Stork Server association (optional — not needed for prometheus-only mode) ---
    stork_server = models.ForeignKey(
        StorkServer,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="agent_groups",
        help_text="The Stork server these agents report to (not required for Prometheus-only mode)",
    )

    # --- Operating Mode ---
    operating_mode = models.CharField(
        max_length=20,
        choices=OPERATING_MODE_CHOICES,
        default="both",
        help_text="Agent operating mode: both roles, Prometheus exporter only, or Stork communication only",
    )

    # --- Agent gRPC settings ---
    agent_port = models.PositiveIntegerField(
        default=8080,
        help_text="Port the Stork agent listens on for gRPC connections from the server (default: 8080)",
    )

    # --- Prometheus Exporter settings ---
    # These are optional: only required when operating_mode includes Prometheus
    # (i.e., "both" or "prometheus-only"). The Stork Agent exposes a single
    # Prometheus exporter endpoint regardless of whether it exports KEA or BIND9 stats.
    prometheus_exporter_address = models.CharField(
        max_length=255,
        blank=True,
        default="",
        validators=[stork_env_value_validator],
        help_text="IP address or hostname for the Prometheus exporter to listen on (e.g., 0.0.0.0). "
        "Required when operating mode includes Prometheus.",
    )
    prometheus_exporter_port = models.PositiveIntegerField(
        null=True,
        blank=True,
        default=None,
        help_text="Port for the Prometheus statistics exporter (e.g., 9547). "
        "Required when operating mode includes Prometheus.",
    )
    prometheus_per_subnet_stats = models.BooleanField(
        default=True,
        help_text="Enable per-subnet statistics export to Prometheus (disable for very large networks)",
    )
    prometheus_exporter_proxy_enabled = models.BooleanField(
        default=False,
        verbose_name="Exporter reverse proxy",
        help_text=(
            "Publish the exporter through the local reverse proxy on the hosts that have one: the members "
            "of an HA relationship with the HA reverse proxy on. There the exporter binds 127.0.0.1, "
            "leaving the public address on its port free for the proxy. Elsewhere it keeps the address above."
        ),
    )
    prometheus_exporter_proxy_path = models.CharField(
        max_length=255,
        default="/metrics",
        validators=[proxy_path_validator],
        verbose_name="Exporter path",
        help_text=(
            "Path of the exporter on the shared proxy port, which the HA relationship sets. Not used without that port."
        ),
    )

    # --- TLS / Security ---
    skip_tls_cert_verification = models.BooleanField(
        default=False,
        verbose_name="Skip Kea TLS verification",
        help_text=(
            "Agent → Kea only: skip certificate verification when the agent connects to Kea's "
            "control API over TLS. This does not affect the agent's connection to the Stork "
            "server — registration has no such option, so that endpoint's name must match its "
            "certificate and the agent host must trust the issuing CA."
        ),
    )

    # --- Logging ---
    log_level = models.CharField(
        max_length=10,
        choices=STORK_LOG_LEVEL_CHOICES,
        default="INFO",
        help_text="Logging level for the Stork agent (DEBUG, INFO, WARN, ERROR)",
    )

    class Meta:
        ordering = ("name",)
        verbose_name = "Stork Agent Group"
        verbose_name_plural = "Stork Agent Groups"

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("plugins:netbox_dhcp_kea_plugin:storkagentgroup", args=[self.pk])

    def clean(self):
        """Validate conditional field requirements based on operating mode."""
        super().clean()
        errors = {}

        # Stork Server is required when operating mode includes Stork communication
        if self.operating_mode in ("both", "stork-only") and not self.stork_server:
            errors["stork_server"] = "A Stork Server is required when operating mode includes Stork communication."

        # Prometheus exporter address and port are required when mode includes Prometheus
        if self.operating_mode in ("both", "prometheus-only"):
            if not self.prometheus_exporter_address:
                errors["prometheus_exporter_address"] = (
                    "Prometheus exporter address is required when operating mode includes Prometheus."
                )
            if not self.prometheus_exporter_port:
                errors["prometheus_exporter_port"] = (
                    "Prometheus exporter port is required when operating mode includes Prometheus."
                )
            elif self.prometheus_exporter_port == self.agent_port:
                errors["prometheus_exporter_port"] = "Prometheus exporter port must be different from the agent port."

        if self.prometheus_exporter_proxy_enabled and not self.runs_exporter:
            errors["prometheus_exporter_proxy_enabled"] = (
                f"This group does not run the Prometheus exporter (operating mode is "
                f"{self.get_operating_mode_display()}), so there is nothing to proxy."
            )

        # The servers check the shared proxy port when they are saved; a port or path changed here checks them all.
        if self.pk:
            for field, problems in self._proxy_route_problems().items():
                errors.setdefault(field, problems)

        if errors:
            raise ValidationError(errors)

    @property
    def runs_exporter(self):
        """Whether the agents of this group run the Prometheus exporter."""
        return self.operating_mode in ("both", "prometheus-only")

    def exporter_proxied_on(self, server):
        """Whether the reverse proxy publishes the exporter on `server`'s host.

        The switch is for all the group's servers, and applies where a host has the
        reverse proxy: on a member of an HA relationship with it on.
        """
        return bool(self.prometheus_exporter_proxy_enabled and self.runs_exporter and server.ha_proxy_enabled)

    # The field of the group a server's problem with the shared proxy port is shown on, by kind.
    # Another kind is the port of the server itself: the group's only where its switch publishes there.
    PROXY_ROUTE_PROBLEM_FIELDS = {
        "agent_port": "agent_port",
        "prometheus_exporter_port": "prometheus_exporter_port",
        "paths": "prometheus_exporter_proxy_path",
    }

    def _proxy_route_problems(self):
        """What this group's ports and exporter path clash with on its servers, as field → reasons."""
        problems = {}
        for server in self.servers.select_related("ha_relationship").order_by("name"):
            # With the group as it is being saved, not as it is stored
            server.stork_agent_group = self
            for kind, reason in server.proxy_route_problems().items():
                field = self.PROXY_ROUTE_PROBLEM_FIELDS.get(kind)
                if field is None and self.exporter_proxied_on(server):
                    field = "prometheus_exporter_proxy_enabled"
                if field:
                    problems.setdefault(field, []).append(f"{server.name}: {reason}")
        return problems

    def to_env_content(self, server=None):
        """Generate Stork Agent environment variable file content.

        Produces the content for /etc/stork/agent.env used by the
        stork-agent systemd service.  When *server* is given the
        STORK_AGENT_HOST line is set to that server's IP; otherwise
        a ``<AGENT_HOST_IP>`` placeholder is emitted.

        Args:
            server: Optional DHCPServer instance whose IP address will
                    be used for STORK_AGENT_HOST.

        Returns:
            str: The environment file content.
        """
        lines = []

        # --- Agent host / port ---
        if server:
            host_ip = str(server.ip_address).split("/")[0]
        else:
            host_ip = "<AGENT_HOST_IP>"

        lines.append("### the IP or hostname to listen on for incoming Stork server connections")
        lines.append(f"STORK_AGENT_HOST={host_ip}")
        lines.append("")
        lines.append("### the TCP port to listen on for incoming Stork server connections")
        lines.append(f"STORK_AGENT_PORT={self.agent_port}")
        lines.append("")

        # --- Operating mode: each setting switches the other role off ---
        if self.operating_mode == "prometheus-only":
            lines.append("### listen for Prometheus requests only, not for commands from the Stork server")
            lines.append("STORK_AGENT_LISTEN_PROMETHEUS_ONLY=true")
            lines.append("")
        elif self.operating_mode == "stork-only":
            lines.append("### listen for commands from the Stork server only, not for Prometheus requests")
            lines.append("STORK_AGENT_LISTEN_STORK_ONLY=true")
            lines.append("")

        # --- Prometheus exporter settings ---
        if self.operating_mode in ("both", "prometheus-only"):
            lines.append("### settings for exporting stats to Prometheus")
            lines.append("### the IP or hostname on which the agent exports Kea statistics to Prometheus")
            # Behind the reverse proxy the exporter has to give up the public
            # address, which the proxy binds on the same port; it would
            # otherwise clash with Envoy over 0.0.0.0.
            exporter_address = self.prometheus_exporter_address
            if server is not None and self.exporter_proxied_on(server):
                exporter_address = "127.0.0.1"
            lines.append(f"STORK_AGENT_PROMETHEUS_KEA_EXPORTER_ADDRESS={exporter_address}")
            lines.append("### the port on which the agent exports Kea statistics to Prometheus")
            lines.append(f"STORK_AGENT_PROMETHEUS_KEA_EXPORTER_PORT={self.prometheus_exporter_port}")
            lines.append("## enable or disable collecting per-subnet stats from Kea")
            per_subnet = "true" if self.prometheus_per_subnet_stats else "false"
            lines.append(f"STORK_AGENT_PROMETHEUS_KEA_EXPORTER_PER_SUBNET_STATS={per_subnet}")
            lines.append("")

        # --- Stork Server URL ---
        if self.stork_server:
            lines.append(
                "### Stork Server URL used by the agent to send REST commands to the server during agent registration"
            )
            lines.append(f"STORK_AGENT_SERVER_URL={self.stork_server.url}")
            lines.append("")

        # --- Skip TLS cert verification ---
        if self.skip_tls_cert_verification:
            lines.append("### Skip TLS certificate verification for connections to Kea over TLS")
            lines.append("STORK_AGENT_SKIP_TLS_CERT_VERIFICATION=true")
            lines.append("")

        # --- Logging ---
        lines.append("### Logging parameters")
        lines.append("### Set logging level. Supported values are: DEBUG, INFO, WARN, ERROR")
        lines.append(f"STORK_LOG_LEVEL={self.log_level}")
        lines.append("")

        return "\n".join(lines)

    @property
    def server_url(self):
        """Return the Stork server URL if configured, for agent registration."""
        if self.stork_server:
            return self.stork_server.url
        return None
