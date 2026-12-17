"""NetBox's prefix API carries each prefix's dhcp_config without a query per prefix."""

import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from rest_framework.test import APIClient

pytestmark = pytest.mark.django_db

URL = reverse("ipam-api:prefix-list")


def _grant(user, model, *actions, constraints=None):
    from core.models import ObjectType
    from users.models import ObjectPermission

    permission = ObjectPermission.objects.create(
        name=f"perm-{user.pk}-{model.__name__}", actions=list(actions), constraints=constraints
    )
    permission.users.add(user)
    permission.object_types.add(ObjectType.objects.get_for_model(model))


@pytest.fixture
def superuser_api():
    client = APIClient()
    client.force_authenticate(user=get_user_model().objects.create_superuser(username="su", password="x"))
    return client


def _ha_pair(dhcp_server_factory, name, first):
    from netbox_dhcp_kea_plugin.models import DHCPHARelationship

    ha = DHCPHARelationship.objects.create(name=name, mode="hot-standby")
    primary = dhcp_server_factory(ip_suffix=first, ha_relationship=ha, ha_role="primary", ha_address=f"10.9.0.{first}")
    dhcp_server_factory(ip_suffix=first + 1, ha_relationship=ha, ha_role="standby", ha_address=f"10.9.0.{first + 1}")
    return primary


def _add_prefixes(count, start, subnet_factory, prefix_factory, dhcp_server_factory):
    """count prefixes: one standalone server's, one HA pair's and one without a subnet, in turn."""
    for index in range(start, start + count):
        prefix = prefix_factory(network=f"10.{100 + index}.0.0/24")
        if index % 3 == 0:
            subnet_factory(server=dhcp_server_factory(ip_suffix=100 + index), prefix=prefix)
        elif index % 3 == 1:
            subnet_factory(server=_ha_pair(dhcp_server_factory, f"ha-{index}", 2 * index + 10), prefix=prefix)


def _queries(client):
    with CaptureQueriesContext(connection) as queries:
        resp = client.get(URL, {"limit": 100})
    assert resp.status_code == 200, resp.data
    return len(queries), resp.data["results"]


def test_queries_do_not_grow_with_the_prefixes(superuser_api, subnet_factory, prefix_factory, dhcp_server_factory):
    _add_prefixes(3, 0, subnet_factory, prefix_factory, dhcp_server_factory)
    few, _ = _queries(superuser_api)
    _add_prefixes(9, 3, subnet_factory, prefix_factory, dhcp_server_factory)
    many, results = _queries(superuser_api)

    assert len(results) == 12
    assert many == few


def test_each_prefix_gets_its_own_relay_config(superuser_api, subnet_factory, prefix_factory, dhcp_server_factory):
    from netbox_dhcp_kea_plugin.models import Subnet

    _add_prefixes(6, 0, subnet_factory, prefix_factory, dhcp_server_factory)
    _, results = _queries(superuser_api)

    expected = {s.prefix_id: s.get_relay_config() for s in Subnet.objects.all()}
    assert len(results) == 6
    for prefix in results:
        got = prefix["dhcp_config"]
        if got is not None:
            got = {**got, "relay_targets": sorted(got["relay_targets"])}
        want = expected.get(prefix["id"])
        if want is not None:
            want = {**want, "relay_targets": sorted(want["relay_targets"])}
        assert got == want, prefix["prefix"]
    with_ha = [p for p in results if p["dhcp_config"] and len(p["dhcp_config"]["relay_targets"]) == 2]
    assert len(with_ha) == 2


def test_the_list_keeps_the_subnet_permission(subnet_factory, prefix_factory, dhcp_server_factory):
    """A user limited to one subnet gets dhcp_config for that prefix only."""
    from ipam.models import Prefix

    from netbox_dhcp_kea_plugin.models import Subnet

    server = dhcp_server_factory(ip_suffix=40)
    shown = subnet_factory(server=server, prefix=prefix_factory(network="10.55.0.0/24"))
    subnet_factory(server=server, prefix=prefix_factory(network="10.56.0.0/24"))
    user = get_user_model().objects.create_user(username="limited", password="x")
    _grant(user, Prefix, "view")
    _grant(user, Subnet, "view", constraints={"pk": shown.pk})
    client = APIClient()
    client.force_authenticate(user=user)

    _, results = _queries(client)

    configs = {p["prefix"]: p["dhcp_config"] for p in results}
    assert configs["10.55.0.0/24"]["relay_targets"] == ["192.168.1.40"]
    assert configs["10.56.0.0/24"] is None


def test_the_detail_view_still_has_it(superuser_api, subnet_factory, prefix_factory, dhcp_server_factory):
    subnet = subnet_factory(server=dhcp_server_factory(ip_suffix=41), prefix=prefix_factory(network="10.57.0.0/24"))

    resp = superuser_api.get(reverse("ipam-api:prefix-detail", args=[subnet.prefix_id]))

    assert resp.data["dhcp_config"] == {"server": {"name": subnet.server.name}, "relay_targets": ["192.168.1.41"]}
