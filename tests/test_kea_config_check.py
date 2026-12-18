"""The demo data's configurations pass Kea's own configuration check.

Every DHCP server is rendered and checked with ``kea-dhcp4 -T``, which also
loads the hook libraries and parses their parameters (the HA hook's among
them), and every D2 configuration with ``kea-dhcp-ddns -t``.

Kea reads TSIG secrets, the HA password and the control socket's
credentials from files while it parses, so the test writes the files the
secret-files list names first, as the deployment would, under a temporary
``kea_secret_dir``.

Skipped unless Kea is installed: see ``tests/kea``.

The demo data uses open source hooks only, so every library it names must
load: a missing one fails the check.
"""

from io import StringIO

import pytest
from django.conf import settings
from django.core.management import call_command

from tests.kea import d2_refusal, dhcp4_refusal, write_secret_files

# Where Kea writes the unix socket of the D2 daemons below: its own run directory
D2_CONTROL_SOCKET = "/var/run/kea/kea-ddns-ctrl-socket"

pytestmark = [pytest.mark.django_db, pytest.mark.kea]


def test_the_demo_data_passes_keas_checks(tmp_path, monkeypatch):
    from netbox_dhcp_kea_plugin.models import D2Daemon, DHCPServer

    monkeypatch.setitem(settings.PLUGINS_CONFIG["netbox_dhcp_kea_plugin"], "kea_secret_dir", str(tmp_path / "secrets"))
    call_command("generate_kea_demo_data", "--force", stdout=StringIO())
    # Covers the D2 control socket, which the demo data leaves unset
    D2Daemon.objects.update(control_socket_path=D2_CONTROL_SOCKET)

    servers = list(DHCPServer.objects.all())
    assert servers, "the demo data created no DHCP servers"

    failures = []
    d2_checked = 0
    for server in servers:
        write_secret_files(server.secret_files())
        config = server.to_kea_dict()
        libraries = [entry["library"] for entry in config["Dhcp4"].get("hooks-libraries", [])]
        assert all("/" not in library for library in libraries), f"{server.name}: {libraries}"
        failures.append(dhcp4_refusal(config, tmp_path, f"{server.name}-dhcp4.json"))

        d2 = server.d2_kea_dict()
        if d2 is not None:
            d2_checked += 1
            failures.append(d2_refusal(d2, tmp_path, f"{server.name}-dhcp-ddns.json"))

    for daemon in D2Daemon.objects.exclude(listener_mode=D2Daemon.LISTENER_MODE_LOCAL):
        d2_checked += 1
        write_secret_files(daemon.secret_files())
        config = daemon.to_kea_dict()
        failures.append(d2_refusal(config, tmp_path, f"{daemon.name}-dhcp-ddns.json"))

    assert d2_checked, "the demo data rendered no D2 configuration"
    failures = [failure for failure in failures if failure]
    assert not failures, "\n\n".join(failures)
