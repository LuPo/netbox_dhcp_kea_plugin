"""The plugin's objects are in NetBox's global search."""

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from netbox.registry import registry
from netbox.search.backends import search_backend

from netbox_dhcp_kea_plugin import models

pytestmark = pytest.mark.django_db

APP_LABEL = "netbox_dhcp_kea_plugin"


def plugin_indexes():
    return [index for label, index in registry["search"].items() if label.startswith(f"{APP_LABEL}.")]


def test_the_main_objects_are_indexed():
    indexed = {index.model for index in plugin_indexes()}

    for model in (
        models.DHCPServer,
        models.DHCPHARelationship,
        models.ClientClass,
        models.OptionData,
        models.OptionDefinition,
        models.VendorOptionSpace,
        models.StaticReservation,
    ):
        assert model in indexed, model.__name__


def test_every_indexed_and_displayed_attribute_is_a_field():
    """NetBox looks display attributes up with _meta.get_field(), so a property would break the results page."""
    for index in plugin_indexes():
        for name, _weight in index.fields:
            index.model._meta.get_field(name)
        for name in index.display_attrs:
            index.model._meta.get_field(name)


def test_secrets_are_not_indexed():
    secrets = {
        models.TSIGKey: {"secret_plaintext", "secret_ref"},
        models.DHCPHARelationship: {
            "ha_basic_auth_user",
            "ha_basic_auth_password",
            "ha_basic_auth_password_ref",
        },
        models.StorkServer: {"db_host", "db_name", "db_user"},
    }
    for index in plugin_indexes():
        names = {name for name, _weight in index.fields} | set(index.display_attrs)
        assert not names & secrets.get(index.model, set()), index.model.__name__


def test_the_search_page_finds_a_server_and_its_ha_relationship(client, dhcp_server_factory):
    relationship = models.DHCPHARelationship.objects.create(name="DHCP-EXAMPLE-SITE", mode="hot-standby")
    server = dhcp_server_factory(
        name="DHCP-EXAMPLE-SITE-01",
        ha_relationship=relationship,
        ha_role="primary",
        ha_address="192.168.1.71",
    )
    # NetBox indexes saves after the transaction commits, which a test never does.
    # One call per model: cache() uses the first object's index for all of them.
    search_backend.cache(relationship)
    search_backend.cache(server)
    client.force_login(get_user_model().objects.create_superuser(username="search", password="x"))

    found = {result.object for result in search_backend.search("DHCP-EXAMPLE-SITE")}
    page = client.get(reverse("search"), {"q": "DHCP-EXAMPLE-SITE"})

    assert found == {relationship, server}
    assert page.status_code == 200
    content = page.content.decode()
    assert server.get_absolute_url() in content
    assert relationship.get_absolute_url() in content
