"""Client class REST API — option data can be attached and is held to the form's rules."""

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework.test import APIClient

pytestmark = pytest.mark.django_db

LIST_URL = "plugins-api:netbox_dhcp_kea_plugin-api:clientclass-list"
DETAIL_URL = "plugins-api:netbox_dhcp_kea_plugin-api:clientclass-detail"


@pytest.fixture
def api_client(db):
    user = get_user_model().objects.create_superuser(username="admin", email="admin@example.com", password="x")
    client = APIClient()
    client.force_authenticate(user=user)
    return client


@pytest.fixture
def other_space_option_data(db):
    """Option 43 option data in a second vendor option space."""
    from netbox_dhcp_kea_plugin.models import OptionData, OptionDefinition, VendorOptionSpace

    space = VendorOptionSpace.objects.create(name="OtherVendor")
    definition = OptionDefinition.objects.create(
        name="other-option", code=7, option_type="string", vendor_option_space=space
    )
    return OptionData.objects.create(
        distinctive_name="other-option-data",
        definition=definition,
        vendor_option_space=space,
        delivery_type="option43",
        data="other-value",
    )


def test_create_attaches_option_data(api_client, option_data):
    from netbox_dhcp_kea_plugin.models import ClientClass

    resp = api_client.post(
        reverse(LIST_URL),
        {"name": "api-class", "test_expression": "option[60].text == 'x'", "option_data": [option_data.pk]},
        format="json",
    )

    assert resp.status_code == 201, resp.content
    # Read back as full objects, as before the field became writable
    assert [item["distinctive_name"] for item in resp.json()["option_data"]] == ["test-option-data"]
    assert list(ClientClass.objects.get(name="api-class").option_data.all()) == [option_data]


def test_update_replaces_and_clears_option_data(api_client, client_class, option_data, option_data_standard):
    client_class.option_data.add(option_data)
    url = reverse(DETAIL_URL, args=[client_class.pk])

    resp = api_client.patch(url, {"option_data": [option_data_standard.pk]}, format="json")
    assert resp.status_code == 200, resp.content
    assert list(client_class.option_data.all()) == [option_data_standard]

    resp = api_client.patch(url, {"option_data": []}, format="json")
    assert resp.status_code == 200, resp.content
    assert not client_class.option_data.exists()


def test_update_without_option_data_keeps_it(api_client, client_class, option_data):
    client_class.option_data.add(option_data)

    resp = api_client.patch(
        reverse(DETAIL_URL, args=[client_class.pk]), {"description": "unchanged options"}, format="json"
    )

    assert resp.status_code == 200, resp.content
    assert list(client_class.option_data.all()) == [option_data]


def test_two_option43_spaces_are_refused(api_client, client_class, option_data, other_space_option_data):
    resp = api_client.patch(
        reverse(DETAIL_URL, args=[client_class.pk]),
        {"option_data": [option_data.pk, other_space_option_data.pk]},
        format="json",
    )

    assert resp.status_code == 400
    assert "only one vendor option space" in str(resp.json()["option_data"])
    assert not client_class.option_data.exists()


def test_create_assigns_servers(api_client, dhcp_server_factory):
    from netbox_dhcp_kea_plugin.models import ClientClass

    server = dhcp_server_factory(name="standalone")

    resp = api_client.post(reverse(LIST_URL), {"name": "api-class", "servers": [server.pk]}, format="json")

    assert resp.status_code == 201, resp.content
    assert [item["name"] for item in resp.json()["servers"]] == ["standalone"]
    assert list(ClientClass.objects.get(name="api-class").servers.all()) == [server]


def test_update_replaces_and_clears_servers(api_client, client_class, dhcp_server_factory):
    first = dhcp_server_factory(name="first")
    second = dhcp_server_factory(name="second")
    client_class.servers.add(first)
    url = reverse(DETAIL_URL, args=[client_class.pk])

    resp = api_client.patch(url, {"servers": [second.pk]}, format="json")
    assert resp.status_code == 200, resp.content
    assert list(client_class.servers.all()) == [second]

    resp = api_client.patch(url, {"servers": []}, format="json")
    assert resp.status_code == 200, resp.content
    assert not client_class.servers.exists()


def test_ha_standby_is_replaced_by_its_primary(api_client, client_class, dhcp_server_factory):
    from netbox_dhcp_kea_plugin.models import DHCPHARelationship

    relationship = DHCPHARelationship.objects.create(name="api-ha", mode="hot-standby")
    primary = dhcp_server_factory(name="ha-primary", ha_relationship=relationship, ha_role="primary")
    standby = dhcp_server_factory(name="ha-standby", ha_relationship=relationship, ha_role="standby")

    resp = api_client.patch(
        reverse(DETAIL_URL, args=[client_class.pk]), {"servers": [standby.pk, primary.pk]}, format="json"
    )

    assert resp.status_code == 200, resp.content
    # Both members resolve to the primary, once; the response shows what was stored
    assert [item["name"] for item in resp.json()["servers"]] == ["ha-primary"]
    assert list(client_class.servers.all()) == [primary]


def test_ha_member_without_primary_is_kept(api_client, client_class, dhcp_server_factory):
    """With no primary to inherit from, the server uses its own classes, so the assignment stays."""
    from netbox_dhcp_kea_plugin.models import DHCPHARelationship

    relationship = DHCPHARelationship.objects.create(name="api-ha-no-primary", mode="hot-standby")
    standby = dhcp_server_factory(name="lonely-standby", ha_relationship=relationship, ha_role="standby")

    resp = api_client.patch(reverse(DETAIL_URL, args=[client_class.pk]), {"servers": [standby.pk]}, format="json")

    assert resp.status_code == 200, resp.content
    assert list(client_class.servers.all()) == [standby]
    assert list(standby.get_effective_client_classes()) == [client_class]


def test_form_keeps_ha_member_without_primary(dhcp_server_factory):
    """The form used to drop such a server from the selection without a word."""
    from netbox_dhcp_kea_plugin.forms import ClientClassForm
    from netbox_dhcp_kea_plugin.models import DHCPHARelationship

    relationship = DHCPHARelationship.objects.create(name="form-ha-no-primary", mode="hot-standby")
    standby = dhcp_server_factory(name="form-standby", ha_relationship=relationship, ha_role="standby")

    form = ClientClassForm(data={"name": "form-class", "servers": [standby.pk]})

    assert form.is_valid(), form.errors
    assert list(form.cleaned_data["servers"]) == [standby]
    assert form._redirected_to_primary is False
