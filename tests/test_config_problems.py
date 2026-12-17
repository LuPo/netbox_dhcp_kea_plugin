"""A server's configuration problems: found while rendering, shown on its KEA Configuration tab and in the API.

Kea refuses a configuration with one MAC address twice in a subnet's
reservations, or twice in the global ones. The addresses come from NetBox's
devices and VMs, so editing a device could break the next deploy of a server.
The render now keeps one reservation per MAC address, a static reservation
over a device's and otherwise the lowest address, and reports the others.

It also reports what Kea takes without doing what was set: a device's address
inside a pool when the subnet's reservations are out of pool, which Kea does
not reserve, and a subnet on an IPv6 prefix, which a Dhcp4 configuration
leaves out. A member() of a class that is not on the server is reported as
what Kea refuses.
"""

import pytest
from django.contrib.auth import get_user_model
from ipam.models import IPRange, Prefix
from netaddr import IPNetwork
from rest_framework.test import APIClient

from netbox_dhcp_kea_plugin.models import ClientClass, Subnet
from tests.test_static_reservations import _make_derived, _reservation

MAC = "02:00:00:00:00:01"


@pytest.fixture
def subnet(dhcp_server):
    return Subnet.objects.create(
        prefix=Prefix.objects.create(prefix="192.0.2.0/24"),
        server=dhcp_server,
        valid_lifetime=3600,
        max_lifetime=7200,
    )


def problems_of(server):
    problems = []
    config = server.to_kea_dict(problems=problems)
    return config, problems


def hw_addresses(reservations):
    return [reservation["hw-address"].lower() for reservation in reservations]


# --- One MAC address twice --------------------------------------------------------------------


def test_two_devices_with_one_mac_render_once_and_are_reported(dhcp_server, subnet):
    _make_derived("192.0.2.0/24", "192.0.2.20/24", MAC, "vm-b")
    _make_derived("192.0.2.0/24", "192.0.2.10/24", MAC, "vm-a")

    config, problems = problems_of(dhcp_server)
    reservations = config["Dhcp4"]["subnet4"][0]["reservations"]

    assert [r["ip-address"] for r in reservations] == ["192.0.2.10"]
    assert len(problems) == 1
    assert problems[0].severity == "warning"
    assert "192.0.2.20" in problems[0].message
    assert "192.0.2.10" in problems[0].message
    assert problems[0].obj == subnet


def test_a_static_reservation_wins_over_a_device_with_its_mac(dhcp_server, subnet):
    _make_derived("192.0.2.0/24", "192.0.2.10/24", MAC, "vm-a")
    _reservation(subnet, "192.0.2.30/24", MAC)

    config, problems = problems_of(dhcp_server)
    reservations = config["Dhcp4"]["subnet4"][0]["reservations"]

    assert [r["ip-address"] for r in reservations] == ["192.0.2.30"]
    assert "192.0.2.10" in problems[0].message


def test_a_mac_compares_whatever_its_case(dhcp_server, subnet):
    _make_derived("192.0.2.0/24", "192.0.2.10/24", MAC.upper(), "vm-a")
    _make_derived("192.0.2.0/24", "192.0.2.20/24", MAC, "vm-b")

    config, problems = problems_of(dhcp_server)

    assert len(config["Dhcp4"]["subnet4"][0]["reservations"]) == 1
    assert len(problems) == 1


def test_different_macs_are_all_rendered_without_problems(dhcp_server, subnet):
    _make_derived("192.0.2.0/24", "192.0.2.10/24", MAC, "vm-a")
    _make_derived("192.0.2.0/24", "192.0.2.20/24", "02:00:00:00:00:02", "vm-b")

    config, problems = problems_of(dhcp_server)

    assert len(config["Dhcp4"]["subnet4"][0]["reservations"]) == 2
    assert problems == []


def test_one_mac_in_two_subnets_is_fine_in_each(dhcp_server, subnet):
    other = Subnet.objects.create(
        prefix=Prefix.objects.create(prefix="198.51.100.0/24"),
        server=dhcp_server,
        valid_lifetime=3600,
        max_lifetime=7200,
    )
    _make_derived("192.0.2.0/24", "192.0.2.10/24", MAC, "vm-a")
    _make_derived("198.51.100.0/24", "198.51.100.10/24", MAC, "vm-b")

    config, problems = problems_of(dhcp_server)

    assert [len(s.get("reservations", [])) for s in config["Dhcp4"]["subnet4"]] == [1, 1]
    assert problems == []
    assert other.pk


def test_one_mac_in_two_subnets_renders_once_in_the_global_reservations(dhcp_server, subnet):
    dhcp_server.reservations_global = True
    dhcp_server.save()
    Subnet.objects.create(
        prefix=Prefix.objects.create(prefix="198.51.100.0/24"),
        server=dhcp_server,
        valid_lifetime=3600,
        max_lifetime=7200,
    )
    _make_derived("198.51.100.0/24", "198.51.100.10/24", MAC, "vm-b")
    _make_derived("192.0.2.0/24", "192.0.2.10/24", MAC, "vm-a")

    config, problems = problems_of(dhcp_server)

    assert hw_addresses(config["Dhcp4"]["reservations"]) == [MAC]
    assert config["Dhcp4"]["reservations"][0]["hostname"].startswith("vm-a")
    assert len(problems) == 1
    assert "global" in problems[0].message


def test_without_a_problems_list_the_render_still_keeps_one_per_mac(dhcp_server, subnet):
    _make_derived("192.0.2.0/24", "192.0.2.10/24", MAC, "vm-a")
    _make_derived("192.0.2.0/24", "192.0.2.20/24", MAC, "vm-b")

    assert len(dhcp_server.to_kea_dict()["Dhcp4"]["subnet4"][0]["reservations"]) == 1
    assert len(subnet.get_kea_reservations()) == 1


# --- What Kea takes, but does not do as set ------------------------------------------------------


def test_a_device_address_inside_a_pool_is_reported_when_reservations_are_out_of_pool(dhcp_server, subnet):
    IPRange.objects.create(start_address=IPNetwork("192.0.2.10/24"), end_address=IPNetwork("192.0.2.50/24"))
    _make_derived("192.0.2.0/24", "192.0.2.20/24", MAC, "vm-a")

    _config, problems = problems_of(dhcp_server)

    assert len(problems) == 1
    assert problems[0].severity == "warning"
    assert "192.0.2.20" in problems[0].message
    assert "192.0.2.10 - 192.0.2.50" in problems[0].message


def test_a_device_address_inside_a_pool_is_fine_when_reservations_may_be_in_pools(dhcp_server, subnet):
    subnet.reservations_out_of_pool = False
    subnet.save()
    IPRange.objects.create(start_address=IPNetwork("192.0.2.10/24"), end_address=IPNetwork("192.0.2.50/24"))
    _make_derived("192.0.2.0/24", "192.0.2.20/24", MAC, "vm-a")

    _config, problems = problems_of(dhcp_server)

    assert problems == []


def test_a_subnet_on_an_ipv6_prefix_is_reported_as_left_out(dhcp_server):
    ipv6 = Subnet.objects.create(
        prefix=Prefix.objects.create(prefix="2001:db8::/64"),
        server=dhcp_server,
        valid_lifetime=3600,
        max_lifetime=7200,
    )

    config, problems = problems_of(dhcp_server)

    assert "subnet4" not in config["Dhcp4"]
    assert [(p.severity, p.obj) for p in problems] == [("warning", ipv6)]


def test_member_of_a_class_not_on_the_server_is_an_error(dhcp_server):
    ClientClass.objects.create(name="phones", test_expression="option[60].text == 'phone'")
    desk = ClientClass.objects.create(name="desk-phones", test_expression="member('phones')")
    dhcp_server.client_classes.add(desk)

    _config, problems = problems_of(dhcp_server)

    assert [(p.severity, p.obj) for p in problems] == [("error", desk)]
    assert "member('phones')" in problems[0].message


def test_member_of_a_class_on_the_server_or_of_a_built_in_class_is_fine(dhcp_server):
    phones = ClientClass.objects.create(name="phones", test_expression="option[60].text == 'phone'")
    desk = ClientClass.objects.create(name="desk-phones", test_expression="member('phones') and member('KNOWN')")
    dhcp_server.client_classes.add(phones, desk)

    _config, problems = problems_of(dhcp_server)

    assert problems == []


# --- Where they show --------------------------------------------------------------------------


@pytest.fixture
def admin():
    return get_user_model().objects.create_superuser(username="admin", email="admin@example.com", password="x")


@pytest.fixture
def two_devices_one_mac(dhcp_server, subnet):
    _make_derived("192.0.2.0/24", "192.0.2.10/24", MAC, "vm-a")
    _make_derived("192.0.2.0/24", "192.0.2.20/24", MAC, "vm-b")
    return dhcp_server


def test_the_api_lists_a_servers_problems(admin, two_devices_one_mac, subnet):
    client = APIClient()
    client.force_authenticate(user=admin)

    url = f"/api/plugins/netbox_dhcp_kea_plugin/dhcp-servers/{two_devices_one_mac.pk}/config-problems/"
    response = client.get(url)

    assert response.status_code == 200
    [problem] = response.json()
    assert problem["severity"] == "warning"
    assert "192.0.2.20" in problem["message"]
    assert problem["object"] == {
        "object_type": "netbox_dhcp_kea_plugin.subnet",
        "id": subnet.pk,
        "display": str(subnet),
    }


def test_the_api_lists_the_checks_the_server_page_shows(admin, dhcp_server):
    unused = ClientClass.objects.create(name="phones", test_expression="", only_in_additional_list=True)
    dhcp_server.client_classes.add(unused)
    client = APIClient()
    client.force_authenticate(user=admin)

    response = client.get(f"/api/plugins/netbox_dhcp_kea_plugin/dhcp-servers/{dhcp_server.pk}/config-problems/")

    assert [(p["severity"], p["object"]["display"]) for p in response.json()] == [("warning", "phones")]


def test_the_api_answers_an_empty_list_for_a_server_without_problems(admin, dhcp_server):
    client = APIClient()
    client.force_authenticate(user=admin)

    response = client.get(f"/api/plugins/netbox_dhcp_kea_plugin/dhcp-servers/{dhcp_server.pk}/config-problems/")

    assert response.json() == []


def test_the_kea_configuration_tab_shows_the_problems(admin, client, two_devices_one_mac):
    client.force_login(admin)

    page = client.get(f"/plugins/netbox_dhcp_kea_plugin/dhcp-servers/{two_devices_one_mac.pk}/kea-config/")

    assert page.status_code == 200
    assert "Configuration problems" in page.content.decode()
    assert "192.0.2.20" in page.content.decode()
