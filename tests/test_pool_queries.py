"""A subnet reads its pool ranges once for what it computes from them, and its addresses only when it needs them."""

import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from netaddr import IPNetwork

pytestmark = pytest.mark.django_db

# The query for the prefix's IP ranges that are pools
READS_POOL_RANGES = 'NOT "ipam_iprange"."mark_utilized"'
# The query for the addresses in use, which the available ones are computed from
READS_ADDRESSES = 'FROM "ipam_ipaddress"'


def queries(func):
    with CaptureQueriesContext(connection) as captured:
        result = func()
    return result, [query["sql"] for query in captured.captured_queries]


def matching(sqls, fragment):
    return len([sql for sql in sqls if fragment in sql])


@pytest.fixture
def subnet(subnet_factory, prefix_factory):
    from ipam.models import IPAddress

    subnet = subnet_factory(prefix=prefix_factory("10.97.0.0/24"))
    IPAddress.objects.create(address="10.97.0.5/24")
    return subnet


@pytest.fixture
def ranged(subnet):
    """The subnet with two IP ranges as pools, one of them configured."""
    from ipam.models import IPRange

    from netbox_dhcp_kea_plugin.models import SubnetPool

    first = IPRange.objects.create(start_address=IPNetwork("10.97.0.100/24"), end_address=IPNetwork("10.97.0.149/24"))
    IPRange.objects.create(start_address=IPNetwork("10.97.0.200/24"), end_address=IPNetwork("10.97.0.209/24"))
    SubnetPool.objects.create(subnet=subnet, ip_range=first)
    return subnet


def test_out_of_pool_addresses_read_the_pool_ranges_once(ranged):
    available, sqls = queries(ranged.get_out_of_pool_available_ips)

    # 254 hosts, less the address in use and the two pools of 50 and 10
    assert available.size == 254 - 1 - 60
    assert matching(sqls, READS_POOL_RANGES) == 1


def test_without_pool_ranges_nothing_is_out_of_pool_and_no_address_is_read(subnet):
    """The pool spans the available space, so there is nothing to compute it from."""
    available, sqls = queries(subnet.get_out_of_pool_available_ips)

    assert available.size == 0
    assert matching(sqls, READS_POOL_RANGES) == 1
    assert matching(sqls, READS_ADDRESSES) == 0


def test_with_in_pool_reservations_allowed_every_available_address_counts(subnet):
    subnet.reservations_out_of_pool = False
    subnet.save()

    available, sqls = queries(subnet.get_out_of_pool_available_ips)

    assert available.size == 253
    assert matching(sqls, READS_POOL_RANGES) == 0


def test_computed_pool_entries_read_the_pool_ranges_once(subnet):
    entries, sqls = queries(subnet.get_pool_entries)

    assert [(entry.pool_range, entry.configured) for entry in entries] == [
        ("10.97.0.2 - 10.97.0.4", False),
        ("10.97.0.6 - 10.97.0.254", False),
    ]
    assert matching(sqls, READS_POOL_RANGES) == 1


def test_pool_entries_from_ranges_say_which_are_configured(ranged):
    entries, sqls = queries(ranged.get_pool_entries)

    assert [(entry.pool_range, entry.configured) for entry in entries] == [
        ("10.97.0.100 - 10.97.0.149", True),
        ("10.97.0.200 - 10.97.0.209", False),
    ]
    assert matching(sqls, READS_POOL_RANGES) == 1


def test_given_pool_ranges_are_not_read_again(ranged):
    """What GraphQL does for a subnet asked for its pools and its out-of-pool count."""
    ranges = ranged.pool_ip_ranges()

    def both():
        return ranged.get_out_of_pool_available_ips(ip_ranges=ranges), ranged.get_pool_entries(ip_ranges=ranges)

    (available, entries), sqls = queries(both)

    assert available.size == 254 - 1 - 60
    assert len(entries) == 2
    assert matching(sqls, READS_POOL_RANGES) == 0


def test_the_pools_tab_reads_the_pool_ranges_once(client, ranged):
    client.force_login(get_user_model().objects.create_superuser(username="su", password="x"))
    url = reverse("plugins:netbox_dhcp_kea_plugin:subnet_pools", args=[ranged.pk])

    response, sqls = queries(lambda: client.get(url))

    assert response.status_code == 200
    content = response.content.decode()
    assert "10.97.0.100 - 10.97.0.149" in content
    assert "10.97.0.200 - 10.97.0.209" in content
    assert matching(sqls, READS_POOL_RANGES) == 1


def test_graphql_gives_pools_and_the_out_of_pool_count(client, ranged):
    client.force_login(get_user_model().objects.create_superuser(username="su", password="x"))
    query = "{ netbox_dhcp_kea_subnet_list { id available_out_of_pool_count pools { pool_range configured } } }"

    response = client.post(reverse("graphql"), {"query": query}, content_type="application/json")

    assert response.status_code == 200
    body = response.json()
    assert "errors" not in body, body
    assert body["data"]["netbox_dhcp_kea_subnet_list"] == [
        {
            "id": str(ranged.pk),
            "available_out_of_pool_count": 254 - 1 - 60,
            "pools": [
                {"pool_range": "10.97.0.100 - 10.97.0.149", "configured": True},
                {"pool_range": "10.97.0.200 - 10.97.0.209", "configured": False},
            ],
        }
    ]
