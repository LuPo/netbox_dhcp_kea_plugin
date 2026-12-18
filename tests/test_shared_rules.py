"""Three rules that have one place each, and that their users agree with it.

The option space of a vendor's option 125 sub-options, the IP ranges that are a
subnet's pools, and the server whose objects an HA member renders. The render,
the pages and the checks all read them, so a change to one reaches all.
"""

import pytest
from dcim.models import MACAddress
from django.core.exceptions import ValidationError
from ipam.models import IPAddress, IPRange
from netaddr import IPAddress as Address
from netaddr import IPNetwork

from netbox_dhcp_kea_plugin.models import (
    ClientClass,
    DHCPHARelationship,
    OptionData,
    OptionDefinition,
    StaticReservation,
    Subnet,
    SubnetPool,
    VendorOptionSpace,
)
from netbox_dhcp_kea_plugin.models.subnets import range_bounds, range_text

# The enterprise number reserved for examples (RFC 5612)
ENTERPRISE_ID = 32473
VIVSO_SPACE = f"vendor-{ENTERPRISE_ID}"


# --- The option space of a vendor sub-option --------------------------------------------------------


def sub_option(delivery_type):
    """Option data for sub-option 1 of a vendor option space, sent in option 43 or in option 125."""
    space = VendorOptionSpace.objects.create(name="example-phones", enterprise_id=ENTERPRISE_ID)
    definition = OptionDefinition.objects.create(
        name="profile", code=1, option_type="string", vendor_option_space=space
    )
    return OptionData.objects.create(
        distinctive_name=f"profile-{delivery_type}",
        definition=definition,
        vendor_option_space=space,
        delivery_type=delivery_type,
        data="desk",
    )


def test_a_vendor_space_names_its_option_125_space_after_the_enterprise():
    assert VendorOptionSpace(name="example-phones", enterprise_id=ENTERPRISE_ID).vivso_space == VIVSO_SPACE


def test_an_option_sent_in_option_125_is_in_the_enterprise_space():
    option = sub_option("vivso")

    assert option.kea_space == VIVSO_SPACE
    assert option.to_kea_dict()["space"] == VIVSO_SPACE
    assert option.vivso_definition()["space"] == VIVSO_SPACE


def test_an_option_sent_in_option_43_is_in_the_vendor_space():
    option = sub_option("option43")

    assert option.kea_space == "example-phones"
    assert option.to_kea_dict()["space"] == "example-phones"
    assert option.vivso_definition() is None


def test_an_option_without_a_vendor_space_is_in_its_own_space(option_data_standard):
    assert option_data_standard.kea_space == "dhcp4"
    assert option_data_standard.to_kea_dict()["space"] == "dhcp4"


def test_a_server_defines_a_vivso_sub_option_in_the_space_its_class_sends_it_in(dhcp_server):
    client_class = ClientClass.objects.create(name="phones", test_expression="option[60].text == 'phone'")
    client_class.option_data.add(sub_option("vivso"))
    client_class.servers.add(dhcp_server)

    dhcp4 = dhcp_server.to_kea_dict()["Dhcp4"]

    sent = [entry for entry in dhcp4["client-classes"][0]["option-data"] if entry["name"] == "profile"]
    assert [entry["space"] for entry in sent] == [VIVSO_SPACE]
    defined = {(definition["space"], definition["name"]) for definition in dhcp4["option-def"]}
    assert (VIVSO_SPACE, "profile") in defined


# --- The IP ranges that are a subnet's pools --------------------------------------------------------


def ip_range(start, end, **fields):
    return IPRange.objects.create(start_address=IPNetwork(start), end_address=IPNetwork(end), **fields)


@pytest.fixture
def ranged(subnet_factory, prefix_factory):
    """A subnet with two IP range pools, the first with a pool configuration, and a range marked utilized."""
    subnet = subnet_factory(prefix=prefix_factory("10.97.0.0/24"), reservations_out_of_pool=True)
    first = ip_range("10.97.0.100/24", "10.97.0.149/24")
    ip_range("10.97.0.200/24", "10.97.0.209/24")
    ip_range("10.97.0.220/24", "10.97.0.229/24", mark_utilized=True)
    SubnetPool.objects.create(subnet=subnet, ip_range=first)
    return Subnet.objects.get(pk=subnet.pk)


def reservation(subnet, address):
    return StaticReservation(
        subnet=subnet,
        ip_address=IPAddress.objects.create(address=address),
        mac_address=MACAddress.objects.create(mac_address="02:00:00:00:00:01"),
    )


def test_a_range_is_written_without_its_mask(ranged):
    first = ranged.pool_ip_ranges()[0]

    assert range_bounds(first) == ("10.97.0.100", "10.97.0.149")
    assert range_text(first) == "10.97.0.100 - 10.97.0.149"


def test_the_pool_addresses_are_those_of_the_ranges_not_marked_utilized(ranged):
    addresses = ranged.pool_address_set()

    assert addresses.size == 60
    for inside in ("10.97.0.100", "10.97.0.149", "10.97.0.200", "10.97.0.209"):
        assert Address(inside) in addresses
    for outside in ("10.97.0.99", "10.97.0.150", "10.97.0.220"):
        assert Address(outside) not in addresses


def test_a_subnet_without_ip_ranges_has_no_pool_addresses_and_no_range_entries(subnet_factory):
    subnet = subnet_factory()

    assert subnet.pool_address_set().size == 0
    assert subnet.range_pool_entries() == []


def test_the_render_the_pools_tab_and_a_pool_name_a_range_the_same(ranged):
    expected = ["10.97.0.100 - 10.97.0.149", "10.97.0.200 - 10.97.0.209"]
    configured = SubnetPool.objects.get(subnet=ranged)

    assert [pool["pool"] for pool in ranged.get_pools()] == expected
    assert [entry.pool_range for entry in ranged.range_pool_entries()] == expected
    assert [entry.pool_range for entry in ranged.get_pool_entries()] == expected
    assert configured.pool_range == expected[0]
    assert configured.to_kea_dict()["pool"] == expected[0]
    assert str(configured) == "10.97.0.0/24 / 10.97.0.100-10.97.0.149"


def test_a_range_entry_carries_its_pool_configuration_when_it_has_one(ranged):
    first, second = ranged.range_pool_entries()

    assert first.configured is True
    assert first.subnet_pool == SubnetPool.objects.get(subnet=ranged)
    assert first.subnet_pool.ip_range is first.ip_range
    assert second.configured is False
    assert second.subnet_pool is None
    assert second.ip_range is not None


def test_a_reservation_is_refused_exactly_where_the_pool_addresses_are(ranged):
    with pytest.raises(ValidationError) as refused:
        reservation(ranged, "10.97.0.120/24").clean()
    assert "ip_address" in refused.value.message_dict

    # A range marked utilized is not a pool, so an address in it can be reserved
    reservation(ranged, "10.97.0.225/24").clean()


def test_the_addresses_offered_for_a_reservation_are_outside_the_pools(ranged):
    offered = ranged.get_out_of_pool_available_ips()

    assert offered.size > 0
    assert (offered & ranged.pool_address_set()).size == 0


# --- Whose objects an HA member renders -------------------------------------------------------------


@pytest.fixture
def without_primary(dhcp_server_factory):
    """Two members of a relationship that has no primary."""
    relationship = DHCPHARelationship.objects.create(name="no-primary", mode="hot-standby")
    standby = dhcp_server_factory(name="no-primary-standby", ha_relationship=relationship, ha_role="standby")
    backup = dhcp_server_factory(name="no-primary-backup", ha_relationship=relationship, ha_role="backup")
    return standby, backup


def test_a_server_outside_ha_renders_its_own(dhcp_server):
    assert dhcp_server.config_source() is dhcp_server
    assert dhcp_server.get_ha_primary() is None
    assert dhcp_server.configures_itself() is True


def test_every_member_of_a_pair_renders_the_primarys(ha_pair):
    _relationship, primary, standby = ha_pair

    assert standby.config_source() == primary
    assert standby.get_ha_primary() == primary
    assert standby.configures_itself() is False

    assert primary.config_source() == primary
    assert primary.get_ha_primary() is None
    assert primary.configures_itself() is True


def test_a_member_of_a_relationship_without_a_primary_renders_its_own(without_primary):
    for member in without_primary:
        assert member.config_source() is member
        assert member.get_ha_primary() is None
        assert member.configures_itself() is True


def test_the_effective_objects_are_those_of_the_source(ha_pair, subnet_factory, option_data_standard):
    _relationship, primary, standby = ha_pair
    subnet = subnet_factory(server=primary)
    client_class = ClientClass.objects.create(name="phones", test_expression="option[60].text == 'phone'")
    client_class.servers.add(primary)
    primary.option_data.add(option_data_standard)

    for member in (primary, standby):
        assert list(member.get_effective_subnet_items()) == [subnet]
        assert list(member.get_effective_client_classes()) == [client_class]
        assert list(member.get_effective_option_data()) == [option_data_standard]


def test_the_standbys_own_objects_are_not_rendered(ha_pair, subnet_factory):
    _relationship, primary, standby = ha_pair
    subnet_factory(server=standby)

    assert list(standby.get_effective_subnet_items()) == []
    assert "subnet4" not in standby.to_kea_dict()["Dhcp4"]


def test_without_a_primary_each_member_renders_its_own_subnets(without_primary, subnet_factory):
    standby, backup = without_primary
    subnet = subnet_factory(server=standby)

    assert list(standby.get_effective_subnet_items()) == [subnet]
    assert list(backup.get_effective_subnet_items()) == []
