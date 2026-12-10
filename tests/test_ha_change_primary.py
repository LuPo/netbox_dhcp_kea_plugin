"""Changing an HA relationship's primary, and the guard that keeps a member's own objects served."""

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.urls import reverse
from rest_framework.test import APIClient

pytestmark = pytest.mark.django_db

PAGE_URL = "plugins:netbox_dhcp_kea_plugin:dhcpharelationship_change_primary"
DETAIL_URL = "plugins:netbox_dhcp_kea_plugin:dhcpharelationship"
API_URL = "plugins-api:netbox_dhcp_kea_plugin-api:dhcpharelationship-change-primary"


def _grant(user, model, *actions):
    from core.models import ObjectType
    from users.models import ObjectPermission

    permission = ObjectPermission.objects.create(
        name=f"perm-{user.pk}-{model.__name__}-{'-'.join(actions)}", actions=list(actions)
    )
    permission.users.add(user)
    permission.object_types.add(ObjectType.objects.get_for_model(model))


def _relationship(name, mode="hot-standby"):
    from netbox_dhcp_kea_plugin.models import DHCPHARelationship

    return DHCPHARelationship.objects.create(name=name, mode=mode)


def _fresh(server):
    from netbox_dhcp_kea_plugin.models import DHCPServer

    return DHCPServer.objects.get(pk=server.pk)


@pytest.fixture
def pair(dhcp_server_factory):
    """A hot-standby relationship with its primary and standby."""
    relationship = _relationship("swap-pair")
    primary = dhcp_server_factory(
        name="swap-primary", ha_relationship=relationship, ha_role="primary", ha_address="192.0.2.1"
    )
    standby = dhcp_server_factory(
        name="swap-standby", ha_relationship=relationship, ha_role="standby", ha_address="192.0.2.2"
    )
    return relationship, primary, standby


@pytest.fixture
def loaded_pair(pair, subnet_factory, client_class, option_data_standard):
    """The pair, with a subnet, a client class and a global option on the primary."""
    relationship, primary, standby = pair
    subnet = subnet_factory(server=primary)
    client_class.servers.add(primary)
    primary.option_data.add(option_data_standard)
    return relationship, primary, standby, subnet


@pytest.fixture
def standalone_with_subnet(dhcp_server_factory, subnet_factory):
    """A server outside any relationship that serves one subnet."""
    server = dhcp_server_factory(name="standalone")
    subnet_factory(server=server)
    return server


# --- DHCPHARelationship.change_primary() ---


def test_change_primary_moves_everything_and_swaps_roles(loaded_pair, client_class, option_data_standard):
    relationship, primary, standby, subnet = loaded_pair

    moved = relationship.change_primary(standby)

    assert moved == {"prefixes": 1, "client_classes": 1, "options": 1}
    assert _fresh(standby).ha_role == "primary"
    assert _fresh(primary).ha_role == "standby"

    subnet.refresh_from_db()
    assert subnet.server == standby
    assert list(client_class.servers.all()) == [standby]
    assert list(standby.option_data.all()) == [option_data_standard]
    assert not primary.subnet_items.exists()
    assert not primary.option_data.exists()


def test_both_members_are_configured_from_the_new_primary(loaded_pair):
    relationship, primary, standby, subnet = loaded_pair

    relationship.change_primary(standby)

    assert list(_fresh(primary).get_effective_subnet_items()) == [subnet]
    assert list(_fresh(standby).get_effective_subnet_items()) == [subnet]
    assert relationship.is_valid_configuration()


def test_former_primary_takes_the_new_primarys_role(dhcp_server_factory):
    relationship = _relationship("swap-lb", mode="load-balancing")
    primary = dhcp_server_factory(name="lb-1", ha_relationship=relationship, ha_role="primary", ha_address="192.0.2.1")
    secondary = dhcp_server_factory(
        name="lb-2", ha_relationship=relationship, ha_role="secondary", ha_address="192.0.2.2"
    )

    relationship.change_primary(secondary)

    assert _fresh(secondary).ha_role == "primary"
    assert _fresh(primary).ha_role == "secondary"


def test_change_primary_refuses_the_current_primary(pair):
    relationship, primary, _standby = pair

    with pytest.raises(ValidationError, match="already is the primary"):
        relationship.change_primary(primary)


def test_change_primary_refuses_a_server_outside_the_relationship(pair, dhcp_server_factory):
    relationship, _primary, _standby = pair
    outsider = dhcp_server_factory(name="outsider")

    with pytest.raises(ValidationError, match="not a member"):
        relationship.change_primary(outsider)


def test_change_primary_needs_a_current_primary(dhcp_server_factory):
    relationship = _relationship("no-primary")
    standby = dhcp_server_factory(
        name="lonely-standby", ha_relationship=relationship, ha_role="standby", ha_address="192.0.2.2"
    )

    assert not relationship.primary_candidates().exists()
    with pytest.raises(ValidationError, match="no primary"):
        relationship.change_primary(standby)


def test_change_primary_is_all_or_nothing(loaded_pair):
    """A server that fails validation stops the change before anything has moved for good."""
    from netbox_dhcp_kea_plugin.models import DHCPServer

    relationship, primary, standby, subnet = loaded_pair
    # An HA member without an HA address does not validate
    DHCPServer.objects.filter(pk=standby.pk).update(ha_address="")

    with pytest.raises(ValidationError):
        relationship.change_primary(standby)

    subnet.refresh_from_db()
    assert subnet.server == primary
    assert _fresh(primary).ha_role == "primary"
    assert _fresh(standby).ha_role == "standby"


# --- The guard in DHCPServer.clean() ---


def test_primary_holding_objects_cannot_give_up_its_role(loaded_pair):
    _relationship_obj, primary, _standby, _subnet = loaded_pair
    primary.ha_role = "standby"

    with pytest.raises(ValidationError, match="Change primary"):
        primary.full_clean()


def test_server_with_subnets_cannot_join_as_non_primary(pair, standalone_with_subnet):
    relationship, _primary, _standby = pair
    server = standalone_with_subnet
    server.ha_relationship = relationship
    server.ha_role = "backup"
    server.ha_address = "192.0.2.3"

    with pytest.raises(ValidationError, match="Cannot join HA relationship") as error:
        server.full_clean()

    assert "swap-primary" in str(error.value)


def test_server_without_objects_can_join_as_non_primary(pair, dhcp_server_factory):
    relationship, _primary, _standby = pair
    server = dhcp_server_factory(name="empty-standalone")
    server.ha_relationship = relationship
    server.ha_role = "backup"
    server.ha_address = "192.0.2.3"

    server.full_clean()


def test_server_with_subnets_can_join_a_relationship_without_primary(standalone_with_subnet):
    """Without a primary each member is configured from its own objects, so nothing is lost."""
    relationship = _relationship("still-forming")
    server = standalone_with_subnet
    server.ha_relationship = relationship
    server.ha_role = "standby"
    server.ha_address = "192.0.2.2"

    server.full_clean()
    server.save()

    assert server.get_effective_subnet_items().count() == 1


def test_server_with_subnets_can_join_as_primary(standalone_with_subnet):
    relationship = _relationship("new-pair")
    server = standalone_with_subnet
    server.ha_relationship = relationship
    server.ha_role = "primary"
    server.ha_address = "192.0.2.1"

    server.full_clean()


def test_member_already_holding_objects_can_still_be_edited(pair, subnet_factory):
    """The guard is about joining; a standby that somehow holds a subnet is not locked out of edits."""
    from netbox_dhcp_kea_plugin.models import Subnet

    _relationship_obj, _primary, standby = pair
    subnet = subnet_factory()
    # Put it there behind the forms' back, as older versions of the API could
    Subnet.objects.filter(pk=subnet.pk).update(server=standby)

    standby.description = "still editable"
    standby.full_clean()


# --- The guard, third case: a server becoming primary while others' objects are being served ---


@pytest.fixture
def forming(dhcp_server_factory, subnet_factory):
    """A relationship with no primary yet: an empty member, and one that serves a subnet."""
    relationship = _relationship("no-primary-yet")
    candidate = dhcp_server_factory(
        name="candidate", ha_relationship=relationship, ha_role="standby", ha_address="192.0.2.1"
    )
    holder = dhcp_server_factory(name="holder", ha_relationship=relationship, ha_role="standby", ha_address="192.0.2.2")
    subnet = subnet_factory(server=holder)
    return relationship, candidate, holder, subnet


def test_member_cannot_become_primary_while_another_member_serves_its_own(forming):
    _relationship_obj, candidate, _holder, _subnet = forming
    candidate.ha_role = "primary"

    with pytest.raises(ValidationError, match="Cannot make 'candidate' the primary") as error:
        candidate.full_clean()

    assert "'holder'" in str(error.value)
    assert "Assign these to 'candidate' first" in str(error.value)


def test_member_can_become_primary_once_it_holds_the_objects(forming):
    _relationship_obj, candidate, _holder, subnet = forming
    subnet.server = candidate
    subnet.save()

    candidate.ha_role = "primary"
    candidate.full_clean()


def test_new_server_cannot_be_added_as_primary_over_a_member_serving_its_own(forming, service_template):
    from ipam.models import IPAddress

    from netbox_dhcp_kea_plugin.models import DHCPServer

    relationship, _candidate, _holder, _subnet = forming
    newcomer = DHCPServer(
        name="newcomer",
        ip_address=IPAddress.objects.create(address="192.168.1.250/24"),
        service_template=service_template,
        status="active",
        ha_relationship=relationship,
        ha_role="primary",
        ha_address="192.0.2.3",
        ha_port=8080,
    )

    with pytest.raises(ValidationError, match="Cannot make 'newcomer' the primary") as error:
        newcomer.full_clean()

    assert "Add 'newcomer' in another role, assign these to it, then make it primary" in str(error.value)


def test_second_primary_is_refused_while_the_first_holds_objects(loaded_pair):
    _relationship_obj, _primary, standby, _subnet = loaded_pair
    standby.ha_role = "primary"

    with pytest.raises(ValidationError, match="Change primary") as error:
        standby.full_clean()

    assert "'swap-primary' is its primary" in str(error.value)
    assert "Use 'Change primary'" in str(error.value)


def test_outsider_is_told_to_join_before_changing_the_primary(loaded_pair, dhcp_server_factory):
    """'Change primary' only offers members, so a server outside has to join first."""
    relationship, _primary, _standby, _subnet = loaded_pair
    outsider = dhcp_server_factory(name="outsider")
    outsider.ha_relationship = relationship
    outsider.ha_role = "primary"
    outsider.ha_address = "192.0.2.9"

    with pytest.raises(ValidationError, match="Cannot make 'outsider' the primary") as error:
        outsider.full_clean()

    assert "Add 'outsider' in another role, then use 'Change primary'" in str(error.value)


def test_second_primary_is_not_refused_when_nothing_would_be_dropped(pair):
    """Two primaries is a configuration error the relationship reports; no object is lost by it."""
    relationship, _primary, standby = pair
    standby.ha_role = "primary"

    standby.full_clean()
    standby.save()

    assert not relationship.is_valid_configuration()


def test_change_primary_leaves_what_a_backup_holds_alone(dhcp_server_factory, subnet_factory):
    """A backup's own subnet was not served before the change and is not what the change is about."""
    from netbox_dhcp_kea_plugin.models import Subnet

    relationship = _relationship("with-backups", mode="passive-backup")
    primary = dhcp_server_factory(name="pb-1", ha_relationship=relationship, ha_role="primary", ha_address="192.0.2.1")
    backup = dhcp_server_factory(name="pb-2", ha_relationship=relationship, ha_role="backup", ha_address="192.0.2.2")
    other_backup = dhcp_server_factory(
        name="pb-3", ha_relationship=relationship, ha_role="backup", ha_address="192.0.2.3"
    )
    served = subnet_factory(server=primary)
    stray = subnet_factory()
    Subnet.objects.filter(pk=stray.pk).update(server=other_backup)

    relationship.change_primary(backup)

    assert _fresh(backup).ha_role == "primary"
    assert _fresh(primary).ha_role == "backup"
    served.refresh_from_db()
    stray.refresh_from_db()
    assert served.server == backup
    assert stray.server == other_backup


# --- The page ---


@pytest.fixture
def superuser_client(client):
    client.force_login(get_user_model().objects.create_superuser(username="ha-admin", password="x"))
    return client


def test_page_lists_what_moves_and_offers_the_other_member(superuser_client, loaded_pair):
    relationship, _primary, standby, _subnet = loaded_pair

    resp = superuser_client.get(reverse(PAGE_URL, kwargs={"pk": relationship.pk}))

    assert resp.status_code == 200
    content = resp.content.decode()
    assert "swap-primary" in content
    assert "1 subnet(s)" in content
    assert list(resp.context["form"].fields["new_primary"].queryset) == [standby]
    # One candidate, so it is already selected
    assert resp.context["form"].fields["new_primary"].initial == standby


def test_page_changes_the_primary(superuser_client, loaded_pair):
    relationship, primary, standby, subnet = loaded_pair

    resp = superuser_client.post(
        reverse(PAGE_URL, kwargs={"pk": relationship.pk}),
        {"new_primary": standby.pk, "confirm": "true"},
    )

    assert resp.status_code == 302
    assert resp.url == relationship.get_absolute_url()
    assert _fresh(standby).ha_role == "primary"
    assert _fresh(primary).ha_role == "standby"
    subnet.refresh_from_db()
    assert subnet.server == standby


def test_page_reports_a_refused_change(superuser_client, loaded_pair):
    from netbox_dhcp_kea_plugin.models import DHCPServer

    relationship, primary, standby, _subnet = loaded_pair
    DHCPServer.objects.filter(pk=standby.pk).update(ha_address="")

    resp = superuser_client.post(
        reverse(PAGE_URL, kwargs={"pk": relationship.pk}),
        {"new_primary": standby.pk, "confirm": "true"},
    )

    assert resp.status_code == 200
    assert "HA address is required" in resp.content.decode()
    assert _fresh(primary).ha_role == "primary"


def test_relationship_page_shows_the_button_only_with_someone_to_hand_over_to(
    superuser_client, pair, dhcp_server_factory
):
    relationship, _primary, _standby = pair
    alone = _relationship("primary-only")
    dhcp_server_factory(name="only-member", ha_relationship=alone, ha_role="primary", ha_address="192.0.2.9")

    with_button = superuser_client.get(reverse(DETAIL_URL, kwargs={"pk": relationship.pk})).content.decode()
    without_button = superuser_client.get(reverse(DETAIL_URL, kwargs={"pk": alone.pk})).content.decode()

    assert reverse(PAGE_URL, kwargs={"pk": relationship.pk}) in with_button
    assert reverse(PAGE_URL, kwargs={"pk": alone.pk}) not in without_button


def test_page_needs_change_permission_on_servers(client, pair):
    from netbox_dhcp_kea_plugin.models import DHCPHARelationship

    relationship, _primary, standby = pair
    user = get_user_model().objects.create_user(username="ha-only", password="x")
    _grant(user, DHCPHARelationship, "view", "change")
    client.force_login(user)

    resp = client.post(
        reverse(PAGE_URL, kwargs={"pk": relationship.pk}),
        {"new_primary": standby.pk, "confirm": "true"},
    )

    assert resp.status_code == 403
    assert _fresh(standby).ha_role == "standby"


# --- The REST API ---


@pytest.fixture
def api_client():
    user = get_user_model().objects.create_superuser(username="ha-api", email="ha-api@example.com", password="x")
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def test_api_changes_the_primary(api_client, loaded_pair):
    relationship, primary, standby, subnet = loaded_pair

    resp = api_client.patch(
        reverse(API_URL, kwargs={"pk": relationship.pk}), {"new_primary": standby.pk}, format="json"
    )

    assert resp.status_code == 200, resp.content
    body = resp.json()
    assert body["moved"] == {"prefixes": 1, "client_classes": 1, "options": 1}
    assert body["relationship"]["id"] == relationship.pk
    assert _fresh(standby).ha_role == "primary"
    assert _fresh(primary).ha_role == "standby"
    subnet.refresh_from_db()
    assert subnet.server == standby


def test_api_refuses_a_server_outside_the_relationship(api_client, pair, dhcp_server_factory):
    relationship, primary, _standby = pair
    outsider = dhcp_server_factory(name="api-outsider")

    resp = api_client.patch(
        reverse(API_URL, kwargs={"pk": relationship.pk}), {"new_primary": outsider.pk}, format="json"
    )

    assert resp.status_code == 400, resp.content
    assert "not a member" in str(resp.json()["errors"])
    assert _fresh(primary).ha_role == "primary"


def test_api_needs_change_permission_on_servers(pair):
    from netbox_dhcp_kea_plugin.models import DHCPHARelationship

    relationship, _primary, standby = pair
    user = get_user_model().objects.create_user(username="ha-api-only", password="x")
    _grant(user, DHCPHARelationship, "view", "change")
    client = APIClient()
    client.force_authenticate(user=user)

    resp = client.patch(reverse(API_URL, kwargs={"pk": relationship.pk}), {"new_primary": standby.pk}, format="json")

    assert resp.status_code == 403, resp.content
    assert _fresh(standby).ha_role == "standby"
