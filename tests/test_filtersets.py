"""The list pages' search box (``q``) and the filters with their own lookup."""

import inspect

import pytest
from dcim.models import MACAddress, Manufacturer
from django_filters import FilterSet
from ipam.models import IPAddress, IPRange
from netaddr import IPNetwork
from netbox.forms import NetBoxModelFilterSetForm
from netbox.registry import registry
from utilities.forms.widgets.modifiers import FilterModifierWidget

from netbox_dhcp_kea_plugin import filtersets, forms
from netbox_dhcp_kea_plugin.models import (
    ClientClass,
    DHCPHARelationship,
    DHCPServer,
    Hook,
    HookGroup,
    OptionData,
    OptionDefinition,
    StaticReservation,
    Subnet,
    SubnetPool,
    VendorOptionSpace,
)

pytestmark = pytest.mark.django_db


def found(filterset_class, data, queryset):
    """The primary keys the filter set keeps."""
    filterset = filterset_class(data, queryset=queryset)
    assert filterset.is_valid(), filterset.errors
    return set(filterset.qs.values_list("pk", flat=True))


def assert_search(filterset_class, queryset, term, expected):
    """`term` finds only `expected`, and a blank search keeps everything."""
    assert found(filterset_class, {"q": term}, queryset) == {expected.pk}
    assert found(filterset_class, {"q": "   "}, queryset) == set(queryset.values_list("pk", flat=True))


# --- Search ---


def test_server_search_by_name_and_description(dhcp_server_factory):
    wanted = dhcp_server_factory(name="dhcp-north")
    other = dhcp_server_factory(name="dhcp-south")
    other.description = "spare"
    other.save()

    assert_search(filtersets.DHCPServerFilterSet, DHCPServer.objects.all(), "NORTH", wanted)
    assert_search(filtersets.DHCPServerFilterSet, DHCPServer.objects.all(), "spare", other)


def test_vendor_option_space_search_by_manufacturer(vendor_option_space):
    other = VendorOptionSpace.objects.create(
        name="OtherVendor", manufacturer=Manufacturer.objects.create(name="Other Maker", slug="other-maker")
    )

    assert_search(filtersets.VendorOptionSpaceFilterSet, VendorOptionSpace.objects.all(), "other maker", other)
    assert_search(
        filtersets.VendorOptionSpaceFilterSet, VendorOptionSpace.objects.all(), "testvendor", vendor_option_space
    )


def test_option_definition_search(option_definition):
    queryset = OptionDefinition.objects.filter(is_standard=False)
    OptionDefinition.objects.create(name="other-option", code=2, option_type="string", option_space="dhcp4")

    assert_search(filtersets.OptionDefinitionFilterSet, queryset, "test-opt", option_definition)


def test_option_data_search_by_value(option_data, option_data_standard):
    assert_search(filtersets.OptionDataFilterSet, OptionData.objects.all(), "standard-value", option_data_standard)
    assert_search(filtersets.OptionDataFilterSet, OptionData.objects.all(), "test-option-data", option_data)


def test_client_class_search_by_test_expression(client_class, client_class_factory):
    other = client_class_factory(name="Phones", test_expression="option[60].hex == 'phone'")

    assert_search(filtersets.ClientClassFilterSet, ClientClass.objects.all(), "'phone'", other)
    assert_search(filtersets.ClientClassFilterSet, ClientClass.objects.all(), "testclass", client_class)


def test_subnet_search_by_prefix(subnet_factory, prefix_factory):
    wanted = subnet_factory(prefix=prefix_factory("192.0.2.0/26"))
    subnet_factory(prefix=prefix_factory("198.51.100.0/26"))

    assert_search(filtersets.SubnetFilterSet, Subnet.objects.all(), "192.0.2", wanted)


@pytest.fixture
def pools(subnet_factory, prefix_factory):
    """A pool in 192.0.2.0/26 and one in 198.51.100.0/26."""
    created = []
    for network in ("192.0.2.0/26", "198.51.100.0/26"):
        subnet = subnet_factory(prefix=prefix_factory(network))
        block = IPNetwork(network)
        ip_range = IPRange.objects.create(
            start_address=IPNetwork(f"{block.network + 10}/26"),
            end_address=IPNetwork(f"{block.network + 20}/26"),
        )
        created.append(SubnetPool.objects.create(subnet=subnet, ip_range=ip_range))
    return created


def test_pool_search_by_subnet_prefix_and_description(pools):
    wanted, other = pools
    other.description = "printers"
    other.save()

    assert_search(filtersets.SubnetPoolFilterSet, SubnetPool.objects.all(), "192.0.2", wanted)
    assert_search(filtersets.SubnetPoolFilterSet, SubnetPool.objects.all(), "printer", other)


def test_static_reservation_search_by_mac_and_hostname(subnet_factory, prefix_factory):
    subnet = subnet_factory(prefix=prefix_factory("192.0.2.0/26"))
    wanted = StaticReservation.objects.create(
        subnet=subnet,
        ip_address=IPAddress.objects.create(address="192.0.2.5/26"),
        mac_address=MACAddress.objects.create(mac_address="00:00:5E:00:53:01"),
        hostname="printer-1",
    )
    other = StaticReservation.objects.create(
        subnet=subnet,
        ip_address=IPAddress.objects.create(address="192.0.2.6/26"),
        mac_address=MACAddress.objects.create(mac_address="00:00:5E:00:53:02"),
        hostname="camera-1",
    )

    assert_search(filtersets.StaticReservationFilterSet, StaticReservation.objects.all(), "53:01", wanted)
    assert_search(filtersets.StaticReservationFilterSet, StaticReservation.objects.all(), "camera", other)


def test_ha_relationship_search():
    wanted = DHCPHARelationship.objects.create(name="pair-north", mode="hot-standby")
    DHCPHARelationship.objects.create(name="pair-south", mode="hot-standby")

    assert_search(filtersets.DHCPHARelationshipFilterSet, DHCPHARelationship.objects.all(), "north", wanted)


def test_hook_search_by_library():
    queryset = Hook.objects.filter(is_standard=False)
    wanted = Hook.objects.create(name="Custom A", library_name="libexample_a.so", allowed_processes=["kea-dhcp4"])
    Hook.objects.create(name="Custom B", library_name="libexample_b.so", allowed_processes=["kea-dhcp4"])

    assert_search(filtersets.HookFilterSet, queryset, "example_a", wanted)


def test_hook_group_search():
    wanted = HookGroup.objects.create(name="Lease tools")
    HookGroup.objects.create(name="Statistics")

    assert_search(filtersets.HookGroupFilterSet, HookGroup.objects.all(), "lease", wanted)


# --- Filters with their own lookup ---


@pytest.fixture
def definitions(vendor_option_space):
    """A custom dhcp4 and dhcp6 definition outside a vendor space, and one in it."""
    return {
        "dhcp4": OptionDefinition.objects.create(
            name="custom-v4", code=240, option_type="string", option_space="dhcp4"
        ),
        "dhcp6": OptionDefinition.objects.create(
            name="custom-v6", code=240, option_type="string", option_space="dhcp6"
        ),
        "vendor": OptionDefinition.objects.create(
            name="vendor-1", code=1, option_type="string", option_space="dhcp4", vendor_option_space=vendor_option_space
        ),
    }


@pytest.mark.parametrize("value", ["null", "0"])
def test_vendor_space_id_null_lists_definitions_outside_vendor_spaces(definitions, value):
    queryset = OptionDefinition.objects.filter(is_standard=False)

    pks = found(filtersets.OptionDefinitionFilterSet, {"vendor_option_space_id": value}, queryset)

    assert pks == {definitions["dhcp4"].pk, definitions["dhcp6"].pk}


def test_vendor_space_id_lists_its_definitions(definitions, vendor_option_space):
    queryset = OptionDefinition.objects.filter(is_standard=False)

    pks = found(filtersets.OptionDefinitionFilterSet, {"vendor_option_space_id": vendor_option_space.pk}, queryset)

    assert pks == {definitions["vendor"].pk}


def test_option_space_filters_definitions_outside_vendor_spaces(definitions):
    queryset = OptionDefinition.objects.filter(is_standard=False)

    pks = found(filtersets.OptionDefinitionFilterSet, {"option_space": "dhcp6"}, queryset)

    assert pks == {definitions["dhcp6"].pk}


def test_option_space_is_ignored_with_a_vendor_space(definitions, vendor_option_space):
    """The option data form sends both; a vendor space's definitions have their own space."""
    queryset = OptionDefinition.objects.filter(is_standard=False)
    data = {"vendor_option_space_id": vendor_option_space.pk, "option_space": "dhcp6"}

    assert found(filtersets.OptionDefinitionFilterSet, data, queryset) == {definitions["vendor"].pk}


def test_client_classes_of_an_ha_subnet_are_the_primarys(dhcp_server_factory, subnet_factory, client_class_factory):
    """A subnet assigned to the standby shows the classes of the pair's primary."""
    ha = DHCPHARelationship.objects.create(name="pair", mode="hot-standby")
    primary = dhcp_server_factory(ha_relationship=ha, ha_role="primary")
    standby = dhcp_server_factory(ha_relationship=ha, ha_role="standby")
    subnet = subnet_factory(server=primary)
    # The subnet keeps pointing at the standby, as one saved before the redirect would
    Subnet.objects.filter(pk=subnet.pk).update(server=standby)
    on_primary = client_class_factory(name="on-primary")
    on_primary.servers.add(primary)
    on_standby = client_class_factory(name="on-standby")
    on_standby.servers.add(standby)

    pks = found(filtersets.ClientClassFilterSet, {"subnet_id": subnet.pk}, ClientClass.objects.all())

    assert pks == {on_primary.pk}


def test_hooks_by_allowed_process():
    queryset = Hook.objects.filter(is_standard=False)
    dhcp4 = Hook.objects.create(name="Only v4", library_name="libonly4.so", allowed_processes=["kea-dhcp4"])
    both = Hook.objects.create(name="Both", library_name="libboth.so", allowed_processes=["kea-dhcp4", "kea-dhcp6"])
    Hook.objects.create(name="Only D2", library_name="libonlyd2.so", allowed_processes=["kea-dhcp-ddns"])

    assert found(filtersets.HookFilterSet, {"allowed_processes": "kea-dhcp4"}, queryset) == {dhcp4.pk, both.pk}


def test_server_filters_follow_the_enabled_features(settings):
    """The Stork and DDNS filters exist only with their features on."""
    plugin = settings.PLUGINS_CONFIG["netbox_dhcp_kea_plugin"]
    settings.PLUGINS_CONFIG = {
        **settings.PLUGINS_CONFIG,
        "netbox_dhcp_kea_plugin": {**plugin, "enable_stork": False, "enable_ddns": False},
    }
    off = filtersets.DHCPServerFilterSet(queryset=DHCPServer.objects.none()).filters

    settings.PLUGINS_CONFIG = {
        **settings.PLUGINS_CONFIG,
        "netbox_dhcp_kea_plugin": {**plugin, "enable_stork": True, "enable_ddns": True},
    }
    on = filtersets.DHCPServerFilterSet(queryset=DHCPServer.objects.none()).filters

    assert not {"stork_agent_group", "d2_daemon", "ddns_policy"} & set(off)
    assert {"stork_agent_group", "d2_daemon", "ddns_policy"} <= set(on)


# --- Stork and DDNS ---


def make_zone(name):
    """A netbox-dns zone; it needs an SOA name server."""
    from netbox_dns.models import NameServer, View, Zone

    view, _ = View.objects.get_or_create(name="default")
    soa, _ = NameServer.objects.get_or_create(name="ns-soa.example.com")
    return Zone.objects.create(name=name, view=view, soa_mname=soa, soa_rname="hostmaster.example.com")


def test_stork_searches():
    from netbox_dhcp_kea_plugin.models import StorkAgentGroup, StorkServer

    def stork_server(name, address, version):
        return StorkServer.objects.create(
            name=name,
            ip_address=IPAddress.objects.create(address=address),
            stork_version=version,
            endpoint_type="ip",
        )

    north = stork_server("stork-north", "192.0.2.31/24", "2.2.0")
    south = stork_server("stork-south", "192.0.2.32/24", "2.4.0")
    lab = StorkAgentGroup.objects.create(name="lab-agents", description="test bench")
    StorkAgentGroup.objects.create(name="campus-agents")

    assert_search(filtersets.StorkServerFilterSet, StorkServer.objects.all(), "NORTH", north)
    assert_search(filtersets.StorkServerFilterSet, StorkServer.objects.all(), "2.4", south)
    assert_search(filtersets.StorkAgentGroupFilterSet, StorkAgentGroup.objects.all(), "bench", lab)


def test_ddns_searches():
    from netbox_dns.models import NameServer

    from netbox_dhcp_kea_plugin.models import D2Daemon, DDNSDomain, DDNSPolicy, DDNSServerOverride, TSIGKey

    key = TSIGKey.objects.create(name="d2.example.com.", description="update key")
    TSIGKey.objects.create(name="other.example.com.")
    d2 = D2Daemon.objects.create(name="d2-north", ip_address=IPAddress.objects.create(address="192.0.2.41/24"))
    D2Daemon.objects.create(name="d2-south", ip_address=IPAddress.objects.create(address="192.0.2.42/24"))
    policy = DDNSPolicy.objects.create(name="campus-updates")
    DDNSPolicy.objects.create(name="lab-updates")
    domain = DDNSDomain.objects.create(zone=make_zone("example.com"))
    other_domain = DDNSDomain.objects.create(zone=make_zone("example.net"))
    override = DDNSServerOverride.objects.create(
        ddns_domain=domain, nameserver=NameServer.objects.create(name="ns1.example.com")
    )
    DDNSServerOverride.objects.create(
        ddns_domain=other_domain, nameserver=NameServer.objects.create(name="ns2.example.net")
    )

    assert_search(filtersets.TSIGKeyFilterSet, TSIGKey.objects.all(), "update key", key)
    assert_search(filtersets.D2DaemonFilterSet, D2Daemon.objects.all(), "north", d2)
    assert_search(filtersets.DDNSPolicyFilterSet, DDNSPolicy.objects.all(), "campus", policy)
    assert_search(filtersets.DDNSDomainFilterSet, DDNSDomain.objects.all(), "example.net", other_domain)
    assert_search(filtersets.DDNSServerOverrideFilterSet, DDNSServerOverride.objects.all(), "ns1", override)


def test_ddns_domain_scope_and_search_by_server(dhcp_server_factory):
    from netbox_dhcp_kea_plugin.models import DDNSDomain

    server = dhcp_server_factory(name="dhcp-north")
    relationship = DHCPHARelationship.objects.create(name="north-pair", mode="hot-standby")
    on_server = DDNSDomain.objects.create(zone=make_zone("server.example.com"), dhcp_server=server)
    on_pair = DDNSDomain.objects.create(zone=make_zone("pair.example.com"), ha_relationship=relationship)
    everywhere = DDNSDomain.objects.create(zone=make_zone("all.example.com"))
    queryset = DDNSDomain.objects.all()

    assert found(filtersets.DDNSDomainFilterSet, {"scope": DDNSDomain.SCOPE_SERVER}, queryset) == {on_server.pk}
    assert found(filtersets.DDNSDomainFilterSet, {"scope": DDNSDomain.SCOPE_HA}, queryset) == {on_pair.pk}
    assert found(filtersets.DDNSDomainFilterSet, {"scope": DDNSDomain.SCOPE_GLOBAL}, queryset) == {everywhere.pk}
    assert_search(filtersets.DDNSDomainFilterSet, queryset, "dhcp-north", on_server)
    assert_search(filtersets.DDNSDomainFilterSet, queryset, "north-pair", on_pair)


# --- Lookup pickers on the filter forms ---


def plugin_classes(module, base, suffix):
    """The plugin's own classes in `module` whose name ends in `suffix`."""
    return [
        cls
        for name, cls in sorted(vars(module).items())
        if name.endswith(suffix)
        and inspect.isclass(cls)
        and issubclass(cls, base)
        and cls.__module__.startswith("netbox_dhcp_kea_plugin.")
    ]


@pytest.mark.parametrize(
    "filterset_class",
    plugin_classes(filtersets, FilterSet, "FilterSet"),
    ids=lambda cls: cls.__name__,
)
def test_every_filterset_is_registered_with_netbox(filterset_class):
    model = filterset_class._meta.model
    assert registry["filtersets"][f"{model._meta.app_label}.{model._meta.model_name}"] is filterset_class


@pytest.mark.parametrize(
    "form_class",
    plugin_classes(forms, NetBoxModelFilterSetForm, "FilterForm"),
    ids=lambda cls: cls.__name__,
)
def test_every_filter_form_offers_lookups(form_class):
    form = form_class()
    assert any(isinstance(field.widget, FilterModifierWidget) for field in form.fields.values())


def test_the_server_name_filter_offers_contains_and_is_not():
    widget = forms.DHCPServerFilterForm().fields["name"].widget
    assert isinstance(widget, FilterModifierWidget)
    lookups = {code for code, _label in widget.lookups}
    assert {"exact", "n", "ic", "isw"} <= lookups
