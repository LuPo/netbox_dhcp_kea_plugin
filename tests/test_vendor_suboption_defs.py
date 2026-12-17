"""Vendor sub-options sent in option 125 (VIVSO) are defined in full, wherever they are set.

Kea wants each sub-option defined in the space ``vendor-<enterprise id>``, beside
the definition in the vendor's own space, and it has to carry ``array``,
``record-types`` and ``encapsulate`` as that one does: without them Kea reads an
array as a single value and refuses a record. A sub-option set on a server, a
subnet or a pool needs the definition as much as one set on a client class:
Kea refuses the configuration when it finds none.
"""

import pytest
from ipam.models import IPRange
from netaddr import IPNetwork

from netbox_dhcp_kea_plugin.models import OptionData, OptionDefinition, VendorOptionSpace
from tests.test_kea_config_check import KEA_DHCP4, run_kea

# The enterprise number reserved for examples (RFC 5612)
ENTERPRISE_ID = 32473
VIVSO_SPACE = f"vendor-{ENTERPRISE_ID}"


@pytest.fixture
def vendor_space():
    return VendorOptionSpace.objects.create(name="example-phones", enterprise_id=ENTERPRISE_ID)


def sub_option(space, name, code, data, delivery_type="vivso", **definition):
    """Option data for a new sub-option of the vendor space."""
    definition = OptionDefinition.objects.create(name=name, code=code, vendor_option_space=space, **definition)
    return OptionData.objects.create(
        distinctive_name=f"{name}-{delivery_type}",
        definition=definition,
        vendor_option_space=space,
        delivery_type=delivery_type,
        data=data,
    )


def definitions(server, space):
    """The server's option definitions in one space, by name."""
    option_defs = server.to_kea_dict()["Dhcp4"].get("option-def", [])
    return {entry["name"]: entry for entry in option_defs if entry["space"] == space}


@pytest.fixture
def vivso_class(dhcp_server, client_class_factory, vendor_space):
    """A class on the server that sends an array, a record and a plain sub-option in option 125."""
    client_class = client_class_factory(name="example-phones")
    client_class.option_data.add(
        sub_option(
            vendor_space,
            "call-servers",
            1,
            "192.0.2.10, 192.0.2.11",
            option_type="ipv4-address",
            is_array=True,
        ),
        sub_option(
            vendor_space,
            "provisioning",
            2,
            "7, 192.0.2.20",
            option_type="record",
            record_types="uint8, ipv4-address",
        ),
        sub_option(vendor_space, "profile", 3, "desk", option_type="string"),
    )
    dhcp_server.client_classes.add(client_class)
    return client_class


def test_a_vivso_array_sub_option_is_defined_as_an_array(dhcp_server, vivso_class):
    assert definitions(dhcp_server, VIVSO_SPACE)["call-servers"] == {
        "name": "call-servers",
        "code": 1,
        "type": "ipv4-address",
        "space": VIVSO_SPACE,
        "array": True,
    }


def test_a_vivso_record_sub_option_keeps_its_record_types(dhcp_server, vivso_class):
    assert definitions(dhcp_server, VIVSO_SPACE)["provisioning"] == {
        "name": "provisioning",
        "code": 2,
        "type": "record",
        "space": VIVSO_SPACE,
        "record-types": "uint8, ipv4-address",
    }


def test_a_plain_vivso_sub_option_gets_no_extra_keys(dhcp_server, vivso_class):
    assert definitions(dhcp_server, VIVSO_SPACE)["profile"] == {
        "name": "profile",
        "code": 3,
        "type": "string",
        "space": VIVSO_SPACE,
    }


def test_a_vivso_sub_option_keeps_the_space_it_encapsulates(dhcp_server, client_class_factory, vendor_space):
    client_class = client_class_factory(name="example-phones")
    client_class.option_data.add(
        sub_option(vendor_space, "nested", 4, "", option_type="empty", encapsulate="example-nested")
    )
    dhcp_server.client_classes.add(client_class)

    assert definitions(dhcp_server, VIVSO_SPACE)["nested"]["encapsulate"] == "example-nested"


def test_the_vendor_space_keeps_its_own_definitions_beside_the_vivso_ones(dhcp_server, vivso_class, vendor_space):
    in_vendor_space = definitions(dhcp_server, vendor_space.name)
    in_vivso_space = definitions(dhcp_server, VIVSO_SPACE)

    assert set(in_vendor_space) == set(in_vivso_space) == {"call-servers", "provisioning", "profile"}
    for name, definition in in_vendor_space.items():
        assert in_vivso_space[name] == {**definition, "space": VIVSO_SPACE}


def test_a_class_gives_its_option_43_sub_options_in_full(client_class_factory, vendor_space):
    client_class = client_class_factory(name="example-phones")
    client_class.option_data.add(
        sub_option(
            vendor_space,
            "call-servers",
            1,
            "192.0.2.10, 192.0.2.11",
            delivery_type="option43",
            option_type="ipv4-address",
            is_array=True,
        )
    )

    assert client_class.get_kea_option_defs() == [
        {
            "name": "call-servers",
            "code": 1,
            "type": "ipv4-address",
            "space": vendor_space.name,
            "array": True,
        }
    ]


PROFILE_DEFINITION = {"name": "profile", "code": 3, "type": "string", "space": VIVSO_SPACE}
PROFILE_DATA = {"space": VIVSO_SPACE, "name": "profile", "code": 3, "data": "desk"}


@pytest.fixture
def profile(vendor_space):
    return sub_option(vendor_space, "profile", 3, "desk", option_type="string")


@pytest.fixture
def subnet(dhcp_server, subnet_factory, prefix_factory):
    return subnet_factory(server=dhcp_server, prefix=prefix_factory("192.0.2.0/24"))


@pytest.fixture
def pool(subnet):
    from netbox_dhcp_kea_plugin.models import SubnetPool

    ip_range = IPRange.objects.create(
        start_address=IPNetwork("192.0.2.10/24"),
        end_address=IPNetwork("192.0.2.50/24"),
    )
    return SubnetPool.objects.create(subnet=subnet, ip_range=ip_range)


def test_a_vivso_sub_option_set_on_a_server_is_defined(dhcp_server, profile):
    dhcp_server.option_data.add(profile)

    dhcp4 = dhcp_server.to_kea_dict()["Dhcp4"]

    assert dhcp4["option-data"] == [PROFILE_DATA]
    assert PROFILE_DEFINITION in dhcp4["option-def"]


def test_a_vivso_sub_option_set_on_a_subnet_is_defined(dhcp_server, subnet, profile):
    subnet.option_data.add(profile)

    dhcp4 = dhcp_server.to_kea_dict()["Dhcp4"]

    assert PROFILE_DATA in dhcp4["subnet4"][0]["option-data"]
    assert PROFILE_DEFINITION in dhcp4["option-def"]


def test_a_vivso_sub_option_set_on_a_pool_is_defined(dhcp_server, pool, profile):
    pool.option_data.add(profile)

    dhcp4 = dhcp_server.to_kea_dict()["Dhcp4"]

    assert dhcp4["subnet4"][0]["pools"][0]["option-data"] == [PROFILE_DATA]
    assert PROFILE_DEFINITION in dhcp4["option-def"]


def test_a_sub_option_set_on_a_server_and_on_its_class_is_defined_once(dhcp_server, vivso_class):
    dhcp_server.option_data.add(*vivso_class.option_data.all())

    option_defs = dhcp_server.to_kea_dict()["Dhcp4"]["option-def"]

    in_vivso_space = [entry["name"] for entry in option_defs if entry["space"] == VIVSO_SPACE]
    assert sorted(in_vivso_space) == ["call-servers", "profile", "provisioning"]


def test_an_option_43_sub_option_gets_no_vivso_definition(dhcp_server, subnet, pool, vendor_space):
    option = sub_option(vendor_space, "profile", 3, "desk", delivery_type="option43", option_type="string")
    dhcp_server.option_data.add(option)
    subnet.option_data.add(option)
    pool.option_data.add(option)

    assert definitions(dhcp_server, VIVSO_SPACE) == {}


@pytest.mark.skipif(KEA_DHCP4 is None, reason="Kea is not installed")
def test_kea_accepts_a_class_with_array_and_record_vivso_sub_options(dhcp_server, vivso_class, tmp_path):
    failure = run_kea(KEA_DHCP4, "-T", dhcp_server.to_kea_dict(), tmp_path, "vivso-dhcp4.json")

    assert failure is None, failure


@pytest.mark.skipif(KEA_DHCP4 is None, reason="Kea is not installed")
def test_kea_accepts_vivso_sub_options_on_a_server_a_subnet_and_a_pool(dhcp_server, subnet, pool, profile, tmp_path):
    dhcp_server.option_data.add(profile)
    subnet.option_data.add(profile)
    pool.option_data.add(profile)

    failure = run_kea(KEA_DHCP4, "-T", dhcp_server.to_kea_dict(), tmp_path, "vivso-scopes-dhcp4.json")

    assert failure is None, failure
