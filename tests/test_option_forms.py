"""The option definition and option data forms: edit and CSV import."""

import pytest
from ipam.models import IPAddress

from netbox_dhcp_kea_plugin.forms import (
    OptionDataForm,
    OptionDefinitionForm,
    OptionDefinitionImportForm,
)
from netbox_dhcp_kea_plugin.models import OptionDataIPSource, OptionDefinition

pytestmark = pytest.mark.django_db


@pytest.fixture
def standard_definition(db):
    """A standard option in the dhcp4 space, on a code the shipped standard options leave free."""
    return OptionDefinition.objects.create(
        name="standard-test-option", code=251, option_type="string", option_space="dhcp4", is_standard=True
    )


def definition(name, option_type, code=240, is_array=False, record_types=""):
    return OptionDefinition.objects.create(
        name=name,
        code=code,
        option_type=option_type,
        option_space="dhcp4",
        is_array=is_array,
        record_types=record_types,
    )


def ip(address):
    return IPAddress.objects.create(address=address)


# --- Option definition edit form ---


def definition_form(**changes):
    data = {"name": "custom-option", "code": 251, "option_type": "string", "option_space": "dhcp4"}
    data.update(changes)
    return OptionDefinitionForm(data=data)


def test_edit_form_refuses_a_standard_code_outside_a_vendor_space(standard_definition):
    form = definition_form()

    assert not form.is_valid()
    assert "already a standard DHCP option (standard-test-option)" in str(form.non_field_errors())


def test_edit_form_takes_a_standard_code_in_a_vendor_space(standard_definition, vendor_option_space):
    form = definition_form(vendor_option_space=vendor_option_space.pk)

    assert form.is_valid(), form.errors


def test_edit_form_offers_record_types_only_for_a_record():
    assert "record_types" not in definition_form().fields
    assert "record_types" in definition_form(option_type="record").fields


# --- Option definition CSV import ---


def test_import_takes_keas_type_and_space():
    form = OptionDefinitionImportForm(data={"name": "v6-option", "code": 240, "type": "string", "space": "dhcp6"})

    assert form.is_valid(), form.errors
    saved = form.save()
    assert (saved.option_type, saved.option_space, saved.vendor_option_space) == ("string", "dhcp6", None)


def test_import_space_names_a_vendor_option_space(vendor_option_space):
    form = OptionDefinitionImportForm(
        data={"name": "vendor-option", "code": 2, "type": "string", "space": vendor_option_space.name}
    )

    assert form.is_valid(), form.errors
    assert form.save().vendor_option_space == vendor_option_space


def test_import_refuses_an_unknown_space(vendor_option_space):
    """A typo in a vendor option space's name doesn't land the definition in dhcp4."""
    form = OptionDefinitionImportForm(data={"name": "typo", "code": 2, "type": "string", "space": "TestVendr"})

    assert not form.is_valid()
    assert form.errors["space"] == ["No vendor option space is named 'TestVendr'."]


def test_import_needs_a_type():
    form = OptionDefinitionImportForm(data={"name": "untyped", "code": 240, "option_space": "dhcp4"})

    assert not form.is_valid()
    assert "option_type" in form.errors


@pytest.mark.parametrize("columns", [{"option_space": "dhcp4"}, {}], ids=["with option_space", "without"])
def test_import_refuses_a_standard_code(standard_definition, columns):
    """Without an option_space column the definition gets dhcp4, so the check still applies."""
    form = OptionDefinitionImportForm(data={"name": "clash", "code": 251, "option_type": "string", **columns})

    assert not form.is_valid()
    assert "is a standard DHCP option (standard-test-option)" in str(form.non_field_errors())


def test_import_update_keeps_the_vendor_space_its_row_leaves_out(standard_definition, vendor_option_space):
    """Updating a vendor definition on a standard code, with only a description in the row."""
    existing = OptionDefinition.objects.create(
        name="vendor-251", code=251, option_type="string", option_space="dhcp4", vendor_option_space=vendor_option_space
    )
    data = {"id": existing.pk, "description": "updated"}
    form = OptionDefinitionImportForm(data=data, instance=existing)
    # As NetBox's bulk import does for an update: only the row's columns stay
    for name in [name for name in form.fields if name not in data]:
        del form.fields[name]

    assert form.is_valid(), form.errors
    assert form.save().description == "updated"


# --- Option data edit form ---


def option_data_form(definition, instance=None, **changes):
    data = {
        "distinctive_name": "form-option",
        "delivery_type": "standard",
        "option_space": "dhcp4",
        "definition": definition.pk,
        "csv_format": True,
    }
    data.update(changes)
    return OptionDataForm(data=data, instance=instance)


def test_a_text_option_has_a_data_field_and_no_address_selectors():
    form = option_data_form(definition("text-option", "string"), data="hello")

    assert "data" in form.fields
    assert "ipam_ip_sources" not in form.fields
    assert form.is_valid(), form.errors
    assert form.save().to_kea_dict()["data"] == "hello"


def test_an_address_list_option_takes_ipam_addresses():
    """The form gets the selection as IPAM lists it, so the addresses go in by address."""
    servers = definition("custom-servers", "ipv4-address", is_array=True)
    higher, lower = ip("192.0.2.20/24"), ip("192.0.2.10/24")

    form = option_data_form(servers, ipam_ip_sources=[higher.pk, lower.pk])

    assert "data" not in form.fields
    assert form.is_valid(), form.errors
    saved = form.save()
    sources = OptionDataIPSource.objects.filter(option_data=saved).order_by("ordinal")
    assert [source.object_id for source in sources] == [lower.pk, higher.pk]
    assert saved.to_kea_dict()["data"] == "192.0.2.10, 192.0.2.20"


def test_a_single_address_option_shows_its_address_when_edited():
    gateway = definition("custom-gateway", "ipv4-address")
    address = ip("192.0.2.1/24")
    saved = option_data_form(gateway, ipam_ip_sources=address.pk)
    assert saved.is_valid(), saved.errors
    option = saved.save()

    form = OptionDataForm(instance=option)

    assert form.initial["ipam_ip_sources"] == [address.pk]


def test_an_address_option_refuses_the_other_family():
    gateway = definition("custom-gateway", "ipv4-address")

    form = option_data_form(gateway, ipam_ip_sources=ip("2001:db8::1/64").pk)

    assert not form.is_valid()
    assert "takes IPv4 addresses" in str(form.non_field_errors())


def test_a_record_without_an_address_is_built_from_its_fields():
    record = definition("custom-record", "record", record_types="uint8, string")

    form = option_data_form(record, record_field_0="5", record_field_1="hello")

    assert {"record_field_0", "record_field_1"} <= set(form.fields)
    assert "data" not in form.fields
    assert form.is_valid(), form.errors
    saved = form.save()
    assert saved.data == "5, hello"
    assert saved.record_manual_fields == {"0": "5", "1": "hello"}
    # Edited again, the form shows the fields' values
    assert OptionDataForm(instance=saved).initial["record_field_1"] == "hello"


def test_a_record_with_an_address_gets_it_from_ipam():
    record = definition("custom-record-ip", "record", record_types="uint8, ipv4-address")
    address = ip("192.0.2.10/24")

    form = option_data_form(record, record_field_0="5", ipam_ip_sources=address.pk)

    assert "record_field_1" not in form.fields
    assert form.is_valid(), form.errors
    saved = form.save()
    assert saved.data == ""
    assert saved.to_kea_dict()["data"] == "5, 192.0.2.10"
