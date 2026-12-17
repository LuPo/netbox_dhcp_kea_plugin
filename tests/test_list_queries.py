"""Lists and a subnet's pages take queries that don't grow with their rows, and don't load hosts to count them."""

import re

import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from netaddr import IPNetwork
from rest_framework.test import APIClient

from tests.test_render_queries import hosts  # noqa: F401 — a fixture

pytestmark = pytest.mark.django_db

UI = "plugins:netbox_dhcp_kea_plugin"
API = "plugins-api:netbox_dhcp_kea_plugin-api"
# The query that loads interfaces with their devices, to derive reservations from them
LOADS_INTERFACES = 'SELECT "dcim_interface"."id"'


@pytest.fixture
def superuser():
    return get_user_model().objects.create_superuser(username="su", password="x")


@pytest.fixture
def ui(client, superuser):
    client.force_login(superuser)
    return client


@pytest.fixture
def api(superuser):
    client = APIClient()
    client.force_authenticate(user=superuser)
    return client


def captured(func):
    with CaptureQueriesContext(connection) as queries:
        response = func()
    assert response.status_code == 200
    # NetBox reads its configuration revision now and then, whatever the page
    return response, [query for query in queries.captured_queries if "core_configrevision" not in query["sql"]]


def count_twice(get, add_rows):
    """The queries a list takes with the rows it has, and after add_rows() gave it more."""
    get()  # what NetBox looks up once per process counts for neither
    _, few = captured(get)
    add_rows()
    get()
    response, many = captured(get)
    return response, len(few), len(many)


@pytest.fixture
def furnished(dhcp_server, subnet_factory, prefix_factory):
    """Adds subnets, each on its own prefix, with a configured pool and a static reservation."""
    from dcim.models import MACAddress
    from ipam.models import IPAddress, IPRange

    from netbox_dhcp_kea_plugin.models import StaticReservation, SubnetPool

    def add(indexes):
        for index in indexes:
            net = f"10.94.{index}"
            subnet = subnet_factory(server=dhcp_server, prefix=prefix_factory(network=f"{net}.0/24"))
            ip_range = IPRange.objects.create(
                start_address=IPNetwork(f"{net}.100/24"), end_address=IPNetwork(f"{net}.110/24")
            )
            SubnetPool.objects.create(subnet=subnet, ip_range=ip_range)
            StaticReservation.objects.create(
                subnet=subnet,
                ip_address=IPAddress.objects.create(address=f"{net}.20/24"),
                mac_address=MACAddress.objects.create(mac_address=f"02:00:00:94:00:{index:02x}"),
            )

    return add


@pytest.mark.parametrize(
    "view,rows_key",
    [
        (f"{UI}:subnetpool_list", None),
        (f"{UI}:staticreservation_list", None),
        (f"{API}:subnetpool-list", "results"),
        (f"{API}:staticreservation-list", "results"),
    ],
)
def test_pools_and_reservations_list_in_the_same_queries_for_more_rows(view, rows_key, ui, api, furnished):
    client = api if rows_key else ui
    url = reverse(view)
    furnished(range(2))

    response, few, many = count_twice(
        lambda: client.get(url, {"per_page": 100, "limit": 100}), lambda: furnished(range(2, 8))
    )

    if rows_key:
        assert len(response.data[rows_key]) == 8
    else:
        assert "10.94.7.0/24" in response.content.decode()
    assert many == few


@pytest.fixture
def options():
    """Adds option data, each in its own vendor space with a manufacturer, with its data from an address."""
    from dcim.models import Manufacturer
    from ipam.models import IPAddress

    from netbox_dhcp_kea_plugin.models import OptionData, OptionDataIPSource, OptionDefinition, VendorOptionSpace

    def add(indexes):
        for index in indexes:
            maker = Manufacturer.objects.create(name=f"Example Maker {index}", slug=f"example-maker-{index}")
            space = VendorOptionSpace.objects.create(
                name=f"example-space-{index}", enterprise_id=32473 + index, manufacturer=maker
            )
            definition = OptionDefinition.objects.create(
                name=f"example-servers-{index}", code=1, option_type="ipv4-address", vendor_option_space=space
            )
            option = OptionData.objects.create(
                distinctive_name=f"example-option-{index}",
                definition=definition,
                vendor_option_space=space,
                delivery_type="option43",
                data="",
            )
            OptionDataIPSource.objects.create(
                option_data=option, ip_source=IPAddress.objects.create(address=f"192.0.2.{10 + index}/24")
            )

    return add


def test_the_option_data_list_takes_the_same_queries_for_more_rows(ui, options):
    url = reverse(f"{UI}:optiondata_list")
    options(range(2))

    response, few, many = count_twice(lambda: ui.get(url, {"per_page": 100}), lambda: options(range(2, 8)))

    content = response.content.decode()
    assert "example-option-7" in content
    # The default columns: the data resolved from the address, and the space with its manufacturer
    assert "192.0.2.17" in content
    assert "example-space-7 (Example Maker 7)" in content
    assert many == few


def test_the_option_data_api_takes_the_same_queries_for_more_rows(api, options):
    url = reverse(f"{API}:optiondata-list")
    options(range(2))

    response, few, many = count_twice(lambda: api.get(url, {"limit": 100}), lambda: options(range(2, 8)))

    assert len(response.data["results"]) == 8
    assert many == few


@pytest.fixture
def subnet(subnet_factory, prefix_factory):
    return subnet_factory(prefix=prefix_factory("10.95.0.0/24"))


@pytest.fixture
def mixed_hosts(subnet, hosts):  # noqa: F811
    """Everything that does and does not give a reservation; returns how many do."""
    from dcim.models import Interface, MACAddress
    from ipam.models import FHRPGroup, FHRPGroupAssignment, IPAddress

    from netbox_dhcp_kea_plugin.models import StaticReservation

    hosts.device("lq-switch", "10.95.0.10/24")
    hosts.device("lq-router", "10.95.0.11/24", oob=True)
    hosts.vm("lq-vm", "10.95.0.12/24")
    # On an interface, but neither primary nor out-of-band
    interface = Interface.objects.get(device__name="lq-switch")
    IPAddress.objects.create(address="10.95.0.13/24", assigned_object=interface)
    # Not assigned at all
    IPAddress.objects.create(address="10.95.0.14/24")
    # A virtual address of an FHRP group
    group = FHRPGroup.objects.create(protocol="vrrp2", group_id=10)
    FHRPGroupAssignment.objects.create(group=group, interface=interface, priority=100)
    IPAddress.objects.create(address="10.95.0.15/24", assigned_object=group)
    # A device in another prefix
    hosts.device("lq-elsewhere", "10.96.0.10/24")

    def static(address, mac):
        StaticReservation.objects.create(
            subnet=subnet,
            ip_address=IPAddress.objects.get_or_create(address=address)[0],
            mac_address=MACAddress.objects.create(mac_address=mac),
        )

    static("10.95.0.20/24", "02:00:00:95:00:20")
    # On a device's address: one reservation, the static one
    static("10.95.0.10/24", "02:00:00:95:00:10")
    return 4


def test_the_reservation_count_is_the_number_of_reservations(subnet, mixed_hosts):
    assert len(subnet.get_reservations()) == mixed_hosts
    assert subnet.reservation_count() == mixed_hosts


def test_the_reservation_count_without_auto_reservations_is_the_static_ones(subnet, mixed_hosts):
    subnet.auto_reservations = False
    subnet.save()

    assert len(subnet.get_reservations()) == 2
    assert subnet.reservation_count() == 2


def test_the_reservation_count_of_an_empty_subnet_is_zero(subnet):
    assert subnet.reservation_count() == 0


@pytest.mark.parametrize(
    "page,host_loads",
    [
        # The subnet's own page shows its KEA entry, reservations included
        ("subnet", 1),
        ("subnet_pools", 0),
        ("subnet_changelog", 0),
        ("subnet_journal", 0),
    ],
)
def test_a_subnet_page_counts_reservations_without_loading_hosts(page, host_loads, ui, subnet, mixed_hosts):
    response, queries = captured(lambda: ui.get(reverse(f"{UI}:{page}", args=[subnet.pk])))

    assert re.search(rf'Reservations\s*<span class="badge[^"]*">{mixed_hosts}</span>', response.content.decode())
    assert len([query for query in queries if query["sql"].startswith(LOADS_INTERFACES)]) == host_loads


def test_the_reservations_tab_loads_the_hosts_once(ui, subnet, mixed_hosts):
    response, queries = captured(lambda: ui.get(reverse(f"{UI}:subnet_reservations", args=[subnet.pk])))

    content = response.content.decode()
    assert "lq-router" in content
    assert "lq-vm" in content
    assert len([query for query in queries if query["sql"].startswith(LOADS_INTERFACES)]) == 1
