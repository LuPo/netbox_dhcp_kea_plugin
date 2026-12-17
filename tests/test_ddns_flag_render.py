"""With enable_ddns off, a configuration carries nothing of DDNS.

Turning the flag off used to hide the DDNS fields and stop rendering the local
D2's DhcpDdns and its TSIG secret files, while Dhcp4 kept its dhcp-ddns block
and the ddns-* keys of the server's, subnets' and pools' policies: kea-dhcp4
went on sending updates to a D2 nobody configured. Now none of it renders, and
what is stored renders again when the flag is turned back on.
"""

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from ipam.models import IPAddress, IPRange
from netaddr import IPNetwork
from rest_framework.test import APIClient

from netbox_dhcp_kea_plugin.models import D2Daemon, DDNSPolicy, SubnetPool


@pytest.fixture
def ddns_everywhere(dhcp_server, subnet_factory, prefix_factory):
    """A server with a local D2 daemon and a DDNS policy on it, its subnet and its pool."""
    dhcp_server.d2_daemon = D2Daemon.objects.create(name="d2-local", listener_mode="local")
    dhcp_server.ddns_enable_updates = True
    dhcp_server.ddns_policy = DDNSPolicy.objects.create(name="server-policy", ddns_send_updates=True)
    dhcp_server.save()

    subnet = subnet_factory(server=dhcp_server, prefix=prefix_factory("192.0.2.0/24"))
    subnet.ddns_policy = DDNSPolicy.objects.create(name="subnet-policy", ddns_qualifying_suffix="example.com")
    subnet.save()

    ip_range = IPRange.objects.create(
        start_address=IPNetwork("192.0.2.10/24"),
        end_address=IPNetwork("192.0.2.50/24"),
    )
    SubnetPool.objects.create(
        subnet=subnet,
        ip_range=ip_range,
        ddns_policy=DDNSPolicy.objects.create(name="pool-policy", ddns_generated_prefix="host"),
    )
    return dhcp_server


@pytest.fixture
def ddns_off(monkeypatch):
    monkeypatch.setitem(settings.PLUGINS_CONFIG["netbox_dhcp_kea_plugin"], "enable_ddns", False)


def ddns_keys(scope):
    return sorted(key for key in scope if key.startswith("ddns") or key == "dhcp-ddns")


def scopes(server):
    """Dhcp4, its subnet and its pool, as rendered."""
    dhcp4 = server.to_kea_dict()["Dhcp4"]
    subnet = dhcp4["subnet4"][0]
    return dhcp4, subnet, subnet["pools"][0]


def test_with_ddns_on_every_scope_carries_its_ddns_keys(ddns_everywhere):
    dhcp4, subnet, pool = scopes(ddns_everywhere)

    assert ddns_keys(dhcp4) == ["ddns-send-updates", "dhcp-ddns"]
    assert ddns_keys(subnet) == ["ddns-qualifying-suffix"]
    assert ddns_keys(pool) == ["ddns-generated-prefix"]


def test_with_ddns_off_no_scope_carries_ddns_keys(ddns_everywhere, ddns_off):
    for scope in scopes(ddns_everywhere):
        assert ddns_keys(scope) == []


def test_with_ddns_off_kea_config_has_no_ddns_at_all(ddns_everywhere, ddns_off):
    user = get_user_model().objects.create_superuser(username="admin", email="admin@example.com", password="x")
    client = APIClient()
    client.force_authenticate(user=user)

    config = client.get(f"/api/plugins/netbox_dhcp_kea_plugin/dhcp-servers/{ddns_everywhere.pk}/kea-config/").json()

    assert "DhcpDdns" not in config
    assert ddns_keys(config["Dhcp4"]) == []


def test_turning_ddns_back_on_renders_what_is_stored(ddns_everywhere, monkeypatch):
    config = settings.PLUGINS_CONFIG["netbox_dhcp_kea_plugin"]
    monkeypatch.setitem(config, "enable_ddns", False)
    scopes(ddns_everywhere)
    monkeypatch.setitem(config, "enable_ddns", True)

    dhcp4, subnet, pool = scopes(ddns_everywhere)

    assert "dhcp-ddns" in dhcp4
    assert ddns_keys(subnet) == ["ddns-qualifying-suffix"]
    assert ddns_keys(pool) == ["ddns-generated-prefix"]


def test_a_remote_d2_daemon_is_not_dialled_with_ddns_off(dhcp_server, ddns_off):
    ip = IPAddress.objects.create(address="192.0.2.53/24")
    dhcp_server.d2_daemon = D2Daemon.objects.create(name="d2-remote", listener_mode="remote", ip_address=ip)
    dhcp_server.ddns_enable_updates = True
    dhcp_server.save()

    assert "dhcp-ddns" not in dhcp_server.to_kea_dict()["Dhcp4"]
