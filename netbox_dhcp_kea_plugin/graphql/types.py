"""GraphQL object types for the DHCP-KEA plugin.

Base ``NetBoxObjectType`` (the models are ``NetBoxModel`` subclasses). Scalar
fields are listed explicitly via ``fields=[...]`` rather than ``"__all__"``, so
a new model field is not in the schema until it is put there. Cross-type
relations are declared as lazy ``Annotated[...]`` attributes pointing at plugin
types, native NetBox types (IPAM Prefix / IPAddress / IPRange / Service, DCIM
Manufacturer / MAC address) or netbox-dns types.

The DDNS and Stork types have query roots only with ``enable_ddns`` and
``enable_stork`` on. So that they are out of the schema when off, no other type
has a relation to them: a DDNS or Stork type names its servers, subnets and
hook groups, not the other way round.

No type has a secret field, by design: GraphQL has no per-field permission like
the REST serializers' ``view_secret_*`` checks. The TSIG key has no secret, the
HA relationship no basic-auth password, and the DHCP server no control socket
credentials.
"""

from typing import TYPE_CHECKING, Annotated

import strawberry
import strawberry_django
from netbox.graphql.types import NetBoxObjectType

from netbox_dhcp_kea_plugin.models import (
    ClientClass,
    D2Daemon,
    DDNSDomain,
    DDNSPolicy,
    DDNSServerOverride,
    DHCPHARelationship,
    DHCPServer,
    Hook,
    HookGroup,
    OptionData,
    OptionDefinition,
    ReservationProfile,
    StaticReservation,
    StorkAgentGroup,
    StorkServer,
    Subnet,
    SubnetPool,
    TSIGKey,
    VendorOptionSpace,
)

from .filters import (
    ClientClassFilter,
    D2DaemonFilter,
    DDNSDomainFilter,
    DDNSPolicyFilter,
    DDNSServerOverrideFilter,
    DHCPHARelationshipFilter,
    DHCPServerFilter,
    HookFilter,
    HookGroupFilter,
    OptionDataFilter,
    OptionDefinitionFilter,
    ReservationProfileFilter,
    StaticReservationFilter,
    StorkAgentGroupFilter,
    StorkServerFilter,
    SubnetFilter,
    SubnetPoolFilter,
    TSIGKeyFilter,
    VendorOptionSpaceFilter,
)

if TYPE_CHECKING:
    # Named by the lazy annotations below, resolved by strawberry at schema build
    from dcim.graphql.types import (
        DeviceRoleType,
        DeviceTypeType,
        MACAddressType,
        ManufacturerType,
        PlatformType,
        SiteType,
    )
    from extras.graphql.types import TagType
    from ipam.graphql.types import IPAddressType, IPRangeType, PrefixType, ServiceType
    from netbox_dns.graphql.types import NetBoxDNSNameServerType, NetBoxDNSZoneType
    from tenancy.graphql.types import TenantType

__all__ = (
    "ClientClassType",
    "D2DaemonType",
    "DDNSDomainType",
    "DDNSPolicyType",
    "DDNSServerOverrideType",
    "DHCPHARelationshipType",
    "DHCPServerType",
    "HookGroupType",
    "HookType",
    "OptionDataType",
    "OptionDefinitionType",
    "ReservationProfileType",
    "StaticReservationType",
    "StorkAgentGroupType",
    "StorkServerType",
    "SubnetType",
    "SubnetPoolType",
    "SubnetPoolEntryType",
    "TSIGKeyType",
    "VendorOptionSpaceType",
)

_PLUGIN_TYPES = "netbox_dhcp_kea_plugin.graphql.types"


def _pool_ranges(subnet):
    """A subnet's pool ranges, read once for the fields of one answer that compute from them."""
    ranges = getattr(subnet, "_graphql_pool_ranges", None)
    if ranges is None:
        ranges = subnet._graphql_pool_ranges = subnet.pool_ip_ranges()
    return ranges


@strawberry.type
class SubnetPoolEntryType:
    """One DHCP pool on a subnet — both explicitly-configured pools and bare /
    computed ones, distinguished by `configured`."""

    pool_range: str
    configured: bool
    ip_range: Annotated["IPRangeType", strawberry.lazy("ipam.graphql.types")] | None = None
    config: Annotated["SubnetPoolType", strawberry.lazy("netbox_dhcp_kea_plugin.graphql.types")] | None = None


@strawberry_django.type(
    DHCPServer,
    fields=[
        "id",
        "name",
        "description",
        "kea_version",
        "status",
        "reservations_global",
        "reservations_in_subnet",
        "reservations_out_of_pool",
        "ha_role",
        "ha_address",
        "ha_port",
        "ha_tls",
        "log_to_file",
        "log_to_stdout",
        "log_severity",
        "log_debuglevel",
        "min_valid_lifetime",
        "allocator",
        "adaptive_lease_time_threshold",
        "next_server",
        "server_hostname",
        "boot_file_name",
    ],
    filters=DHCPServerFilter,
    pagination=True,
)
class DHCPServerType(NetBoxObjectType):
    name: str
    ip_address: Annotated["IPAddressType", strawberry.lazy("ipam.graphql.types")]
    service: Annotated["ServiceType", strawberry.lazy("ipam.graphql.types")] | None
    next_server_address: Annotated["IPAddressType", strawberry.lazy("ipam.graphql.types")] | None
    subnet_items: list[Annotated["SubnetType", strawberry.lazy("netbox_dhcp_kea_plugin.graphql.types")]]
    ha_relationship: Annotated["DHCPHARelationshipType", strawberry.lazy(_PLUGIN_TYPES)] | None
    client_classes: list[Annotated["ClientClassType", strawberry.lazy(_PLUGIN_TYPES)]]
    option_data: list[Annotated["OptionDataType", strawberry.lazy(_PLUGIN_TYPES)]]
    hook_groups: list[Annotated["HookGroupType", strawberry.lazy(_PLUGIN_TYPES)]]

    @strawberry_django.field
    def effective_kea_version(self) -> str:
        """The Kea version the server runs: its own, its HA relationship's, or the plugin's default."""
        return self.effective_kea_version


@strawberry_django.type(
    ClientClass,
    fields=[
        "id",
        "name",
        "test_expression",
        "description",
        "only_in_additional_list",
        "next_server",
        "server_hostname",
        "boot_file_name",
    ],
    filters=ClientClassFilter,
    pagination=True,
)
class ClientClassType(NetBoxObjectType):
    name: str
    servers: list[Annotated["DHCPServerType", strawberry.lazy("netbox_dhcp_kea_plugin.graphql.types")]]
    option_data: list[Annotated["OptionDataType", strawberry.lazy(_PLUGIN_TYPES)]]
    next_server_address: Annotated["IPAddressType", strawberry.lazy("ipam.graphql.types")] | None
    reservation_profiles: list[Annotated["ReservationProfileType", strawberry.lazy(_PLUGIN_TYPES)]]


@strawberry_django.type(
    Subnet,
    fields=[
        "id",
        "valid_lifetime",
        "max_lifetime",
        "min_valid_lifetime",
        "allocator",
        "adaptive_lease_time_threshold",
        "routers_option_offset",
        "reservations_global",
        "reservations_in_subnet",
        "reservations_out_of_pool",
        "reservations_only",
        "auto_reservations",
        "next_server",
        "server_hostname",
        "boot_file_name",
    ],
    filters=SubnetFilter,
    pagination=True,
)
class SubnetType(NetBoxObjectType):
    prefix: Annotated["PrefixType", strawberry.lazy("ipam.graphql.types")]
    server: Annotated["DHCPServerType", strawberry.lazy("netbox_dhcp_kea_plugin.graphql.types")]
    client_class: Annotated["ClientClassType", strawberry.lazy("netbox_dhcp_kea_plugin.graphql.types")] | None
    next_server_address: Annotated["IPAddressType", strawberry.lazy("ipam.graphql.types")] | None
    subnet_pools: list[Annotated["SubnetPoolType", strawberry.lazy("netbox_dhcp_kea_plugin.graphql.types")]]
    static_reservations: list[
        Annotated[
            "StaticReservationType",
            strawberry.lazy("netbox_dhcp_kea_plugin.graphql.types"),
        ]
    ]
    option_data: list[Annotated["OptionDataType", strawberry.lazy(_PLUGIN_TYPES)]]

    @strawberry_django.field(
        description=(
            "Number of out-of-pool addresses available for a static reservation "
            "(available IPs minus the dynamic pool ranges)."
        )
    )
    def available_out_of_pool_count(self) -> int:
        return self.get_out_of_pool_available_ips(ip_ranges=_pool_ranges(self)).size

    @strawberry_django.field(
        description=(
            "All DHCP pools the subnet emits — both explicitly-configured pools "
            "(with their backing IP Range and config) and bare/computed pools — "
            "each flagged with `configured`."
        )
    )
    def pools(self) -> list[SubnetPoolEntryType]:
        return [
            SubnetPoolEntryType(
                pool_range=entry.pool_range,
                configured=entry.configured,
                ip_range=entry.ip_range,
                config=entry.subnet_pool,
            )
            for entry in self.get_pool_entries(ip_ranges=_pool_ranges(self))
        ]


@strawberry_django.type(
    SubnetPool,
    fields=[
        "id",
        "description",
    ],
    filters=SubnetPoolFilter,
    pagination=True,
)
class SubnetPoolType(NetBoxObjectType):
    subnet: Annotated["SubnetType", strawberry.lazy("netbox_dhcp_kea_plugin.graphql.types")]
    ip_range: Annotated["IPRangeType", strawberry.lazy("ipam.graphql.types")]
    client_class: Annotated["ClientClassType", strawberry.lazy("netbox_dhcp_kea_plugin.graphql.types")] | None
    option_data: list[Annotated["OptionDataType", strawberry.lazy(_PLUGIN_TYPES)]]


@strawberry_django.type(
    StaticReservation,
    fields=[
        "id",
        "hostname",
        "description",
        "source",
        "external_id",
        "last_synced",
    ],
    filters=StaticReservationFilter,
    pagination=True,
)
class StaticReservationType(NetBoxObjectType):
    subnet: Annotated["SubnetType", strawberry.lazy("netbox_dhcp_kea_plugin.graphql.types")]
    ip_address: Annotated["IPAddressType", strawberry.lazy("ipam.graphql.types")]
    mac_address: Annotated["MACAddressType", strawberry.lazy("dcim.graphql.types")]
    profiles: list[Annotated["ReservationProfileType", strawberry.lazy(_PLUGIN_TYPES)]]


@strawberry_django.type(
    ReservationProfile,
    fields=[
        "id",
        "name",
        "description",
        "weight",
        "next_server",
        "server_hostname",
        "boot_file_name",
    ],
    filters=ReservationProfileFilter,
    pagination=True,
)
class ReservationProfileType(NetBoxObjectType):
    name: str
    # The pickers: a host matches with one of the values in each of them that has any
    manufacturers: list[Annotated["ManufacturerType", strawberry.lazy("dcim.graphql.types")]]
    device_types: list[Annotated["DeviceTypeType", strawberry.lazy("dcim.graphql.types")]]
    roles: list[Annotated["DeviceRoleType", strawberry.lazy("dcim.graphql.types")]]
    platforms: list[Annotated["PlatformType", strawberry.lazy("dcim.graphql.types")]]
    sites: list[Annotated["SiteType", strawberry.lazy("dcim.graphql.types")]]
    tenants: list[Annotated["TenantType", strawberry.lazy("tenancy.graphql.types")]]
    host_tags: list[Annotated["TagType", strawberry.lazy("extras.graphql.types")]]
    next_server_address: Annotated["IPAddressType", strawberry.lazy("ipam.graphql.types")] | None
    client_classes: list[Annotated["ClientClassType", strawberry.lazy(_PLUGIN_TYPES)]]
    static_reservations: list[Annotated["StaticReservationType", strawberry.lazy(_PLUGIN_TYPES)]]


# --- HA relationships, hooks and options ---


@strawberry_django.type(
    DHCPHARelationship,
    # No ha_basic_auth_password: see the module docstring.
    fields=[
        "id",
        "name",
        "description",
        "mode",
        "kea_version",
        "heartbeat_delay",
        "max_response_delay",
        "max_ack_delay",
        "max_unacked_clients",
        "max_rejected_lease_updates",
        "enable_multi_threading",
        "http_dedicated_listener",
        "restrict_commands",
        "http_listener_threads",
        "http_client_threads",
        "ha_proxy_enabled",
        "proxy_path_port",
        "ha_basic_auth_user",
        "ha_basic_auth_password_backend",
        "ha_basic_auth_password_ref",
    ],
    filters=DHCPHARelationshipFilter,
    pagination=True,
)
class DHCPHARelationshipType(NetBoxObjectType):
    name: str
    servers: list[Annotated["DHCPServerType", strawberry.lazy(_PLUGIN_TYPES)]]

    @strawberry_django.field(
        only=["kea_version"],
        description="The Kea version the members run: the relationship's, or the plugin's default.",
    )
    def effective_kea_version(self) -> str:
        return self.effective_kea_version


@strawberry_django.type(
    Hook,
    fields=["id", "name", "library_name", "description", "is_standard", "parameters"],
    filters=HookFilter,
    pagination=True,
)
class HookType(NetBoxObjectType):
    name: str
    allowed_processes: list[str]
    hook_groups: list[Annotated["HookGroupType", strawberry.lazy(_PLUGIN_TYPES)]]


@strawberry_django.type(
    HookGroup,
    fields=["id", "name", "description", "library_path"],
    filters=HookGroupFilter,
    pagination=True,
)
class HookGroupType(NetBoxObjectType):
    name: str
    hooks: list[Annotated["HookType", strawberry.lazy(_PLUGIN_TYPES)]]
    servers: list[Annotated["DHCPServerType", strawberry.lazy(_PLUGIN_TYPES)]]


@strawberry_django.type(
    VendorOptionSpace,
    fields=["id", "name", "enterprise_id", "description"],
    filters=VendorOptionSpaceFilter,
    pagination=True,
)
class VendorOptionSpaceType(NetBoxObjectType):
    name: str
    manufacturer: Annotated["ManufacturerType", strawberry.lazy("dcim.graphql.types")] | None
    option_definitions: list[Annotated["OptionDefinitionType", strawberry.lazy(_PLUGIN_TYPES)]]
    option_data_instances: list[Annotated["OptionDataType", strawberry.lazy(_PLUGIN_TYPES)]]


@strawberry_django.type(
    OptionDefinition,
    fields=[
        "id",
        "name",
        "code",
        "option_type",
        "option_space",
        "is_array",
        "encapsulate",
        "record_types",
        "description",
        "is_standard",
    ],
    filters=OptionDefinitionFilter,
    pagination=True,
)
class OptionDefinitionType(NetBoxObjectType):
    name: str
    vendor_option_space: Annotated["VendorOptionSpaceType", strawberry.lazy(_PLUGIN_TYPES)] | None
    option_data_instances: list[Annotated["OptionDataType", strawberry.lazy(_PLUGIN_TYPES)]]


@strawberry_django.type(
    OptionData,
    fields=[
        "id",
        "distinctive_name",
        "option_space",
        "delivery_type",
        "data",
        "record_manual_fields",
        "always_send",
        "csv_format",
        "description",
    ],
    filters=OptionDataFilter,
    pagination=True,
)
class OptionDataType(NetBoxObjectType):
    distinctive_name: str
    definition: Annotated["OptionDefinitionType", strawberry.lazy(_PLUGIN_TYPES)] | None
    vendor_option_space: Annotated["VendorOptionSpaceType", strawberry.lazy(_PLUGIN_TYPES)] | None
    dhcp_servers: list[Annotated["DHCPServerType", strawberry.lazy(_PLUGIN_TYPES)]]
    subnet_items: list[Annotated["SubnetType", strawberry.lazy(_PLUGIN_TYPES)]]
    pool_configs: list[Annotated["SubnetPoolType", strawberry.lazy(_PLUGIN_TYPES)]]
    client_classes: list[Annotated["ClientClassType", strawberry.lazy(_PLUGIN_TYPES)]]

    @strawberry_django.field(
        select_related=["definition"],
        description="The option's name in Kea, from its definition.",
    )
    def name(self) -> str | None:
        return self.name

    @strawberry_django.field(
        select_related=["definition"],
        description="The option's code, from its definition.",
    )
    def code(self) -> int | None:
        return self.code

    @strawberry_django.field(
        only=["delivery_type", "option_space"],
        select_related=["vendor_option_space"],
        description=(
            "The option space Kea gets the option in: vendor-<enterprise id> when it is sent in "
            "option 125, else its vendor option space, else its own space."
        ),
    )
    def kea_space(self) -> str:
        return self.kea_space


# --- Stork ---


@strawberry_django.type(
    StorkServer,
    fields=[
        "id",
        "name",
        "description",
        "status",
        "rest_port",
        "rest_base_url",
        "use_tls",
        "endpoint_type",
        "endpoint_record_id",
        "endpoint_fqdn",
        "db_host",
        "db_port",
        "db_name",
        "db_user",
        "db_ssl_mode",
        "enable_metrics",
        "grafana_url",
        "default_agent_registration",
        "stork_version",
        "log_level",
    ],
    filters=StorkServerFilter,
    pagination=True,
)
class StorkServerType(NetBoxObjectType):
    name: str
    ip_address: Annotated["IPAddressType", strawberry.lazy("ipam.graphql.types")]
    agent_groups: list[Annotated["StorkAgentGroupType", strawberry.lazy(_PLUGIN_TYPES)]]

    @strawberry_django.field(
        only=["use_tls", "rest_base_url", "rest_port", "endpoint_type", "endpoint_fqdn"],
        select_related=["ip_address"],
        description="The URL agents register against.",
    )
    def endpoint_url(self) -> str:
        return self.url


@strawberry_django.type(
    StorkAgentGroup,
    fields=[
        "id",
        "name",
        "description",
        "operating_mode",
        "agent_port",
        "prometheus_exporter_address",
        "prometheus_exporter_port",
        "prometheus_per_subnet_stats",
        "prometheus_exporter_proxy_enabled",
        "prometheus_exporter_proxy_path",
        "skip_tls_cert_verification",
        "log_level",
    ],
    filters=StorkAgentGroupFilter,
    pagination=True,
)
class StorkAgentGroupType(NetBoxObjectType):
    name: str
    stork_server: Annotated["StorkServerType", strawberry.lazy(_PLUGIN_TYPES)] | None
    servers: list[Annotated["DHCPServerType", strawberry.lazy(_PLUGIN_TYPES)]]


# --- DDNS ---


@strawberry_django.type(
    TSIGKey,
    # No secret_plaintext: see the module docstring.
    fields=["id", "name", "description", "algorithm", "digest_bits", "secret_backend", "secret_ref"],
    filters=TSIGKeyFilter,
    pagination=True,
)
class TSIGKeyType(NetBoxObjectType):
    name: str


@strawberry_django.type(
    D2Daemon,
    fields=[
        "id",
        "name",
        "description",
        "listener_mode",
        "port",
        "dns_server_timeout",
        "control_socket_path",
        "ncr_protocol",
        "ncr_format",
        "log_to_file",
        "log_to_stdout",
        "log_severity",
        "log_debuglevel",
    ],
    filters=D2DaemonFilter,
    pagination=True,
)
class D2DaemonType(NetBoxObjectType):
    name: str
    ip_address: Annotated["IPAddressType", strawberry.lazy("ipam.graphql.types")] | None

    hook_groups: list[Annotated["HookGroupType", strawberry.lazy(_PLUGIN_TYPES)]]

    @strawberry_django.field(description="DHCP servers using this daemon; their subnets decide its domains.")
    def servers(self) -> list[Annotated["DHCPServerType", strawberry.lazy(_PLUGIN_TYPES)]]:
        return list(self.servers_using())


@strawberry_django.type(
    DDNSDomain,
    fields=["id", "always_include", "user_context"],
    filters=DDNSDomainFilter,
    pagination=True,
)
class DDNSDomainType(NetBoxObjectType):
    dhcp_server: Annotated["DHCPServerType", strawberry.lazy(_PLUGIN_TYPES)] | None
    ha_relationship: Annotated["DHCPHARelationshipType", strawberry.lazy(_PLUGIN_TYPES)] | None
    zone: Annotated["NetBoxDNSZoneType", strawberry.lazy("netbox_dns.graphql.types")]
    tsig_key: Annotated["TSIGKeyType", strawberry.lazy(_PLUGIN_TYPES)] | None
    server_overrides: list[Annotated["DDNSServerOverrideType", strawberry.lazy(_PLUGIN_TYPES)]]

    @strawberry_django.field(description="Whether the zone is a reverse (in-addr.arpa / ip6.arpa) zone.")
    def is_reverse(self) -> bool:
        return self.is_reverse

    @strawberry_django.field(description="global, ha_relationship or server.")
    def scope(self) -> str:
        return self.scope

    @strawberry_django.field(description="ID of the HA relationship this entry is limited to, if any.")
    def ha_relationship_id(self) -> int | None:
        return self.ha_relationship_id


@strawberry_django.type(
    DDNSServerOverride,
    fields=["id", "port", "description"],
    filters=DDNSServerOverrideFilter,
    pagination=True,
)
class DDNSServerOverrideType(NetBoxObjectType):
    ddns_domain: Annotated["DDNSDomainType", strawberry.lazy(_PLUGIN_TYPES)]
    nameserver: Annotated["NetBoxDNSNameServerType", strawberry.lazy("netbox_dns.graphql.types")]
    tsig_key: Annotated["TSIGKeyType", strawberry.lazy(_PLUGIN_TYPES)] | None


@strawberry_django.type(
    DDNSPolicy,
    fields=[
        "id",
        "name",
        "description",
        "ddns_send_updates",
        "ddns_override_no_update",
        "ddns_override_client_update",
        "ddns_replace_client_name",
        "ddns_generated_prefix",
        "ddns_qualifying_suffix",
        "hostname_char_set",
        "hostname_char_replacement",
        "ddns_update_on_renew",
        "ddns_conflict_resolution_mode",
        "ddns_ttl_percent",
        "ddns_ttl",
        "ddns_ttl_min",
        "ddns_ttl_max",
    ],
    filters=DDNSPolicyFilter,
    pagination=True,
)
class DDNSPolicyType(NetBoxObjectType):
    name: str
    servers: list[Annotated["DHCPServerType", strawberry.lazy(_PLUGIN_TYPES)]]
    subnets: list[Annotated["SubnetType", strawberry.lazy(_PLUGIN_TYPES)]]
    pools: list[Annotated["SubnetPoolType", strawberry.lazy(_PLUGIN_TYPES)]]
