"""What a hook library needs in its entry before Kea loads it.

Kea refuses a configuration when one of its hook libraries does not load. Two
libraries need a ``parameters`` map, even an empty one: the plugin gives them
one.

The last class asks Kea itself, and is skipped unless Kea is installed: see
``tests/kea``.
"""

import pytest

from netbox_dhcp_kea_plugin.models import Hook, HookGroup
from tests.kea import dhcp4_refusal, installed_version, write_secret_files

pytestmark = pytest.mark.django_db

DDNS_TUNING = "libdhcp_ddns_tuning.so"
LEASE_CMDS = "libdhcp_lease_cmds.so"
PING_CHECK = "libdhcp_ping_check.so"


def standard(library, parameters=None):
    """The catalogue's hook for a library, with these parameters, saved as they are."""
    hook = Hook.objects.get(library_name=library, is_standard=True)
    hook.parameters = parameters
    hook.save()
    return hook


def custom(name, library, parameters=None, process="kea-dhcp4"):
    return Hook.objects.create(name=name, library_name=library, allowed_processes=[process], parameters=parameters)


def group_of(*hooks, name="hooks"):
    group = HookGroup.objects.create(name=name)
    group.hooks.set(hooks)
    return group


def on_kea(server, version):
    server.kea_version = version
    server.save()
    return server


class TestTheEntryKeaIsGiven:
    @pytest.mark.parametrize("library", [DDNS_TUNING, PING_CHECK])
    @pytest.mark.parametrize("parameters", [None, {}])
    def test_a_library_that_needs_a_parameters_map_gets_an_empty_one(self, library, parameters):
        assert standard(library, parameters).to_kea_dict() == {"library": library, "parameters": {}}

    def test_its_own_parameters_are_kept(self):
        hook = standard(PING_CHECK, {"min-ping-requests": 2})

        assert hook.to_kea_dict() == {"library": PING_CHECK, "parameters": {"min-ping-requests": 2}}

    def test_another_library_gets_no_parameters_when_it_has_none(self):
        assert standard(LEASE_CMDS).to_kea_dict() == {"library": LEASE_CMDS}

    def test_a_custom_hook_that_gives_the_library_as_a_path_gets_the_map_too(self):
        hook = custom("own ping check", "/opt/kea/hooks/libdhcp_ping_check.so")

        assert hook.to_kea_dict() == {"library": "/opt/kea/hooks/libdhcp_ping_check.so", "parameters": {}}

    def test_a_servers_configuration_has_the_map(self, dhcp_server):
        group_of(standard(DDNS_TUNING)).servers.add(dhcp_server)

        libraries = dhcp_server.to_kea_dict()["Dhcp4"]["hooks-libraries"]

        assert libraries == [{"library": DDNS_TUNING, "parameters": {}}]


@pytest.mark.kea
class TestKeaAgrees:
    """Skipped unless Kea is installed: see ``tests/kea``."""

    @pytest.fixture
    def server(self, dhcp_server, tmp_path, monkeypatch, settings):
        plugin_settings = settings.PLUGINS_CONFIG["netbox_dhcp_kea_plugin"]
        monkeypatch.setitem(plugin_settings, "kea_secret_dir", str(tmp_path / "secrets"))
        on_kea(dhcp_server, installed_version())
        write_secret_files(dhcp_server.secret_files())
        return dhcp_server

    @pytest.mark.parametrize("library", [DDNS_TUNING, PING_CHECK])
    def test_kea_loads_a_library_that_needs_a_parameters_map(self, server, library, tmp_path):
        group_of(standard(library)).servers.add(server)

        refusal = dhcp4_refusal(server.to_kea_dict(), tmp_path)

        assert refusal is None, refusal
