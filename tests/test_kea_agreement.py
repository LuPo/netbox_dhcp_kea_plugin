"""Kea refuses what the plugin refuses, and accepts what the plugin renders instead.

The plugin refuses a value when it is saved if Kea would refuse the whole
configuration the value ends up in (``tests/test_kea_refused_values.py``). What
it cannot refuse, because the data is NetBox's own, it renders around and
reports (``tests/test_config_problems.py``, ``tests/test_ha_without_primary.py``).

Those rules were read from Kea's documentation and tried by hand. These tests
give Kea itself the same values, so a rule that is stricter or looser than
Kea's, or one a Kea release changes, fails here.

A test of a refusal also checks Kea's message for the words it has for that
fault, so a configuration Kea refuses for another reason does not pass.
"""

import pytest
from django.conf import settings
from ipam.models import IPAddress, IPRange, Prefix
from netaddr import IPNetwork

from netbox_dhcp_kea_plugin.models import (
    ClientClass,
    DHCPHARelationship,
    Hook,
    Subnet,
    VendorOptionSpace,
)
from tests.kea import d2_refusal, dhcp4_refusal, write_secret_files
from tests.test_kea_refused_values import (
    BUILT_IN_CLASSES,
    DHCP4_CODES_REFUSED,
    DHCP4_CODES_TAKEN,
    HOOK_PARAMETERS_REFUSED,
    OPTION_NAMES_REFUSED,
    OPTION_NAMES_TAKEN,
    RECORD_TYPES_REFUSED,
    SPACE_NAMES_REFUSED,
    TSIG_KEY_NAMES_REFUSED,
    TSIG_KEY_NAMES_TAKEN,
    TYPES_WITHOUT_AN_ARRAY,
    VENDOR_SPACE_NAMES_REFUSED,
    definition,
    errors_of,
    pxe_class,
    tsig_key,
)
from tests.test_static_reservations import _make_derived

pytestmark = [pytest.mark.django_db, pytest.mark.kea]

MAC = "02:00:00:00:00:01"


def dhcp4(**keys):
    """A Dhcp4 configuration of these keys alone, a dash for each underscore."""
    return {"Dhcp4": {key.replace("_", "-"): value for key, value in keys.items()}}


def assert_refused(refusal, tmp_path, saying):
    """Kea refused, in these words. The file's path is left out: it holds the test's name."""
    assert refusal is not None, "Kea accepted the configuration"
    assert saying in refusal.replace(str(tmp_path), ""), refusal


def assert_kea_refuses(config, tmp_path, saying):
    assert_refused(dhcp4_refusal(config, tmp_path), tmp_path, saying)


def assert_kea_accepts(config, tmp_path):
    refusal = dhcp4_refusal(config, tmp_path)

    assert refusal is None, refusal


@pytest.fixture
def secret_dir(tmp_path, monkeypatch):
    """Secret files go under the test's own directory, where Kea reads them."""
    directory = tmp_path / "secrets"
    monkeypatch.setitem(settings.PLUGINS_CONFIG["netbox_dhcp_kea_plugin"], "kea_secret_dir", str(directory))
    return directory


def render(server):
    """The server's configuration, with its secret files written as the deployment would."""
    write_secret_files(server.secret_files())
    return server.to_kea_dict()


# --- Hook parameters --------------------------------------------------------------------------


def lease_commands(parameters):
    """A hook library every Kea has, so only its parameters can be at fault."""
    return Hook(
        name="lease-commands",
        library_name="libdhcp_lease_cmds.so",
        allowed_processes=["kea-dhcp4"],
        parameters=parameters,
    )


@pytest.mark.parametrize("parameters", HOOK_PARAMETERS_REFUSED)
def test_hook_parameters_that_are_not_a_map(parameters, tmp_path):
    hook = lease_commands(parameters)

    assert errors_of(hook, "parameters")
    assert_kea_refuses(dhcp4(hooks_libraries=[hook.to_kea_dict()]), tmp_path, "expecting {")


@pytest.mark.parametrize("parameters", [None, {"key": "value"}])
def test_hook_parameters_that_are_a_map_or_empty(parameters, tmp_path):
    hook = lease_commands(parameters)

    assert errors_of(hook, "parameters") == []
    assert_kea_accepts(dhcp4(hooks_libraries=[hook.to_kea_dict()]), tmp_path)


# --- Boot fields of a client class --------------------------------------------------------------


def saved_class(**fields):
    """A class as a row saved before the plugin had the rule: created without validation."""
    return ClientClass.objects.create(name="pxe", **fields)


@pytest.mark.parametrize(
    ("field", "value", "saying"),
    [
        ("server_hostname", "a" * 64, "server-hostname must be at most 63 bytes long"),
        # 63 characters, 64 bytes: é takes two
        ("server_hostname", "a" * 62 + "é", "server-hostname must be at most 63 bytes long"),
        ("boot_file_name", "a" * 129, "boot-file-name must be at most 127 bytes long"),
    ],
)
def test_a_boot_field_longer_than_the_packet_holds(field, value, saying, tmp_path):
    assert errors_of(pxe_class(**{field: value}), field)
    assert_kea_refuses(dhcp4(client_classes=[saved_class(**{field: value}).to_kea_dict()]), tmp_path, saying)


def test_boot_fields_as_long_as_the_packet_holds(tmp_path):
    fields = {"server_hostname": "a" * 63, "boot_file_name": "a" * 127}

    assert errors_of(pxe_class(**fields)) == []
    assert_kea_accepts(dhcp4(client_classes=[saved_class(**fields).to_kea_dict()]), tmp_path)


# --- member() in a client class test -------------------------------------------------------------


def class_entry(name, test):
    return ClientClass(name=name, test_expression=test)


def classes(*entries):
    return dhcp4(client_classes=[{"name": entry.name, "test": entry.test_expression} for entry in entries])


def test_member_of_a_class_that_does_not_exist(tmp_path):
    desk_phones = class_entry("desk-phones", "member('Missing')")

    assert errors_of(desk_phones, "test_expression")
    assert_kea_refuses(classes(desk_phones), tmp_path, "Not defined client class 'Missing'")


def test_member_of_the_class_itself(tmp_path):
    desk_phones = class_entry("desk-phones", "member('desk-phones')")

    assert errors_of(desk_phones, "test_expression")
    assert_kea_refuses(classes(desk_phones), tmp_path, "Not defined client class 'desk-phones'")


def test_member_of_the_built_in_classes(tmp_path):
    entries = [class_entry(f"class-{index}", f"member('{name}')") for index, name in enumerate(BUILT_IN_CLASSES)]

    for entry in entries:
        assert errors_of(entry, "test_expression") == []
    assert_kea_accepts(classes(*entries), tmp_path)


def test_member_of_a_class_defined_before(tmp_path):
    phones = ClientClass.objects.create(name="phones", test_expression="option[60].text == 'phone'")
    desk_phones = class_entry("desk-phones", "member('phones')")

    assert errors_of(desk_phones, "test_expression") == []
    assert_kea_accepts(classes(phones, desk_phones), tmp_path)


# --- Option definitions ---------------------------------------------------------------------------


def option_defs(*definitions):
    return dhcp4(option_def=[entry.to_kea_dict() for entry in definitions])


@pytest.mark.parametrize("name", OPTION_NAMES_REFUSED)
def test_an_option_name_kea_does_not_take(name, tmp_path):
    option = definition(name=name)

    assert errors_of(option, "name")
    assert_kea_refuses(option_defs(option), tmp_path, "invalid option name")


def test_the_option_names_kea_takes(tmp_path):
    options = [definition(name=name, code=224 + index) for index, name in enumerate(OPTION_NAMES_TAKEN)]

    for option in options:
        assert errors_of(option, "name") == []
    assert_kea_accepts(option_defs(*options), tmp_path)


@pytest.mark.parametrize("space", SPACE_NAMES_REFUSED)
def test_an_encapsulated_space_name_kea_does_not_take(space, tmp_path):
    option = definition(option_type="empty", encapsulate=space)

    assert errors_of(option, "encapsulate")
    assert_kea_refuses(option_defs(option), tmp_path, "invalid encapsulated option space name")


@pytest.mark.parametrize("name", VENDOR_SPACE_NAMES_REFUSED)
def test_a_vendor_option_space_name_kea_does_not_take(name, tmp_path):
    space = VendorOptionSpace(name=name, enterprise_id=32473)

    assert errors_of(space, "name")
    assert_kea_refuses(
        option_defs(definition(code=1, vendor_option_space=space)), tmp_path, "invalid option space name"
    )


def test_a_vendor_option_space_name_kea_takes(tmp_path):
    space = VendorOptionSpace(name="example-phones", enterprise_id=32473)

    assert errors_of(space, "name") == []
    assert_kea_accepts(option_defs(definition(code=1, vendor_option_space=space)), tmp_path)


@pytest.mark.parametrize("option_type", TYPES_WITHOUT_AN_ARRAY)
def test_an_array_of_a_type_kea_has_no_array_of(option_type, tmp_path):
    option = definition(option_type=option_type, is_array=True)

    assert errors_of(option)
    assert_kea_refuses(option_defs(option), tmp_path, "is not a valid option definition")


def test_an_array_that_encapsulates_a_space(tmp_path):
    option = definition(option_type="uint8", is_array=True, encapsulate="other")

    assert errors_of(option)
    assert_kea_refuses(option_defs(option), tmp_path, "may not encapsulate any option space")


@pytest.mark.parametrize("record_types", RECORD_TYPES_REFUSED)
def test_record_types_kea_cannot_build(record_types, tmp_path):
    option = definition(option_type="record", record_types=record_types)

    assert errors_of(option)
    assert_kea_refuses(option_defs(option), tmp_path, "record")  # "type 'record'", or "to the record"


def test_the_definitions_kea_can_build(tmp_path):
    options = [
        definition(name="addresses", code=224, option_type="ipv4-address", is_array=True),
        definition(name="pairs", code=225, option_type="record", record_types="uint8, ipv4-address"),
    ]

    for option in options:
        assert errors_of(option) == []
    assert_kea_accepts(option_defs(*options), tmp_path)


@pytest.mark.parametrize("code", DHCP4_CODES_REFUSED)
def test_a_dhcp4_code_kea_reserves(code, tmp_path):
    option = definition(code=code)

    assert errors_of(option)
    assert_kea_refuses(option_defs(option), tmp_path, f"invalid option code '{code}'")


def test_the_dhcp4_codes_kea_takes(tmp_path):
    options = [definition(name=f"site-option-{code}", code=code) for code in DHCP4_CODES_TAKEN]

    for option in options:
        assert errors_of(option) == []
    assert_kea_accepts(option_defs(*options), tmp_path)


def test_a_vendor_code_over_255(tmp_path):
    space = VendorOptionSpace.objects.create(name="example-phones", enterprise_id=32473)
    too_high = definition(code=256, vendor_option_space=space)
    highest = definition(code=255, vendor_option_space=space)

    assert errors_of(too_high)
    assert_kea_refuses(option_defs(too_high), tmp_path, "invalid option code '256'")
    assert errors_of(highest) == []
    assert_kea_accepts(option_defs(highest), tmp_path)


# --- TSIG key names -------------------------------------------------------------------------------


def d2_with_keys(names, tmp_path):
    """A D2 configuration with a key of each name. The secret is a file, as the plugin renders it."""
    secret = tmp_path / "tsig.secret"
    secret.write_text("c2VjcmV0LWZvci1hLXRlc3Qta2V5LW9ubHk=")
    keys = [{"name": name, "algorithm": "hmac-sha256", "secret-file": str(secret)} for name in names]
    return {"DhcpDdns": {"ip-address": "127.0.0.1", "port": 53001, "tsig-keys": keys}}


@pytest.mark.parametrize("name", [*TSIG_KEY_NAMES_REFUSED, ".".join(["a" * 63] * 4) + "."])
def test_a_tsig_key_name_d2_does_not_take(name, tmp_path):
    assert errors_of(tsig_key(name), "name")

    assert_refused(d2_refusal(d2_with_keys([name], tmp_path), tmp_path), tmp_path, "Cannot make D2TsigKey")


def test_the_tsig_key_names_d2_takes(tmp_path):
    for name in TSIG_KEY_NAMES_TAKEN:
        assert errors_of(tsig_key(name), "name") == []

    refusal = d2_refusal(d2_with_keys(TSIG_KEY_NAMES_TAKEN, tmp_path), tmp_path)

    assert refusal is None, refusal


# --- One MAC address twice, addresses inside pools, IPv6 ---------------------------------------------


def reservation(address, mac=MAC):
    return {"hw-address": mac, "ip-address": address}


def subnet4(number, reservations, **keys):
    return {"id": number, "subnet": f"192.0.{number}.0/24", "reservations": reservations, **keys}


def test_kea_refuses_one_mac_twice_in_a_subnet(tmp_path):
    config = dhcp4(subnet4=[subnet4(2, [reservation("192.0.2.10"), reservation("192.0.2.20")])])

    assert_kea_refuses(config, tmp_path, f"failed to add new host using the HW address '{MAC}'")


def test_kea_refuses_one_mac_twice_in_the_global_reservations(tmp_path):
    config = dhcp4(
        reservations=[reservation("192.0.2.10"), reservation("192.0.3.10")],
        subnet4=[subnet4(2, []), subnet4(3, [])],
    )

    assert_kea_refuses(config, tmp_path, f"failed to add new host using the HW address '{MAC}'")


def test_kea_accepts_one_mac_in_two_subnets(tmp_path):
    config = dhcp4(subnet4=[subnet4(2, [reservation("192.0.2.10")]), subnet4(3, [reservation("192.0.3.10")])])

    assert_kea_accepts(config, tmp_path)


def test_kea_says_nothing_about_a_reservation_inside_a_pool(tmp_path):
    """Kea does not reserve it when reservations are out of pool: only the plugin's check tells."""
    config = dhcp4(
        subnet4=[
            subnet4(
                2,
                [reservation("192.0.2.150")],
                pools=[{"pool": "192.0.2.100 - 192.0.2.200"}],
                **{"reservations-out-of-pool": True, "reservations-in-subnet": True},
            )
        ]
    )

    assert_kea_accepts(config, tmp_path)


def test_kea_refuses_an_ipv6_subnet_in_dhcp4(tmp_path):
    config = dhcp4(subnet4=[{"id": 1, "subnet": "2001:db8::/64"}])

    assert_kea_refuses(config, tmp_path, "Non IPv4 prefix 2001:db8::")


@pytest.fixture
def subnet(dhcp_server):
    return Subnet.objects.create(
        prefix=Prefix.objects.create(prefix="192.0.2.0/24"),
        server=dhcp_server,
        valid_lifetime=3600,
        max_lifetime=7200,
    )


def other_subnet(server):
    return Subnet.objects.create(
        prefix=Prefix.objects.create(prefix="198.51.100.0/24"),
        server=server,
        valid_lifetime=3600,
        max_lifetime=7200,
    )


def test_kea_accepts_what_two_hosts_with_one_mac_render(dhcp_server, subnet, secret_dir, tmp_path):
    _make_derived("192.0.2.0/24", "192.0.2.10/24", MAC, "vm-a")
    _make_derived("192.0.2.0/24", "192.0.2.20/24", MAC, "vm-b")

    assert len(dhcp_server.config_problems()) == 1
    assert_kea_accepts(render(dhcp_server), tmp_path)


def test_kea_accepts_what_one_mac_in_two_subnets_renders_as_global_reservations(
    dhcp_server, subnet, secret_dir, tmp_path
):
    dhcp_server.reservations_global = True
    dhcp_server.save()
    other_subnet(dhcp_server)
    _make_derived("192.0.2.0/24", "192.0.2.10/24", MAC, "vm-a")
    _make_derived("198.51.100.0/24", "198.51.100.10/24", MAC, "vm-b")

    config = render(dhcp_server)

    assert len(config["Dhcp4"]["reservations"]) == 1
    assert_kea_accepts(config, tmp_path)


def test_kea_accepts_what_a_host_inside_a_pool_renders(dhcp_server, subnet, secret_dir, tmp_path):
    IPRange.objects.create(start_address=IPNetwork("192.0.2.100/24"), end_address=IPNetwork("192.0.2.200/24"))
    _make_derived("192.0.2.0/24", "192.0.2.150/24", MAC, "vm-a")

    assert len(dhcp_server.config_problems()) == 1
    assert_kea_accepts(render(dhcp_server), tmp_path)


def test_kea_accepts_what_a_server_with_an_ipv6_subnet_renders(dhcp_server, subnet, secret_dir, tmp_path):
    Subnet.objects.create(
        prefix=Prefix.objects.create(prefix="2001:db8::/64"),
        server=dhcp_server,
        valid_lifetime=3600,
        max_lifetime=7200,
    )

    assert len(dhcp_server.config_problems()) == 1
    assert_kea_accepts(render(dhcp_server), tmp_path)


def test_kea_accepts_the_boot_fields_a_subnet_renders(dhcp_server, subnet, secret_dir, tmp_path):
    subnet.next_server_address = IPAddress.objects.create(address="192.0.2.10/24")
    subnet.server_hostname = "a" * 63
    subnet.boot_file_name = "a" * 127
    subnet.save()

    config = render(dhcp_server)

    assert config["Dhcp4"]["subnet4"][0]["next-server"] == "192.0.2.10"
    assert_kea_accepts(config, tmp_path)


def test_kea_accepts_the_boot_fields_a_server_renders_globally(dhcp_server, subnet, secret_dir, tmp_path):
    dhcp_server.next_server_address = IPAddress.objects.create(address="192.0.2.10/24")
    dhcp_server.server_hostname = "a" * 63
    dhcp_server.boot_file_name = "a" * 127
    dhcp_server.save()

    config = render(dhcp_server)

    assert config["Dhcp4"]["next-server"] == "192.0.2.10"
    assert_kea_accepts(config, tmp_path)


def test_kea_refuses_a_subnets_boot_field_longer_than_the_packet_holds(dhcp_server, subnet, secret_dir, tmp_path):
    subnet.server_hostname = "a" * 64

    assert errors_of(subnet, "server_hostname")
    Subnet.objects.filter(pk=subnet.pk).update(server_hostname="a" * 64)
    assert_kea_refuses(render(dhcp_server), tmp_path, "server-hostname must be at most 63 bytes long")


# --- Where the plugin is stricter than Kea ---------------------------------------------------------------


def test_kea_takes_a_boot_file_name_that_fills_the_field_and_the_plugin_does_not(tmp_path):
    """Kea names 127 bytes as the most and lets 128 through, which leaves the packet's field no closing zero byte."""
    fields = {"boot_file_name": "a" * 128}

    assert errors_of(pxe_class(**fields), "boot_file_name")
    assert_kea_accepts(dhcp4(client_classes=[saved_class(**fields).to_kea_dict()]), tmp_path)


def test_kea_skips_an_empty_record_type_and_the_plugin_refuses_it(tmp_path):
    option = definition(option_type="record", record_types="uint8, , string")

    assert errors_of(option)
    assert_kea_accepts(option_defs(option), tmp_path)


# --- An HA relationship without a primary -------------------------------------------------------------


def ha_member(factory, relationship, role, host):
    return factory(
        name=f"kea-{host}",
        ha_relationship=relationship,
        ha_role=role,
        ha_address=f"192.168.1.{host}",
        ha_port=8000,
    )


def test_kea_refuses_hot_standby_without_a_primary(dhcp_server_factory, secret_dir, tmp_path):
    relationship = DHCPHARelationship.objects.create(name="site-ha", mode="hot-standby")
    first = ha_member(dhcp_server_factory, relationship, "standby", 21)
    ha_member(dhcp_server_factory, relationship, "backup", 22)

    assert relationship.configuration_errors()
    assert_kea_refuses(render(first), tmp_path, "primary server required in the hot standby configuration")


def test_kea_accepts_hot_standby_with_a_primary_and_a_standby(ha_pair, secret_dir, tmp_path):
    relationship, primary, standby = ha_pair

    assert relationship.configuration_errors() == []
    assert_kea_accepts(render(primary), tmp_path)
    assert_kea_accepts(render(standby), tmp_path)
