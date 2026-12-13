"""A checkbox column left out of a CSV import gets the model's default, not False."""

import pytest
from django.db import models

from netbox_dhcp_kea_plugin import forms
from netbox_dhcp_kea_plugin.forms.common import ImportModelDefaultsMixin
from netbox_dhcp_kea_plugin.models import DHCPHARelationship

pytestmark = pytest.mark.django_db

# Import form -> its fields whose model default is True
TRUE_DEFAULTS = {
    "OptionDataImportForm": ["csv_format"],
    "DHCPHARelationshipImportForm": ["enable_multi_threading", "http_dedicated_listener", "restrict_commands"],
    "D2DaemonImportForm": ["log_to_file", "log_to_stdout"],
    "DHCPServerImportForm": ["ha_auto_failover", "log_to_file", "log_to_stdout"],
    "StorkAgentGroupImportForm": ["prometheus_per_subnet_stats"],
}


def true_default_fields(form_class):
    """The form's fields backed by a model BooleanField that defaults to True."""
    meta = form_class._meta
    return sorted(
        field.name
        for field in meta.model._meta.get_fields()
        if isinstance(field, models.BooleanField) and field.default is True and field.name in (meta.fields or ())
    )


def test_every_import_form_with_a_true_default_uses_the_mixin():
    import_forms = {name: getattr(forms, name) for name in forms.__all__ if name.endswith("ImportForm")}
    needing = {name: true_default_fields(cls) for name, cls in import_forms.items() if true_default_fields(cls)}

    assert needing == {name: sorted(fields) for name, fields in TRUE_DEFAULTS.items()}
    for name in needing:
        assert issubclass(import_forms[name], ImportModelDefaultsMixin), name


@pytest.mark.parametrize("form_name", sorted(TRUE_DEFAULTS))
def test_a_left_out_column_gets_the_default(form_name):
    # Only the defaults matter here: other required columns may fail
    form = getattr(forms, form_name)(data={"name": "imported"})
    form.is_valid()

    for field in TRUE_DEFAULTS[form_name]:
        assert form.cleaned_data[field] is True, field


def ha_row(**columns):
    """A new HA relationship's CSV row: the import requires the timing and auth columns."""
    return {
        "name": "pair",
        "mode": "hot-standby",
        "heartbeat_delay": "10000",
        "max_response_delay": "60000",
        "max_ack_delay": "5000",
        "max_unacked_clients": "5",
        "max_rejected_lease_updates": "10",
        "http_listener_threads": "4",
        "http_client_threads": "4",
        "ha_basic_auth_password_backend": "plaintext",
        **columns,
    }


def test_a_left_out_ha_column_saves_the_default():
    form = forms.DHCPHARelationshipImportForm(data=ha_row())

    assert form.is_valid(), form.errors
    relationship = form.save()
    assert relationship.enable_multi_threading is True
    assert relationship.http_dedicated_listener is True


def test_a_false_column_stays_false():
    form = forms.DHCPHARelationshipImportForm(data=ha_row(enable_multi_threading="false"))

    assert form.is_valid(), form.errors
    relationship = form.save()
    assert relationship.enable_multi_threading is False
    assert relationship.http_dedicated_listener is True


def test_option_data_without_csv_format_takes_text(option_definition_no_vendor):
    """It was False, and the import then wanted the data in hex."""
    form = forms.OptionDataImportForm(
        data={
            "distinctive_name": "imported",
            "definition": option_definition_no_vendor.name,
            "option_space": "dhcp4",
            "data": "hello",
        }
    )

    assert form.is_valid(), form.errors
    option = form.save()
    assert option.csv_format is True
    assert "csv-format" not in option.to_kea_dict()


def test_an_update_keeps_what_its_row_leaves_out():
    relationship = DHCPHARelationship.objects.create(name="pair", mode="hot-standby", enable_multi_threading=False)
    data = {"id": relationship.pk, "description": "updated"}
    form = forms.DHCPHARelationshipImportForm(data=data, instance=relationship)
    # As NetBox's bulk import does for an update: only the row's columns stay
    for name in [name for name in form.fields if name not in data]:
        del form.fields[name]

    assert form.is_valid(), form.errors
    assert form.save().enable_multi_threading is False
