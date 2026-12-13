"""No hook loads into the Control Agent: Kea 3.0 deprecated it and Kea 3.2 removed it.

The plugin never rendered a Control Agent configuration, so a hook that listed
only kea-ctrl-agent was never loaded anywhere.
"""

import pytest

pytestmark = pytest.mark.django_db


def test_the_control_agent_is_not_a_process():
    from netbox_dhcp_kea_plugin.models import Hook

    assert "kea-ctrl-agent" not in dict(Hook.PROCESS_CHOICES)


def test_the_rbac_hook_loads_into_the_dhcp_and_d2_daemons():
    from netbox_dhcp_kea_plugin.models import Hook

    rbac = Hook.objects.get(library_name="libdhcp_rbac.so")

    assert rbac.is_standard
    assert rbac.allowed_processes == ["kea-dhcp4", "kea-dhcp6", "kea-dhcp-ddns"]


def test_no_standard_hook_lists_the_control_agent():
    from netbox_dhcp_kea_plugin.models import Hook

    assert not Hook.objects.filter(allowed_processes__contains=["kea-ctrl-agent"]).exists()


def test_a_hook_for_the_control_agent_is_refused():
    from netbox_dhcp_kea_plugin.forms import HookForm

    form = HookForm(
        data={"name": "ca-hook", "library_name": "libca.so", "allowed_processes": ["kea-ctrl-agent"], "parameters": ""}
    )

    assert not form.is_valid()
    assert "allowed_processes" in form.errors


def test_the_migration_fixes_an_existing_install():
    """Run 0025's data step on rows as 0002 and users left them."""
    import importlib

    from django.apps import apps

    from netbox_dhcp_kea_plugin.models import Hook

    migration = importlib.import_module("netbox_dhcp_kea_plugin.migrations.0025_drop_ctrl_agent")
    Hook.objects.filter(library_name="libdhcp_rbac.so").update(allowed_processes=["kea-ctrl-agent"], description="old")
    both = Hook.objects.create(
        name="both", library_name="libboth.so", allowed_processes=["kea-ctrl-agent", "kea-dhcp4"]
    )
    only = Hook.objects.create(name="only", library_name="libonly.so", allowed_processes=["kea-ctrl-agent"])

    migration.drop_control_agent(apps, None)

    rbac = Hook.objects.get(library_name="libdhcp_rbac.so")
    assert rbac.allowed_processes == ["kea-dhcp4", "kea-dhcp6", "kea-dhcp-ddns"]
    assert rbac.description == migration.RBAC_DESCRIPTION
    both.refresh_from_db()
    only.refresh_from_db()
    assert both.allowed_processes == ["kea-dhcp4"]
    assert only.allowed_processes == []
