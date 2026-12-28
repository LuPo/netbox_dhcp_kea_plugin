"""One owner for each setting the members of an HA relationship share (#150).

Lease handling, the reservation modes, the DDNS queue size and the DDNS user context
come from the primary, as its subnets, client classes and global options do. The D2
daemon, DDNS updates and the DDNS policy come from the relationship. What a member has
stored of them itself stays, unused, and counts again when it leaves.
"""

from decimal import Decimal

import pytest
from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.urls import reverse

from netbox_dhcp_kea_plugin.forms import DHCPServerForm
from netbox_dhcp_kea_plugin.models import D2Daemon, DDNSPolicy, DHCPHARelationship, DHCPServer
from netbox_dhcp_kea_plugin.models.problems import WARNING
from netbox_dhcp_kea_plugin.models.servers import PRIMARY_SETTINGS, RELATIONSHIP_SETTINGS
from tests.kea import dhcp4_refusal, write_secret_files
from tests.test_dhcpserver_form import _form_data

pytestmark = pytest.mark.django_db

PRIMARY_VALUES = {
    "valid_lifetime": 7200,
    "max_valid_lifetime": 14400,
    "min_valid_lifetime": 900,
    "allocator": "flq",
    "adaptive_lease_time_threshold": Decimal("0.80"),
    "renew_timer": 1800,
    "rebind_timer": 3600,
    "decline_probation_period": 600,
    "reservations_global": True,
    "reservations_in_subnet": False,
    "reservations_out_of_pool": False,
    "ddns_max_queue_size": 2048,
    "ddns_user_context": {"site": "a"},
}
# Every one differs from the primary's
STANDBY_VALUES = {
    "valid_lifetime": 3600,
    "max_valid_lifetime": 3600,
    "min_valid_lifetime": 300,
    "allocator": "random",
    "adaptive_lease_time_threshold": None,
    "renew_timer": 600,
    "rebind_timer": 1200,
    "decline_probation_period": 60,
    "reservations_global": False,
    "reservations_in_subnet": True,
    "reservations_out_of_pool": True,
    "ddns_max_queue_size": 16,
    "ddns_user_context": {"site": "b"},
}
RENDERED_FROM_PRIMARY = {
    "valid-lifetime": 7200,
    "max-valid-lifetime": 14400,
    "min-valid-lifetime": 900,
    "allocator": "flq",
    "adaptive-lease-time-threshold": 0.8,
    "renew-timer": 1800,
    "rebind-timer": 3600,
    "decline-probation-period": 600,
    "reservations-global": True,
    "reservations-in-subnet": False,
    "reservations-out-of-pool": False,
    "max-queue-size": 2048,
    "user-context": {"site": "a"},
}
RENDERED_FROM_STANDBY = {
    "valid-lifetime": 3600,
    "max-valid-lifetime": 3600,
    "min-valid-lifetime": 300,
    "allocator": "random",
    "adaptive-lease-time-threshold": None,
    "renew-timer": 600,
    "rebind-timer": 1200,
    "decline-probation-period": 60,
    "reservations-global": False,
    "reservations-in-subnet": True,
    "reservations-out-of-pool": True,
    "max-queue-size": 16,
    "user-context": {"site": "b"},
}
# What a standby may not change, with a value none of the two has
OTHER_VALUES = {
    "valid_lifetime": 3000,
    "max_valid_lifetime": 20000,
    "min_valid_lifetime": 200,
    "allocator": "iterative",
    "adaptive_lease_time_threshold": Decimal("0.50"),
    "renew_timer": 500,
    "rebind_timer": 1100,
    "decline_probation_period": 30,
    "reservations_global": True,
    "reservations_in_subnet": False,
    "reservations_out_of_pool": False,
    "ddns_max_queue_size": 99,
    "ddns_user_context": {"site": "c"},
}


def fresh(server):
    return DHCPServer.objects.get(pk=server.pk)


def stored(server):
    """What the server has stored itself of the settings its primary sets."""
    row = fresh(server)
    return {name: getattr(row, name) for name in PRIMARY_SETTINGS}


def rendered(server):
    """What a server's configuration has of the settings the members share."""
    dhcp4 = fresh(server).to_kea_dict()["Dhcp4"]
    ddns = dhcp4.get("dhcp-ddns") or {}
    found = {key: dhcp4.get(key) for key in RENDERED_FROM_PRIMARY if key not in ("max-queue-size", "user-context")}
    return {**found, "max-queue-size": ddns.get("max-queue-size"), "user-context": ddns.get("user-context")}


def problems(instance):
    with pytest.raises(ValidationError) as exc:
        instance.full_clean()
    return exc.value.message_dict


def new_member(relationship, service_template, **fields):
    """A server about to be added to the relationship as a backup, not saved yet."""
    from ipam.models import IPAddress

    return DHCPServer(
        name="site-ha-added",
        ip_address=IPAddress.objects.create(address="192.168.1.200/24"),
        service_template=service_template,
        ha_relationship=relationship,
        ha_role="backup",
        ha_address="192.0.2.10",
        ha_port=8080,
        **fields,
    )


@pytest.fixture
def daemon():
    from ipam.models import IPAddress

    return D2Daemon.objects.create(
        name="d2-shared", listener_mode="remote", ip_address=IPAddress.objects.create(address="10.0.1.50/24")
    )


@pytest.fixture
def other_daemon():
    from ipam.models import IPAddress

    return D2Daemon.objects.create(
        name="d2-own", listener_mode="remote", ip_address=IPAddress.objects.create(address="10.0.1.51/24")
    )


@pytest.fixture
def pair(ha_pair_factory, daemon):
    """A pair on Kea 3.2 whose relationship has a D2 daemon: (relationship, primary, standby).

    The two members have stored different values for everything the primary sets.
    """
    relationship, primary, standby = ha_pair_factory("site-ha")
    relationship.kea_version = "3.2"
    relationship.d2_daemon = daemon
    relationship.save()
    primary = fresh(primary)
    for name, value in PRIMARY_VALUES.items():
        setattr(primary, name, value)
    primary.full_clean()
    primary.save()
    # A standby can't be given them any more, so they are stored as an upgrade leaves them
    DHCPServer.objects.filter(pk=standby.pk).update(**STANDBY_VALUES)
    return relationship, fresh(primary), fresh(standby)


@pytest.fixture
def without_a_primary(dhcp_server_factory):
    """Two standbys of a relationship that has no primary, each with its own values."""
    relationship = DHCPHARelationship.objects.create(name="no-primary", mode="hot-standby", kea_version="3.2")
    members = []
    for index, values in enumerate((PRIMARY_VALUES, STANDBY_VALUES)):
        member = dhcp_server_factory(
            name=f"lone-{index}", ha_relationship=relationship, ha_role="standby", ha_address=f"192.0.2.{index + 1}"
        )
        DHCPServer.objects.filter(pk=member.pk).update(**values)
        members.append(fresh(member))
    return relationship, *members


class TestOwners:
    def test_a_standby_takes_them_from_the_primary(self, pair):
        relationship, primary, standby = pair

        assert {name: standby.setting_in_effect(name) for name in PRIMARY_SETTINGS} == PRIMARY_VALUES
        assert set(standby.settings_set_elsewhere()) == {*PRIMARY_SETTINGS, *RELATIONSHIP_SETTINGS}
        assert standby.setting_owner("valid_lifetime") == primary
        assert standby.setting_owner("d2_daemon") == relationship

    def test_the_primary_sets_its_own_but_not_the_relationships(self, pair):
        relationship, primary, _standby = pair

        assert set(primary.settings_set_elsewhere()) == set(RELATIONSHIP_SETTINGS)
        assert primary.setting_owner("valid_lifetime") is primary
        assert primary.setting_owner("ddns_policy") == relationship

    def test_a_server_outside_ha_sets_everything(self, dhcp_server):
        assert dhcp_server.settings_set_elsewhere() == {}
        assert dhcp_server.setting_owner("d2_daemon") is dhcp_server

    def test_without_a_primary_each_member_sets_its_lease_handling(self, without_a_primary):
        _relationship, first, second = without_a_primary

        assert set(first.settings_set_elsewhere()) == set(RELATIONSHIP_SETTINGS)
        assert second.setting_in_effect("valid_lifetime") == 3600

    def test_something_else_is_the_servers_own(self, pair):
        _relationship, _primary, standby = pair

        assert standby.setting_owner("ha_port") is standby


class TestRendering:
    def test_a_standby_renders_what_the_primary_sets(self, pair):
        _relationship, primary, standby = pair

        assert rendered(primary) == RENDERED_FROM_PRIMARY
        assert rendered(standby) == RENDERED_FROM_PRIMARY

    def test_without_a_primary_each_member_renders_its_own(self, without_a_primary, daemon):
        relationship, first, second = without_a_primary
        relationship.d2_daemon = daemon
        relationship.save()

        assert rendered(first) == RENDERED_FROM_PRIMARY
        assert rendered(second) == RENDERED_FROM_STANDBY

    def test_a_standby_keeps_what_it_has_stored(self, pair):
        _relationship, _primary, standby = pair

        assert stored(standby) == STANDBY_VALUES

    def test_a_member_that_leaves_gets_its_stored_values_back(self, pair, daemon):
        _relationship, _primary, standby = pair
        standby.ha_relationship = None
        standby.ha_role = ""
        standby.d2_daemon = daemon
        standby.full_clean()
        standby.save()

        assert rendered(standby) == RENDERED_FROM_STANDBY

    def test_an_older_member_gets_no_threshold_from_the_primary(self, pair):
        """A version that changed under the primary's threshold: the key is left out for the member that refuses it."""
        _relationship, primary, standby = pair
        DHCPServer.objects.filter(pk=standby.pk).update(kea_version="3.0")

        assert rendered(primary)["adaptive-lease-time-threshold"] == 0.8
        assert rendered(standby)["adaptive-lease-time-threshold"] is None
        assert rendered(standby)["allocator"] == "flq"


@pytest.mark.kea
class TestKeaReadsIt:
    """Skipped unless Kea is installed: see ``tests/kea``."""

    def test_a_member_on_an_older_kea_with_what_its_primary_sets(self, pair, tmp_path, monkeypatch, settings):
        """Kea 3.0 refuses a threshold, so there this is also the check that the member gets none."""
        _relationship, _primary, standby = pair
        plugin_settings = settings.PLUGINS_CONFIG["netbox_dhcp_kea_plugin"]
        monkeypatch.setitem(plugin_settings, "kea_secret_dir", str(tmp_path / "secrets"))
        DHCPServer.objects.filter(pk=standby.pk).update(kea_version="3.0")
        standby = fresh(standby)
        write_secret_files(standby.secret_files())

        config = standby.to_kea_dict()

        assert config["Dhcp4"]["allocator"] == "flq"
        assert config["Dhcp4"]["dhcp-ddns"]["max-queue-size"] == 2048
        refusal = dhcp4_refusal(config, tmp_path)
        assert refusal is None, refusal


class TestRelationshipSettings:
    def test_a_members_own_d2_daemon_is_not_used(self, pair, other_daemon):
        relationship, primary, _standby = pair
        DHCPServer.objects.filter(pk=primary.pk).update(d2_daemon=other_daemon)
        DHCPHARelationship.objects.filter(pk=relationship.pk).update(d2_daemon=None)
        primary = fresh(primary)

        assert primary.effective_d2_daemon is None
        assert "dhcp-ddns" not in primary.to_kea_dict()["Dhcp4"]

    def test_a_members_own_policy_is_not_used(self, pair):
        _relationship, primary, _standby = pair
        own = DDNSPolicy.objects.create(name="own", ddns_qualifying_suffix="own.example.com")
        DHCPServer.objects.filter(pk=primary.pk).update(ddns_policy=own)
        primary = fresh(primary)

        assert primary.effective_ddns_policy is None
        assert "ddns-qualifying-suffix" not in primary.to_kea_dict()["Dhcp4"]

    def test_updates_are_switched_on_the_relationship(self, pair):
        relationship, primary, standby = pair
        DHCPServer.objects.filter(pk=standby.pk).update(ddns_enable_updates=True)
        relationship.ddns_enable_updates = False
        relationship.save()

        for member in (primary, standby):
            assert fresh(member).to_kea_dict()["Dhcp4"]["dhcp-ddns"]["enable-updates"] is False

    def test_a_server_outside_ha_uses_its_own(self, dhcp_server, other_daemon):
        dhcp_server.d2_daemon = other_daemon
        dhcp_server.save()

        assert dhcp_server.effective_d2_daemon == other_daemon

    def test_an_unused_d2_daemon_is_a_configuration_problem(self, pair, other_daemon):
        """As after an upgrade from a version that took the member's own: no updates are sent, and this says why."""
        relationship, primary, _standby = pair
        DHCPServer.objects.filter(pk=primary.pk).update(d2_daemon=other_daemon)
        DHCPHARelationship.objects.filter(pk=relationship.pk).update(d2_daemon=None)
        primary = fresh(primary)

        found = [problem for problem in primary.config_problems() if "d2-own" in problem.message]

        assert [problem.severity for problem in found] == [WARNING]
        assert "HA relationship 'site-ha'" in found[0].message
        assert found[0].obj == primary

    def test_an_unused_policy_is_a_configuration_problem(self, pair):
        _relationship, primary, _standby = pair
        own = DDNSPolicy.objects.create(name="policy-own")
        DHCPServer.objects.filter(pk=primary.pk).update(ddns_policy=own)

        found = [problem for problem in fresh(primary).config_problems() if "policy-own" in problem.message]

        assert [problem.severity for problem in found] == [WARNING]

    def test_a_relationship_that_sets_one_leaves_nothing_to_say(self, pair, other_daemon):
        _relationship, primary, _standby = pair
        DHCPServer.objects.filter(pk=primary.pk).update(d2_daemon=other_daemon)

        assert not [problem for problem in fresh(primary).config_problems() if "d2-own" in problem.message]

    def test_a_daemon_counts_the_members_of_its_relationships(self, pair, daemon, other_daemon, dhcp_server):
        """Not a member that has stored it, which sends its updates elsewhere or nowhere."""
        _relationship, primary, standby = pair
        DHCPServer.objects.filter(pk=primary.pk).update(d2_daemon=other_daemon)
        dhcp_server.d2_daemon = other_daemon
        dhcp_server.save()

        assert list(daemon.servers_using()) == [primary, standby]
        assert list(other_daemon.servers_using()) == [dhcp_server]

    def test_a_daemon_does_not_count_a_member_whose_relationship_sets_none(self, pair, other_daemon):
        relationship, primary, _standby = pair
        DHCPServer.objects.filter(pk=primary.pk).update(d2_daemon=other_daemon)
        DHCPHARelationship.objects.filter(pk=relationship.pk).update(d2_daemon=None)

        assert list(other_daemon.servers_using()) == []

    def test_a_policy_counts_the_members_of_its_relationships(self, pair, dhcp_server):
        """As a daemon does: not a member that has stored it, which takes its relationship's."""
        relationship, primary, standby = pair
        shared = DDNSPolicy.objects.create(name="policy-shared")
        own = DDNSPolicy.objects.create(name="policy-own")
        DHCPHARelationship.objects.filter(pk=relationship.pk).update(ddns_policy=shared)
        DHCPServer.objects.filter(pk=standby.pk).update(ddns_policy=own)
        dhcp_server.ddns_policy = own
        dhcp_server.save()

        assert list(shared.servers_using()) == [primary, standby]
        assert list(own.servers_using()) == [dhcp_server]

    def test_a_policys_pages_list_the_servers_that_use_it(self, pair, admin_client):
        relationship, _primary, standby = pair
        shared = DDNSPolicy.objects.create(name="policy-shared")
        own = DDNSPolicy.objects.create(name="policy-own")
        DHCPHARelationship.objects.filter(pk=relationship.pk).update(ddns_policy=shared)
        DHCPServer.objects.filter(pk=standby.pk).update(ddns_policy=own)

        def tab(policy):
            url = reverse("plugins:netbox_dhcp_kea_plugin:ddnspolicy_servers", args=[policy.pk])
            return admin_client.get(url)

        assert [server.name for server in tab(shared).context["table"].data] == ["site-ha-primary", "site-ha-standby"]
        assert list(tab(own).context["table"].data) == []
        listed = admin_client.get(reverse("plugins:netbox_dhcp_kea_plugin:ddnspolicy_list")).context["table"]
        counts = {row.record.name: row.get_cell_value("servers_count") for row in listed.rows}
        assert counts == {"policy-shared": 2, "policy-own": 0}

    def test_the_servers_page_says_it_too(self, pair, other_daemon, admin_client):
        relationship, primary, _standby = pair
        DHCPServer.objects.filter(pk=primary.pk).update(d2_daemon=other_daemon)
        DHCPHARelationship.objects.filter(pk=relationship.pk).update(d2_daemon=None)

        page = admin_client.get(primary.get_absolute_url()).text

        assert "d2-own" in page
        assert "sets none" in page


class TestChangesAreRefused:
    @pytest.mark.parametrize("name", PRIMARY_SETTINGS)
    def test_a_standby_cannot_change_what_its_primary_sets(self, pair, name):
        _relationship, _primary, standby = pair
        setattr(standby, name, OTHER_VALUES[name])

        found = problems(standby)

        assert list(found) == [name]
        assert "site-ha-primary" in found[name][0]

    @pytest.mark.parametrize("name", RELATIONSHIP_SETTINGS)
    def test_a_member_cannot_change_what_its_relationship_sets(self, pair, name, other_daemon):
        _relationship, primary, _standby = pair
        value = {
            "d2_daemon": other_daemon,
            "ddns_enable_updates": not primary.ddns_enable_updates,
            "ddns_policy": DDNSPolicy.objects.create(name="another"),
        }[name]
        setattr(primary, name, value)

        found = problems(primary)

        assert list(found) == [name]
        assert "HA relationship 'site-ha'" in found[name][0]
        assert "site-ha-primary" not in found[name][0]

    def test_the_primary_changes_its_own(self, pair):
        _relationship, primary, standby = pair
        primary.valid_lifetime = 5000
        primary.full_clean()
        primary.save()

        assert rendered(standby)["valid-lifetime"] == 5000

    def test_without_a_primary_a_member_changes_its_own(self, without_a_primary):
        _relationship, _first, second = without_a_primary
        second.valid_lifetime = 3000

        second.full_clean()

    def test_a_server_joins_with_what_it_has_stored(self, pair, dhcp_server_factory):
        relationship, _primary, _standby = pair
        backup = dhcp_server_factory(name="site-ha-backup")
        DHCPServer.objects.filter(pk=backup.pk).update(**STANDBY_VALUES)
        backup = fresh(backup)
        backup.ha_relationship = relationship
        backup.ha_role = "backup"
        backup.ha_address = "192.0.2.9"
        backup.full_clean()
        backup.save()

        assert stored(backup) == STANDBY_VALUES
        assert rendered(backup) == RENDERED_FROM_PRIMARY

    def test_a_server_added_as_a_member_keeps_what_it_brings(self, pair, service_template):
        relationship, _primary, _standby = pair
        added = new_member(relationship, service_template, valid_lifetime=3000)

        added.full_clean()

    def test_bulk_edit_is_refused_for_a_standby(self, pair, admin_client):
        _relationship, _primary, standby = pair

        response = admin_client.post(
            reverse("plugins:netbox_dhcp_kea_plugin:dhcpserver_bulk_edit"),
            {"pk": [standby.pk], "_apply": "", "reservations_global": "true"},
        )

        assert "site-ha-primary" in response.text
        assert stored(standby) == STANDBY_VALUES


class TestLeaseProblems:
    def test_the_primarys_threshold_is_refused_while_a_member_runs_an_older_kea(self, pair):
        _relationship, primary, standby = pair
        DHCPServer.objects.filter(pk=standby.pk).update(kea_version="3.0")
        primary.adaptive_lease_time_threshold = Decimal("0.70")

        found = problems(primary)

        assert list(found) == ["adaptive_lease_time_threshold"]
        assert "site-ha-standby" in found["adaptive_lease_time_threshold"][0]
        assert "3.1.1" in found["adaptive_lease_time_threshold"][0]

    def test_a_member_cannot_go_below_what_the_primarys_threshold_needs(self, pair):
        _relationship, _primary, standby = pair
        standby.kea_version = "3.0"

        found = problems(standby)

        assert list(found) == ["kea_version"]
        assert "site-ha-primary" in found["kea_version"][0]
        assert "3.1.1" in found["kea_version"][0]

    def test_a_standby_is_not_held_to_what_it_has_stored(self, pair):
        """Alone they would be refused: a threshold without the flq allocator, a minimum above the valid lifetime."""
        _relationship, _primary, standby = pair
        DHCPServer.objects.filter(pk=standby.pk).update(
            adaptive_lease_time_threshold=Decimal("0.50"), min_valid_lifetime=99999
        )

        fresh(standby).full_clean()

    def test_a_standby_is_not_held_to_the_timers_and_context_it_has_stored(self, pair):
        """It could not correct them: its form has no such field, and a change is refused."""
        _relationship, _primary, standby = pair
        DHCPServer.objects.filter(pk=standby.pk).update(
            renew_timer=5000, rebind_timer=100, ddns_user_context=["not", "an", "object"]
        )

        fresh(standby).full_clean()

    @pytest.mark.parametrize(
        ("brought", "field"),
        [
            ({"renew_timer": 5000, "rebind_timer": 100}, "renew_timer"),
            ({"valid_lifetime": 9000, "max_valid_lifetime": 7200}, "valid_lifetime"),
            ({"valid_lifetime": 3600, "min_valid_lifetime": 99999}, "min_valid_lifetime"),
            (
                {"adaptive_lease_time_threshold": Decimal("0.50"), "allocator": "random"},
                "adaptive_lease_time_threshold",
            ),
            ({"ddns_user_context": ["not", "an", "object"]}, "ddns_user_context"),
        ],
    )
    def test_what_a_new_member_brings_is_checked(self, pair, service_template, brought, field):
        """It is stored for the day the server leaves, and only the add form has the fields to correct it."""
        relationship, _primary, _standby = pair
        added = new_member(relationship, service_template, **brought)

        assert field in problems(added)

    def test_a_new_member_cannot_run_a_kea_below_what_a_subnets_threshold_needs(
        self, pair, subnet_factory, service_template
    ):
        """The subnets it would render are its primary's, so they are there before it is."""
        relationship, primary, _standby = pair
        DHCPServer.objects.filter(pk=primary.pk).update(adaptive_lease_time_threshold=None)
        subnet_factory(
            server=fresh(primary),
            allocator="flq",
            adaptive_lease_time_threshold=Decimal("0.90"),
            min_valid_lifetime=900,
        )
        added = new_member(relationship, service_template, kea_version="3.0")

        found = problems(added)

        assert list(found) == ["kea_version"]
        assert "3.1.1" in found["kea_version"][0]

    def test_a_server_outside_ha_is_held_to_its_timers(self, dhcp_server):
        dhcp_server.renew_timer = 5000
        dhcp_server.rebind_timer = 100

        assert problems(dhcp_server)

    def test_a_problem_of_the_primary_is_not_put_on_a_field_of_the_standby(self, pair):
        """A row saved before the check was there. The standby's form has none of these fields."""
        _relationship, primary, standby = pair
        DHCPServer.objects.filter(pk=primary.pk).update(min_valid_lifetime=99999)

        found = problems(fresh(standby))

        assert list(found) == [NON_FIELD_ERRORS]
        assert "99999" in found[NON_FIELD_ERRORS][0]

    def test_a_subnet_takes_the_primarys_allocator_for_every_member(self, pair, subnet_factory):
        """The standby has stored another allocator, which nothing uses."""
        _relationship, primary, _standby = pair
        subnet = subnet_factory(server=primary)
        subnet.adaptive_lease_time_threshold = Decimal("0.90")
        subnet.min_valid_lifetime = 600

        assert subnet.lease_problems() == {}

    def test_lowering_the_relationships_version_names_the_primary_whose_threshold_it_breaks(self, pair):
        relationship, _primary, _standby = pair
        relationship.kea_version = "3.0"

        found = problems(relationship)

        assert "server site-ha-primary" in found["kea_version"][0]
        assert "server site-ha-standby" not in found["kea_version"][0]


class TestChangePrimary:
    def test_the_new_primary_takes_over_the_settings(self, pair):
        relationship, primary, standby = pair

        relationship.change_primary(standby)

        assert fresh(standby).ha_role == "primary"
        assert stored(standby) == PRIMARY_VALUES
        assert stored(primary) == PRIMARY_VALUES

    def test_both_configurations_keep_them(self, pair):
        relationship, primary, standby = pair

        relationship.change_primary(standby)

        assert rendered(primary) == RENDERED_FROM_PRIMARY
        assert rendered(standby) == RENDERED_FROM_PRIMARY

    def test_the_page_says_that_they_go_along(self, pair, admin_client):
        relationship, _primary, _standby = pair
        url = reverse("plugins:netbox_dhcp_kea_plugin:dhcpharelationship_change_primary", args=[relationship.pk])

        page = admin_client.get(url).text

        assert "lease handling" in page.lower()
        assert "reservation mode" in page.lower()


def field_names(server):
    return set(DHCPServerForm(instance=server).fields)


def headings(server):
    return [fieldset.name for fieldset in DHCPServerForm(instance=server).fieldsets]


class TestForm:
    def test_a_server_outside_ha_has_every_field(self, dhcp_server):
        assert {*PRIMARY_SETTINGS, *RELATIONSHIP_SETTINGS} <= field_names(dhcp_server)

    def test_the_primary_lacks_what_the_relationship_sets(self, pair):
        _relationship, primary, _standby = pair

        assert set(PRIMARY_SETTINGS) <= field_names(primary)
        assert not set(RELATIONSHIP_SETTINGS) & field_names(primary)
        assert "DDNS" in headings(primary)

    def test_a_standby_lacks_everything_that_is_set_elsewhere(self, pair):
        _relationship, _primary, standby = pair

        assert not {*PRIMARY_SETTINGS, *RELATIONSHIP_SETTINGS} & field_names(standby)

    def test_a_standby_has_no_heading_left_over(self, pair):
        _relationship, _primary, standby = pair

        assert not {"Lease Handling", "Reservations", "DDNS"} & set(headings(standby))

    def test_without_a_primary_a_member_has_its_lease_fields(self, without_a_primary):
        _relationship, first, _second = without_a_primary

        assert set(PRIMARY_SETTINGS) <= field_names(first)
        assert not set(RELATIONSHIP_SETTINGS) & field_names(first)

    def test_a_new_server_has_every_field(self):
        assert {*PRIMARY_SETTINGS, *RELATIONSHIP_SETTINGS} <= set(DHCPServerForm().fields)

    def test_saving_a_standby_leaves_what_it_has_stored(self, pair):
        """The form sends none of them, and an unticked box must not count as a change."""
        relationship, _primary, standby = pair
        data = _form_data(
            standby,
            description="edited",
            ha_relationship=relationship.pk,
            ha_role="standby",
            ha_address=standby.ha_address,
        )

        form = DHCPServerForm(data=data, instance=standby)

        assert form.is_valid(), form.errors
        form.save()
        assert fresh(standby).description == "edited"
        assert stored(standby) == STANDBY_VALUES
        assert fresh(standby).ddns_enable_updates is True

    def test_a_problem_of_the_primary_shows_at_the_top_of_the_standbys_form(self, pair):
        relationship, primary, standby = pair
        DHCPServer.objects.filter(pk=primary.pk).update(min_valid_lifetime=99999)
        standby = fresh(standby)
        data = _form_data(standby, ha_relationship=relationship.pk, ha_role="standby", ha_address=standby.ha_address)

        form = DHCPServerForm(data=data, instance=standby)

        assert not form.is_valid()
        assert "99999" in form.non_field_errors()[0]

    def test_an_error_on_a_field_the_form_lacks_shows_at_the_top(self, pair, monkeypatch):
        """Whatever the model says about a field that was left out: Django raises for it otherwise."""
        relationship, _primary, standby = pair

        def refuse(self):
            raise ValidationError({"valid_lifetime": "Refused for the test."})

        monkeypatch.setattr(DHCPServer, "clean", refuse)
        data = _form_data(standby, ha_relationship=relationship.pk, ha_role="standby", ha_address=standby.ha_address)

        form = DHCPServerForm(data=data, instance=standby)

        assert not form.is_valid()
        assert form.non_field_errors() == ["Refused for the test."]

    def test_with_ddns_off_the_form_has_no_ddns_field_at_all(self, dhcp_server, monkeypatch, settings):
        monkeypatch.setitem(settings.PLUGINS_CONFIG["netbox_dhcp_kea_plugin"], "enable_ddns", False)

        assert not {name for name in field_names(dhcp_server) if "ddns" in name or name == "d2_daemon"}
        assert "DDNS" not in headings(dhcp_server)

    def test_the_edit_page_of_a_standby_says_where_they_are_set(self, pair, admin_client):
        _relationship, _primary, standby = pair
        url = reverse("plugins:netbox_dhcp_kea_plugin:dhcpserver_edit", args=[standby.pk])

        page = admin_client.get(url).text

        assert 'name="valid_lifetime"' not in page
        assert "site-ha-primary" in page


class TestPage:
    def test_a_standby_shows_the_primarys_values_and_says_so(self, pair, admin_client):
        _relationship, primary, standby = pair

        page = admin_client.get(standby.get_absolute_url()).text

        assert "7200 seconds" in page
        # What the standby has stored: its min valid lifetime and rebind timer
        assert "300 seconds" not in page
        assert "1200 seconds" not in page
        assert page.count("from primary") >= 2
        assert f'href="{primary.get_absolute_url()}"' in page

    def test_the_primary_shows_its_own_without_a_note(self, pair, admin_client):
        _relationship, primary, _standby = pair

        page = admin_client.get(primary.get_absolute_url()).text

        assert "7200 seconds" in page
        assert "from primary" not in page

    def test_a_standby_shows_the_ddns_settings_and_their_owners(self, pair, admin_client):
        _relationship, _primary, standby = pair

        page = admin_client.get(standby.get_absolute_url()).text

        assert "d2-shared" in page
        assert page.count("from HA relationship") >= 3
        assert "2048" in page

    def test_a_server_outside_ha_has_no_note(self, dhcp_server, admin_client):
        page = admin_client.get(dhcp_server.get_absolute_url()).text

        assert "Lease Handling" in page
        assert "from primary" not in page
        assert "from HA relationship" not in page


def api_url(server):
    return reverse("plugins-api:netbox_dhcp_kea_plugin-api:dhcpserver-detail", args=[server.pk])


class TestRestApi:
    def test_a_standby_reads_as_the_values_in_effect(self, pair, api_client):
        _relationship, primary, standby = pair

        on_primary = api_client.get(api_url(primary)).data
        on_standby = api_client.get(api_url(standby)).data

        assert on_standby["valid_lifetime"] == 7200
        assert on_standby["reservations_global"] is True
        assert on_standby["ddns_user_context"] == {"site": "a"}
        assert {name: on_standby[name] for name in PRIMARY_SETTINGS} == {
            name: on_primary[name] for name in PRIMARY_SETTINGS
        }

    def test_a_member_reads_as_what_its_relationship_sets(self, pair, api_client, other_daemon):
        relationship, _primary, standby = pair
        DHCPServer.objects.filter(pk=standby.pk).update(d2_daemon=other_daemon, ddns_enable_updates=True)
        DHCPHARelationship.objects.filter(pk=relationship.pk).update(ddns_enable_updates=False)

        data = api_client.get(api_url(standby)).data

        assert data["d2_daemon"]["name"] == "d2-shared"
        assert data["ddns_enable_updates"] is False
        assert data["ddns_policy"] is None

    def test_a_change_is_refused_and_says_where_to_make_it(self, pair, api_client):
        _relationship, _primary, standby = pair

        response = api_client.patch(api_url(standby), {"valid_lifetime": 3000}, format="json")

        assert response.status_code == 400
        assert "site-ha-primary" in response.data["valid_lifetime"][0]
        assert stored(standby) == STANDBY_VALUES

    def test_a_change_to_what_the_relationship_sets_is_refused(self, pair, api_client):
        _relationship, primary, _standby = pair

        response = api_client.patch(api_url(primary), {"ddns_enable_updates": False}, format="json")

        assert response.status_code == 400
        assert "HA relationship 'site-ha'" in response.data["ddns_enable_updates"][0]

    def test_what_the_standby_has_stored_is_refused_like_any_other_value(self, pair, api_client):
        """It is not the value in effect: accepting it would answer with another value than the one sent."""
        _relationship, _primary, standby = pair
        assert stored(standby)["valid_lifetime"] == 3600

        response = api_client.patch(api_url(standby), {"valid_lifetime": 3600}, format="json")

        assert response.status_code == 400
        assert "site-ha-primary" in response.data["valid_lifetime"][0]

    def test_sending_back_what_was_read_changes_nothing_stored(self, pair, api_client):
        _relationship, _primary, standby = pair
        read = api_client.get(api_url(standby)).data

        response = api_client.put(api_url(standby), read, format="json")

        assert response.status_code == 200, response.data
        assert stored(standby) == STANDBY_VALUES
        assert response.data["valid_lifetime"] == 7200

    def test_the_value_in_effect_is_accepted_and_not_stored(self, pair, api_client):
        _relationship, _primary, standby = pair

        response = api_client.patch(api_url(standby), {"valid_lifetime": 7200, "description": "patched"}, format="json")

        assert response.status_code == 200, response.data
        assert fresh(standby).description == "patched"
        assert stored(standby) == STANDBY_VALUES

    def test_the_primary_is_changed_as_before(self, pair, api_client):
        _relationship, primary, standby = pair

        response = api_client.patch(api_url(primary), {"valid_lifetime": 5000}, format="json")

        assert response.status_code == 200, response.data
        assert api_client.get(api_url(standby)).data["valid_lifetime"] == 5000
