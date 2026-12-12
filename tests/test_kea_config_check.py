"""The demo data's configurations pass Kea's own configuration check.

Every DHCP server is rendered and checked with ``kea-dhcp4 -T``, which also
loads the hook libraries and parses their parameters (the HA hook's among
them), and every D2 configuration with ``kea-dhcp-ddns -t``.

Kea reads TSIG secrets, the HA password and the control socket's
credentials from files while it parses, so the test writes the files the
secret-files list names first, as the deployment would, under a temporary
``kea_secret_dir``.

Skipped unless Kea is installed. CI installs it from ISC's packages
(``.github/scripts/install-kea.sh``). Set ``KEA_DHCP4`` and ``KEA_DHCP_DDNS``
to use other binaries, and ``KEA_CHECK_FLAGS`` to pass extra flags.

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
from django.conf import settings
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


# What a file holding an OpenBao reference gets here: base64, so a TSIG key accepts it
DUMMY_RESOLVED_SECRET = "ZHVtbXktc2VjcmV0LXJlc29sdmVkLWZyb20tb3BlbmJhbw=="


def write_secret_files(files):
    """Write each listed file as the deployment would: the value, or a stand-in for a reference."""
    from pathlib import Path

    for entry in files:
        path = Path(entry.path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(DUMMY_RESOLVED_SECRET if entry.by_reference else entry.value)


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
        failures.append(run_kea(KEA_DHCP4, "-T", config, tmp_path, f"{server.name}-dhcp4.json"))

        d2 = server.d2_kea_dict()
        if d2 is not None:
            d2_checked += 1
            failures.append(run_kea(KEA_DHCP_DDNS, "-t", d2, tmp_path, f"{server.name}-dhcp-ddns.json"))

    for daemon in D2Daemon.objects.exclude(listener_mode=D2Daemon.LISTENER_MODE_LOCAL):
        d2_checked += 1
        write_secret_files(daemon.secret_files())
        config = daemon.to_kea_dict()
        failures.append(run_kea(KEA_DHCP_DDNS, "-t", config, tmp_path, f"{daemon.name}-dhcp-ddns.json"))

    assert d2_checked, "the demo data rendered no D2 configuration"
    failures = [failure for failure in failures if failure]
    assert not failures, "\n\n".join(failures)
