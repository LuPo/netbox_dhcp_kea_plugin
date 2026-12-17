"""Option data import: a row finds its definition by name, by code, or both, in the row's space.

A definition is unique by vendor option space and code, not by name. The same
name can be in the standard space and in any number of vendor spaces.
"""

import pytest

from netbox_dhcp_kea_plugin.models import OptionData, OptionDefinition, VendorOptionSpace
from tests.test_import_export import drop_id, export, import_csv, rows

pytestmark = pytest.mark.django_db

HEADER = "distinctive_name,definition,code,vendor_option_space,delivery_type,data\n"


def _definition_of(distinctive_name):
    return OptionData.objects.get(distinctive_name=distinctive_name).definition


@pytest.fixture
def boot_server():
    """One name in the standard space and in two vendor spaces, with code 1 in both of those."""
    vendor_a = VendorOptionSpace.objects.create(name="vendor-a", enterprise_id=64001)
    vendor_b = VendorOptionSpace.objects.create(name="vendor-b", enterprise_id=64002)
    return {
        "standard": OptionDefinition.objects.create(
            name="boot-server", code=240, option_type="string", option_space="dhcp4"
        ),
        "vendor-a": OptionDefinition.objects.create(
            name="boot-server", code=1, option_type="string", vendor_option_space=vendor_a
        ),
        "vendor-b": OptionDefinition.objects.create(
            name="boot-server", code=1, option_type="string", vendor_option_space=vendor_b
        ),
    }


@pytest.fixture
def second_in_vendor_a(boot_server):
    """Another definition of the same name in vendor-a, under another code."""
    return OptionDefinition.objects.create(
        name="boot-server",
        code=7,
        option_type="string",
        vendor_option_space=boot_server["vendor-a"].vendor_option_space,
    )


def test_the_import_takes_a_code_column(admin_client, option_definition_no_vendor):
    errors = import_csv(admin_client, OptionData, HEADER + "by-both,standard-option,100,,standard,x\n")

    assert errors == []
    assert _definition_of("by-both") == option_definition_no_vendor


def test_a_name_in_several_spaces_is_found_in_the_rows_space(admin_client, boot_server):
    text = (
        HEADER
        + "in-a,boot-server,,vendor-a,option43,one\n"
        + "in-b,boot-server,,vendor-b,option43,two\n"
        + "plain,boot-server,,,standard,three\n"
    )

    errors = import_csv(admin_client, OptionData, text)

    assert errors == []
    assert _definition_of("in-a") == boot_server["vendor-a"]
    assert _definition_of("in-b") == boot_server["vendor-b"]
    assert _definition_of("plain") == boot_server["standard"]


def test_a_code_tells_apart_two_of_one_name_in_one_space(admin_client, boot_server, second_in_vendor_a):
    text = HEADER + "first,boot-server,1,vendor-a,option43,one\n" + "second,boot-server,7,vendor-a,option43,two\n"

    errors = import_csv(admin_client, OptionData, text)

    assert errors == []
    assert _definition_of("first") == boot_server["vendor-a"]
    assert _definition_of("second") == second_in_vendor_a


def test_a_code_alone_finds_the_definition(admin_client, boot_server):
    text = (
        "distinctive_name,code,vendor_option_space,delivery_type,data\n"
        + "by-code,1,vendor-b,option43,one\n"
        + "plain-by-code,240,,standard,two\n"
    )

    errors = import_csv(admin_client, OptionData, text)

    assert errors == []
    assert _definition_of("by-code") == boot_server["vendor-b"]
    assert _definition_of("plain-by-code") == boot_server["standard"]


def test_a_name_and_a_code_that_disagree_are_refused(admin_client, option_definition_no_vendor):
    errors = import_csv(admin_client, OptionData, HEADER + "wrong,standard-option,101,,standard,x\n")

    assert errors
    assert not OptionData.objects.filter(distinctive_name="wrong").exists()


def test_a_row_needs_a_name_or_a_code(admin_client, option_definition_no_vendor):
    errors = import_csv(admin_client, OptionData, "distinctive_name,delivery_type,data\nnothing,standard,x\n")

    assert errors
    assert not OptionData.objects.filter(distinctive_name="nothing").exists()


def test_a_name_that_still_fits_several_is_refused_and_says_how(admin_client, boot_server, second_in_vendor_a):
    errors = import_csv(admin_client, OptionData, HEADER + "which,boot-server,,vendor-a,option43,x\n")

    assert "give its code as well" in " ".join(errors)
    assert not OptionData.objects.filter(distinctive_name="which").exists()


def test_a_name_only_one_definition_has_is_found_as_before(admin_client, option_definition):
    """A row need not name the space of a definition whose name is the only one."""
    errors = import_csv(admin_client, OptionData, "distinctive_name,definition,data\nas-before,test-option,x\n")

    assert errors == []
    assert _definition_of("as-before") == option_definition


def test_the_export_has_the_code_and_imports_again(admin_client, boot_server):
    for key in ("vendor-a", "vendor-b"):
        definition = boot_server[key]
        OptionData.objects.create(
            distinctive_name=f"value-{key}",
            definition=definition,
            vendor_option_space=definition.vendor_option_space,
            delivery_type="option43",
            data=key,
        )

    exported = export(admin_client, OptionData)
    header, *data = rows(exported)
    codes = {row[header.index("distinctive_name")]: row[header.index("code")] for row in data}

    assert codes == {"value-vendor-a": "1", "value-vendor-b": "1"}
    assert import_csv(admin_client, OptionData, exported) == []

    OptionData.objects.all().delete()
    assert import_csv(admin_client, OptionData, drop_id(exported)) == []
    assert _definition_of("value-vendor-a") == boot_server["vendor-a"]
    assert _definition_of("value-vendor-b") == boot_server["vendor-b"]


def test_an_update_may_give_the_code_alone(admin_client, boot_server, second_in_vendor_a):
    definition = boot_server["vendor-a"]
    value = OptionData.objects.create(
        distinctive_name="moves",
        definition=definition,
        vendor_option_space=definition.vendor_option_space,
        delivery_type="option43",
        data="x",
    )

    errors = import_csv(admin_client, OptionData, f"id,code\n{value.pk},7\n")

    assert errors == []
    assert _definition_of("moves") == second_in_vendor_a


def test_an_update_without_either_keeps_the_definition(admin_client, boot_server):
    definition = boot_server["vendor-a"]
    value = OptionData.objects.create(
        distinctive_name="stays",
        definition=definition,
        vendor_option_space=definition.vendor_option_space,
        delivery_type="option43",
        data="x",
    )

    errors = import_csv(admin_client, OptionData, f"id,data\n{value.pk},y\n")

    assert errors == []
    value.refresh_from_db()
    assert (value.definition, value.data) == (definition, "y")
