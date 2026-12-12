"""The demo data's rendered configuration, compared with a committed snapshot.

Any change to how the plugin renders a configuration shows in the pull request
as a change to the files in ``tests/snapshots/demo_data/``: one per DHCP server,
as its kea-config endpoint serves it (``Dhcp4``, and ``DhcpDdns`` for a local D2
daemon), and one per remote D2 daemon. After an intended change, rewrite them
with ``make snapshots`` (or ``UPDATE_SNAPSHOTS=1``) and review the diff.

The demo data is generated with a fixed seed, under the plugin's default
settings with DDNS on, whatever the local ``configuration.py`` sets. Subnet IDs
are the subnets' primary keys, which differ from run to run, so they are
renumbered in creation order. Secrets render redacted.
"""

import copy
import difflib
import json
import os
from io import StringIO
from pathlib import Path

import pytest
from django.core.management import call_command
from django.utils.text import slugify

SNAPSHOT_DIR = Path(__file__).parent / "snapshots" / "demo_data"
UPDATE_SNAPSHOTS = os.environ.get("UPDATE_SNAPSHOTS") == "1"
SEED = 1

pytestmark = pytest.mark.django_db


@pytest.fixture
def default_plugin_settings(monkeypatch):
    """The plugin's default settings with DDNS on, as tests/netbox_configuration.py has them."""
    from django.conf import settings

    from netbox_dhcp_kea_plugin import DHCPKEAConfig

    config = copy.deepcopy(DHCPKEAConfig.default_settings)
    config.update(enable_netbox_dns=True, enable_ddns=True)
    monkeypatch.setitem(settings.PLUGINS_CONFIG, "netbox_dhcp_kea_plugin", config)


def render_documents():
    """File name to configuration, for every DHCP server and remote D2 daemon."""
    from netbox_dhcp_kea_plugin.models import D2Daemon, DHCPServer

    documents = {}
    for server in DHCPServer.objects.order_by("name"):
        config = server.to_kea_dict(redact_secrets=True)
        if server.runs_local_d2():
            config.update(server.d2_kea_dict(redact_secrets=True))
        documents[f"{slugify(server.name)}.json"] = config
    for daemon in D2Daemon.objects.order_by("name"):
        if not daemon.is_local:
            documents[f"d2-{slugify(daemon.name)}.json"] = daemon.to_kea_dict(redact_secrets=True)
    return documents


def renumber_subnet_ids(documents):
    """Replace each subnet's ID, its primary key, with its place in creation order."""
    subnets = []

    def collect(node):
        if isinstance(node, dict):
            if "subnet" in node and "id" in node:
                subnets.append(node)
            for value in node.values():
                collect(value)
        elif isinstance(node, list):
            for value in node:
                collect(value)

    collect(documents)
    numbers = {pk: number for number, pk in enumerate(sorted({subnet["id"] for subnet in subnets}), start=1)}
    for subnet in subnets:
        subnet["id"] = numbers[subnet["id"]]


def write_snapshots(rendered):
    SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
    for path in SNAPSHOT_DIR.glob("*.json"):
        if path.name not in rendered:
            path.unlink()
    for name, text in rendered.items():
        (SNAPSHOT_DIR / name).write_text(text)


def test_the_demo_datas_configuration_matches_the_snapshot(default_plugin_settings):
    call_command("generate_kea_demo_data", force=True, seed=SEED, stdout=StringIO())
    documents = render_documents()
    assert documents, "the demo data rendered no configuration"
    renumber_subnet_ids(documents)
    rendered = {name: json.dumps(config, indent=2) + "\n" for name, config in documents.items()}

    if UPDATE_SNAPSHOTS:
        write_snapshots(rendered)
        return

    committed = {path.name: path.read_text() for path in SNAPSHOT_DIR.glob("*.json")}
    differences = []
    for name in sorted(rendered.keys() | committed.keys()):
        differences.extend(
            difflib.unified_diff(
                committed.get(name, "").splitlines(keepends=True),
                rendered.get(name, "").splitlines(keepends=True),
                fromfile=f"snapshot/{name}",
                tofile=f"rendered/{name}",
            )
        )
    assert not differences, (
        "The rendered configuration differs from tests/snapshots/demo_data/. If the change is "
        "intended, rewrite the snapshots with `make snapshots` and commit them.\n\n" + "".join(differences)
    )
