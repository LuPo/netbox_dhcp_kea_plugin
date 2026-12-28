"""A column with a model default may be left out of a new object's CSV row: it gets the default."""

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
    "SubnetImportForm": ["auto_reservations"],
}


# Import form -> its columns with a model default that a new object's row may leave out
OPTIONAL_DEFAULTS = {
    "D2DaemonImportForm": ["listener_mode", "ncr_format", "ncr_protocol", "port"],
    "DHCPHARelationshipImportForm": [
        "ha_basic_auth_password_backend",
        "heartbeat_delay",
        "http_client_threads",
        "http_listener_threads",
        "max_ack_delay",
        "max_rejected_lease_updates",
        "max_response_delay",
        "max_unacked_clients",
    ],
    "DHCPServerImportForm": ["ctrl_socket_auth_password_backend"],
    "OptionDataImportForm": ["option_space"],
    "ReservationProfileImportForm": ["weight"],
    "StorkAgentGroupImportForm": ["agent_port", "log_level", "operating_mode", "prometheus_exporter_proxy_path"],
    "StorkServerImportForm": [
        "db_host",
        "db_name",
        "db_port",
        "db_ssl_mode",
        "db_user",
        "default_agent_registration",
        "endpoint_type",
        "log_level",
        "rest_port",
    ],
    "SubnetImportForm": ["max_lifetime", "routers_option_offset", "valid_lifetime"],
    "TSIGKeyImportForm": ["algorithm", "secret_backend"],
}

# Columns with a model default a row must still give
KEEP_REQUIRED = {
    "DHCPHARelationshipImportForm": ("mode",),
    "DHCPServerImportForm": ("status",),
    "HookImportForm": ("allowed_processes",),
    "StorkServerImportForm": ("status",),
}


def import_forms():
    return {name: getattr(forms, name) for name in forms.__all__ if name.endswith("ImportForm")}


def model_field(form_class, name):
    try:
        return form_class._meta.model._meta.get_field(name)
    except Exception:
        return None


def true_default_fields(form_class):
    """The form's fields backed by a model BooleanField that defaults to True."""
    meta = form_class._meta
    return sorted(
        field.name
        for field in meta.model._meta.get_fields()
        if isinstance(field, models.BooleanField) and field.default is True and field.name in (meta.fields or ())
    )


def required_default_fields(form_class):
    """The columns a new object's row has to give though their model field has a default."""
    names = []
    for name, field in form_class.base_fields.items():
        model = model_field(form_class, name)
        if field.required and model is not None and model.has_default():
            names.append(name)
    return sorted(names)


def test_every_import_form_with_a_true_default_uses_the_mixin():
    needing = {name: true_default_fields(cls) for name, cls in import_forms().items() if true_default_fields(cls)}

    assert needing == {name: sorted(fields) for name, fields in TRUE_DEFAULTS.items()}
    for name in needing:
        assert issubclass(import_forms()[name], ImportModelDefaultsMixin), name


def test_every_required_column_with_a_default_is_optional_or_kept():
    expected = {
        name: sorted([*OPTIONAL_DEFAULTS.get(name, ()), *KEEP_REQUIRED.get(name, ())])
        for name in {*OPTIONAL_DEFAULTS, *KEEP_REQUIRED}
    }
    needing = {name: fields for name, cls in import_forms().items() if (fields := required_default_fields(cls))}

    assert needing == expected
    for name, cls in import_forms().items():
        if name in OPTIONAL_DEFAULTS:
            assert issubclass(cls, ImportModelDefaultsMixin), name
        assert tuple(getattr(cls, "keep_required", ())) == KEEP_REQUIRED.get(name, ()), name


@pytest.mark.parametrize("form_name", sorted(OPTIONAL_DEFAULTS))
def test_a_new_row_may_leave_out_a_column_with_a_default(form_name):
    form = getattr(forms, form_name)(data={})

    for name in OPTIONAL_DEFAULTS[form_name]:
        assert form.fields[name].required is False, name
    for name in KEEP_REQUIRED.get(form_name, ()):
        assert form.fields[name].required is True, name


@pytest.mark.parametrize("form_name", sorted(OPTIONAL_DEFAULTS))
def test_a_left_out_or_blank_column_gets_the_model_default(form_name):
    columns = OPTIONAL_DEFAULTS[form_name]
    blank = columns[0]
    form = getattr(forms, form_name)(data={blank: ""})
    form.is_valid()  # other required columns may fail

    for name in columns:
        assert form.cleaned_data[name] == model_field(type(form), name).get_default(), name


def test_an_update_still_requires_what_its_row_gives():
    relationship = DHCPHARelationship.objects.create(name="pair", mode="hot-standby")
    form = forms.DHCPHARelationshipImportForm(data={"id": relationship.pk}, instance=relationship)

    assert form.fields["heartbeat_delay"].required is True


@pytest.mark.parametrize("form_name", sorted(TRUE_DEFAULTS))
def test_a_left_out_column_gets_the_default(form_name):
    # Only the defaults matter here: other required columns may fail
    form = getattr(forms, form_name)(data={"name": "imported"})
    form.is_valid()

    for field in TRUE_DEFAULTS[form_name]:
        assert form.cleaned_data[field] is True, field


def ha_row(**columns):
    """A new HA relationship's CSV row: only the name and the mode are required."""
    return {"name": "pair", "mode": "hot-standby", **columns}


def test_a_left_out_ha_column_saves_the_default():
    form = forms.DHCPHARelationshipImportForm(data=ha_row(heartbeat_delay=""))

    assert form.is_valid(), form.errors
    relationship = form.save()
    assert relationship.enable_multi_threading is True
    assert relationship.http_dedicated_listener is True
    assert relationship.heartbeat_delay == DHCPHARelationship._meta.get_field("heartbeat_delay").get_default()
    assert relationship.ha_basic_auth_password_backend == "plaintext"


def test_a_given_column_overrides_the_default():
    form = forms.DHCPHARelationshipImportForm(data=ha_row(heartbeat_delay="2500"))

    assert form.is_valid(), form.errors
    assert form.save().heartbeat_delay == 2500


def test_a_kept_column_is_still_required():
    form = forms.DHCPHARelationshipImportForm(data={"name": "pair"})

    assert not form.is_valid()
    assert "mode" in form.errors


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
