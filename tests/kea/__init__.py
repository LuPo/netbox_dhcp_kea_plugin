"""Kea itself, for the tests that check a configuration with it.

``kea-dhcp4 -T`` and ``kea-dhcp-ddns -t`` parse a configuration as the daemons
do when they start, and exit non-zero when Kea would refuse it. ``-T`` also
loads the hook libraries and parses their parameters.

A test that runs them is marked ``kea``, and is skipped unless Kea is
installed: on ``PATH``, or named by ``KEA_DHCP4`` and ``KEA_DHCP_DDNS``.
``make kea-image`` builds a container image with Kea, and ``make test-kea``
runs the marked tests with the wrappers in ``bin/``. CI installs ISC's packages
with ``.github/scripts/install-kea.sh``. ``KEA_CHECK_FLAGS`` adds flags.

Kea reads TSIG secrets, the HA password and the control socket's credentials
from files while it parses, so a test writes the files the secret-files list
names first, as the deployment would (``write_secret_files``).
"""

import json
import os
import shlex
import shutil
import subprocess
from pathlib import Path

KEA_DHCP4 = os.environ.get("KEA_DHCP4") or shutil.which("kea-dhcp4")
KEA_DHCP_DDNS = os.environ.get("KEA_DHCP_DDNS") or shutil.which("kea-dhcp-ddns")
KEA_CHECK_FLAGS = shlex.split(os.environ.get("KEA_CHECK_FLAGS", ""))
KEA_INSTALLED = KEA_DHCP4 is not None and KEA_DHCP_DDNS is not None

# What a file holding an OpenBao reference gets here: base64, so a TSIG key accepts it
DUMMY_RESOLVED_SECRET = "ZHVtbXktc2VjcmV0LXJlc29sdmVkLWZyb20tb3BlbmJhbw=="


def run_kea(binary, flag, config, directory, name):
    """Write the configuration and check it. Returns Kea's output on failure, else None.

    The file holds what the ``kea-config`` endpoint serves: UTF-8, not JSON's
    escapes for it, which Kea reads as one byte each. Kea's output is not always UTF-8.
    """
    path = directory / name
    path.write_text(json.dumps(config, indent=2, ensure_ascii=False), encoding="utf-8")
    result = subprocess.run(
        [binary, *KEA_CHECK_FLAGS, flag, str(path)],
        capture_output=True,
        text=True,
        errors="replace",
        timeout=120,
    )
    if result.returncode == 0:
        return None
    return f"{name}: {binary} {flag} exited {result.returncode}\n{result.stdout}{result.stderr}"


def installed_version():
    """The installed Kea's version as ``kea-dhcp4 -v`` prints it, such as 3.0.5."""
    result = subprocess.run([KEA_DHCP4, "-v"], capture_output=True, text=True, timeout=120, check=True)
    return result.stdout.strip()


def dhcp4_refusal(config, directory, name="dhcp4.json"):
    """What kea-dhcp4 says when it refuses the configuration, else None."""
    return run_kea(KEA_DHCP4, "-T", config, directory, name)


def d2_refusal(config, directory, name="dhcp-ddns.json"):
    """What kea-dhcp-ddns says when it refuses the configuration, else None."""
    return run_kea(KEA_DHCP_DDNS, "-t", config, directory, name)


def write_secret_files(files):
    """Write each listed file as the deployment would: the value, or a stand-in for a reference."""
    for entry in files:
        path = Path(entry.path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(DUMMY_RESOLVED_SECRET if entry.by_reference else entry.value)
