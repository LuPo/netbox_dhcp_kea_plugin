"""Values Kea refuses are refused when they are saved, not when Kea loads them.

Each of these made Kea refuse the whole configuration it was in, checked with
``kea-dhcp4 -T`` and ``kea-dhcp-ddns -t`` on Kea 3.0 and 3.2: hook parameters
that are not a map, boot fields longer than a DHCP packet holds, option
definition and option space names Kea does not take, option definitions Kea
cannot build, a ``member()`` of a class Kea does not know, and TSIG key names
D2 cannot parse.

Stork's env files are written line by line from model fields, so a value with
a line break, a quote or a backslash would set or change another variable.

A TSIG key, an HA relationship and a DHCP server each name a secret file
(``secret_files.py``). A name that gives no file name broke rendering, and two
names that give the same file name only clashed at deploy time.
"""

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from rest_framework.test import APIClient

from netbox_dhcp_kea_plugin.models import (
    ClientClass,
    DHCPHARelationship,
    DHCPServer,
    Hook,
    OptionDefinition,
    StorkAgentGroup,
    StorkServer,
    TSIGKey,
    VendorOptionSpace,
)


def errors_of(instance, field=None):
    """The messages full_clean() gives for one field, or for the whole object when field is None."""
    try:
        instance.full_clean()
    except ValidationError as exc:
        messages = exc.message_dict
        if field is None:
            return messages.get("__all__", [])
        return messages.get(field, [])
    return []


def field_errors(model, field, value):
    """The messages the model field's own validation gives for a value."""
    try:
        model._meta.get_field(field).clean(value, None)
    except ValidationError as exc:
        return exc.messages
    return []


# The values below are named, because tests/test_kea_agreement.py gives the same ones to Kea.

# --- Hook parameters --------------------------------------------------------------------------

HOOK_PARAMETERS_REFUSED = [["a", "b"], "a string", 42]
HOOK_PARAMETERS_TAKEN = [None, {}, {"key": "value"}]


def hook(parameters):
    return Hook(
        name="example", library_name="libdhcp_example.so", allowed_processes=["kea-dhcp4"], parameters=parameters
    )


@pytest.mark.parametrize("parameters", HOOK_PARAMETERS_REFUSED)
def test_hook_parameters_that_are_not_a_map_are_refused(parameters):
    assert errors_of(hook(parameters), "parameters")


@pytest.mark.parametrize("parameters", HOOK_PARAMETERS_TAKEN)
def test_hook_parameters_that_are_a_map_or_empty_are_taken(parameters):
    assert errors_of(hook(parameters), "parameters") == []


def test_the_api_refuses_hook_parameters_that_are_not_a_map():
    user = get_user_model().objects.create_superuser(username="admin", email="admin@example.com", password="x")
    client = APIClient()
    client.force_authenticate(user=user)

    response = client.post(
        "/api/plugins/netbox_dhcp_kea_plugin/hooks/",
        {
            "name": "example",
            "library_name": "libdhcp_example.so",
            "allowed_processes": ["kea-dhcp4"],
            "parameters": ["a", "b"],
        },
        format="json",
    )

    assert response.status_code == 400
    assert "parameters" in response.json()


def test_every_standard_hook_passes():
    for standard_hook in Hook.objects.filter(is_standard=True):
        standard_hook.full_clean()


# --- Boot fields of a client class --------------------------------------------------------------


def pxe_class(**fields):
    return ClientClass(name="pxe", **fields)


def test_a_server_hostname_of_63_bytes_is_taken():
    assert errors_of(pxe_class(server_hostname="a" * 63), "server_hostname") == []


def test_a_server_hostname_over_63_bytes_is_refused():
    assert errors_of(pxe_class(server_hostname="a" * 64), "server_hostname")


def test_a_server_hostname_counts_bytes_not_characters():
    # 63 characters, 64 bytes: é takes two
    assert errors_of(pxe_class(server_hostname="a" * 62 + "é"), "server_hostname")


def test_a_boot_file_name_of_127_bytes_is_taken():
    assert errors_of(pxe_class(boot_file_name="a" * 127), "boot_file_name") == []


def test_a_boot_file_name_over_127_bytes_is_refused():
    assert errors_of(pxe_class(boot_file_name="a" * 128), "boot_file_name")


# --- member() in a client class test -------------------------------------------------------------


@pytest.fixture
def phones():
    return ClientClass.objects.create(name="phones", test_expression="option[60].text == 'phone'")


def test_member_of_a_class_that_does_not_exist_is_refused():
    errors = errors_of(ClientClass(name="desk-phones", test_expression="member('Missing')"), "test_expression")

    assert errors
    assert "Missing" in errors[0]


BUILT_IN_CLASSES = ["ALL", "KNOWN", "UNKNOWN", "BOOTP", "VENDOR_CLASS_docsis3.0", "HA_server1", "AFTER_x", "EXTERNAL_x"]


@pytest.mark.parametrize("name", BUILT_IN_CLASSES)
def test_member_of_a_built_in_class_is_taken(name):
    assert errors_of(ClientClass(name="desk-phones", test_expression=f"member('{name}')"), "test_expression") == []


def test_member_of_a_class_that_exists_is_taken(phones):
    test = "member('phones') and option[60].text == 'desk'"

    assert errors_of(ClientClass(name="desk-phones", test_expression=test), "test_expression") == []


def test_member_of_the_class_itself_is_refused():
    errors = errors_of(ClientClass(name="desk-phones", test_expression="member('desk-phones')"), "test_expression")

    assert errors


def test_a_test_saved_before_is_checked_only_when_it_changes(phones):
    ClientClass.objects.filter(pk=phones.pk).update(test_expression="member('Missing')")
    phones.refresh_from_db()
    phones.description = "only the description changes"

    assert errors_of(phones, "test_expression") == []

    phones.test_expression = "member('Missing') or member('ALL')"
    assert errors_of(phones, "test_expression")


# --- Option definition and option space names -----------------------------------------------------


def definition(**fields):
    values = {"name": "site-option", "code": 224, "option_type": "string", "option_space": "dhcp4"}
    values.update(fields)
    return OptionDefinition(**values)


OPTION_NAMES_TAKEN = ["foo-bar_1", "a", "Foo", "1foo", "a__b"]
OPTION_NAMES_REFUSED = ["foo bar", "foo.bar", "-foo", "foo-", "_foo", "foo_", "foo/bar", "foo:bar", "fóo"]
SPACE_NAMES_REFUSED = ["foo bar", "foo.bar", "-foo", "foo_"]
VENDOR_SPACE_NAMES_REFUSED = ["example phones", "example.phones", "example-phones-"]


@pytest.mark.parametrize("name", OPTION_NAMES_TAKEN)
def test_option_names_kea_takes_are_taken(name):
    assert errors_of(definition(name=name), "name") == []


@pytest.mark.parametrize("name", OPTION_NAMES_REFUSED)
def test_option_names_kea_refuses_are_refused(name):
    assert errors_of(definition(name=name), "name")


@pytest.mark.parametrize("space", SPACE_NAMES_REFUSED)
def test_an_encapsulated_space_name_kea_refuses_is_refused(space):
    assert errors_of(definition(option_type="empty", encapsulate=space), "encapsulate")


@pytest.mark.parametrize("name", VENDOR_SPACE_NAMES_REFUSED)
def test_vendor_option_space_names_kea_refuses_are_refused(name):
    assert errors_of(VendorOptionSpace(name=name), "name")


def test_a_vendor_option_space_name_kea_takes_is_taken():
    assert errors_of(VendorOptionSpace(name="example-phones"), "name") == []


# --- Option definitions Kea cannot build -----------------------------------------------------------


TYPES_WITHOUT_AN_ARRAY = ["string", "binary", "empty"]
RECORD_TYPES_REFUSED = ["uint8", "uint8, strng", "uint8, empty", "uint8, record"]
DHCP4_CODES_REFUSED = [0, 255]
DHCP4_CODES_TAKEN = [224, 254]


@pytest.mark.parametrize("option_type", TYPES_WITHOUT_AN_ARRAY)
def test_an_array_of_a_type_kea_has_no_array_of_is_refused(option_type):
    assert errors_of(definition(option_type=option_type, is_array=True))


def test_an_array_of_addresses_is_taken():
    assert errors_of(definition(option_type="ipv4-address", is_array=True)) == []


def test_an_array_that_encapsulates_a_space_is_refused():
    assert errors_of(definition(option_type="uint8", is_array=True, encapsulate="other"))


@pytest.mark.parametrize("record_types", RECORD_TYPES_REFUSED)
def test_record_types_kea_cannot_build_are_refused(record_types):
    assert errors_of(definition(option_type="record", record_types=record_types))


def test_an_empty_record_type_is_refused():
    # Kea skips an empty element. Here it is refused, as the slip it most likely is.
    assert errors_of(definition(option_type="record", record_types="uint8, , string"))


def test_record_types_kea_can_build_are_taken():
    assert errors_of(definition(option_type="record", record_types="uint8, ipv4-address")) == []


def test_record_types_go_with_a_definition_that_is_no_longer_a_record():
    saved = definition(option_type="record", record_types="uint8, ipv4-address")
    saved.save()
    saved.option_type = "string"

    saved.full_clean()

    assert saved.record_types == ""
    assert "record-types" not in saved.to_kea_dict()


@pytest.mark.parametrize("code", DHCP4_CODES_REFUSED)
def test_the_dhcp4_codes_kea_reserves_are_refused(code):
    assert errors_of(definition(code=code))


@pytest.mark.parametrize("code", DHCP4_CODES_TAKEN)
def test_dhcp4_codes_kea_takes_are_taken(code):
    assert errors_of(definition(code=code)) == []


def test_a_vendor_code_over_255_is_refused():
    space = VendorOptionSpace.objects.create(name="example-phones", enterprise_id=32473)

    assert errors_of(definition(code=256, vendor_option_space=space))
    assert errors_of(definition(code=255, vendor_option_space=space)) == []


def test_every_standard_definition_passes_the_rules_kea_has():
    standards = OptionDefinition.objects.filter(is_standard=True)

    assert standards
    for standard in standards:
        assert standard.kea_problems() == [], standard.name
        assert field_errors(OptionDefinition, "name", standard.name) == [], standard.name


# --- Stork env file values ---------------------------------------------------------------------------

STORK_SERVER_ENV_FIELDS = ["db_host", "db_name", "db_user", "rest_base_url", "endpoint_fqdn"]


@pytest.mark.parametrize("field", STORK_SERVER_ENV_FIELDS)
@pytest.mark.parametrize(
    "value", ["stork\nSTORK_DATABASE_PASSWORD=x", "stork\r", "two words", 'quo"te', "back\\slash", "tab\there"]
)
def test_a_stork_server_value_that_could_break_its_env_line_is_refused(field, value):
    assert field_errors(StorkServer, field, value)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("db_host", "db.example.com"),
        ("db_name", "stork"),
        ("db_user", "stork_user"),
        ("rest_base_url", "/stork/"),
        ("endpoint_fqdn", "stork.example.com"),
    ],
)
def test_ordinary_stork_server_values_are_taken(field, value):
    assert field_errors(StorkServer, field, value) == []


def test_a_stork_exporter_address_that_could_break_its_env_line_is_refused():
    assert field_errors(StorkAgentGroup, "prometheus_exporter_address", "0.0.0.0\nSTORK_X=1")
    assert field_errors(StorkAgentGroup, "prometheus_exporter_address", "0.0.0.0") == []


# --- TSIG key names --------------------------------------------------------------------------------


def tsig_key(name):
    return TSIGKey(name=name, algorithm="HMAC-SHA256")


TSIG_KEY_NAMES_TAKEN = ["d2.example.com.", "d2.example.com", "d2key", "d2_key.example.com", "a" * 63 + ".example.com"]
TSIG_KEY_NAMES_REFUSED = ["d2:key", "d2..example.com", ".d2.example.com", "a" * 64 + ".example.com", "..."]


@pytest.mark.parametrize("name", TSIG_KEY_NAMES_TAKEN)
def test_tsig_key_names_d2_takes_are_taken(name):
    assert errors_of(tsig_key(name), "name") == []


@pytest.mark.parametrize("name", TSIG_KEY_NAMES_REFUSED)
def test_tsig_key_names_d2_refuses_are_refused(name):
    assert errors_of(tsig_key(name), "name")


def test_a_tsig_key_name_longer_than_a_dns_name_is_refused():
    name = ".".join(["a" * 63] * 4) + "."

    assert errors_of(tsig_key(name), "name")


# --- Names that become secret file names ---------------------------------------------------------------


def test_a_tsig_key_whose_file_name_another_key_has_is_refused():
    TSIGKey.objects.create(name="d2 key", algorithm="HMAC-SHA256", secret_plaintext="LSWXnfkKZjdPJI5QxlpnfQ==")

    errors = errors_of(tsig_key("d2-key"), "name")

    assert errors
    assert "d2 key" in errors[0]


def test_an_ha_relationship_whose_file_name_another_has_is_refused():
    DHCPHARelationship.objects.create(name="Site A")

    assert errors_of(DHCPHARelationship(name="Site-A"), "name")
    assert errors_of(DHCPHARelationship(name="Site B"), "name") == []


def test_a_dhcp_server_whose_file_name_another_server_has_is_refused(dhcp_server_factory):
    dhcp_server_factory(name="dhcp 1")

    assert errors_of(DHCPServer(name="dhcp-1"), "name")
    assert errors_of(DHCPServer(name="dhcp-2"), "name") == []


def test_a_dhcp_server_name_that_gives_no_file_name_is_refused():
    assert errors_of(DHCPServer(name="@@@"), "name")


def test_a_name_saved_before_is_checked_only_when_it_changes(dhcp_server_factory):
    dhcp_server_factory(name="dhcp 1")
    other = dhcp_server_factory(name="other")
    DHCPServer.objects.filter(pk=other.pk).update(name="dhcp-1")
    other.refresh_from_db()

    assert errors_of(other, "name") == []


# --- Rendering a name saved before the checks ------------------------------------------------------------


@pytest.fixture
def server_without_a_file_name(dhcp_server_factory):
    """A server saved before the checks, whose name gives its control socket's secret directory no name."""
    server = dhcp_server_factory(name="placeholder")
    DHCPServer.objects.filter(pk=server.pk).update(
        name="@@@",
        ctrl_socket_type="http",
        ctrl_socket_http_address="127.0.0.1",
        ctrl_socket_http_port=8000,
        ctrl_socket_auth_user="stork",
        ctrl_socket_auth_password="example-password",
    )
    server.refresh_from_db()
    return server


def test_kea_config_answers_409_for_a_name_that_gives_no_file_name(server_without_a_file_name):
    user = get_user_model().objects.create_superuser(username="admin", email="admin@example.com", password="x")
    client = APIClient()
    client.force_authenticate(user=user)

    response = client.get(
        f"/api/plugins/netbox_dhcp_kea_plugin/dhcp-servers/{server_without_a_file_name.pk}/kea-config/"
    )

    assert response.status_code == 409
    assert "file" in response.json()["detail"]


def test_the_kea_configuration_tab_shows_why_it_cannot_render(server_without_a_file_name, client):
    user = get_user_model().objects.create_superuser(username="admin", email="admin@example.com", password="x")
    client.force_login(user)

    response = client.get(f"/plugins/netbox_dhcp_kea_plugin/dhcp-servers/{server_without_a_file_name.pk}/kea-config/")

    assert response.status_code == 200
    assert "can&#x27;t name a secret file" in response.content.decode()
