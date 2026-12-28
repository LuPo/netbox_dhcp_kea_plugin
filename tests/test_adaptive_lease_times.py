"""Min valid lifetime, the allocator and adaptive lease times on servers and subnets (#68)."""

from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError

from netbox_dhcp_kea_plugin.models import DHCPHARelationship

pytestmark = pytest.mark.django_db


@pytest.fixture
def server(dhcp_server_factory):
    """A server on Kea 3.2, which takes adaptive lease times."""
    server = dhcp_server_factory(name="alt-server")
    server.kea_version = "3.2"
    server.save()
    return server


def adaptive(obj, threshold="0.80", allocator="flq", min_valid_lifetime=600):
    obj.adaptive_lease_time_threshold = Decimal(threshold)
    obj.allocator = allocator
    obj.min_valid_lifetime = min_valid_lifetime
    return obj


# Rendering


def test_nothing_is_rendered_when_blank(server, subnet_factory):
    subnet = subnet_factory(server=server)

    dhcp4 = server.to_kea_dict()["Dhcp4"]
    rendered = subnet.to_kea_dict()

    for key in ("min-valid-lifetime", "allocator", "adaptive-lease-time-threshold"):
        assert key not in dhcp4, key
        assert key not in rendered, key


def test_server_renders_what_is_set(server):
    adaptive(server).save()

    dhcp4 = server.to_kea_dict()["Dhcp4"]

    assert dhcp4["min-valid-lifetime"] == 600
    assert dhcp4["allocator"] == "flq"
    assert dhcp4["adaptive-lease-time-threshold"] == 0.8
    assert isinstance(dhcp4["adaptive-lease-time-threshold"], float)


def test_subnet_renders_what_is_set(server, subnet_factory):
    subnet = adaptive(subnet_factory(server=server), threshold="1.00")
    subnet.save()

    rendered = subnet.to_kea_dict()

    assert rendered["min-valid-lifetime"] == 600
    assert rendered["allocator"] == "flq"
    assert rendered["adaptive-lease-time-threshold"] == 1.0


def test_allocator_alone_is_rendered(server):
    server.allocator = "random"

    assert server.to_kea_dict()["Dhcp4"]["allocator"] == "random"
    assert "adaptive-lease-time-threshold" not in server.to_kea_dict()["Dhcp4"]


# Lifetimes: min ≤ valid ≤ max, as Kea checks


def test_server_min_above_valid_is_refused(server):
    server.min_valid_lifetime = server.valid_lifetime + 1

    assert "min_valid_lifetime" in server.lease_problems()


def test_server_valid_above_max_is_refused(server):
    server.max_valid_lifetime = server.valid_lifetime - 1

    assert "valid_lifetime" in server.lease_problems()


def test_subnet_min_above_valid_is_refused(server, subnet_factory):
    subnet = subnet_factory(server=server)
    subnet.min_valid_lifetime = subnet.valid_lifetime + 1

    assert "min_valid_lifetime" in subnet.lease_problems()


def test_subnet_takes_the_server_minimum(server, subnet_factory):
    """Kea checks a subnet with no minimum of its own against the server's."""
    server.min_valid_lifetime = 3000
    server.save()
    subnet = subnet_factory(server=server)
    subnet.valid_lifetime = 2000

    problems = subnet.lease_problems()

    assert "valid_lifetime" in problems
    assert "alt-server" in problems["valid_lifetime"]


def test_subnet_minimum_of_its_own_wins(server, subnet_factory):
    server.min_valid_lifetime = 3000
    server.save()
    subnet = subnet_factory(server=server)
    subnet.valid_lifetime = 2000
    subnet.min_valid_lifetime = 1000

    assert subnet.lease_problems() == {}


def test_server_minimum_above_a_subnet_valid_is_refused(server, subnet_factory):
    subnet = subnet_factory(server=server)
    server.min_valid_lifetime = subnet.valid_lifetime + 1
    server.valid_lifetime = subnet.valid_lifetime + 100

    problems = server.lease_problems()

    assert "min_valid_lifetime" in problems
    assert str(subnet) in problems["min_valid_lifetime"]


def test_lifetime_problem_is_raised_by_clean(server, subnet_factory):
    subnet = subnet_factory(server=server)
    subnet.min_valid_lifetime = subnet.valid_lifetime + 1

    with pytest.raises(ValidationError) as excinfo:
        subnet.clean()

    assert "min_valid_lifetime" in excinfo.value.message_dict


# The threshold needs flq


def test_server_threshold_with_flq_is_accepted(server):
    assert adaptive(server).lease_problems() == {}


@pytest.mark.parametrize("allocator", ["", "iterative", "random"])
def test_server_threshold_without_flq_is_refused(server, allocator):
    problems = adaptive(server, allocator=allocator).lease_problems()

    assert "flq" in problems["adaptive_lease_time_threshold"]


def test_subnet_threshold_takes_the_server_allocator(server, subnet_factory):
    server.allocator = "flq"
    server.save()
    subnet = adaptive(subnet_factory(server=server), allocator="")

    assert subnet.lease_problems() == {}


def test_subnet_threshold_without_flq_is_refused(server, subnet_factory):
    subnet = adaptive(subnet_factory(server=server), allocator="iterative")

    assert "flq" in subnet.lease_problems()["adaptive_lease_time_threshold"]


def test_server_allocator_change_checks_its_subnets(server, subnet_factory):
    server.allocator = "flq"
    server.save()
    subnet = adaptive(subnet_factory(server=server), allocator="")
    subnet.save()
    server.allocator = "random"

    problems = server.lease_problems()

    assert str(subnet) in problems["allocator"]


# The threshold needs Kea 3.1.1


@pytest.mark.parametrize("version", ["3.0", "3.0.5", "3.1", "3.1.0"])
def test_threshold_before_kea_3_1_1_is_refused(server, version):
    server.kea_version = version

    problems = adaptive(server).lease_problems()

    assert "3.1.1" in problems["adaptive_lease_time_threshold"]


@pytest.mark.parametrize("version", ["3.1.1", "3.2", "3.2.1"])
def test_threshold_from_kea_3_1_1_is_accepted(server, version):
    server.kea_version = version

    assert adaptive(server).lease_problems() == {}


def test_allocator_and_min_are_fine_on_kea_3_0(server, subnet_factory):
    server.kea_version = "3.0"
    server.allocator = "flq"
    server.min_valid_lifetime = 600
    subnet = subnet_factory(server=server)
    subnet.allocator = "flq"
    subnet.min_valid_lifetime = 600

    assert server.lease_problems() == {}
    assert subnet.lease_problems() == {}


def test_subnet_threshold_on_a_kea_3_0_server_is_refused(server, subnet_factory):
    server.kea_version = "3.0"
    server.save()
    subnet = adaptive(subnet_factory(server=server))

    assert "3.1.1" in subnet.lease_problems()["adaptive_lease_time_threshold"]


def test_server_version_lowered_under_a_subnet_threshold_is_refused(server, subnet_factory):
    subnet = adaptive(subnet_factory(server=server))
    subnet.save()
    server.kea_version = "3.0"

    problems = server.lease_problems()

    assert str(subnet) in problems["kea_version"]


# HA: members serve the primary's subnets with their own global settings


@pytest.fixture
def pair(dhcp_server_factory):
    relationship = DHCPHARelationship.objects.create(name="alt-pair", mode="hot-standby", kea_version="3.2")
    primary = dhcp_server_factory(
        name="alt-primary", ha_relationship=relationship, ha_role="primary", ha_address="10.68.0.1"
    )
    standby = dhcp_server_factory(
        name="alt-standby", ha_relationship=relationship, ha_role="standby", ha_address="10.68.0.2"
    )
    return relationship, primary, standby


def test_subnet_takes_the_primarys_allocator_on_every_member(pair, subnet_factory):
    """The standby has stored none, and Kea's default is not flq: but it renders the primary's."""
    _relationship, primary, standby = pair
    primary.allocator = "flq"
    primary.save()
    subnet = adaptive(subnet_factory(server=primary), allocator="")

    assert standby.allocator == ""
    assert subnet.lease_problems() == {}


def test_ha_version_lowered_under_a_threshold_is_refused(pair, subnet_factory):
    relationship, primary, _standby = pair
    adaptive(subnet_factory(server=primary)).save()
    relationship.kea_version = "3.0"

    with pytest.raises(ValidationError) as excinfo:
        relationship.clean()

    assert "3.1.1" in excinfo.value.message_dict["kea_version"][0]


def test_subnet_threshold_is_refused_while_a_member_runs_an_older_kea(pair, subnet_factory):
    """Each member renders the subnet for the Kea it runs, and 3.0 refuses the threshold."""
    _relationship, primary, standby = pair
    standby.kea_version = "3.0"
    standby.save()
    primary.allocator = "flq"
    primary.save()
    subnet = adaptive(subnet_factory(server=primary), allocator="")

    problems = subnet.lease_problems()

    assert "alt-standby" in problems["adaptive_lease_time_threshold"]
    assert "3.1.1" in problems["adaptive_lease_time_threshold"]


def test_member_version_lowered_under_a_subnet_threshold_is_refused(pair, subnet_factory):
    _relationship, primary, standby = pair
    adaptive(subnet_factory(server=primary)).save()
    standby.kea_version = "3.0"

    with pytest.raises(ValidationError) as excinfo:
        standby.full_clean()

    assert "3.1.1" in excinfo.value.message_dict["kea_version"][0]


def test_ha_version_lowered_leaves_a_member_with_its_own_version_alone(pair, subnet_factory):
    """Only the members that follow the relationship get the lower version."""
    relationship, primary, standby = pair
    for member in (primary, standby):
        member.kea_version = "3.2"
        member.save()
    adaptive(subnet_factory(server=primary)).save()
    relationship.kea_version = "3.0"

    relationship.clean()


def test_ha_version_lowered_names_the_member_that_follows_it(pair, subnet_factory):
    relationship, primary, _standby = pair
    primary.kea_version = "3.2"
    primary.save()
    adaptive(subnet_factory(server=primary)).save()
    relationship.kea_version = "3.0"

    with pytest.raises(ValidationError) as excinfo:
        relationship.clean()

    assert "alt-standby" in excinfo.value.message_dict["kea_version"][0]


def test_a_member_on_an_older_kea_gets_no_threshold_in_its_subnets(pair, subnet_factory):
    """A version that changed under a saved threshold: the key is left out for the member that would refuse it."""
    from netbox_dhcp_kea_plugin.models import DHCPServer

    _relationship, primary, standby = pair
    adaptive(subnet_factory(server=primary)).save()
    DHCPServer.objects.filter(pk=standby.pk).update(kea_version="3.0")
    standby.refresh_from_db()
    primary.refresh_from_db()

    on_primary = primary.to_kea_dict()["Dhcp4"]["subnet4"][0]
    on_standby = standby.to_kea_dict()["Dhcp4"]["subnet4"][0]

    assert on_primary["adaptive-lease-time-threshold"] == 0.8
    assert "adaptive-lease-time-threshold" not in on_standby
    assert on_standby["allocator"] == "flq"


def test_ha_version_lowered_without_a_threshold_is_accepted(pair):
    relationship, primary, _standby = pair
    primary.allocator = "flq"
    primary.save()
    relationship.kea_version = "3.0"

    assert relationship._adaptive_lease_version_problem() is None


# Forms and the threshold's range


@pytest.mark.parametrize("value", ["0", "0.00", "1.01", "-0.5"])
def test_threshold_out_of_range_is_refused(server, value):
    server.adaptive_lease_time_threshold = Decimal(value)

    with pytest.raises(ValidationError) as excinfo:
        server.clean_fields(exclude=[f.name for f in server._meta.fields if f.name != "adaptive_lease_time_threshold"])

    assert "adaptive_lease_time_threshold" in excinfo.value.message_dict


def test_subnet_import_takes_the_new_columns(server, prefix_factory):
    from netbox_dhcp_kea_plugin.forms import SubnetImportForm

    prefix = prefix_factory()
    form = SubnetImportForm(
        data={
            "prefix": str(prefix.prefix),
            "server": server.name,
            "min_valid_lifetime": "600",
            "allocator": "flq",
            "adaptive_lease_time_threshold": "0.75",
        }
    )

    assert form.is_valid(), form.errors
    subnet = form.save()
    assert subnet.to_kea_dict()["adaptive-lease-time-threshold"] == 0.75


# The guard: a Kea before 3.1.1 never gets the threshold, even one saved under a later version


def test_server_threshold_is_left_out_below_kea_3_1_1(server):
    adaptive(server).save()
    server.kea_version = "3.0"

    dhcp4 = server.to_kea_dict()["Dhcp4"]

    assert "adaptive-lease-time-threshold" not in dhcp4
    assert dhcp4["allocator"] == "flq"
    assert dhcp4["min-valid-lifetime"] == 600


def test_subnet_threshold_is_left_out_below_kea_3_1_1(server, subnet_factory):
    subnet = adaptive(subnet_factory(server=server))
    subnet.save()
    server.kea_version = "3.0"
    server.save()
    subnet.refresh_from_db()

    rendered = subnet.to_kea_dict()

    assert "adaptive-lease-time-threshold" not in rendered
    assert rendered["allocator"] == "flq"


def test_default_kea_version_lowered_under_a_threshold(dhcp_server_factory, subnet_factory, monkeypatch):
    """A blank kea_version follows the setting, which nothing re-checks when it changes."""
    from django.conf import settings

    plugin_config = settings.PLUGINS_CONFIG["netbox_dhcp_kea_plugin"]
    # Saved while the default is 3.2, which takes the threshold
    monkeypatch.setitem(plugin_config, "default_kea_version", "3.2")
    server = dhcp_server_factory(name="alt-default")
    subnet = adaptive(subnet_factory(server=server))
    subnet.save()
    adaptive(server).save()

    assert "adaptive-lease-time-threshold" in server.to_kea_dict()["Dhcp4"]
    assert "adaptive-lease-time-threshold" in server.to_kea_dict()["Dhcp4"]["subnet4"][0]

    monkeypatch.setitem(plugin_config, "default_kea_version", "3.0")
    dhcp4 = server.to_kea_dict()["Dhcp4"]
    assert "adaptive-lease-time-threshold" not in dhcp4
    assert "adaptive-lease-time-threshold" not in dhcp4["subnet4"][0]
