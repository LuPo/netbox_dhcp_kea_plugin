"""A member of an HA relationship without a primary is configured from its own objects.

With a primary, every member renders the primary's subnets, client classes and
global options, and the others' edit forms and checks leave theirs out. With
no primary, each member renders its own; it used to count as a standby all the
same, so nobody could edit or check what it rendered. Kea refuses an HA
configuration without a primary in every mode, so the member's page says what
the relationship lacks.
"""

import pytest
from django.contrib.auth import get_user_model

from netbox_dhcp_kea_plugin.forms import DHCPServerForm
from netbox_dhcp_kea_plugin.models import ClientClass, DHCPHARelationship


@pytest.fixture
def relationship():
    return DHCPHARelationship.objects.create(name="site-ha", mode="hot-standby")


def member(factory, relationship, role, suffix):
    return factory(
        name=f"kea-{suffix}",
        ha_relationship=relationship,
        ha_role=role,
        ha_address=f"192.168.1.{suffix}",
        ha_port=8000,
    )


@pytest.fixture
def lone_standby(dhcp_server_factory, relationship):
    """The only member of a relationship that has no primary."""
    return member(dhcp_server_factory, relationship, "standby", 20)


@pytest.fixture
def pair(dhcp_server_factory, relationship):
    primary = member(dhcp_server_factory, relationship, "primary", 21)
    standby = member(dhcp_server_factory, relationship, "standby", 22)
    return primary, standby


def test_a_member_without_a_primary_configures_itself(lone_standby):
    assert lone_standby.configures_itself() is True


def test_a_standby_under_a_primary_does_not(pair):
    primary, standby = pair

    assert primary.configures_itself() is True
    assert standby.configures_itself() is False


def test_a_server_outside_ha_configures_itself(dhcp_server):
    assert dhcp_server.configures_itself() is True


def test_the_edit_form_keeps_the_fields_of_a_member_without_a_primary(lone_standby):
    form = DHCPServerForm(instance=lone_standby)

    assert "option_data" in form.fields
    assert "client_classes" in form.fields


def test_the_edit_form_drops_them_for_a_standby_under_a_primary(pair):
    _primary, standby = pair
    form = DHCPServerForm(instance=standby)

    assert "option_data" not in form.fields
    assert "client_classes" not in form.fields


def test_the_class_checks_run_for_a_member_without_a_primary(lone_standby):
    unused = ClientClass.objects.create(name="phones", test_expression="", only_in_additional_list=True)
    lone_standby.client_classes.add(unused)

    assert lone_standby.get_unused_only_in_additional_list_classes() == [unused]


@pytest.fixture
def superuser_client(client):
    user = get_user_model().objects.create_superuser(username="admin", email="admin@example.com", password="x")
    client.force_login(user)
    return client


def test_the_page_of_a_member_without_a_primary_says_what_the_relationship_lacks(superuser_client, lone_standby):
    page = superuser_client.get(lone_standby.get_absolute_url()).content.decode()

    assert "Hot standby needs exactly one primary server; found 0." in page
    assert "Configs on Primary" not in page


def test_the_page_of_a_standby_under_a_primary_keeps_its_badge(superuser_client, pair):
    _primary, standby = pair

    page = superuser_client.get(standby.get_absolute_url()).content.decode()

    assert "Configs on Primary" in page
    assert "needs exactly one primary" not in page
