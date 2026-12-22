"""GraphQL filters for the DHCP-KEA plugin models.

Base ``NetBoxModelFilter`` (the plugin's models are ``NetBoxModel`` subclasses).
Explicit relation-filter fields are declared (lazily) for the cross-type
traversals callers need — notably ``SubnetFilter.prefix`` so subnets can be
filtered by ``prefix.role.name`` and scope/site.
"""

from typing import TYPE_CHECKING, Annotated

import strawberry
import strawberry_django
from netbox.graphql.filters import NetBoxModelFilter
from strawberry_django import ComparisonFilterLookup, FilterLookup, StrFilterLookup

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

if TYPE_CHECKING:
    from dcim.graphql.filters import MACAddressFilter
    from ipam.graphql.filters import (
        IPAddressFilter,
        IPRangeFilter,
        PrefixFilter,
    )

__all__ = (
    "ClientClassFilter",
    "D2DaemonFilter",
    "DDNSDomainFilter",
    "DDNSPolicyFilter",
    "DDNSServerOverrideFilter",
    "DHCPHARelationshipFilter",
    "DHCPServerFilter",
    "HookFilter",
    "HookGroupFilter",
    "OptionDataFilter",
    "OptionDefinitionFilter",
    "ReservationProfileFilter",
    "StaticReservationFilter",
    "StorkAgentGroupFilter",
    "StorkServerFilter",
    "SubnetFilter",
    "SubnetPoolFilter",
    "TSIGKeyFilter",
    "VendorOptionSpaceFilter",
)

_PLUGIN_FILTERS = "netbox_dhcp_kea_plugin.graphql.filters"


@strawberry_django.filter_type(ClientClass, lookups=True)
class ClientClassFilter(NetBoxModelFilter):
    name: StrFilterLookup | None = strawberry_django.filter_field()


@strawberry_django.filter_type(DHCPServer, lookups=True)
class DHCPServerFilter(NetBoxModelFilter):
    name: StrFilterLookup | None = strawberry_django.filter_field()
    ip_address: Annotated["IPAddressFilter", strawberry.lazy("ipam.graphql.filters")] | None = (
        strawberry_django.filter_field()
    )
    ha_relationship: Annotated["DHCPHARelationshipFilter", strawberry.lazy(_PLUGIN_FILTERS)] | None = (
        strawberry_django.filter_field()
    )


@strawberry_django.filter_type(Subnet, lookups=True)
class SubnetFilter(NetBoxModelFilter):
    prefix: Annotated["PrefixFilter", strawberry.lazy("ipam.graphql.filters")] | None = strawberry_django.filter_field()
    server: (
        Annotated[
            "DHCPServerFilter",
            strawberry.lazy("netbox_dhcp_kea_plugin.graphql.filters"),
        ]
        | None
    ) = strawberry_django.filter_field()
    client_class: (
        Annotated[
            "ClientClassFilter",
            strawberry.lazy("netbox_dhcp_kea_plugin.graphql.filters"),
        ]
        | None
    ) = strawberry_django.filter_field()


@strawberry_django.filter_type(StaticReservation, lookups=True)
class StaticReservationFilter(NetBoxModelFilter):
    subnet: (
        Annotated[
            "SubnetFilter",
            strawberry.lazy("netbox_dhcp_kea_plugin.graphql.filters"),
        ]
        | None
    ) = strawberry_django.filter_field()
    ip_address: Annotated["IPAddressFilter", strawberry.lazy("ipam.graphql.filters")] | None = (
        strawberry_django.filter_field()
    )
    mac_address: Annotated["MACAddressFilter", strawberry.lazy("dcim.graphql.filters")] | None = (
        strawberry_django.filter_field()
    )


@strawberry_django.filter_type(ReservationProfile, lookups=True)
class ReservationProfileFilter(NetBoxModelFilter):
    name: StrFilterLookup | None = strawberry_django.filter_field()
    weight: ComparisonFilterLookup[int] | None = strawberry_django.filter_field()
    client_classes: Annotated["ClientClassFilter", strawberry.lazy(_PLUGIN_FILTERS)] | None = (
        strawberry_django.filter_field()
    )


@strawberry_django.filter_type(SubnetPool, lookups=True)
class SubnetPoolFilter(NetBoxModelFilter):
    subnet: (
        Annotated[
            "SubnetFilter",
            strawberry.lazy("netbox_dhcp_kea_plugin.graphql.filters"),
        ]
        | None
    ) = strawberry_django.filter_field()
    ip_range: Annotated["IPRangeFilter", strawberry.lazy("ipam.graphql.filters")] | None = (
        strawberry_django.filter_field()
    )
    client_class: (
        Annotated[
            "ClientClassFilter",
            strawberry.lazy("netbox_dhcp_kea_plugin.graphql.filters"),
        ]
        | None
    ) = strawberry_django.filter_field()


# --- HA relationships, hooks, options and Stork ---


@strawberry_django.filter_type(DHCPHARelationship, lookups=True)
class DHCPHARelationshipFilter(NetBoxModelFilter):
    name: StrFilterLookup | None = strawberry_django.filter_field()
    mode: StrFilterLookup | None = strawberry_django.filter_field()


@strawberry_django.filter_type(Hook, lookups=True)
class HookFilter(NetBoxModelFilter):
    name: StrFilterLookup | None = strawberry_django.filter_field()
    library_name: StrFilterLookup | None = strawberry_django.filter_field()
    is_standard: FilterLookup[bool] | None = strawberry_django.filter_field()


@strawberry_django.filter_type(HookGroup, lookups=True)
class HookGroupFilter(NetBoxModelFilter):
    name: StrFilterLookup | None = strawberry_django.filter_field()
    hooks: Annotated["HookFilter", strawberry.lazy(_PLUGIN_FILTERS)] | None = strawberry_django.filter_field()
    servers: Annotated["DHCPServerFilter", strawberry.lazy(_PLUGIN_FILTERS)] | None = strawberry_django.filter_field()


@strawberry_django.filter_type(VendorOptionSpace, lookups=True)
class VendorOptionSpaceFilter(NetBoxModelFilter):
    name: StrFilterLookup | None = strawberry_django.filter_field()
    enterprise_id: ComparisonFilterLookup[int] | None = strawberry_django.filter_field()


@strawberry_django.filter_type(OptionDefinition, lookups=True)
class OptionDefinitionFilter(NetBoxModelFilter):
    name: StrFilterLookup | None = strawberry_django.filter_field()
    code: ComparisonFilterLookup[int] | None = strawberry_django.filter_field()
    option_space: StrFilterLookup | None = strawberry_django.filter_field()
    is_standard: FilterLookup[bool] | None = strawberry_django.filter_field()
    vendor_option_space: Annotated["VendorOptionSpaceFilter", strawberry.lazy(_PLUGIN_FILTERS)] | None = (
        strawberry_django.filter_field()
    )


@strawberry_django.filter_type(OptionData, lookups=True)
class OptionDataFilter(NetBoxModelFilter):
    distinctive_name: StrFilterLookup | None = strawberry_django.filter_field()
    delivery_type: StrFilterLookup | None = strawberry_django.filter_field()
    definition: Annotated["OptionDefinitionFilter", strawberry.lazy(_PLUGIN_FILTERS)] | None = (
        strawberry_django.filter_field()
    )
    vendor_option_space: Annotated["VendorOptionSpaceFilter", strawberry.lazy(_PLUGIN_FILTERS)] | None = (
        strawberry_django.filter_field()
    )
    dhcp_servers: Annotated["DHCPServerFilter", strawberry.lazy(_PLUGIN_FILTERS)] | None = (
        strawberry_django.filter_field()
    )


@strawberry_django.filter_type(StorkServer, lookups=True)
class StorkServerFilter(NetBoxModelFilter):
    name: StrFilterLookup | None = strawberry_django.filter_field()
    ip_address: Annotated["IPAddressFilter", strawberry.lazy("ipam.graphql.filters")] | None = (
        strawberry_django.filter_field()
    )


@strawberry_django.filter_type(StorkAgentGroup, lookups=True)
class StorkAgentGroupFilter(NetBoxModelFilter):
    name: StrFilterLookup | None = strawberry_django.filter_field()
    stork_server: Annotated["StorkServerFilter", strawberry.lazy(_PLUGIN_FILTERS)] | None = (
        strawberry_django.filter_field()
    )


# --- DDNS ---


@strawberry_django.filter_type(TSIGKey, lookups=True)
class TSIGKeyFilter(NetBoxModelFilter):
    name: StrFilterLookup | None = strawberry_django.filter_field()


@strawberry_django.filter_type(D2Daemon, lookups=True)
class D2DaemonFilter(NetBoxModelFilter):
    name: StrFilterLookup | None = strawberry_django.filter_field()


@strawberry_django.filter_type(DDNSDomain, lookups=True)
class DDNSDomainFilter(NetBoxModelFilter):
    dhcp_server: (
        Annotated[
            "DHCPServerFilter",
            strawberry.lazy("netbox_dhcp_kea_plugin.graphql.filters"),
        ]
        | None
    ) = strawberry_django.filter_field()
    tsig_key: (
        Annotated[
            "TSIGKeyFilter",
            strawberry.lazy("netbox_dhcp_kea_plugin.graphql.filters"),
        ]
        | None
    ) = strawberry_django.filter_field()


@strawberry_django.filter_type(DDNSServerOverride, lookups=True)
class DDNSServerOverrideFilter(NetBoxModelFilter):
    ddns_domain: (
        Annotated[
            "DDNSDomainFilter",
            strawberry.lazy("netbox_dhcp_kea_plugin.graphql.filters"),
        ]
        | None
    ) = strawberry_django.filter_field()


@strawberry_django.filter_type(DDNSPolicy, lookups=True)
class DDNSPolicyFilter(NetBoxModelFilter):
    name: StrFilterLookup | None = strawberry_django.filter_field()
