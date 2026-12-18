"""Top-level package for NetBox DHCP-KEA Plugin."""

__author__ = """Łukasz Polański"""
__email__ = "wookasz@gmail.com"
__version__ = "1.0.2"


from netbox.plugins import PluginConfig
from rest_framework import serializers

# <path>#<field> relative to the KV mount: one or more segments, no leading
# "kv" mount segment, one field.
DEFAULT_SECRET_REFERENCE_PATTERN = r"(?!kv[/#])[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*#[A-Za-z0-9._-]+"


class DHCPKEAConfig(PluginConfig):
    name = "netbox_dhcp_kea_plugin"
    verbose_name = "NetBox DHCP-KEA Plugin"
    description = "NetBox plugin for KEA DHCP configuration"
    version = __version__
    author = __author__
    author_email = __email__
    base_url = "netbox_dhcp_kea_plugin"
    # An older NetBox skips the plugin with a warning instead of loading it
    min_version = "4.7"
    default_settings = {
        "top_level_menu": True,
        "menu_name": "DHCP KEA",
        "enable_stork": True,
        "enable_netbox_dns": False,
        # The Kea version a DHCP server with a blank kea_version runs: a release
        # train ("3.0") or a full version ("3.2.1"). The deployment installs from it.
        "default_kea_version": "3.0",
        # Where Kea reads its secrets from: TSIG keys, the HA password and the
        # control socket's credentials are files under here, which the
        # deployment writes from the secret-files endpoints. Absolute and
        # normalised: the deployment deletes what is under it and not listed.
        "kea_secret_dir": "/etc/kea/secrets",
        # Where Kea writes its log files: kea-dhcp4.log and kea-dhcp-ddns.log.
        # Kea 3.0 and later refuse any other directory than their own log
        # directory (/var/log/kea, or KEA_LOG_FILE_DIR), so this has to match it.
        "kea_log_dir": "/var/log/kea",
        # Kea rotates a log file at this size in bytes, keeping this many old ones
        "kea_log_maxsize": 20 * 1024 * 1024,
        "kea_log_maxver": 5,
        # Zone suffixes the internal PKI will issue certificates for. When set, a
        # pki_fqdn outside them is refused on save, and the DNS record picker only
        # offers records in these zones. Empty (the default) disables the check.
        "pki_allowed_zone_suffixes": [],
        "enable_ddns": False,
        "ddns_secret_backend": "plaintext",
        # How a TSIG key with the "vault" backend renders its secret. "{ref}" is
        # replaced by the key's secret_ref. NetBox never reads the secret store;
        # the deployment substitutes this on the target, so the format only has
        # to match whatever does the substituting.
        "ddns_secret_reference_template": "${BAO:{ref}}",
        # Regular expression a vault-backend secret_ref must fully match. The
        # default is <path>#<field>, relative to the KV mount (no "kv/"), in
        # letters, digits, '.', '_' and '-' — what the deployment can find in
        # the rendered placeholder. Empty disables the check.
        "ddns_secret_reference_pattern": DEFAULT_SECRET_REFERENCE_PATTERN,
        # KEA 3.0 accepts control sockets only in its run directory, never /tmp.
        "d2_default_control_socket_path": "/var/run/kea/kea-ddns-ctrl-socket",
        "model_defaults": {
            # Global scope: the Dhcp4 block on each DHCP server.
            "DHCPServer": {
                "valid_lifetime": 3600,
                "max_valid_lifetime": 7200,
                # None omits the key entirely and lets KEA apply its own 86400,
                # a full day per declined address. Set a shorter window here to
                # have every new server start with it.
                "decline_probation_period": None,
            },
            # Local scope: each subnet, which overrides the global values above.
            "Subnet": {
                "valid_lifetime": 3600,
                "max_lifetime": 7200,
                "reservations_global": False,
                "reservations_in_subnet": True,
                "reservations_out_of_pool": True,
                "reservations_only": False,
            },
        },
        "demo_data": {
            "enabled": False,
            "vendor_option_spaces": 3,
            "option_definitions_per_space": 5,
            "option_data": 10,
            "client_classes": 5,
            "dhcp_servers": 3,
            "ha_relationships": 1,
            "dhcp_subnets": 5,
        },
    }

    def ready(self):
        """Extend Prefix API serializer with DHCP config and relay targets."""
        super().ready()

        # Integrity for the PKI identity binding. No-op without netbox_dns.
        from .signals import connect_dns_signals

        connect_dns_signals()

        from ipam.api.serializers import PrefixSerializer
        from ipam.models import Prefix

        from .models import Subnet

        def relay_configs(serializer, prefixes):
            """{prefix id: relay config} for the prefixes' subnets the user may view, in a few queries."""
            subnets = Subnet.objects.select_related("server__ip_address").prefetch_related(
                "server__ha_relationship__servers__ip_address"
            )
            request = serializer.context.get("request")
            if request is not None:
                # Viewing the prefix is not enough. Without a request there is
                # no user to ask, as when an event rule builds its payload.
                subnets = subnets.restrict(request.user, "view")
            return {
                subnet.prefix_id: subnet.get_relay_config()
                for subnet in subnets.filter(prefix__in=[prefix.pk for prefix in prefixes])
            }

        def get_dhcp_config(self, obj):
            """Return DHCP config with server info and relay targets, to a user who may view the subnet.

            In a list, the first prefix loads the configs of every prefix on the page.
            """
            cache = self.__dict__.setdefault("_dhcp_kea_relay_configs", {})
            if obj.pk not in cache:
                page = getattr(self.parent, "instance", None) if self.parent is not None else None
                prefixes = [obj]
                if page is not None and not isinstance(page, Prefix):
                    prefixes = [prefix for prefix in page if prefix.pk not in cache] or [obj]
                found = relay_configs(self, prefixes)
                cache.update({prefix.pk: found.get(prefix.pk) for prefix in prefixes})
            return cache.get(obj.pk)

        # Create the SerializerMethodField
        dhcp_config_field = serializers.SerializerMethodField()

        # Add to _declared_fields (this is what DRF actually uses)
        PrefixSerializer._declared_fields["dhcp_config"] = dhcp_config_field

        # Add the method to the class
        PrefixSerializer.get_dhcp_config = get_dhcp_config

        # Add dhcp_config to the fields list
        if hasattr(PrefixSerializer.Meta, "fields") and isinstance(PrefixSerializer.Meta.fields, list):
            if "dhcp_config" not in PrefixSerializer.Meta.fields:
                PrefixSerializer.Meta.fields.append("dhcp_config")

        # Protect IP sources from deletion — GenericFK has no DB-level constraint
        self._register_ip_source_protection()

        # DDNS depends on netbox-dns for Zone and NameServer objects
        self._validate_ddns_dependencies()

        self._validate_default_kea_version()
        self._validate_kea_secret_dir()
        self._validate_kea_logging()

    @staticmethod
    def _validate_kea_secret_dir():
        """Raise if kea_secret_dir is not a clean absolute directory."""
        from django.core.exceptions import ImproperlyConfigured
        from netbox.plugins import get_plugin_config

        from .secret_files import secret_dir_problem

        value = get_plugin_config("netbox_dhcp_kea_plugin", "kea_secret_dir")
        problem = secret_dir_problem(value)
        if problem:
            raise ImproperlyConfigured(f"netbox_dhcp_kea_plugin: kea_secret_dir {value!r} is not usable: {problem}.")

    @staticmethod
    def _validate_kea_logging():
        """Raise if kea_log_dir, kea_log_maxsize or kea_log_maxver can't be rendered."""
        from django.core.exceptions import ImproperlyConfigured
        from netbox.plugins import get_plugin_config

        from .models.loggers import log_rotation_problem
        from .secret_files import secret_dir_problem

        value = get_plugin_config("netbox_dhcp_kea_plugin", "kea_log_dir")
        problem = secret_dir_problem(value)
        if problem:
            raise ImproperlyConfigured(f"netbox_dhcp_kea_plugin: kea_log_dir {value!r} is not usable: {problem}.")
        problem = log_rotation_problem(
            get_plugin_config("netbox_dhcp_kea_plugin", "kea_log_maxsize"),
            get_plugin_config("netbox_dhcp_kea_plugin", "kea_log_maxver"),
        )
        if problem:
            raise ImproperlyConfigured(f"netbox_dhcp_kea_plugin: {problem}.")

    @staticmethod
    def _validate_default_kea_version():
        """Raise if default_kea_version is not a Kea version a server could hold."""
        import re

        from django.core.exceptions import ImproperlyConfigured
        from netbox.plugins import get_plugin_config

        from .models.servers import KEA_VERSION_PATTERN

        value = get_plugin_config("netbox_dhcp_kea_plugin", "default_kea_version")
        if not isinstance(value, str) or not re.fullmatch(KEA_VERSION_PATTERN, value):
            raise ImproperlyConfigured(
                f"netbox_dhcp_kea_plugin: default_kea_version must be a release train such as "
                f"'3.0' or a full version such as '3.2.1', not {value!r}."
            )

    @staticmethod
    def _validate_ddns_dependencies():
        """Raise if enable_ddns=True but netbox-dns isn't available."""
        from django.conf import settings
        from django.core.exceptions import ImproperlyConfigured

        cfg = settings.PLUGINS_CONFIG.get("netbox_dhcp_kea_plugin", {})
        if not cfg.get("enable_ddns"):
            return

        if not cfg.get("enable_netbox_dns"):
            raise ImproperlyConfigured(
                "netbox_dhcp_kea_plugin: enable_ddns=True requires "
                "enable_netbox_dns=True — DDNS zones and nameservers are "
                "pulled from the netbox-plugin-dns integration."
            )

        try:
            import netbox_dns  # noqa: F401
        except ImportError as exc:
            raise ImproperlyConfigured(
                "netbox_dhcp_kea_plugin: enable_ddns=True but "
                "netbox_dns could not be imported. Install netbox-plugin-dns "
                "and add it to PLUGINS."
            ) from exc

    @staticmethod
    def _register_ip_source_protection():
        """Register pre_delete signal to prevent deletion of objects linked as IP sources."""
        from django.contrib.contenttypes.models import ContentType
        from django.db.models import ProtectedError
        from django.db.models.signals import pre_delete

        from .models import OptionDataIPSource

        def protect_ip_source(sender, instance, **kwargs):
            ct = ContentType.objects.get_for_model(instance)
            refs = OptionDataIPSource.objects.filter(content_type=ct, object_id=instance.pk)
            if refs.exists():
                option_names = ", ".join(refs.values_list("option_data__distinctive_name", flat=True))
                raise ProtectedError(
                    f"Cannot delete {instance} — it is linked as an IP source on Option Data: {option_names}",
                    set(refs),
                )

        # Protect IPAM IPAddress
        from ipam.models import IPAddress

        pre_delete.connect(protect_ip_source, sender=IPAddress)

        # Protect netbox-dns Record if available
        try:
            from netbox_dns.models import Record as DNSRecord

            pre_delete.connect(protect_ip_source, sender=DNSRecord)
        except ImportError:
            pass


config = DHCPKEAConfig
