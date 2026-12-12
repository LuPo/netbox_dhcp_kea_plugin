"""The demo data's configurations pass Kea's own configuration check.

Every DHCP server is rendered and checked with ``kea-dhcp4 -T``, which also
loads the hook libraries and parses their parameters (the HA hook's among
them), and every D2 configuration with ``kea-dhcp-ddns -t``.

Skipped unless Kea is installed. CI installs it from ISC's packages
(``.github/scripts/install-kea.sh``). Set ``KEA_DHCP4`` and ``KEA_DHCP_DDNS``
to use other binaries, and ``KEA_CHECK_FLAGS`` to pass extra flags, such as
``-X`` to turn off the security checks of Kea 3.2 and later.

The demo data uses open source hooks only, so every library it names must
load: a missing one fails the check.
"""

import json
import os
import shlex
import shutil
import subprocess
from io import StringIO

import pytest
from django.core.management import call_command

KEA_DHCP4 = os.environ.get("KEA_DHCP4") or shutil.which("kea-dhcp4")
KEA_DHCP_DDNS = os.environ.get("KEA_DHCP_DDNS") or shutil.which("kea-dhcp-ddns")
KEA_CHECK_FLAGS = shlex.split(os.environ.get("KEA_CHECK_FLAGS", ""))

# Where Kea writes the unix socket of the D2 daemons below: its own run directory
D2_CONTROL_SOCKET = "/var/run/kea/kea-ddns-ctrl-socket"

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.skipif(KEA_DHCP4 is None or KEA_DHCP_DDNS is None, reason="Kea is not installed"),
]


def run_kea(binary, flag, config, directory, name):
    """Write the configuration and check it. Returns Kea's output on failure, else None."""
    path = directory / name
    path.write_text(json.dumps(config, indent=2))
    result = subprocess.run(
        [binary, *KEA_CHECK_FLAGS, flag, str(path)],
        capture_output=True,
        text=True,
        timeout=120,
    )
    if result.returncode == 0:
        return None
    return f"{name}: {binary} {flag} exited {result.returncode}\n{result.stdout}{result.stderr}"


def test_the_demo_data_passes_keas_checks(tmp_path):
    from netbox_dhcp_kea_plugin.models import D2Daemon, DHCPServer

    call_command("generate_kea_demo_data", "--force", stdout=StringIO())
    # Covers the D2 control socket, which the demo data leaves unset
    D2Daemon.objects.update(control_socket_path=D2_CONTROL_SOCKET)

    servers = list(DHCPServer.objects.all())
    assert servers, "the demo data created no DHCP servers"

    failures = []
    d2_checked = 0
    for server in servers:
        config = server.to_kea_dict()
        libraries = [entry["library"] for entry in config["Dhcp4"].get("hooks-libraries", [])]
        assert all("/" not in library for library in libraries), f"{server.name}: {libraries}"
        failures.append(run_kea(KEA_DHCP4, "-T", config, tmp_path, f"{server.name}-dhcp4.json"))

        d2 = server.d2_kea_dict()
        if d2 is not None:
            d2_checked += 1
            failures.append(run_kea(KEA_DHCP_DDNS, "-t", d2, tmp_path, f"{server.name}-dhcp-ddns.json"))

    for daemon in D2Daemon.objects.exclude(listener_mode=D2Daemon.LISTENER_MODE_LOCAL):
        d2_checked += 1
        config = daemon.to_kea_dict()
        failures.append(run_kea(KEA_DHCP_DDNS, "-t", config, tmp_path, f"{daemon.name}-dhcp-ddns.json"))

    assert d2_checked, "the demo data rendered no D2 configuration"
    failures = [failure for failure in failures if failure]
    assert not failures, "\n\n".join(failures)
