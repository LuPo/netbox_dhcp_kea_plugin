"""A standard option definition's page is read-only: a badge, and no Edit or Delete."""

import pytest
from django.urls import reverse

pytestmark = pytest.mark.django_db

READ_ONLY_BADGE = "Standard Option (Read-Only)"


@pytest.fixture
def standard_definition(db):
    """A standard option in the dhcp4 space, on a code the shipped standard options leave free."""
    from netbox_dhcp_kea_plugin.models import OptionDefinition

    return OptionDefinition.objects.create(
        name="standard-test-option", code=251, option_type="string", option_space="dhcp4", is_standard=True
    )


def page(client, user, definition):
    client.force_login(user)
    resp = client.get(reverse("plugins:netbox_dhcp_kea_plugin:optiondefinition", args=[definition.pk]))
    assert resp.status_code == 200
    return resp.content.decode()


def test_a_standard_definitions_page_has_no_edit_or_delete_button(client, admin_user, standard_definition):
    content = page(client, admin_user, standard_definition)

    assert READ_ONLY_BADGE in content
    assert reverse("plugins:netbox_dhcp_kea_plugin:optiondefinition_edit", args=[standard_definition.pk]) not in content
    assert (
        reverse("plugins:netbox_dhcp_kea_plugin:optiondefinition_delete", args=[standard_definition.pk]) not in content
    )


def test_a_custom_definitions_page_has_edit_and_delete_buttons(client, admin_user, option_definition):
    content = page(client, admin_user, option_definition)

    assert READ_ONLY_BADGE not in content
    assert reverse("plugins:netbox_dhcp_kea_plugin:optiondefinition_edit", args=[option_definition.pk]) in content
    assert reverse("plugins:netbox_dhcp_kea_plugin:optiondefinition_delete", args=[option_definition.pk]) in content
