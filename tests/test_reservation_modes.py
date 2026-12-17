"""Where reservations go, and which pools a subnet gets, under Kea's reservation modes.

Kea has three flags, on the server and on each subnet: ``reservations-global``,
``reservations-in-subnet`` and ``reservations-out-of-pool``. A subnet that leaves
one unset inherits the server's. ``reservations_only`` is the plugin's own: a
subnet without pools.

The tests render real objects: a server, subnets on prefixes, and devices whose
primary address gives each a reservation.
"""

import pytest
from ipam.models import IPRange
from netaddr import IPNetwork

from netbox_dhcp_kea_plugin.models import Subnet

pytestmark = pytest.mark.django_db


@pytest.fixture
def make_subnet(dhcp_server, prefix_factory, subnet_factory):
    """A function making a subnet of the server, read back as a render reads it."""

    def make(network="10.0.0.0/24", is_pool=False, **fields):
        prefix = prefix_factory(network)
        if is_pool:
            prefix.is_pool = True
            prefix.save()
        subnet = subnet_factory(server=dhcp_server, prefix=prefix, **fields)
        return Subnet.objects.get(pk=subnet.pk)

    return make


def dhcp4(server):
    return server.to_kea_dict()["Dhcp4"]


def entry_of(subnet):
    """The subnet as its server renders it."""
    entries = {entry["id"]: entry for entry in dhcp4(subnet.server)["subnet4"]}
    return entries[subnet.pk]


def pools_of(subnet):
    return [pool["pool"] for pool in entry_of(subnet).get("pools", [])]


FLAGS = ("reservations-global", "reservations-in-subnet", "reservations-out-of-pool")


# --- The flags a subnet renders -------------------------------------------------------------------


def test_a_subnet_renders_no_flag_it_leaves_unset(make_subnet):
    entry = entry_of(make_subnet())

    assert [flag for flag in FLAGS if flag in entry] == []


@pytest.mark.parametrize(
    ("is_global", "in_subnet", "out_of_pool"),
    [(True, False, False), (False, False, False), (True, True, True)],
)
def test_a_subnet_renders_the_flags_it_sets(make_subnet, is_global, in_subnet, out_of_pool):
    subnet = make_subnet(
        reservations_global=is_global, reservations_in_subnet=in_subnet, reservations_out_of_pool=out_of_pool
    )

    entry = entry_of(subnet)

    assert [entry[flag] for flag in FLAGS] == [is_global, in_subnet, out_of_pool]


def test_a_subnet_renders_only_the_flag_it_sets(make_subnet):
    entry = entry_of(make_subnet(reservations_global=True))

    assert entry["reservations-global"] is True
    assert "reservations-in-subnet" not in entry
    assert "reservations-out-of-pool" not in entry


# --- The flags a server renders -------------------------------------------------------------------


def test_a_server_renders_its_defaults(dhcp_server):
    config = dhcp4(dhcp_server)

    assert [config[flag] for flag in FLAGS] == [False, True, True]


@pytest.mark.parametrize(
    ("is_global", "in_subnet", "out_of_pool"),
    [(True, False, False), (True, True, True), (False, False, False)],
)
def test_a_server_renders_the_flags_it_sets(dhcp_server, is_global, in_subnet, out_of_pool):
    dhcp_server.reservations_global = is_global
    dhcp_server.reservations_in_subnet = in_subnet
    dhcp_server.reservations_out_of_pool = out_of_pool
    dhcp_server.save()

    config = dhcp4(dhcp_server)

    assert [config[flag] for flag in FLAGS] == [is_global, in_subnet, out_of_pool]


def test_a_subnets_own_flags_stand_beside_the_servers(dhcp_server, make_subnet, hosts):
    dhcp_server.reservations_global = True
    dhcp_server.reservations_in_subnet = False
    dhcp_server.reservations_out_of_pool = False
    dhcp_server.save()
    subnet = make_subnet(reservations_global=False, reservations_in_subnet=True, reservations_out_of_pool=True)
    hosts.device("host1", "10.0.0.10/24")

    config = dhcp4(dhcp_server)
    entry = config["subnet4"][0]

    assert [config[flag] for flag in FLAGS] == [True, False, False]
    assert [entry[flag] for flag in FLAGS] == [False, True, True]
    assert [reservation["ip-address"] for reservation in entry["reservations"]] == ["10.0.0.10"]
    assert "reservations" not in config
    assert subnet.pk == entry["id"]


# --- Where a subnet's reservations go ---------------------------------------------------------------


def test_reservations_are_in_the_subnet_when_they_are_not_global(make_subnet, hosts):
    subnet = make_subnet(reservations_global=False)
    first = hosts.device("host1", "10.0.0.10/24")
    second = hosts.device("host2", "10.0.0.20/24")

    assert entry_of(subnet)["reservations"] == [
        {"ip-address": "10.0.0.10", "hw-address": first, "hostname": "host1"},
        {"ip-address": "10.0.0.20", "hw-address": second, "hostname": "host2"},
    ]
    assert "reservations" not in dhcp4(subnet.server)


@pytest.mark.parametrize("in_subnet", [False, True])
def test_global_reservations_leave_the_subnet(make_subnet, hosts, in_subnet):
    """Whatever reservations-in-subnet says: a subnet with global reservations lists none of its own."""
    subnet = make_subnet(reservations_global=True, reservations_in_subnet=in_subnet)
    mac = hosts.device("host1", "10.0.0.10/24")

    assert "reservations" not in entry_of(subnet)
    assert dhcp4(subnet.server)["reservations"] == [{"hw-address": mac, "hostname": "host1"}]


def test_a_subnet_without_hosts_has_no_reservations_key(make_subnet):
    subnet = make_subnet(reservations_global=False)

    assert "reservations" not in entry_of(subnet)
    assert "reservations" not in dhcp4(subnet.server)


def test_a_subnet_inherits_in_subnet_reservations_from_its_server(make_subnet, hosts):
    subnet = make_subnet()
    hosts.device("host1", "10.0.0.10/24")

    assert subnet.reservations_global is None
    assert len(entry_of(subnet)["reservations"]) == 1
    assert "reservations" not in dhcp4(subnet.server)


def test_a_subnet_inherits_global_reservations_from_its_server(dhcp_server, make_subnet, hosts):
    dhcp_server.reservations_global = True
    dhcp_server.save()
    subnet = make_subnet()
    mac = hosts.device("inherited-host", "10.0.0.10/24")

    assert subnet.reservations_global is None
    assert "reservations" not in entry_of(subnet)
    assert dhcp4(dhcp_server)["reservations"] == [{"hw-address": mac, "hostname": "inherited-host"}]


def test_reservations_stay_in_a_subnet_that_turns_them_off(make_subnet, hosts):
    """With reservations-in-subnet off Kea ignores them. The flag decides, so they are still rendered."""
    subnet = make_subnet(reservations_global=False, reservations_in_subnet=False, reservations_out_of_pool=False)
    hosts.device("host1", "10.0.0.10/24")

    entry = entry_of(subnet)

    assert entry["reservations-in-subnet"] is False
    assert [reservation["ip-address"] for reservation in entry["reservations"]] == ["10.0.0.10"]
    assert "reservations" not in dhcp4(subnet.server)


# --- What a global reservation holds ------------------------------------------------------------------


def test_a_global_reservation_has_no_address(make_subnet, hosts):
    subnet = make_subnet(reservations_global=True)
    first = hosts.device("host1", "10.0.0.10/24")
    second = hosts.vm("host2", "10.0.0.20/24")

    assert dhcp4(subnet.server)["reservations"] == [
        {"hw-address": first, "hostname": "host1"},
        {"hw-address": second, "hostname": "host2"},
    ]


def test_a_host_without_a_mac_address_gets_no_global_reservation(make_subnet, hosts):
    subnet = make_subnet(reservations_global=True)
    mac = hosts.device("host1", "10.0.0.10/24")
    hosts.device("host2", "10.0.0.20/24", mac=None)

    assert dhcp4(subnet.server)["reservations"] == [{"hw-address": mac, "hostname": "host1"}]


def test_a_host_without_a_mac_address_gets_no_reservation_in_its_subnet(make_subnet, hosts):
    subnet = make_subnet(reservations_global=False)
    mac = hosts.device("host1", "10.0.0.10/24")
    hosts.device("host2", "10.0.0.20/24", mac=None)

    assert [reservation["hw-address"] for reservation in entry_of(subnet)["reservations"]] == [mac]


# --- A server with several subnets --------------------------------------------------------------------


def test_a_server_gathers_the_global_reservations_of_its_subnets(dhcp_server, make_subnet, hosts):
    make_subnet("10.0.0.0/24", reservations_global=True, reservations_in_subnet=False)
    make_subnet("10.1.0.0/24", reservations_global=True, reservations_in_subnet=False)
    first = hosts.device("host1", "10.0.0.10/24")
    second = hosts.device("host2", "10.1.0.10/24")

    assert dhcp4(dhcp_server)["reservations"] == [
        {"hw-address": first, "hostname": "host1"},
        {"hw-address": second, "hostname": "host2"},
    ]


def test_a_server_keeps_global_and_in_subnet_reservations_apart(dhcp_server, make_subnet, hosts):
    global_subnet = make_subnet("10.0.0.0/24", reservations_global=True, reservations_in_subnet=False)
    local_subnet = make_subnet(
        "10.1.0.0/24", reservations_global=False, reservations_in_subnet=True, reservations_out_of_pool=False
    )
    global_mac = hosts.device("global-host", "10.0.0.10/24")
    local_mac = hosts.device("local-host", "10.1.0.10/24")

    config = dhcp4(dhcp_server)
    entries = {entry["id"]: entry for entry in config["subnet4"]}

    assert config["reservations"] == [{"hw-address": global_mac, "hostname": "global-host"}]
    assert "reservations" not in entries[global_subnet.pk]
    assert entries[local_subnet.pk]["reservations"] == [
        {"ip-address": "10.1.0.10", "hw-address": local_mac, "hostname": "local-host"}
    ]
    assert [entries[local_subnet.pk][flag] for flag in FLAGS] == [False, True, False]
    assert [entries[global_subnet.pk][flag] for flag in FLAGS[:2]] == [True, False]


# --- The pools of a subnet ----------------------------------------------------------------------------


def test_a_reservations_only_subnet_has_no_pools(make_subnet):
    subnet = make_subnet(reservations_only=True)

    assert "pools" not in entry_of(subnet)


def test_out_of_pool_reservations_keep_addresses_in_use_and_the_gateway_out_of_the_pools(make_subnet, hosts):
    subnet = make_subnet(reservations_out_of_pool=True)
    hosts.address("10.0.0.4/24")

    assert pools_of(subnet) == ["10.0.0.2 - 10.0.0.3", "10.0.0.5 - 10.0.0.254"]


def test_in_pool_reservations_leave_only_the_gateway_out(make_subnet, hosts):
    """Kea sorts out a reservation inside a pool itself, so an address in use stays in."""
    subnet = make_subnet(reservations_out_of_pool=False)
    hosts.address("10.0.0.4/24")

    assert pools_of(subnet) == ["10.0.0.2 - 10.0.0.254"]


@pytest.mark.parametrize(
    ("offset", "pools"),
    [
        (128, ["10.0.0.1 - 10.0.0.127", "10.0.0.129 - 10.0.0.254"]),
        (254, ["10.0.0.1 - 10.0.0.253"]),
        # No gateway at all
        (0, ["10.0.0.1 - 10.0.0.254"]),
    ],
)
def test_the_pool_is_split_around_the_gateway(make_subnet, offset, pools):
    subnet = make_subnet(reservations_out_of_pool=False, routers_option_offset=offset)

    assert pools_of(subnet) == pools


def test_a_pool_prefix_gives_its_first_and_last_address_too(make_subnet):
    subnet = make_subnet(is_pool=True, reservations_out_of_pool=False)

    assert pools_of(subnet) == ["10.0.0.0 - 10.0.0.0", "10.0.0.2 - 10.0.0.255"]


@pytest.mark.parametrize("out_of_pool", [True, False])
def test_ip_ranges_are_the_pools_whatever_the_mode(make_subnet, out_of_pool):
    IPRange.objects.create(start_address=IPNetwork("10.50.0.10/24"), end_address=IPNetwork("10.50.0.50/24"))
    subnet = make_subnet("10.50.0.0/24", reservations_out_of_pool=out_of_pool)

    assert pools_of(subnet) == ["10.50.0.10 - 10.50.0.50"]
    # A subnet's own page asks for them, without a server's render having loaded anything
    assert subnet.get_pools() == [{"pool": "10.50.0.10 - 10.50.0.50"}]


def test_a_subnet_just_created_gives_the_pools_it_will_render(dhcp_server, prefix_factory, subnet_factory):
    """Its prefix is still the text it was created with, not yet read back from the database."""
    subnet = subnet_factory(server=dhcp_server, prefix=prefix_factory("10.0.0.0/24"), reservations_out_of_pool=False)

    assert isinstance(subnet.prefix.prefix, str)
    assert subnet.get_pools() == [{"pool": "10.0.0.2 - 10.0.0.254"}]
