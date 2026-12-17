"""Rendering a server's D2 configuration reads each domain's per-server overrides with the domains."""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from tests.test_ddns_derived import _key, domain, server, zone  # noqa: F401
from tests.test_ddns_models import (  # noqa: F401
    d2_daemon,
    d2_listener_ip,
    name_server,
    tsig_key,
)

pytestmark = pytest.mark.django_db

# The query for one domain's overrides
READS_OVERRIDES = 'FROM "netbox_dhcp_kea_plugin_ddnsserveroverride"'


def rendered(srv):
    with CaptureQueriesContext(connection) as captured:
        config = srv.d2_kea_dict()
    return config, len([query for query in captured.captured_queries if READS_OVERRIDES in query["sql"]])


def test_overrides_are_read_once_for_all_domains(server, domain, name_server):  # noqa: F811
    from netbox_dhcp_kea_plugin.models import DDNSServerOverride

    srv = server()
    for index in range(4):
        entry = domain(f"zone-{index}.example.org", always_include=True, tsig_key=_key(f"zone-key-{index}"))
        DDNSServerOverride.objects.create(
            ddns_domain=entry, nameserver=name_server, port=5300 + index, tsig_key=_key(f"server-key-{index}")
        )

    config, override_queries = rendered(srv)

    forward = config["DhcpDdns"]["forward-ddns"]["ddns-domains"]
    assert [entry["name"] for entry in forward] == [f"zone-{index}.example.org." for index in range(4)]
    assert [entry["dns-servers"][0]["port"] for entry in forward] == [5300, 5301, 5302, 5303]
    assert [entry["dns-servers"][0]["key-name"] for entry in forward] == [f"server-key-{index}" for index in range(4)]
    # Each domain's own key and its override's key are both defined
    assert len(config["DhcpDdns"]["tsig-keys"]) == 8
    assert override_queries == 1
