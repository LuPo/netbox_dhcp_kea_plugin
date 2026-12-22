"""GraphQL query roots for the DHCP-KEA plugin.

One Query class per exposed model; each provides a single-object and a `_list`
field. NetBox merges these into the global schema (see ``graphql/__init__.py``).
"""

import strawberry
import strawberry_django

from .types import (
    ClientClassType,
    D2DaemonType,
    DDNSDomainType,
    DDNSPolicyType,
    DDNSServerOverrideType,
    DHCPHARelationshipType,
    DHCPServerType,
    HookGroupType,
    HookType,
    OptionDataType,
    OptionDefinitionType,
    ReservationProfileType,
    StaticReservationType,
    StorkAgentGroupType,
    StorkServerType,
    SubnetPoolType,
    SubnetType,
    TSIGKeyType,
    VendorOptionSpaceType,
)


@strawberry.type(name="Query")
class NetBoxDHCPKeaDHCPServerQuery:
    netbox_dhcp_kea_dhcp_server: DHCPServerType = strawberry_django.field()
    netbox_dhcp_kea_dhcp_server_list: list[DHCPServerType] = strawberry_django.field()


@strawberry.type(name="Query")
class NetBoxDHCPKeaSubnetQuery:
    netbox_dhcp_kea_subnet: SubnetType = strawberry_django.field()
    netbox_dhcp_kea_subnet_list: list[SubnetType] = strawberry_django.field()


@strawberry.type(name="Query")
class NetBoxDHCPKeaSubnetPoolQuery:
    netbox_dhcp_kea_subnet_pool: SubnetPoolType = strawberry_django.field()
    netbox_dhcp_kea_subnet_pool_list: list[SubnetPoolType] = strawberry_django.field()


@strawberry.type(name="Query")
class NetBoxDHCPKeaClientClassQuery:
    netbox_dhcp_kea_client_class: ClientClassType = strawberry_django.field()
    netbox_dhcp_kea_client_class_list: list[ClientClassType] = strawberry_django.field()


@strawberry.type(name="Query")
class NetBoxDHCPKeaStaticReservationQuery:
    netbox_dhcp_kea_static_reservation: StaticReservationType = strawberry_django.field()
    netbox_dhcp_kea_static_reservation_list: list[StaticReservationType] = strawberry_django.field()


@strawberry.type(name="Query")
class NetBoxDHCPKeaReservationProfileQuery:
    netbox_dhcp_kea_reservation_profile: ReservationProfileType = strawberry_django.field()
    netbox_dhcp_kea_reservation_profile_list: list[ReservationProfileType] = strawberry_django.field()


@strawberry.type(name="Query")
class NetBoxDHCPKeaHARelationshipQuery:
    netbox_dhcp_kea_ha_relationship: DHCPHARelationshipType = strawberry_django.field()
    netbox_dhcp_kea_ha_relationship_list: list[DHCPHARelationshipType] = strawberry_django.field()


@strawberry.type(name="Query")
class NetBoxDHCPKeaHookQuery:
    netbox_dhcp_kea_hook: HookType = strawberry_django.field()
    netbox_dhcp_kea_hook_list: list[HookType] = strawberry_django.field()


@strawberry.type(name="Query")
class NetBoxDHCPKeaHookGroupQuery:
    netbox_dhcp_kea_hook_group: HookGroupType = strawberry_django.field()
    netbox_dhcp_kea_hook_group_list: list[HookGroupType] = strawberry_django.field()


@strawberry.type(name="Query")
class NetBoxDHCPKeaVendorOptionSpaceQuery:
    netbox_dhcp_kea_vendor_option_space: VendorOptionSpaceType = strawberry_django.field()
    netbox_dhcp_kea_vendor_option_space_list: list[VendorOptionSpaceType] = strawberry_django.field()


@strawberry.type(name="Query")
class NetBoxDHCPKeaOptionDefinitionQuery:
    netbox_dhcp_kea_option_definition: OptionDefinitionType = strawberry_django.field()
    netbox_dhcp_kea_option_definition_list: list[OptionDefinitionType] = strawberry_django.field()


@strawberry.type(name="Query")
class NetBoxDHCPKeaOptionDataQuery:
    netbox_dhcp_kea_option_data: OptionDataType = strawberry_django.field()
    netbox_dhcp_kea_option_data_list: list[OptionDataType] = strawberry_django.field()


# --- Stork (registered only when enable_stork is on; see graphql/__init__.py) ---


@strawberry.type(name="Query")
class NetBoxDHCPKeaStorkServerQuery:
    netbox_dhcp_kea_stork_server: StorkServerType = strawberry_django.field()
    netbox_dhcp_kea_stork_server_list: list[StorkServerType] = strawberry_django.field()


@strawberry.type(name="Query")
class NetBoxDHCPKeaStorkAgentGroupQuery:
    netbox_dhcp_kea_stork_agent_group: StorkAgentGroupType = strawberry_django.field()
    netbox_dhcp_kea_stork_agent_group_list: list[StorkAgentGroupType] = strawberry_django.field()


# --- DDNS (registered only when enable_ddns is on; see graphql/__init__.py) ---


@strawberry.type(name="Query")
class NetBoxDHCPKeaTSIGKeyQuery:
    netbox_dhcp_kea_tsig_key: TSIGKeyType = strawberry_django.field()
    netbox_dhcp_kea_tsig_key_list: list[TSIGKeyType] = strawberry_django.field()


@strawberry.type(name="Query")
class NetBoxDHCPKeaD2DaemonQuery:
    netbox_dhcp_kea_d2_daemon: D2DaemonType = strawberry_django.field()
    netbox_dhcp_kea_d2_daemon_list: list[D2DaemonType] = strawberry_django.field()


@strawberry.type(name="Query")
class NetBoxDHCPKeaDDNSDomainQuery:
    netbox_dhcp_kea_ddns_domain: DDNSDomainType = strawberry_django.field()
    netbox_dhcp_kea_ddns_domain_list: list[DDNSDomainType] = strawberry_django.field()


@strawberry.type(name="Query")
class NetBoxDHCPKeaDDNSServerOverrideQuery:
    netbox_dhcp_kea_ddns_server_override: DDNSServerOverrideType = strawberry_django.field()
    netbox_dhcp_kea_ddns_server_override_list: list[DDNSServerOverrideType] = strawberry_django.field()


@strawberry.type(name="Query")
class NetBoxDHCPKeaDDNSPolicyQuery:
    netbox_dhcp_kea_ddns_policy: DDNSPolicyType = strawberry_django.field()
    netbox_dhcp_kea_ddns_policy_list: list[DDNSPolicyType] = strawberry_django.field()
