"""What a model stores can be read through the REST API.

A field added to a model is easily added to its edit form alone. A subnet's
Auto Reservations was: it changes the rendered configuration, and no API,
list, page or import showed it.
"""

import pytest
from django.apps import apps
from django.urls import reverse

from netbox_dhcp_kea_plugin.models import Subnet
from tests.test_graphql import _gql, gql_client  # noqa: F401
from tests.test_import_export import export, import_csv, rows
from tests.test_subnet_api_writes import SUBNET_DETAIL_URL, SUBNET_LIST_URL, api_client  # noqa: F401

pytestmark = pytest.mark.django_db

# NetBox's own bookkeeping, which its base serializer handles
NOT_DATA = {"id", "created", "last_updated", "custom_field_data"}

# (model, field): why the API leaves it out
LEFT_OUT = {
    ("OptionDataIPSource", "option_data"): "an IP source is read and written inside its option data",
    ("OptionDataIPSource", "tags"): "an IP source is one row of its option data, not an object of its own in the API",
}


def test_every_model_field_is_in_its_serializer():
    from netbox_dhcp_kea_plugin.api import serializers

    missing = []
    for model in apps.get_app_config("netbox_dhcp_kea_plugin").get_models():
        serializer = getattr(serializers, f"{model.__name__}Serializer", None)
        assert serializer is not None, f"{model.__name__} has no serializer"
        stored = {field.name for field in model._meta.get_fields() if field.concrete and not field.auto_created}
        for name in sorted(stored - NOT_DATA - set(serializer.Meta.fields)):
            if (model.__name__, name) not in LEFT_OUT:
                missing.append(f"{model.__name__}.{name}")

    assert not missing, f"Not in the REST API: {', '.join(missing)}. Add each to its serializer, or to LEFT_OUT."


def test_what_is_left_out_is_still_left_out():
    """An entry of LEFT_OUT that no longer applies should go."""
    from netbox_dhcp_kea_plugin.api import serializers

    for model_name, field in LEFT_OUT:
        assert field not in getattr(serializers, f"{model_name}Serializer").Meta.fields


class TestAutoReservations:
    @pytest.fixture
    def subnet(self, subnet_factory):
        return subnet_factory()

    def test_the_api_reads_and_sets_it(self, api_client, subnet):  # noqa: F811
        url = reverse(SUBNET_DETAIL_URL, args=[subnet.pk])

        assert api_client.get(url).data["auto_reservations"] is True

        resp = api_client.patch(url, {"auto_reservations": False}, format="json")
        subnet.refresh_from_db()
        assert resp.status_code == 200, resp.data
        assert subnet.auto_reservations is False

    def test_the_api_filters_by_it(self, api_client, subnet, subnet_factory):  # noqa: F811
        off = subnet_factory()
        Subnet.objects.filter(pk=off.pk).update(auto_reservations=False)

        resp = api_client.get(reverse(SUBNET_LIST_URL), {"auto_reservations": "false"})

        assert [row["id"] for row in resp.data["results"]] == [off.pk]

    def test_graphql_has_it(self, gql_client, subnet):  # noqa: F811
        data = _gql(gql_client, "{ netbox_dhcp_kea_subnet_list { id auto_reservations } }")

        assert data["netbox_dhcp_kea_subnet_list"] == [{"id": str(subnet.pk), "auto_reservations": True}]

    def test_the_export_has_it_and_the_import_sets_it(self, admin_client, subnet):
        header, row = rows(export(admin_client, Subnet))
        assert row[header.index("auto_reservations")] == "true"

        errors = import_csv(admin_client, Subnet, f"id,auto_reservations\n{subnet.pk},false\n")

        subnet.refresh_from_db()
        assert errors == []
        assert subnet.auto_reservations is False

    def test_a_new_subnet_from_an_import_gets_the_default(self, admin_client, prefix_factory, dhcp_server):
        prefix = prefix_factory()

        errors = import_csv(admin_client, Subnet, f"prefix,server\n{prefix.prefix},{dhcp_server.name}\n")

        assert errors == []
        assert Subnet.objects.get(prefix=prefix).auto_reservations is True

    def test_the_page_shows_it(self, admin_client, subnet):
        page = admin_client.get(subnet.get_absolute_url()).content.decode()

        assert "Auto Reservations" in page

    def test_the_list_can_show_it(self):
        from netbox_dhcp_kea_plugin.tables import SubnetTable

        assert "auto_reservations" in SubnetTable.base_columns


class TestOtherFields:
    def test_a_reservations_last_sync_is_read_and_set(self, api_client, subnet_factory):  # noqa: F811
        from dcim.models import MACAddress
        from ipam.models import IPAddress
        from netaddr import IPNetwork

        from netbox_dhcp_kea_plugin.models import StaticReservation

        subnet = subnet_factory()
        network = IPNetwork(str(subnet.prefix.prefix))
        reservation = StaticReservation.objects.create(
            subnet=subnet,
            ip_address=IPAddress.objects.create(address=f"{network[40]}/{network.prefixlen}"),
            mac_address=MACAddress.objects.create(mac_address="02:00:00:00:00:40"),
            source="nac",
        )
        url = reverse("plugins-api:netbox_dhcp_kea_plugin-api:staticreservation-detail", args=[reservation.pk])

        assert api_client.get(url).data["last_synced"] is None

        resp = api_client.patch(url, {"last_synced": "2026-01-15T10:00:00Z"}, format="json")
        reservation.refresh_from_db()
        assert resp.status_code == 200, resp.data
        assert reservation.last_synced.isoformat() == "2026-01-15T10:00:00+00:00"

    def test_an_option_datas_record_fields_are_read_only(self, api_client, option_data_standard):  # noqa: F811
        url = reverse("plugins-api:netbox_dhcp_kea_plugin-api:optiondata-detail", args=[option_data_standard.pk])

        assert api_client.get(url).data["record_manual_fields"] is None

        resp = api_client.patch(url, {"record_manual_fields": {"0": "changed"}}, format="json")
        option_data_standard.refresh_from_db()
        assert resp.status_code == 200, resp.data
        assert option_data_standard.record_manual_fields is None
