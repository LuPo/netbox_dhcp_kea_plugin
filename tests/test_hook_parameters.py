"""What a hook library needs in its entry before Kea loads it.

Kea refuses a configuration when one of its hook libraries does not load. Two
libraries need a ``parameters`` map, even an empty one: the plugin gives them
one. Four need a parameter the plugin cannot make up: it names the hook that
lacks it among a server's configuration problems, among a D2 daemon's errors
and on the hook's own page.

The last class asks Kea itself, and is skipped unless Kea is installed: see
``tests/kea``.
"""

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from netbox_dhcp_kea_plugin.models import D2Daemon, DHCPServer, Hook, HookGroup
from netbox_dhcp_kea_plugin.models.problems import ERROR
from tests.kea import dhcp4_refusal, installed_version, write_secret_files

pytestmark = pytest.mark.django_db

DDNS_TUNING = "libdhcp_ddns_tuning.so"
FLEX_ID = "libdhcp_flex_id.so"
FLEX_OPTION = "libdhcp_flex_option.so"
LEASE_CMDS = "libdhcp_lease_cmds.so"
LEASE_QUERY = "libdhcp_lease_query.so"
PING_CHECK = "libdhcp_ping_check.so"
RUN_SCRIPT = "libdhcp_run_script.so"

REQUESTERS = {"requesters": ["192.0.2.10"]}

# Library, the hook's parameters, the parameter the library lacks with them: on every Kea
LACKING = [
    (LEASE_QUERY, None, "requesters"),
    (LEASE_QUERY, {}, "requesters"),
    (LEASE_QUERY, {"requesters": []}, "requesters"),
    (LEASE_QUERY, {"requesters": "192.0.2.10"}, "requesters"),
    (FLEX_OPTION, None, "options"),
    (FLEX_OPTION, {"options": "none"}, "options"),
    (FLEX_OPTION, {"options": {}}, "options"),
    (RUN_SCRIPT, None, "name"),
    (RUN_SCRIPT, {"name": ""}, "name"),
    (RUN_SCRIPT, {"name": 5}, "name"),
    (FLEX_ID, {"identifier-expression": 5}, "identifier-expression"),
    (FLEX_ID, {"identifier-expression": None}, "identifier-expression"),
]
# The same, where Kea 3.2 and later load the library without the parameter
LACKING_BEFORE_3_2 = [
    (FLEX_ID, None, "identifier-expression"),
    (FLEX_ID, {}, "identifier-expression"),
]
# Library and parameters Kea loads it with. The last one takes none.
COMPLETE = [
    (LEASE_QUERY, REQUESTERS),
    (FLEX_OPTION, {"options": []}),
    (FLEX_ID, {"identifier-expression": ""}),
    (LEASE_CMDS, None),
]
# Kea loads Run Script only when the file is there too, which NetBox cannot know
SCRIPT = {"name": "/usr/share/kea/scripts/notify.sh"}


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


def problems_of(server, hook):
    return [problem for problem in server.config_problems() if problem.obj == hook]


def on_kea(server, version):
    server.kea_version = version
    server.save()
    return server


@pytest.fixture
def logged_in(client):
    client.force_login(get_user_model().objects.create_superuser(username="hook-pages", password="x"))
    return client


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


class TestWhatALibraryNeeds:
    @pytest.mark.parametrize(("library", "parameters", "parameter"), [*LACKING, *LACKING_BEFORE_3_2])
    def test_a_hook_without_it_is_told_which_parameter(self, library, parameters, parameter):
        problem = standard(library, parameters).load_problem("3.0")

        assert f"does not load {library} without the parameter {parameter}," in problem

    @pytest.mark.parametrize(("library", "parameters", "parameter"), LACKING)
    def test_what_every_kea_refuses_is_a_problem_on_kea_3_2_too(self, library, parameters, parameter):
        problem = standard(library, parameters).load_problem("3.2")

        assert problem.startswith(f"Kea does not load {library} without the parameter {parameter},")

    @pytest.mark.parametrize(("library", "parameters"), [*COMPLETE, (RUN_SCRIPT, SCRIPT)])
    def test_a_hook_with_it_has_no_problem(self, library, parameters):
        assert standard(library, parameters).load_problem("3.0") is None

    @pytest.mark.parametrize("parameters", [["a", "b"], "a string", 42])
    def test_parameters_that_are_not_a_map_lack_it_too(self, parameters):
        """A row from before the plugin refused such parameters."""
        problem = standard(LEASE_QUERY, parameters).load_problem("3.0")

        assert "without the parameter requesters," in problem

    @pytest.mark.parametrize(("library", "parameters", "parameter"), LACKING_BEFORE_3_2)
    @pytest.mark.parametrize("version", ["3.0", "3.0.5"])
    def test_flex_id_needs_its_expression_before_kea_3_2(self, library, parameters, parameter, version):
        assert standard(library, parameters).load_problem(version)

    @pytest.mark.parametrize(("library", "parameters", "parameter"), LACKING_BEFORE_3_2)
    @pytest.mark.parametrize("version", ["3.2", "3.2.1", "3.4"])
    def test_flex_id_needs_no_expression_from_kea_3_2_on(self, library, parameters, parameter, version):
        assert standard(library, parameters).load_problem(version) is None

    def test_without_a_version_it_says_which_kea_needs_the_parameter(self):
        assert standard(FLEX_ID).load_problem().startswith("Kea before 3.2 does not load")

    def test_what_every_kea_needs_names_no_version(self):
        assert standard(LEASE_QUERY).load_problem().startswith("Kea does not load")
        assert standard(FLEX_ID, {"identifier-expression": 5}).load_problem().startswith("Kea does not load")

    def test_a_custom_hook_that_gives_the_library_as_a_path_is_checked_too(self):
        hook = custom("own lease query", "/opt/kea/hooks/libdhcp_lease_query.so")

        assert "without the parameter requesters," in hook.load_problem("3.0")


class TestAServersProblems:
    def test_a_hook_that_lacks_its_parameter_is_an_error_on_the_hook(self, dhcp_server):
        hook = standard(LEASE_QUERY)
        group_of(hook).servers.add(dhcp_server)

        [problem] = problems_of(dhcp_server, hook)

        assert problem.severity == ERROR
        assert "does not load libdhcp_lease_query.so without the parameter requesters," in problem.message

    def test_rendering_finds_it(self, dhcp_server):
        """The KEA Configuration tab shows what rendering finds."""
        hook = standard(LEASE_QUERY)
        group_of(hook).servers.add(dhcp_server)
        problems = []

        dhcp_server.to_kea_dict(problems)

        assert [problem.obj for problem in problems] == [hook]

    def test_the_kea_configuration_tab_lists_it_with_a_link_to_the_hook(self, logged_in, dhcp_server):
        hook = standard(LEASE_QUERY)
        group_of(hook).servers.add(dhcp_server)
        url = reverse("plugins:netbox_dhcp_kea_plugin:dhcpserver_kea_config", kwargs={"pk": dhcp_server.pk})

        page = logged_in.get(url).content.decode()

        assert f'<a href="{hook.get_absolute_url()}">Lease Query</a>:' in page
        assert "does not load libdhcp_lease_query.so without the parameter requesters," in page

    def test_a_hook_that_has_it_is_none(self, dhcp_server):
        hook = standard(LEASE_QUERY, REQUESTERS)
        group_of(hook).servers.add(dhcp_server)

        assert problems_of(dhcp_server, hook) == []

    def test_a_hook_of_another_process_is_not_given_to_kea_and_not_named(self, dhcp_server):
        hook = custom("lease query for v6", LEASE_QUERY, process="kea-dhcp6")
        group_of(hook).servers.add(dhcp_server)

        assert "hooks-libraries" not in dhcp_server.to_kea_dict()["Dhcp4"]
        assert problems_of(dhcp_server, hook) == []

    def test_a_hook_another_one_stands_in_for_is_not_named(self, dhcp_server):
        """Kea is given a library once: the hook of the first group that has it."""
        given = custom("own lease query", LEASE_QUERY, REQUESTERS)
        left_out = standard(LEASE_QUERY)
        group_of(given, name="1-first").servers.add(dhcp_server)
        group_of(left_out, name="2-second").servers.add(dhcp_server)

        assert dhcp_server.to_kea_dict()["Dhcp4"]["hooks-libraries"] == [given.to_kea_dict()]
        assert problems_of(dhcp_server, left_out) == []

    def test_the_hook_that_stands_in_is_named_when_it_lacks_the_parameter(self, dhcp_server):
        given = custom("own lease query", LEASE_QUERY)
        left_out = standard(LEASE_QUERY, REQUESTERS)
        group_of(given, name="1-first").servers.add(dhcp_server)
        group_of(left_out, name="2-second").servers.add(dhcp_server)

        assert len(problems_of(dhcp_server, given)) == 1

    def test_flex_id_is_named_for_a_server_on_kea_3_0(self, dhcp_server):
        hook = standard(FLEX_ID)
        group_of(hook).servers.add(dhcp_server)

        assert len(problems_of(on_kea(dhcp_server, "3.0"), hook)) == 1

    def test_flex_id_is_not_named_for_a_server_on_kea_3_2(self, dhcp_server):
        hook = standard(FLEX_ID)
        group_of(hook).servers.add(dhcp_server)

        assert problems_of(on_kea(dhcp_server, "3.2"), hook) == []

    def test_a_member_of_an_ha_relationship_is_checked_for_the_kea_it_runs(self, ha_pair):
        """Its own version, or the relationship's while it has none."""
        relationship, primary, standby = ha_pair
        relationship.kea_version = "3.2"
        relationship.save()
        DHCPServer.objects.filter(pk=standby.pk).update(kea_version="3.0")
        hook = standard(FLEX_ID)
        group_of(hook).servers.add(primary, standby)

        assert problems_of(DHCPServer.objects.get(pk=primary.pk), hook) == []
        assert len(problems_of(DHCPServer.objects.get(pk=standby.pk), hook)) == 1


class TestAD2DaemonsErrors:
    """No library kea-dhcp-ddns loads is known to need a parameter, so a custom hook stands for one."""

    NAMED = "Hook own script: Kea does not load libdhcp_run_script.so without the parameter name,"

    @pytest.fixture
    def daemon(self):
        return D2Daemon.objects.create(name="d2-hooks", listener_mode="local", port=53001)

    def test_a_hook_that_lacks_its_parameter_is_named(self, daemon):
        group_of(custom("own script", RUN_SCRIPT, process="kea-dhcp-ddns")).d2_daemons.add(daemon)

        assert [error for error in daemon.configuration_errors() if error.startswith(self.NAMED)]

    def test_a_server_that_uses_the_daemon_lists_it_on_the_daemon(self, daemon, dhcp_server):
        group_of(custom("own script", RUN_SCRIPT, process="kea-dhcp-ddns")).d2_daemons.add(daemon)
        dhcp_server.d2_daemon = daemon
        dhcp_server.save()

        messages = [problem.message for problem in dhcp_server.config_problems() if problem.obj == daemon]

        assert [message for message in messages if message.startswith(self.NAMED)]

    def test_a_hook_that_has_it_is_not(self, daemon):
        before = daemon.configuration_errors()
        group_of(custom("own script", RUN_SCRIPT, SCRIPT, process="kea-dhcp-ddns")).d2_daemons.add(daemon)

        assert daemon.configuration_errors() == before

    def test_a_hook_of_another_process_is_not_named(self, daemon):
        before = daemon.configuration_errors()
        group_of(standard(LEASE_QUERY)).d2_daemons.add(daemon)

        assert daemon.configuration_errors() == before

    def test_a_daemon_that_is_not_saved_yet_has_no_hooks_to_name(self):
        daemon = D2Daemon(name="d2-new", listener_mode="local", port=53001)

        assert not [error for error in daemon.configuration_errors() if error.startswith("Hook ")]


class TestTheHooksPage:
    @pytest.fixture
    def page_of(self, logged_in):
        def page_of(hook):
            return logged_in.get(hook.get_absolute_url()).content.decode()

        return page_of

    def test_it_says_which_parameter_the_library_lacks(self, page_of):
        page = page_of(standard(LEASE_QUERY))

        assert "Kea does not load libdhcp_lease_query.so without the parameter requesters," in page

    def test_it_says_which_kea_needs_the_parameter(self, page_of):
        assert "Kea before 3.2 does not load libdhcp_flex_id.so" in page_of(standard(FLEX_ID))

    def test_it_says_nothing_when_the_library_has_its_parameter(self, page_of):
        assert "does not load" not in page_of(standard(LEASE_QUERY, REQUESTERS))

    def test_the_note_has_a_row_of_its_own_above_the_panels(self, page_of):
        """Across both columns, not in the left one."""
        page = page_of(standard(LEASE_QUERY))

        rows = page.split('<div class="row">')
        note = next(index for index, row in enumerate(rows) if "does not load" in row)
        assert 'class="card' not in "".join(rows[: note + 1])
        assert 'class="card' in "".join(rows[note + 1 :])


def first_error(refusal):
    """The first error Kea logs for a library it does not load: the library's own reason."""
    return next(line for line in refusal.splitlines() if " ERROR " in line)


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

    @pytest.mark.parametrize(("library", "parameters", "parameter"), [*LACKING, *LACKING_BEFORE_3_2])
    def test_kea_refuses_the_hooks_the_plugin_names_and_for_that_parameter(
        self, server, library, parameters, parameter, tmp_path
    ):
        """Flex ID without its expression is refused by Kea 3.0, and loaded by Kea 3.2, where it is not named."""
        hook = standard(library, parameters)
        group_of(hook).servers.add(server)

        refusal = dhcp4_refusal(server.to_kea_dict(), tmp_path)

        named = bool(problems_of(server, hook))
        assert named == (refusal is not None), refusal
        if refusal:
            assert parameter in first_error(refusal)

    @pytest.mark.parametrize(("library", "parameters"), COMPLETE)
    def test_kea_loads_the_hooks_the_plugin_does_not_name(self, server, library, parameters, tmp_path):
        hook = standard(library, parameters)
        group_of(hook).servers.add(server)

        refusal = dhcp4_refusal(server.to_kea_dict(), tmp_path)

        assert problems_of(server, hook) == []
        assert refusal is None, refusal
