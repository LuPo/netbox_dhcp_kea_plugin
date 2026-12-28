"""A form draws no heading and no label for fields it has left out.

NetBox draws the heading of a fieldset and the label of an inline row even when
the form has none of their fields, so a form that removes fields has to leave
their rows and groups out of its fieldsets too.
"""

import importlib
import inspect
import pkgutil

import pytest
from django import forms
from django.urls import reverse
from utilities.forms.rendering import FieldSet, InlineFields, ObjectAttribute

import netbox_dhcp_kea_plugin.forms
from netbox_dhcp_kea_plugin.forms.common import ShownFieldSets


class _Form(forms.Form):
    name = forms.CharField()
    address = forms.CharField()
    port = forms.IntegerField()
    comment = forms.CharField()

    fieldsets = ShownFieldSets(
        FieldSet("name", InlineFields("address", "port", label="Listener"), name="General"),
        FieldSet("comment", ObjectAttribute("pk"), name="Notes"),
    )


def _drawn(form):
    """The headings a form draws, each with the labels or names of its rows."""
    return {
        fieldset.name: [getattr(row, "label", None) or getattr(row, "name", row) for row in fieldset.items]
        for fieldset in form.fieldsets
    }


class TestShownFieldSets:
    def test_a_form_with_all_its_fields_draws_everything(self):
        assert _drawn(_Form()) == {"General": ["name", "Listener"], "Notes": ["comment", "pk"]}

    def test_an_inline_row_without_fields_is_left_out(self):
        form = _Form()
        del form.fields["address"]
        del form.fields["port"]

        assert _drawn(form)["General"] == ["name"]

    def test_an_inline_row_keeps_its_label_while_one_field_is_left(self):
        form = _Form()
        del form.fields["port"]

        assert _drawn(form)["General"] == ["name", "Listener"]

    def test_a_group_without_rows_is_left_out(self):
        form = _Form()
        for name in ("name", "address", "port"):
            del form.fields[name]

        assert list(_drawn(form)) == ["Notes"]

    def test_a_row_that_is_no_field_is_kept(self):
        form = _Form()
        del form.fields["comment"]

        assert _drawn(form)["Notes"] == ["pk"]

    def test_the_class_has_all_of_them(self):
        assert [fieldset.name for fieldset in _Form.fieldsets] == ["General", "Notes"]


def _plugin_forms():
    """Every form class of the plugin that has fieldsets."""
    found = []
    package = netbox_dhcp_kea_plugin.forms
    for module_info in pkgutil.iter_modules(package.__path__):
        module = importlib.import_module(f"{package.__name__}.{module_info.name}")
        for _, form in inspect.getmembers(module, inspect.isclass):
            if form.__module__ == module.__name__ and issubclass(form, forms.BaseForm):
                if getattr(form, "fieldsets", None):
                    found.append(form)
    return found


@pytest.mark.django_db
@pytest.mark.parametrize("form_class", _plugin_forms(), ids=lambda form: form.__name__)
def test_no_plugin_form_draws_a_group_for_fields_it_lacks(form_class):
    form = form_class()

    form.fields.clear()

    assert [fieldset.name for fieldset in form.fieldsets] == []


@pytest.mark.django_db
class TestPages:
    def _daemon_page(self, client, **fields):
        from netbox_dhcp_kea_plugin.models import D2Daemon

        daemon = D2Daemon.objects.create(name="d2", **fields)
        return client.get(reverse("plugins:netbox_dhcp_kea_plugin:d2daemon_edit", args=[daemon.pk])).text

    def test_a_remote_d2_daemon_has_a_listener_row(self, admin_client):
        from ipam.models import IPAddress

        address = IPAddress.objects.create(address="192.0.2.53/24")

        page = self._daemon_page(admin_client, listener_mode="remote", ip_address=address)

        assert 'aria-label="Listener"' in page

    def test_a_local_d2_daemon_has_none(self, admin_client):
        page = self._daemon_page(admin_client, listener_mode="local")

        assert 'aria-label="Listener"' not in page

    @pytest.mark.parametrize(("member", "drawn"), [(0, True), (1, False)], ids=["primary", "standby"])
    def test_only_the_primary_has_headings_for_what_it_holds(self, ha_pair, admin_client, member, drawn):
        server = ha_pair[1:][member]

        page = admin_client.get(reverse("plugins:netbox_dhcp_kea_plugin:dhcpserver_edit", args=[server.pk])).text

        for heading in ("DHCP Configuration", "Boot Options"):
            assert (f'aria-label="{heading}"' in page) is drawn
