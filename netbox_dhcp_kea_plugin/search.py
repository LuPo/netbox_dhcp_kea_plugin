"""NetBox global search for the plugin's objects.

NetBox imports this module when it loads the plugin; each decorated index adds
its model to the global search. Secrets (TSIG key secrets, the HA basic-auth
password, Stork database credentials) are never indexed.

A subnet, a pool and a DDNS domain have no name of their own: they are found by
their prefix, IP range and zone. NetBox stores what it searches when an object
is saved, so after a prefix, a range or a zone is renumbered or renamed they are
found by the old value until they are saved again or reindexed.

Objects saved before an index existed are found only after a reindex:
``manage.py reindex netbox_dhcp_kea_plugin``.
"""

from netbox.search import FieldTypes, SearchIndex, register_search

from . import models

CATEGORY = "DHCP KEA"


@register_search
class DHCPServerIndex(SearchIndex):
    model = models.DHCPServer
    category = CATEGORY
    fields = (
        ("name", 100),
        ("pki_fqdn", 300),
        ("ha_address", 300),
        ("description", 500),
    )
    display_attrs = ("ip_address", "status", "ha_relationship", "ha_role", "description")


@register_search
class DHCPHARelationshipIndex(SearchIndex):
    model = models.DHCPHARelationship
    category = CATEGORY
    fields = (
        ("name", 100),
        ("description", 500),
    )
    display_attrs = ("mode", "description")


@register_search
class SubnetIndex(SearchIndex):
    model = models.Subnet
    category = CATEGORY
    fields = (
        ("prefix", 100),
        ("server_hostname", 1000),
        ("boot_file_name", 1000),
    )
    display_attrs = ("server", "client_class")

    @staticmethod
    def get_field_type(instance, field_name):
        # Stored as a network, as NetBox stores a prefix: an address inside it finds the subnet
        if field_name == "prefix":
            return FieldTypes.CIDR
        return SearchIndex.get_field_type(instance, field_name)


@register_search
class SubnetPoolIndex(SearchIndex):
    model = models.SubnetPool
    category = CATEGORY
    fields = (
        # The range as Kea gets it, "first - last": an IP range's own name shortens the last address
        ("pool_range", 100),
        ("description", 500),
    )
    display_attrs = ("subnet", "client_class", "description")


@register_search
class ClientClassIndex(SearchIndex):
    model = models.ClientClass
    category = CATEGORY
    fields = (
        ("name", 100),
        ("description", 500),
        ("server_hostname", 1000),
        ("boot_file_name", 1000),
        # Finds the classes that match e.g. a vendor class identifier
        ("test_expression", 2000),
    )
    display_attrs = ("only_in_additional_list", "description")


@register_search
class ReservationProfileIndex(SearchIndex):
    model = models.ReservationProfile
    category = CATEGORY
    fields = (
        ("name", 100),
        ("description", 500),
        ("server_hostname", 1000),
        # The template, so a profile is found by the path its hosts fetch
        ("boot_file_name", 1000),
    )
    display_attrs = ("weight", "description")


@register_search
class OptionDataIndex(SearchIndex):
    model = models.OptionData
    category = CATEGORY
    fields = (
        ("distinctive_name", 100),
        ("description", 500),
        # Finds the options that send e.g. an address or a host name
        ("data", 1000),
    )
    display_attrs = ("definition", "vendor_option_space", "delivery_type", "description")


@register_search
class OptionDefinitionIndex(SearchIndex):
    model = models.OptionDefinition
    category = CATEGORY
    fields = (
        ("name", 100),
        ("description", 500),
    )
    display_attrs = ("code", "option_type", "vendor_option_space", "description")


@register_search
class VendorOptionSpaceIndex(SearchIndex):
    model = models.VendorOptionSpace
    category = CATEGORY
    fields = (
        ("name", 100),
        ("description", 500),
    )
    display_attrs = ("enterprise_id", "manufacturer", "description")


@register_search
class StaticReservationIndex(SearchIndex):
    model = models.StaticReservation
    category = CATEGORY
    fields = (
        ("hostname", 100),
        ("external_id", 300),
        ("description", 500),
    )
    display_attrs = ("subnet", "ip_address", "mac_address", "description")


@register_search
class HookIndex(SearchIndex):
    model = models.Hook
    category = CATEGORY
    fields = (
        ("name", 100),
        ("library_name", 200),
        ("description", 500),
    )
    display_attrs = ("library_name", "description")


@register_search
class HookGroupIndex(SearchIndex):
    model = models.HookGroup
    category = CATEGORY
    fields = (
        ("name", 100),
        ("description", 500),
    )
    display_attrs = ("library_path", "description")


@register_search
class StorkServerIndex(SearchIndex):
    model = models.StorkServer
    category = CATEGORY
    fields = (
        ("name", 100),
        ("endpoint_fqdn", 300),
        ("description", 500),
    )
    display_attrs = ("status", "description")


@register_search
class StorkAgentGroupIndex(SearchIndex):
    model = models.StorkAgentGroup
    category = CATEGORY
    fields = (
        ("name", 100),
        ("description", 500),
    )
    display_attrs = ("stork_server", "operating_mode", "description")


@register_search
class TSIGKeyIndex(SearchIndex):
    model = models.TSIGKey
    category = CATEGORY
    fields = (
        ("name", 100),
        ("description", 500),
    )
    display_attrs = ("algorithm", "description")


@register_search
class D2DaemonIndex(SearchIndex):
    model = models.D2Daemon
    category = CATEGORY
    fields = (
        ("name", 100),
        ("description", 500),
    )
    display_attrs = ("description",)


@register_search
class DDNSDomainIndex(SearchIndex):
    model = models.DDNSDomain
    category = CATEGORY
    fields = (("zone", 100),)
    display_attrs = ("dhcp_server", "ha_relationship", "tsig_key")


@register_search
class DDNSServerOverrideIndex(SearchIndex):
    model = models.DDNSServerOverride
    category = CATEGORY
    fields = (
        ("nameserver", 100),
        ("description", 500),
    )
    display_attrs = ("ddns_domain", "port", "description")


@register_search
class DDNSPolicyIndex(SearchIndex):
    model = models.DDNSPolicy
    category = CATEGORY
    fields = (
        ("name", 100),
        ("ddns_qualifying_suffix", 300),
        ("description", 500),
    )
    display_attrs = ("ddns_qualifying_suffix", "description")
