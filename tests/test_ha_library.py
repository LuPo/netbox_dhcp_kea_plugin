"""``libdhcp_ha.so`` comes from the HA relationship, never from a hook group.

The plugin gives Kea the library for a member of an HA relationship, with the
relationship's parameters. Kea refuses the library without them, so the hook
catalogue has no hook for it, a hook can't name it, and a hook saved before
that rule is left out of the configuration.

The last class asks Kea itself, and is skipped unless Kea is installed: see
``tests/kea``.
"""

import functools
import importlib

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db.migrations.loader import MigrationLoader
from django.urls import reverse
from extras.models import Tag, TaggedItem

from netbox_dhcp_kea_plugin.forms import HookForm
from netbox_dhcp_kea_plugin.models import D2Daemon, DHCPServer, Hook, HookGroup
from netbox_dhcp_kea_plugin.models.problems import WARNING
from tests.kea import dhcp4_refusal, write_secret_files

pytestmark = pytest.mark.django_db

HA = "libdhcp_ha.so"
LEASE_CMDS = "libdhcp_lease_cmds.so"
# As a file name, as a custom hook may give it, and with the space around it that Kea takes off
NAMES = [HA, "/opt/kea/hooks/libdhcp_ha.so", "libdhcp_ha.so ", " libdhcp_ha.so", "libdhcp_ha.so\t"]

MIGRATION = importlib.import_module("netbox_dhcp_kea_plugin.migrations.0032_drop_ha_hook")


def from_before(library=HA, name="old HA hook"):
    """A hook that names the library, saved before the plugin refused it."""
    return Hook.objects.create(name=name, library_name=library, allowed_processes=["kea-dhcp4"])


def group_of(*hooks, name="hooks", library_path=""):
    group = HookGroup.objects.create(name=name, library_path=library_path)
    group.hooks.set(hooks)
    return group


def libraries_of(server):
    return [entry["library"] for entry in server.to_kea_dict()["Dhcp4"].get("hooks-libraries", [])]


def problems_of(server, hook):
    return [problem for problem in server.config_problems() if problem.obj == hook]


@functools.cache
def models_of_a_migration():
    """The models a migration is given: a hook deleted through these keeps its tags."""
    return MigrationLoader(None).project_state().apps


def catalogue_hook(library=HA):
    """The catalogue's hook for the library, as it was before the migration."""
    return Hook.objects.create(
        name="High Availability",
        library_name=library,
        allowed_processes=["kea-dhcp4", "kea-dhcp6"],
        is_standard=True,
    )


@pytest.fixture
def logged_in(client):
    client.force_login(get_user_model().objects.create_superuser(username="ha-library", password="x"))
    return client


class TestTheCatalogue:
    def test_it_has_no_hook_for_the_library(self):
        assert not Hook.objects.filter(library_name=HA).exists()


class TestAHookCannotNameIt:
    @pytest.mark.parametrize("library", NAMES)
    def test_saving_one_is_refused_on_the_library(self, library):
        hook = Hook(name="own HA hook", library_name=library, allowed_processes=["kea-dhcp4"])

        with pytest.raises(ValidationError) as refused:
            hook.full_clean()

        assert list(refused.value.message_dict) == ["library_name"]
        assert "HA relationship" in refused.value.message_dict["library_name"][0]

    def test_the_api_refuses_one(self, api_client):
        response = api_client.post(
            "/api/plugins/netbox_dhcp_kea_plugin/hooks/",
            {"name": "own HA hook", "library_name": HA, "allowed_processes": ["kea-dhcp4"]},
            format="json",
        )

        assert response.status_code == 400
        assert list(response.json()) == ["library_name"]
        assert not Hook.objects.filter(name="own HA hook").exists()

    def test_the_api_refuses_renaming_a_hook_to_it(self, api_client):
        hook = Hook.objects.create(name="own hook", library_name="libown.so", allowed_processes=["kea-dhcp4"])

        response = api_client.patch(
            f"/api/plugins/netbox_dhcp_kea_plugin/hooks/{hook.pk}/",
            {"library_name": HA},
            format="json",
        )

        assert response.status_code == 400
        assert list(response.json()) == ["library_name"]
        hook.refresh_from_db()
        assert hook.library_name == "libown.so"

    def test_the_form_refuses_one(self):
        form = HookForm(
            data={"name": "own HA hook", "library_name": HA, "allowed_processes": ["kea-dhcp4"], "parameters": ""}
        )

        assert not form.is_valid()
        assert list(form.errors) == ["library_name"]

    def test_a_library_with_a_name_that_only_starts_like_it_is_taken(self):
        Hook(name="own hook", library_name="libdhcp_ha.so.1", allowed_processes=["kea-dhcp4"]).full_clean()


class TestAHookFromBeforeTheRule:
    @pytest.mark.parametrize("library", NAMES)
    def test_a_server_outside_an_ha_relationship_is_not_given_the_library(self, dhcp_server, library):
        group_of(from_before(library)).servers.add(dhcp_server)

        assert libraries_of(dhcp_server) == []

    def test_the_other_hooks_of_its_group_are_given(self, dhcp_server):
        lease_cmds = Hook.objects.get(library_name=LEASE_CMDS)
        group_of(from_before(), lease_cmds).servers.add(dhcp_server)

        assert libraries_of(dhcp_server) == [LEASE_CMDS]

    def test_the_servers_problems_say_it_is_left_out(self, dhcp_server):
        hook = from_before()
        group_of(hook).servers.add(dhcp_server)

        [problem] = problems_of(dhcp_server, hook)

        assert problem.severity == WARNING
        assert "left out" in problem.message
        assert "HA relationship" in problem.message

    def test_the_kea_configuration_tab_says_so_with_a_link_to_the_hook(self, logged_in, dhcp_server):
        hook = from_before()
        group_of(hook).servers.add(dhcp_server)
        url = reverse("plugins:netbox_dhcp_kea_plugin:dhcpserver_kea_config", kwargs={"pk": dhcp_server.pk})

        page = logged_in.get(url).content.decode()

        assert f'<a href="{hook.get_absolute_url()}">old HA hook</a>:' in page
        assert "The hook is left out" in page

    def test_it_is_said_once_for_a_hook_in_two_groups_of_the_server(self, dhcp_server):
        hook = from_before()
        group_of(hook, name="1-first").servers.add(dhcp_server)
        group_of(hook, name="2-second").servers.add(dhcp_server)

        assert len(problems_of(dhcp_server, hook)) == 1

    @pytest.mark.parametrize("library", NAMES)
    def test_a_member_gets_the_library_once_with_the_relationships_parameters(self, ha_pair, library):
        _relationship, primary, _standby = ha_pair
        hook = from_before(library)
        group_of(hook).servers.add(primary)
        primary = DHCPServer.objects.get(pk=primary.pk)

        entries = [entry for entry in primary.to_kea_dict()["Dhcp4"]["hooks-libraries"] if HA in entry["library"]]

        assert [entry["library"] for entry in entries] == [HA]
        assert list(entries[0]["parameters"]) == ["high-availability"]
        assert len(problems_of(primary, hook)) == 1

    def test_it_does_not_decide_the_directory_of_a_members_library(self, ha_pair):
        """The directory all the server's groups share, else Kea's own: these two differ."""
        _relationship, primary, _standby = ha_pair
        group_of(from_before(), name="1-first", library_path="/opt/kea/hooks").servers.add(primary)
        group_of(name="2-second", library_path="/usr/lib/kea/hooks").servers.add(primary)
        primary = DHCPServer.objects.get(pk=primary.pk)

        assert libraries_of(primary) == [LEASE_CMDS, HA]


class TestAD2Daemon:
    def test_it_is_not_given_the_library_either(self):
        daemon = D2Daemon.objects.create(name="d2-hooks", listener_mode="local", port=53001)
        hook = Hook.objects.create(name="old HA hook", library_name=HA, allowed_processes=["kea-dhcp-ddns"])
        other = Hook.objects.create(name="own hook", library_name="libown.so", allowed_processes=["kea-dhcp-ddns"])
        group_of(hook, other).d2_daemons.add(daemon)

        assert [entry["library"] for entry in daemon.get_hooks_libraries()] == ["libown.so"]


class TestTheMigration:
    """0032 on a catalogue that still has the hook, as an upgrade finds it."""

    @staticmethod
    def migrate():
        MIGRATION.drop_ha_hook(models_of_a_migration(), None)

    @pytest.mark.parametrize("library", NAMES)
    def test_the_catalogues_hook_goes_however_its_library_is_written(self, library):
        hook = catalogue_hook(library)

        self.migrate()

        assert not Hook.objects.filter(pk=hook.pk).exists()

    def test_it_goes_from_its_hook_groups_and_the_other_hooks_stay_in_them(self):
        lease_cmds = Hook.objects.get(library_name=LEASE_CMDS)
        group = group_of(catalogue_hook(), lease_cmds)

        self.migrate()

        assert list(group.hooks.all()) == [lease_cmds]

    def test_its_tags_go_with_it(self):
        tag = Tag.objects.create(name="ha", slug="ha")
        catalogue_hook().tags.add(tag)

        self.migrate()

        assert not TaggedItem.objects.filter(tag=tag).exists()

    def test_a_custom_hook_that_names_the_library_stays(self):
        catalogue_hook()
        custom = from_before()

        self.migrate()

        assert Hook.objects.filter(pk=custom.pk).exists()

    def test_the_rest_of_the_catalogue_stays(self):
        others = set(Hook.objects.filter(is_standard=True).values_list("library_name", flat=True))
        catalogue_hook()

        self.migrate()

        assert set(Hook.objects.filter(is_standard=True).values_list("library_name", flat=True)) == others

    @pytest.mark.parametrize("library", ["libdhcp_ha.so.1", "notlibdhcp_ha.so"])
    def test_a_library_with_a_name_that_only_looks_like_it_stays(self, library):
        hook = catalogue_hook(library)

        self.migrate()

        assert Hook.objects.filter(pk=hook.pk).exists()

    def test_it_runs_where_the_hook_is_already_gone(self):
        self.migrate()

        assert not Hook.objects.filter(library_name=HA).exists()


@pytest.mark.kea
class TestKeaReadsIt:
    """Skipped unless Kea is installed: see ``tests/kea``."""

    def test_a_server_outside_an_ha_relationship_with_such_a_hook(self, dhcp_server, tmp_path, monkeypatch, settings):
        plugin_settings = settings.PLUGINS_CONFIG["netbox_dhcp_kea_plugin"]
        monkeypatch.setitem(plugin_settings, "kea_secret_dir", str(tmp_path / "secrets"))
        lease_cmds = Hook.objects.get(library_name=LEASE_CMDS)
        group_of(from_before(), lease_cmds).servers.add(dhcp_server)
        write_secret_files(dhcp_server.secret_files())

        refusal = dhcp4_refusal(dhcp_server.to_kea_dict(), tmp_path)

        assert refusal is None, refusal
