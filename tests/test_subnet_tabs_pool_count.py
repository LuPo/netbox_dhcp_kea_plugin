"""The Subnets tabs of a server, a client class and a DDNS policy show each subnet's pools, as the main list does."""

import re

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from netaddr import IPNetwork

pytestmark = pytest.mark.django_db

UI = "plugins:netbox_dhcp_kea_plugin"


@pytest.fixture
def subnet(dhcp_server, subnet_factory, prefix_factory, client_class_factory):
    """A subnet with two configured pools, a restricting class that is also evaluated, and a DDNS policy."""
    from ipam.models import IPRange

    from netbox_dhcp_kea_plugin.models import DDNSPolicy, SubnetPool

    subnet = subnet_factory(server=dhcp_server, prefix=prefix_factory("10.98.0.0/24"))
    for start, end in ((100, 119), (200, 209)):
        ip_range = IPRange.objects.create(
            start_address=IPNetwork(f"10.98.0.{start}/24"), end_address=IPNetwork(f"10.98.0.{end}/24")
        )
        SubnetPool.objects.create(subnet=subnet, ip_range=ip_range)
    restricting = client_class_factory(name="example-restricting")
    additional = client_class_factory(name="example-additional")
    dhcp_server.client_classes.add(restricting, additional)
    subnet.client_class = restricting
    subnet.ddns_policy = DDNSPolicy.objects.create(name="example-policy")
    subnet.save()
    subnet.evaluate_additional_classes.add(additional)
    return subnet


def pools_cell(client, view, pk):
    """The Pools cell of the one subnet row on a Subnets tab."""
    response = client.get(reverse(f"{UI}:{view}", args=[pk]))
    assert response.status_code == 200
    content = response.content.decode()
    rows = re.findall(r"<tr[^>]*>(?:(?!</tr>).)*10\.98\.0\.0/24(?:(?!</tr>).)*</tr>", content, re.DOTALL)
    assert len(rows) == 1, "one row for the subnet, also when it matches a filter twice"
    headers = [
        re.sub(r"<[^>]+>", "", header).strip() for header in re.findall(r"<th[^>]*>(.*?)</th>", content, re.DOTALL)
    ]
    cells = [re.sub(r"<[^>]+>", "", cell).strip() for cell in re.findall(r"<td[^>]*>(.*?)</td>", rows[0], re.DOTALL)]
    return cells[headers.index("Pools")]


@pytest.fixture
def ui(client):
    client.force_login(get_user_model().objects.create_superuser(username="su", password="x"))
    return client


def test_a_servers_subnets_tab_shows_the_pool_count(ui, subnet):
    assert pools_cell(ui, "dhcpserver_prefixes", subnet.server_id) == "2"


def test_a_restricting_classs_subnets_tab_shows_the_pool_count(ui, subnet):
    assert pools_cell(ui, "clientclass_prefixes", subnet.client_class_id) == "2"


def test_an_additional_classs_subnets_tab_shows_the_pool_count(ui, subnet):
    additional = subnet.evaluate_additional_classes.get()

    assert pools_cell(ui, "clientclass_prefixes", additional.pk) == "2"


def test_a_ddns_policys_subnets_tab_shows_the_pool_count(ui, subnet):
    assert pools_cell(ui, "ddnspolicy_subnets", subnet.ddns_policy_id) == "2"
