"""A list's "All Data" export is the CSV its import reads, and importing it gives the same objects back."""

import csv
import io
from collections import Counter

import pytest
from core.models import ObjectType
from django.apps import apps
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import transaction
from django.db.models import ProtectedError
from django.urls import reverse
from extras.models import CustomField
from ipam.models import IPAddress
from netbox.registry import registry
from users.models import ObjectPermission

from netbox_dhcp_kea_plugin.export import ImportReadyExportMixin
from netbox_dhcp_kea_plugin.models import Hook, OptionDefinition, Subnet, TSIGKey

APP = "netbox_dhcp_kea_plugin"
pytestmark = pytest.mark.django_db


def registered_view(model, action):
    import netbox_dhcp_kea_plugin.views  # noqa: F401  (registers the views)

    for entry in registry["views"][APP].get(model._meta.model_name, []):
        if entry["name"] == action:
            return entry["view"]
    return None


def exported_types():
    """(model, list view) for every list view with the import-ready export."""
    result = []
    for model in sorted(apps.get_app_config(APP).get_models(), key=lambda m: m.__name__):
        view = registered_view(model, "list")
        if view is not None and issubclass(view, ImportReadyExportMixin):
            result.append((model, view))
    return result


def export(client, model, query=""):
    url = reverse(f"plugins:{APP}:{model._meta.model_name}_list")
    response = client.get(f"{url}?export{query}")
    assert response.status_code == 200, response
    return response.content.decode()


def rows(text):
    return list(csv.reader(io.StringIO(text)))


def import_csv(client, model, text):
    """Import `text` through the import page; the errors when it is refused."""
    url = reverse(f"plugins:{APP}:{model._meta.model_name}_bulk_import")
    response = client.post(url, {"data": text, "format": "csv", "csv_delimiter": ","})
    if response.status_code == 302:
        return []
    return [str(error) for error in response.context["form"].non_field_errors()] or ["refused"]


def drop_id(text):
    """The file without its id column, so an import creates the objects."""
    output = io.StringIO()
    csv.writer(output, lineterminator="\n").writerows(row[1:] for row in rows(text))
    return output.getvalue()


def without_id(text):
    """The rows without their first column, id."""
    return Counter(tuple(row[1:]) for row in rows(text)[1:])


@pytest.fixture
def demo(settings, monkeypatch):
    plugin_settings = {
        **settings.PLUGINS_CONFIG[APP],
        "enable_stork": True,
        "enable_ddns": True,
        "enable_netbox_dns": True,
        "demo_data": {**apps.get_app_config(APP).default_settings["demo_data"], "enabled": True},
    }
    monkeypatch.setitem(settings.PLUGINS_CONFIG, APP, plugin_settings)
    call_command("generate_kea_demo_data", "--seed", "7", stdout=io.StringIO())
    # Custom fields on subnets: text, boolean, and an object, which the import takes by ID
    subnet_type = ObjectType.objects.get_for_model(Subnet)
    for name, field_type, related in (
        ("team", "text", None),
        ("monitored", "boolean", None),
        ("gateway", "object", ObjectType.objects.get_for_model(IPAddress)),
    ):
        field = CustomField.objects.create(name=name, type=field_type, related_object_type=related)
        field.object_types.set([subnet_type])
    for subnet in Subnet.objects.select_related("server"):
        subnet.custom_field_data.update(team="netops", monitored=True, gateway=subnet.server.ip_address_id)
        subnet.save()
    # The demo data uses only standard hooks, which the export leaves out
    Hook.objects.create(
        name="Custom Hook",
        library_name="libdhcp_custom.so",
        allowed_processes=["kea-dhcp4", "kea-dhcp6"],
        parameters={"mode": "audit", "levels": [1, 2]},
    )


def test_every_import_has_the_import_ready_export():
    import netbox_dhcp_kea_plugin.views  # noqa: F401

    for model in apps.get_app_config(APP).get_models():
        import_view = registered_view(model, "bulk_import")
        if import_view is None:
            continue
        list_view = registered_view(model, "list")
        assert issubclass(list_view, ImportReadyExportMixin), model.__name__
        assert list_view.import_form is import_view.model_form, model.__name__


def test_importing_the_export_gives_the_same_objects(demo, admin_client):
    subnet_header = rows(export(admin_client, Subnet))[0]
    assert {"cf_team", "cf_monitored", "cf_gateway"} <= set(subnet_header)

    failures = []
    for model, view in exported_types():
        name = model.__name__
        before = export(admin_client, model)
        header, *data = rows(before)
        if not data:
            failures.append(f"{name}: the demo data has none to export")
            continue

        # As it is: the rows update their objects to what they already are
        savepoint = transaction.savepoint_create()
        errors = import_csv(admin_client, model, before)
        after = export(admin_client, model)
        transaction.savepoint_rollback(savepoint)
        if errors:
            failures.append(f"{name}, update: {errors[:2]}")
        elif after != before:
            failures.append(f"{name}, update: the export changed")

        # Without id: the rows create the objects again
        savepoint = transaction.savepoint_create()
        try:
            view().export_queryset(view.queryset.model.objects.all()).delete()
        except ProtectedError:
            transaction.savepoint_rollback(savepoint)
            continue
        errors = import_csv(admin_client, model, drop_id(before))
        after = export(admin_client, model)
        transaction.savepoint_rollback(savepoint)
        if errors:
            failures.append(f"{name}, create: {errors[:2]}")
        elif without_id(after) != without_id(before):
            failures.append(f"{name}, create: {sorted((without_id(before) - without_id(after)).elements())[:1]}")

    assert not failures, "\n".join(failures)


def test_the_export_skips_standard_definitions_and_follows_the_filters(admin_client):
    custom = OptionDefinition.objects.create(name="custom-one", code=240, option_type="string", option_space="dhcp4")
    OptionDefinition.objects.create(name="custom-two", code=241, option_type="string", option_space="dhcp4")

    ids = [row[0] for row in rows(export(admin_client, OptionDefinition))[1:]]
    filtered = [row[0] for row in rows(export(admin_client, OptionDefinition, "&q=custom-one"))[1:]]

    assert len(ids) == 2
    assert filtered == [str(custom.pk)]


@pytest.mark.parametrize("permitted", [True, False])
def test_a_secret_is_exported_only_with_its_permission(client, permitted):
    TSIGKey.objects.create(name="key.example.com.", algorithm="HMAC-SHA256", secret_backend="plaintext")
    user = get_user_model().objects.create_user(username="exporter")
    permission = ObjectPermission.objects.create(name="view keys", actions=["view"])
    permission.users.add(user)
    permission.object_types.add(ObjectType.objects.get_for_model(TSIGKey))
    if permitted:
        permission.actions = ["view", "view_secret"]
        permission.save()
    client.force_login(user)

    header = rows(export(client, TSIGKey))[0]

    assert ("secret_plaintext" in header) is permitted


def test_the_export_has_only_the_objects_the_user_may_view(client):
    allowed = TSIGKey.objects.create(name="allowed.example.com.", algorithm="HMAC-SHA256")
    TSIGKey.objects.create(name="hidden.example.com.", algorithm="HMAC-SHA256")
    user = get_user_model().objects.create_user(username="exporter")
    permission = ObjectPermission.objects.create(
        name="view one key", actions=["view"], constraints={"name": "allowed.example.com."}
    )
    permission.users.add(user)
    permission.object_types.add(ObjectType.objects.get_for_model(TSIGKey))
    client.force_login(user)

    ids = [row[0] for row in rows(export(client, TSIGKey))[1:]]

    assert ids == [str(allowed.pk)]


@pytest.mark.parametrize("model_name", ["optiondefinition", "optiondata", "subnet"])
def test_the_current_view_export_works(admin_client, model_name):
    """The option lists passed an argument NetBox's tables refuse, and failed."""
    url = reverse(f"plugins:{APP}:{model_name}_list")

    assert admin_client.get(f"{url}?export=table").status_code == 200
