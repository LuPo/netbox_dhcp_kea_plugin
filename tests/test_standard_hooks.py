"""Standard hooks keep their library on every write path, not only in the edit form."""

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework.test import APIClient

pytestmark = pytest.mark.django_db

DETAIL_URL = "plugins-api:netbox_dhcp_kea_plugin-api:hook-detail"
LIST_URL = "plugins-api:netbox_dhcp_kea_plugin-api:hook-list"


@pytest.fixture
def api_client(db):
    user = get_user_model().objects.create_superuser(username="api-admin", email="admin@example.com", password="x")
    client = APIClient()
    client.force_authenticate(user=user)
    return client


@pytest.fixture
def standard_hook(db):
    from netbox_dhcp_kea_plugin.models import Hook

    return Hook.objects.create(
        name="Example Standard Hook",
        library_name="libdhcp_example.so",
        description="Shipped with the plugin",
        is_standard=True,
        allowed_processes=["kea-dhcp4"],
    )


@pytest.fixture
def custom_hook(db):
    from netbox_dhcp_kea_plugin.models import Hook

    return Hook.objects.create(
        name="Example Custom Hook",
        library_name="/opt/example/libcustom.so",
        allowed_processes=["kea-dhcp4"],
    )


class TestAPI:
    def test_the_parameters_of_a_standard_hook_can_change(self, api_client, standard_hook):
        resp = api_client.patch(
            reverse(DETAIL_URL, args=[standard_hook.pk]), {"parameters": {"key": "value"}}, format="json"
        )

        assert resp.status_code == 200, resp.content
        standard_hook.refresh_from_db()
        assert standard_hook.parameters == {"key": "value"}

    def test_the_library_of_a_standard_hook_cannot_change(self, api_client, standard_hook):
        resp = api_client.patch(
            reverse(DETAIL_URL, args=[standard_hook.pk]), {"library_name": "libdhcp_other.so"}, format="json"
        )

        assert resp.status_code == 400
        assert "library_name" in resp.json()
        standard_hook.refresh_from_db()
        assert standard_hook.library_name == "libdhcp_example.so"

    def test_a_write_cannot_clear_the_standard_flag(self, api_client, standard_hook):
        api_client.patch(reverse(DETAIL_URL, args=[standard_hook.pk]), {"is_standard": False}, format="json")

        standard_hook.refresh_from_db()
        assert standard_hook.is_standard is True

    def test_a_new_hook_is_never_standard(self, api_client):
        from netbox_dhcp_kea_plugin.models import Hook

        resp = api_client.post(
            reverse(LIST_URL),
            {
                "name": "Posted Hook",
                "library_name": "libposted.so",
                "allowed_processes": ["kea-dhcp4"],
                "is_standard": True,
            },
            format="json",
        )

        assert resp.status_code == 201, resp.content
        assert Hook.objects.get(name="Posted Hook").is_standard is False

    def test_a_standard_hook_cannot_be_deleted(self, api_client, standard_hook):
        from netbox_dhcp_kea_plugin.models import Hook

        resp = api_client.delete(reverse(DETAIL_URL, args=[standard_hook.pk]))

        assert resp.status_code == 400
        assert "standard hook" in resp.json()["detail"]
        assert Hook.objects.filter(pk=standard_hook.pk).exists()

    def test_a_custom_hook_can_be_deleted(self, api_client, custom_hook):
        from netbox_dhcp_kea_plugin.models import Hook

        resp = api_client.delete(reverse(DETAIL_URL, args=[custom_hook.pk]))

        assert resp.status_code == 204
        assert not Hook.objects.filter(pk=custom_hook.pk).exists()


class TestUI:
    def test_the_delete_view_refuses_a_standard_hook(self, client, admin_user, standard_hook):
        from netbox_dhcp_kea_plugin.models import Hook

        client.force_login(admin_user)

        resp = client.post(
            reverse("plugins:netbox_dhcp_kea_plugin:hook_delete", args=[standard_hook.pk]), {"confirm": True}
        )

        assert resp.status_code == 302
        assert Hook.objects.filter(pk=standard_hook.pk).exists()

    def test_a_bulk_delete_with_a_standard_hook_deletes_nothing(self, client, admin_user, standard_hook, custom_hook):
        from netbox_dhcp_kea_plugin.models import Hook

        client.force_login(admin_user)

        client.post(
            reverse("plugins:netbox_dhcp_kea_plugin:hook_bulk_delete"),
            {"pk": [standard_hook.pk, custom_hook.pk], "_confirm": True, "confirm": True},
        )

        assert Hook.objects.filter(pk__in=[standard_hook.pk, custom_hook.pk]).count() == 2

    @pytest.mark.parametrize("view", ["hook", "hook_hook_groups"])
    def test_a_standard_hooks_pages_have_no_delete_button(self, client, admin_user, standard_hook, view):
        client.force_login(admin_user)

        resp = client.get(reverse(f"plugins:netbox_dhcp_kea_plugin:{view}", args=[standard_hook.pk]))

        assert resp.status_code == 200
        content = resp.content.decode()
        assert reverse("plugins:netbox_dhcp_kea_plugin:hook_edit", args=[standard_hook.pk]) in content
        assert reverse("plugins:netbox_dhcp_kea_plugin:hook_delete", args=[standard_hook.pk]) not in content

    @pytest.mark.parametrize("view", ["hook", "hook_hook_groups"])
    def test_a_custom_hooks_pages_have_a_delete_button(self, client, admin_user, custom_hook, view):
        client.force_login(admin_user)

        resp = client.get(reverse(f"plugins:netbox_dhcp_kea_plugin:{view}", args=[custom_hook.pk]))

        assert resp.status_code == 200
        assert reverse("plugins:netbox_dhcp_kea_plugin:hook_delete", args=[custom_hook.pk]) in resp.content.decode()


class TestCSVImport:
    def test_an_import_cannot_change_a_standard_hook(self, standard_hook):
        from netbox_dhcp_kea_plugin.forms import HookImportForm

        form = HookImportForm(
            instance=standard_hook,
            data={
                "name": standard_hook.name,
                "library_name": "libdhcp_other.so",
                "description": standard_hook.description,
                "allowed_processes": "kea-dhcp4",
            },
        )

        assert not form.is_valid()
        assert "library_name" in form.errors

    def test_an_import_creates_a_custom_hook(self):
        from netbox_dhcp_kea_plugin.forms import HookImportForm

        form = HookImportForm(
            data={
                "name": "Imported Hook",
                "library_name": "libimported.so",
                "allowed_processes": "kea-dhcp4",
            }
        )

        assert form.is_valid(), form.errors
        assert form.save().is_standard is False

    def test_a_csv_with_the_is_standard_column_is_refused(self, client, admin_user):
        from netbox_dhcp_kea_plugin.models import Hook

        client.force_login(admin_user)

        resp = client.post(
            reverse("plugins:netbox_dhcp_kea_plugin:hook_bulk_import"),
            {
                "data": "name,library_name,is_standard,allowed_processes\nImported Hook,libimported.so,false,kea-dhcp4",
                "format": "csv",
                "csv_delimiter": ",",
            },
        )

        assert resp.status_code == 200
        assert "Unrecognized header: is_standard" in str(resp.context["form"].errors)
        assert not Hook.objects.filter(name="Imported Hook").exists()


def test_an_unchanged_standard_hook_is_valid(standard_hook):
    standard_hook.parameters = {"key": "value"}

    standard_hook.full_clean()
