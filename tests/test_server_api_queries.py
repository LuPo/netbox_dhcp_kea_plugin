"""The DHCP server REST list, which a deployment's inventory reads, takes the same queries for more servers."""

import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from rest_framework.test import APIClient

pytestmark = pytest.mark.django_db

URL = reverse("plugins-api:netbox_dhcp_kea_plugin-api:dhcpserver-list")


@pytest.fixture
def api():
    client = APIClient()
    client.force_authenticate(user=get_user_model().objects.create_superuser(username="su", password="x"))
    return client


@pytest.fixture
def option(option_data_standard):
    """A global option whose data comes from an address in IPAM."""
    from ipam.models import IPAddress

    from netbox_dhcp_kea_plugin.models import OptionDataIPSource

    OptionDataIPSource.objects.create(
        option_data=option_data_standard, ip_source=IPAddress.objects.create(address="192.0.2.53/24")
    )
    return option_data_standard


@pytest.fixture
def servers(dhcp_server_factory, option):
    """Adds an HA pair with a D2 daemon and DDNS policy on its relationship, and a server with its own."""
    from netbox_dhcp_kea_plugin.models import D2Daemon, DDNSPolicy, DHCPHARelationship

    def add(indexes):
        for index in indexes:
            first = 10 + 3 * index
            ha = DHCPHARelationship.objects.create(
                name=f"example-ha-{index}",
                mode="hot-standby",
                ha_proxy_enabled=True,
                d2_daemon=D2Daemon.objects.create(name=f"example-d2-ha-{index}", listener_mode="local"),
                ddns_policy=DDNSPolicy.objects.create(name=f"example-policy-ha-{index}"),
            )
            for role, suffix in (("primary", first), ("standby", first + 1)):
                member = dhcp_server_factory(
                    name=f"example-{role}-{index}",
                    ip_suffix=suffix,
                    ha_relationship=ha,
                    ha_role=role,
                    ha_address=f"192.168.1.{suffix}",
                    pki_fqdn=f"{role}-{index}.dhcp.example.com",
                )
                member.option_data.add(option)
            alone = dhcp_server_factory(name=f"example-alone-{index}", ip_suffix=first + 2)
            alone.d2_daemon = D2Daemon.objects.create(name=f"example-d2-{index}", listener_mode="local")
            alone.ddns_policy = DDNSPolicy.objects.create(name=f"example-policy-{index}")
            alone.save()
            alone.option_data.add(option)

    return add


def listed(api):
    api.get(URL, {"limit": 100})  # what NetBox looks up once per process counts for neither
    with CaptureQueriesContext(connection) as queries:
        response = api.get(URL, {"limit": 100})
    assert response.status_code == 200, response.data
    count = len([query for query in queries.captured_queries if "core_configrevision" not in query["sql"]])
    return {server["name"]: server for server in response.data["results"]}, count


def test_the_list_takes_the_same_queries_for_more_servers(api, servers):
    servers(range(2))
    _, few = listed(api)
    servers(range(2, 6))
    results, many = listed(api)

    assert len(results) == 18
    assert many == few


def test_the_list_gives_each_server_what_its_own_page_gives(api, servers):
    """Loading the relations for the whole list changes nothing in a server's entry."""
    from netbox_dhcp_kea_plugin.models import DHCPServer

    servers(range(2))
    results, _ = listed(api)

    for server in DHCPServer.objects.all():
        detail = api.get(reverse("plugins-api:netbox_dhcp_kea_plugin-api:dhcpserver-detail", args=[server.pk]))
        assert detail.status_code == 200
        assert results[server.name] == detail.data, server.name

    primary = results["example-primary-1"]
    assert primary["ha_relationship"]["name"] == "example-ha-1"
    assert primary["effective_d2_daemon"] == {
        "id": primary["effective_d2_daemon"]["id"],
        "name": "example-d2-ha-1",
        "inherited_from_ha_relationship": True,
    }
    assert [peer["name"] for peer in primary["ha_proxy"]["peers"]] == ["example-standby-1"]
    assert primary["option_data"][0]["data"] == "192.0.2.53"
    alone = results["example-alone-1"]
    assert alone["d2_daemon"]["name"] == "example-d2-1"
    assert alone["ddns_policy"]["name"] == "example-policy-1"
    assert alone["ha_proxy"] == {"enabled": False}
