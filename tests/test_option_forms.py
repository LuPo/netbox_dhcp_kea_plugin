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


def test_edit_form_refuses_a_code_kea_defines_itself(vendor_option_space):
    """Kea sets option 53, the message type, itself: no standard definition here, and no custom one."""
    form = definition_form(code=53)

    assert not form.is_valid()
    assert "Kea defines dhcp4 option 53 itself" in str(form.non_field_errors())
    assert definition_form(code=53, vendor_option_space=vendor_option_space.pk).is_valid()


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


def test_import_refuses_a_code_kea_defines_itself():
    form = OptionDefinitionImportForm(data={"name": "client-fqdn", "code": 81, "option_type": "string"})

    assert not form.is_valid()
    assert "Kea defines dhcp4 option 81 itself" in str(form.non_field_errors())


def test_import_update_without_a_code_column_reports_a_code_kea_defines(vendor_option_space):
    """An earlier definition on such a code, updated by a row without the code column."""
    existing = OptionDefinition.objects.create(name="old-82", code=82, option_type="string", option_space="dhcp4")
    data = {"id": existing.pk, "description": "updated"}
    form = OptionDefinitionImportForm(data=data, instance=existing)
    for name in [name for name in form.fields if name not in data]:
        del form.fields[name]

    assert not form.is_valid()
    assert "Kea defines dhcp4 option 82 itself" in str(form.non_field_errors())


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


@pytest.fixture
def dns_record(db):
    """An A record in a netbox-dns zone."""
    from netbox_dns.models import NameServer, Record, View, Zone

    view, _ = View.objects.get_or_create(name="default")
    soa, _ = NameServer.objects.get_or_create(name="ns-soa.example.com")
    zone = Zone.objects.create(name="example.com", view=view, soa_mname=soa, soa_rname="hostmaster.example.com")
    return Record.objects.create(zone=zone, name="ns1", type="A", value="192.0.2.53")


@pytest.mark.parametrize("enabled", [True, False])
def test_an_address_option_offers_dns_records_only_with_netbox_dns(settings, monkeypatch, enabled):
    monkeypatch.setitem(settings.PLUGINS_CONFIG["netbox_dhcp_kea_plugin"], "enable_netbox_dns", enabled)
    servers = definition("custom-servers", "ipv4-address", is_array=True)

    assert ("dns_record_sources" in option_data_form(servers).fields) is enabled


def test_an_address_list_option_takes_ipam_addresses_and_dns_records(settings, monkeypatch, dns_record):
    """The IPAM addresses come first, then the DNS records."""
    monkeypatch.setitem(settings.PLUGINS_CONFIG["netbox_dhcp_kea_plugin"], "enable_netbox_dns", True)
    servers = definition("custom-servers", "ipv4-address", is_array=True)
    address = ip("192.0.2.10/24")

    form = option_data_form(servers, ipam_ip_sources=[address.pk], dns_record_sources=[dns_record.pk])

    assert form.is_valid(), form.errors
    saved = form.save()
    sources = OptionDataIPSource.objects.filter(option_data=saved).order_by("ordinal")
    assert [(source.content_type.model, source.object_id) for source in sources] == [
        ("ipaddress", address.pk),
        ("record", dns_record.pk),
    ]
    assert saved.to_kea_dict()["data"] == "192.0.2.10, 192.0.2.53"
    # Edited again, the form shows both selections
    initial = OptionDataForm(instance=saved).initial
    assert initial["ipam_ip_sources"] == [address.pk]
    assert initial["dns_record_sources"] == [dns_record.pk]


def test_a_single_address_option_refuses_an_address_and_a_record(settings, monkeypatch, dns_record):
    monkeypatch.setitem(settings.PLUGINS_CONFIG["netbox_dhcp_kea_plugin"], "enable_netbox_dns", True)
    gateway = definition("custom-gateway", "ipv4-address")

    form = option_data_form(gateway, ipam_ip_sources=ip("192.0.2.1/24").pk, dns_record_sources=dns_record.pk)

    assert not form.is_valid()
    assert "is not an array: choose an IPAM address or a DNS record, not both" in str(form.non_field_errors())
