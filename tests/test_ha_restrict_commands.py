"""HA restrict-commands: on by default, rendered for every Kea version.

Kea's HA hook accepts an unknown or misplaced key without complaint, so these
tests pin where the key goes: on the relationship, beside ``mode``, as Kea's
HA parser reads it, not under ``multi-threading`` or on a peer.
"""

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework.test import APIClient

pytestmark = pytest.mark.django_db


@pytest.fixture
def pair(dhcp_server_factory):
    from netbox_dhcp_kea_plugin.models import DHCPHARelationship

    ha = DHCPHARelationship.objects.create(name="restrict-pair", mode="hot-standby")
    primary = dhcp_server_factory(
        name="restrict-1", ip_suffix=140, ha_relationship=ha, ha_role="primary", ha_address="10.100.0.1"
    )
    dhcp_server_factory(
        name="restrict-2", ip_suffix=141, ha_relationship=ha, ha_role="standby", ha_address="10.100.0.2"
    )
    return ha, primary


def _ha_config(server):
    hooks = server.to_kea_dict()["Dhcp4"]["hooks-libraries"]
    (ha_hook,) = [hook for hook in hooks if "high-availability" in hook.get("parameters", {})]
    return ha_hook["parameters"]["high-availability"][0]


def test_it_is_on_by_default(pair):
    ha, primary = pair

    assert ha.restrict_commands is True
    assert _ha_config(primary)["restrict-commands"] is True


def test_it_can_be_turned_off(pair):
    ha, primary = pair
    ha.restrict_commands = False
    ha.save()

    assert _ha_config(primary)["restrict-commands"] is False


def test_it_sits_on_the_relationship_only(pair):
    _ha, primary = pair

    config = _ha_config(primary)

    assert "restrict-commands" not in config["multi-threading"]
    assert all("restrict-commands" not in peer for peer in config["peers"])


def test_it_is_rendered_without_multi_threading(pair):
    ha, primary = pair
    ha.enable_multi_threading = False
    ha.save()

    assert _ha_config(primary)["restrict-commands"] is True


def test_the_api_reads_and_writes_it(pair):
    ha, _primary = pair
    client = APIClient()
    client.force_authenticate(user=get_user_model().objects.create_superuser(username="restrict", password="x"))
    url = reverse("plugins-api:netbox_dhcp_kea_plugin-api:dhcpharelationship-detail", args=[ha.pk])

    assert client.get(url).data["restrict_commands"] is True
    resp = client.patch(url, {"restrict_commands": False}, format="json")

    assert resp.status_code == 200, resp.data
    ha.refresh_from_db()
    assert ha.restrict_commands is False


def test_the_form_has_it():
    from netbox_dhcp_kea_plugin.forms import DHCPHARelationshipForm

    assert "restrict_commands" in DHCPHARelationshipForm().fields
