"""Option definition and option data REST API — vendor option spaces, definitions and values can be written."""

import pytest
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.urls import reverse
from rest_framework.test import APIClient

pytestmark = pytest.mark.django_db

DEFINITION_LIST_URL = "plugins-api:netbox_dhcp_kea_plugin-api:optiondefinition-list"
DEFINITION_DETAIL_URL = "plugins-api:netbox_dhcp_kea_plugin-api:optiondefinition-detail"
DATA_LIST_URL = "plugins-api:netbox_dhcp_kea_plugin-api:optiondata-list"
DATA_DETAIL_URL = "plugins-api:netbox_dhcp_kea_plugin-api:optiondata-detail"


@pytest.fixture
def api_client(db):
    user = get_user_model().objects.create_superuser(username="admin", email="admin@example.com", password="x")
    client = APIClient()
    client.force_authenticate(user=user)
    return client


@pytest.fixture
def other_vendor_option_space(db):
    from netbox_dhcp_kea_plugin.models import VendorOptionSpace

    return VendorOptionSpace.objects.create(name="OtherVendor")


@pytest.fixture
def standard_definition(db):
    """A standard option in the dhcp4 space, on a code the shipped standard options leave free."""
    from netbox_dhcp_kea_plugin.models import OptionDefinition

    return OptionDefinition.objects.create(
        name="standard-test-option", code=251, option_type="string", option_space="dhcp4", is_standard=True
    )


@pytest.fixture
def ipv4_definition(db):
    from netbox_dhcp_kea_plugin.models import OptionDefinition

    return OptionDefinition.objects.create(
        name="test-servers", code=240, option_type="ipv4-address", option_space="dhcp4", is_array=True
    )


# --- Option definitions -------------------------------------------------------------------


def test_create_definition_in_vendor_option_space(api_client, vendor_option_space):
    from netbox_dhcp_kea_plugin.models import OptionDefinition

    resp = api_client.post(
        reverse(DEFINITION_LIST_URL),
        {"name": "config-file", "code": 1, "option_type": "string", "vendor_option_space": vendor_option_space.pk},
        format="json",
    )

    assert resp.status_code == 201, resp.content
    # Written as an ID, read back as a brief object
    assert resp.json()["vendor_option_space"]["name"] == "TestVendor"
    assert OptionDefinition.objects.get(name="config-file").vendor_option_space == vendor_option_space


def test_create_definition_without_vendor_option_space(api_client):
    resp = api_client.post(
        reverse(DEFINITION_LIST_URL),
        {"name": "custom-option", "code": 230, "option_type": "string"},
        format="json",
    )

    assert resp.status_code == 201, resp.content
    assert resp.json()["vendor_option_space"] is None


def test_vendor_space_definition_is_reached_by_id(api_client, option_definition):
    """The list hides vendor-space definitions by default; the detail routes must not."""
    from netbox_dhcp_kea_plugin.models import OptionDefinition

    url = reverse(DEFINITION_DETAIL_URL, args=[option_definition.pk])

    resp = api_client.get(url)
    assert resp.status_code == 200, resp.content
    assert resp.json()["name"] == "test-option"

    resp = api_client.patch(url, {"description": "changed"}, format="json")
    assert resp.status_code == 200, resp.content
    option_definition.refresh_from_db()
    assert option_definition.description == "changed"

    resp = api_client.delete(url)
    assert resp.status_code == 204, resp.content
    assert not OptionDefinition.objects.filter(pk=option_definition.pk).exists()


def test_definition_list_still_narrows_to_non_vendor_by_default(
    api_client, option_definition, option_definition_no_vendor
):
    url = reverse(DEFINITION_LIST_URL)

    resp = api_client.get(url, {"name": [option_definition.name, option_definition_no_vendor.name]})
    assert [item["name"] for item in resp.json()["results"]] == ["standard-option"]

    resp = api_client.get(url, {"vendor_option_space_id": option_definition.vendor_option_space_id})
    assert [item["name"] for item in resp.json()["results"]] == ["test-option"]


def test_update_moves_definition_in_and_out_of_a_vendor_option_space(api_client, vendor_option_space):
    from netbox_dhcp_kea_plugin.models import OptionDefinition

    definition = OptionDefinition.objects.create(name="movable-option", code=231, option_type="string")
    url = reverse(DEFINITION_DETAIL_URL, args=[definition.pk])

    resp = api_client.patch(url, {"vendor_option_space": vendor_option_space.pk}, format="json")
    assert resp.status_code == 200, resp.content
    definition.refresh_from_db()
    assert definition.vendor_option_space == vendor_option_space

    resp = api_client.patch(url, {"vendor_option_space": None}, format="json")
    assert resp.status_code == 200, resp.content
    definition.refresh_from_db()
    assert definition.vendor_option_space is None


def test_definition_code_is_unique_within_a_vendor_option_space(
    api_client, option_definition, vendor_option_space, other_vendor_option_space
):
    payload = {"name": "second-option", "code": option_definition.code, "option_type": "string"}

    resp = api_client.post(
        reverse(DEFINITION_LIST_URL), {**payload, "vendor_option_space": vendor_option_space.pk}, format="json"
    )
    assert resp.status_code == 400, resp.content
    assert "already has a definition with code 1" in resp.json()["code"][0]

    # The same code in another vendor option space is a different option
    resp = api_client.post(
        reverse(DEFINITION_LIST_URL), {**payload, "vendor_option_space": other_vendor_option_space.pk}, format="json"
    )
    assert resp.status_code == 201, resp.content


def test_definition_does_not_clash_with_itself(api_client, option_definition):
    resp = api_client.patch(
        reverse(DEFINITION_DETAIL_URL, args=[option_definition.pk]),
        {"code": option_definition.code, "name": "renamed-option"},
        format="json",
    )

    assert resp.status_code == 200, resp.content


def test_definition_cannot_reuse_a_standard_option_code(api_client, standard_definition, vendor_option_space):
    payload = {"name": "my-option", "code": standard_definition.code, "option_type": "string"}

    resp = api_client.post(reverse(DEFINITION_LIST_URL), payload, format="json")
    assert resp.status_code == 400, resp.content
    assert "already a standard DHCP option (standard-test-option)" in resp.json()["code"][0]

    # Inside a vendor option space the code is free
    resp = api_client.post(
        reverse(DEFINITION_LIST_URL), {**payload, "vendor_option_space": vendor_option_space.pk}, format="json"
    )
    assert resp.status_code == 201, resp.content

    # ... but the definition cannot then leave the vendor option space with that code
    resp = api_client.patch(
        reverse(DEFINITION_DETAIL_URL, args=[resp.json()["id"]]), {"vendor_option_space": None}, format="json"
    )
    assert resp.status_code == 400, resp.content
    assert "already a standard DHCP option" in resp.json()["code"][0]


@pytest.mark.parametrize("code", [53, 82])
def test_definition_cannot_take_a_code_kea_defines_itself(api_client, vendor_option_space, code):
    """Kea defines these dhcp4 options without a standard definition here, and refuses another one."""
    payload = {"name": "my-option", "code": code, "option_type": "string"}

    resp = api_client.post(reverse(DEFINITION_LIST_URL), payload, format="json")
    assert resp.status_code == 400, resp.content
    assert f"Kea defines dhcp4 option {code} itself" in resp.content.decode()

    # Inside a vendor option space the code is free
    resp = api_client.post(
        reverse(DEFINITION_LIST_URL), {**payload, "vendor_option_space": vendor_option_space.pk}, format="json"
    )
    assert resp.status_code == 201, resp.content


# --- Option data --------------------------------------------------------------------------


def test_create_option_data_takes_the_vendor_option_space_from_the_definition(api_client, option_definition):
    from netbox_dhcp_kea_plugin.models import OptionData

    resp = api_client.post(
        reverse(DATA_LIST_URL),
        {
            "distinctive_name": "api-option-data",
            "definition": option_definition.pk,
            "delivery_type": "option43",
            "data": "some-value",
        },
        format="json",
    )

    assert resp.status_code == 201, resp.content
    body = resp.json()
    assert body["definition"]["name"] == "test-option"
    assert body["vendor_option_space"]["name"] == "TestVendor"
    assert body["data"] == "some-value"

    stored = OptionData.objects.get(distinctive_name="api-option-data")
    assert stored.definition == option_definition
    assert stored.vendor_option_space == option_definition.vendor_option_space
    assert stored.data == "some-value"


def test_create_option_data_for_a_direct_option(api_client, option_definition_no_vendor):
    from netbox_dhcp_kea_plugin.models import OptionData

    resp = api_client.post(
        reverse(DATA_LIST_URL),
        {"distinctive_name": "api-direct-option", "definition": option_definition_no_vendor.pk, "data": "value"},
        format="json",
    )

    assert resp.status_code == 201, resp.content
    stored = OptionData.objects.get(distinctive_name="api-direct-option")
    assert stored.delivery_type == "standard"
    assert stored.vendor_option_space is None
    assert stored.data == "value"


def test_create_option_data_needs_a_definition(api_client):
    resp = api_client.post(
        reverse(DATA_LIST_URL), {"distinctive_name": "no-definition", "data": "value"}, format="json"
    )

    assert resp.status_code == 400, resp.content
    assert "definition" in resp.json()


def test_option_data_vendor_option_space_has_to_match_the_definition(
    api_client, option_definition, option_definition_no_vendor, other_vendor_option_space
):
    payload = {"distinctive_name": "mismatch", "delivery_type": "option43", "data": "value"}

    resp = api_client.post(
        reverse(DATA_LIST_URL),
        {**payload, "definition": option_definition.pk, "vendor_option_space": other_vendor_option_space.pk},
        format="json",
    )
    assert resp.status_code == 400, resp.content
    assert "belongs to vendor option space 'TestVendor'" in resp.json()["vendor_option_space"][0]

    resp = api_client.post(
        reverse(DATA_LIST_URL),
        {
            **payload,
            "definition": option_definition_no_vendor.pk,
            "vendor_option_space": other_vendor_option_space.pk,
        },
        format="json",
    )
    assert resp.status_code == 400, resp.content
    assert "belongs to no vendor option space" in resp.json()["vendor_option_space"][0]


def test_option_data_in_a_vendor_option_space_cannot_be_delivered_directly(api_client, option_definition):
    """The model's delivery rules see the vendor option space taken from the definition."""
    resp = api_client.post(
        reverse(DATA_LIST_URL),
        {"distinctive_name": "direct-vendor", "definition": option_definition.pk, "data": "value"},
        format="json",
    )

    assert resp.status_code == 400, resp.content
    assert "vendor_option_space" in resp.json()


def test_update_option_data_value(api_client, option_data):
    resp = api_client.patch(reverse(DATA_DETAIL_URL, args=[option_data.pk]), {"data": "new-value"}, format="json")

    assert resp.status_code == 200, resp.content
    assert resp.json()["data"] == "new-value"
    option_data.refresh_from_db()
    assert option_data.data == "new-value"


def test_option_data_value_is_checked_against_the_definition_type(api_client, ipv4_definition):
    payload = {"distinctive_name": "api-servers", "definition": ipv4_definition.pk}

    resp = api_client.post(reverse(DATA_LIST_URL), {**payload, "data": "not-an-address"}, format="json")
    assert resp.status_code == 400, resp.content
    assert "data" in resp.json()

    resp = api_client.post(reverse(DATA_LIST_URL), {**payload, "data": "192.0.2.10, 192.0.2.11"}, format="json")
    assert resp.status_code == 201, resp.content
    assert resp.json()["data"] == "192.0.2.10, 192.0.2.11"


def test_update_option_data_definition_moves_the_vendor_option_space(
    api_client, option_data, other_vendor_option_space
):
    from netbox_dhcp_kea_plugin.models import OptionDefinition

    other_definition = OptionDefinition.objects.create(
        name="other-option", code=7, option_type="string", vendor_option_space=other_vendor_option_space
    )

    resp = api_client.patch(
        reverse(DATA_DETAIL_URL, args=[option_data.pk]), {"definition": other_definition.pk}, format="json"
    )

    assert resp.status_code == 200, resp.content
    option_data.refresh_from_db()
    assert option_data.definition == other_definition
    assert option_data.vendor_option_space == other_vendor_option_space


def test_update_option_data_vendor_option_space_alone_has_to_match(api_client, option_data, other_vendor_option_space):
    resp = api_client.patch(
        reverse(DATA_DETAIL_URL, args=[option_data.pk]),
        {"vendor_option_space": other_vendor_option_space.pk},
        format="json",
    )

    assert resp.status_code == 400, resp.content
    assert "vendor_option_space" in resp.json()


def test_update_of_other_fields_leaves_definition_and_space_alone(api_client, option_data):
    resp = api_client.patch(
        reverse(DATA_DETAIL_URL, args=[option_data.pk]), {"description": "only this"}, format="json"
    )

    assert resp.status_code == 200, resp.content
    option_data.refresh_from_db()
    assert option_data.description == "only this"
    assert option_data.definition.name == "test-option"
    assert option_data.vendor_option_space.name == "TestVendor"
    assert option_data.data == "test-value"


def test_value_from_ip_sources_cannot_be_overwritten(api_client, ipv4_definition):
    """With IP sources the stored value is ignored, so a write to it is refused rather than lost."""
    from ipam.models import IPAddress

    from netbox_dhcp_kea_plugin.models import OptionData, OptionDataIPSource

    address = IPAddress.objects.create(address="192.0.2.53/24")
    option_data = OptionData.objects.create(distinctive_name="from-ipam", definition=ipv4_definition, data="")
    OptionDataIPSource.objects.create(
        option_data=option_data,
        content_type=ContentType.objects.get(app_label="ipam", model="ipaddress"),
        object_id=address.pk,
        ordinal=0,
    )
    url = reverse(DATA_DETAIL_URL, args=[option_data.pk])

    # Read back as it goes into the KEA configuration
    resp = api_client.get(url)
    assert resp.json()["data"] == "192.0.2.53"

    resp = api_client.patch(url, {"data": "192.0.2.99"}, format="json")
    assert resp.status_code == 400, resp.content
    assert "IP sources" in resp.json()["data"][0]

    # Sending back what was read changes nothing
    resp = api_client.patch(url, {"data": "192.0.2.53", "description": "round trip"}, format="json")
    assert resp.status_code == 200, resp.content
    option_data.refresh_from_db()
    assert option_data.data == ""
    assert option_data.description == "round trip"
    assert resp.json()["data"] == "192.0.2.53"


# --- Standard definitions are read-only, as in the UI --------------------------------------


def test_standard_definition_shows_is_standard(api_client, standard_definition):
    resp = api_client.get(reverse(DEFINITION_DETAIL_URL, args=[standard_definition.pk]))

    assert resp.status_code == 200, resp.content
    assert resp.json()["is_standard"] is True


def test_standard_definition_cannot_be_changed(api_client, standard_definition):
    url = reverse(DEFINITION_DETAIL_URL, args=[standard_definition.pk])

    resp = api_client.patch(url, {"description": "changed"}, format="json")

    assert resp.status_code == 400, resp.content
    assert "cannot be modified" in str(resp.json())
    standard_definition.refresh_from_db()
    assert standard_definition.description == ""


def test_standard_definition_cannot_be_changed_in_bulk(api_client, standard_definition):
    resp = api_client.patch(
        reverse(DEFINITION_LIST_URL), [{"id": standard_definition.pk, "description": "changed"}], format="json"
    )

    assert resp.status_code == 400, resp.content
    standard_definition.refresh_from_db()
    assert standard_definition.description == ""


def test_is_standard_cannot_be_written(api_client):
    from netbox_dhcp_kea_plugin.models import OptionDefinition

    resp = api_client.post(
        reverse(DEFINITION_LIST_URL),
        {"name": "not-standard", "code": 232, "option_type": "string", "is_standard": True},
        format="json",
    )

    assert resp.status_code == 201, resp.content
    assert OptionDefinition.objects.get(name="not-standard").is_standard is False


def test_standard_definition_cannot_be_deleted(api_client, standard_definition, option_definition):
    from netbox_dhcp_kea_plugin.models import OptionDefinition

    resp = api_client.delete(reverse(DEFINITION_DETAIL_URL, args=[standard_definition.pk]))
    assert resp.status_code == 400, resp.content
    assert "cannot be deleted" in str(resp.json())

    # In bulk the whole batch is refused
    resp = api_client.delete(
        reverse(DEFINITION_LIST_URL), [{"id": standard_definition.pk}, {"id": option_definition.pk}], format="json"
    )
    assert resp.status_code == 400, resp.content
    assert OptionDefinition.objects.filter(pk__in=[standard_definition.pk, option_definition.pk]).count() == 2


# --- IP sources: written as object_type / object_id pairs ---------------------------------


@pytest.fixture
def ipv4_single_definition(db):
    from netbox_dhcp_kea_plugin.models import OptionDefinition

    return OptionDefinition.objects.create(name="test-server", code=241, option_type="ipv4-address")


@pytest.fixture
def addresses(db):
    from ipam.models import IPAddress

    return [IPAddress.objects.create(address=f"192.0.2.{host}/24") for host in (21, 22, 23)]


def _dns_record(name, record_type, value):
    from netbox_dns.models import NameServer, Record, View, Zone

    view, _ = View.objects.get_or_create(name="default")
    soa = NameServer.objects.get_or_create(name="ns-soa.example.net")[0]
    zone, _ = Zone.objects.get_or_create(
        name="sources.example.net", view=view, defaults={"soa_mname": soa, "soa_rname": "hostmaster.example.net"}
    )
    return Record.objects.create(zone=zone, name=name, type=record_type, value=value)


def _ipam(address):
    return {"object_type": "ipam.ipaddress", "object_id": address.pk}


def test_create_option_data_with_ip_sources(api_client, ipv4_definition, addresses):
    from netbox_dhcp_kea_plugin.models import OptionData

    resp = api_client.post(
        reverse(DATA_LIST_URL),
        {
            "distinctive_name": "api-sources",
            "definition": ipv4_definition.pk,
            "ip_sources": [_ipam(addresses[1]), _ipam(addresses[0])],
        },
        format="json",
    )

    assert resp.status_code == 201, resp.content
    body = resp.json()
    # The list order is the order of the addresses in the option
    assert body["data"] == "192.0.2.22, 192.0.2.21"
    assert [(s["object_type"], s["object_id"], s["ordinal"]) for s in body["ip_sources"]] == [
        ("ipam.ipaddress", addresses[1].pk, 0),
        ("ipam.ipaddress", addresses[0].pk, 1),
    ]
    assert body["ip_sources"][0]["resolved_ip"] == "192.0.2.22"
    stored = OptionData.objects.get(distinctive_name="api-sources")
    assert [s.object_id for s in stored.ip_sources.order_by("ordinal")] == [addresses[1].pk, addresses[0].pk]


def test_update_replaces_and_clears_ip_sources(api_client, ipv4_definition, addresses):
    from netbox_dhcp_kea_plugin.models import OptionData

    option_data = OptionData.objects.create(distinctive_name="sources", definition=ipv4_definition)
    url = reverse(DATA_DETAIL_URL, args=[option_data.pk])

    resp = api_client.patch(url, {"ip_sources": [_ipam(addresses[0]), _ipam(addresses[2])]}, format="json")
    assert resp.status_code == 200, resp.content
    assert resp.json()["data"] == "192.0.2.21, 192.0.2.23"

    resp = api_client.patch(url, {"ip_sources": [_ipam(addresses[2])]}, format="json")
    assert resp.status_code == 200, resp.content
    assert resp.json()["data"] == "192.0.2.23"
    assert option_data.ip_sources.count() == 1

    # Leaving the field out keeps the list
    resp = api_client.patch(url, {"description": "kept"}, format="json")
    assert resp.status_code == 200, resp.content
    assert option_data.ip_sources.count() == 1

    # Clearing the list and writing the value by hand in one request
    resp = api_client.patch(url, {"ip_sources": [], "data": "192.0.2.99"}, format="json")
    assert resp.status_code == 200, resp.content
    assert not option_data.ip_sources.exists()
    assert resp.json()["data"] == "192.0.2.99"


def test_dns_record_ip_source(api_client, ipv4_definition):
    record = _dns_record("ntp", "A", "192.0.2.123")

    resp = api_client.post(
        reverse(DATA_LIST_URL),
        {
            "distinctive_name": "from-dns",
            "definition": ipv4_definition.pk,
            "ip_sources": [{"object_type": "netbox_dns.record", "object_id": record.pk}],
        },
        format="json",
    )

    assert resp.status_code == 201, resp.content
    assert resp.json()["data"] == "192.0.2.123"
    assert resp.json()["ip_sources"][0]["object_type"] == "netbox_dns.record"


def test_dns_record_ip_source_has_to_be_an_address_record(api_client, ipv4_definition):
    record = _dns_record("mail", "MX", "10 mx.example.net.")

    resp = api_client.post(
        reverse(DATA_LIST_URL),
        {
            "distinctive_name": "from-mx",
            "definition": ipv4_definition.pk,
            "ip_sources": [{"object_type": "netbox_dns.record", "object_id": record.pk}],
        },
        format="json",
    )

    assert resp.status_code == 400, resp.content
    assert "A, AAAA or CNAME" in str(resp.json())


def test_ip_source_type_and_object_have_to_exist(api_client, ipv4_definition):
    payload = {"distinctive_name": "bad-source", "definition": ipv4_definition.pk}

    resp = api_client.post(
        reverse(DATA_LIST_URL),
        {**payload, "ip_sources": [{"object_type": "dcim.device", "object_id": 1}]},
        format="json",
    )
    assert resp.status_code == 400, resp.content
    assert "object_type" in str(resp.json())

    resp = api_client.post(
        reverse(DATA_LIST_URL),
        {**payload, "ip_sources": [{"object_type": "ipam.ipaddress", "object_id": 999999}]},
        format="json",
    )
    assert resp.status_code == 400, resp.content
    assert "No IP address with ID 999999" in str(resp.json())


def test_ip_source_listed_twice_is_refused(api_client, ipv4_definition, addresses):
    resp = api_client.post(
        reverse(DATA_LIST_URL),
        {
            "distinctive_name": "twice",
            "definition": ipv4_definition.pk,
            "ip_sources": [_ipam(addresses[0]), _ipam(addresses[0])],
        },
        format="json",
    )

    assert resp.status_code == 400, resp.content
    assert "more than once" in resp.json()["ip_sources"][0]


def test_non_array_option_takes_one_ip_source(api_client, ipv4_single_definition, addresses):
    payload = {"distinctive_name": "single", "definition": ipv4_single_definition.pk}

    resp = api_client.post(
        reverse(DATA_LIST_URL), {**payload, "ip_sources": [_ipam(addresses[0]), _ipam(addresses[1])]}, format="json"
    )
    assert resp.status_code == 400, resp.content
    assert "takes one IP source" in resp.json()["ip_sources"][0]

    resp = api_client.post(reverse(DATA_LIST_URL), {**payload, "ip_sources": [_ipam(addresses[0])]}, format="json")
    assert resp.status_code == 201, resp.content


def test_ip_sources_need_an_address_definition(api_client, option_definition_no_vendor, addresses):
    resp = api_client.post(
        reverse(DATA_LIST_URL),
        {
            "distinctive_name": "string-with-sources",
            "definition": option_definition_no_vendor.pk,
            "ip_sources": [_ipam(addresses[0])],
        },
        format="json",
    )

    assert resp.status_code == 400, resp.content
    assert "takes no IP sources" in resp.json()["ip_sources"][0]


def test_definition_change_has_to_drop_ip_sources(api_client, ipv4_definition, option_definition_no_vendor, addresses):
    from netbox_dhcp_kea_plugin.models import OptionData

    option_data = OptionData.objects.create(distinctive_name="moving", definition=ipv4_definition)
    url = reverse(DATA_DETAIL_URL, args=[option_data.pk])
    resp = api_client.patch(url, {"ip_sources": [_ipam(addresses[0])]}, format="json")
    assert resp.status_code == 200, resp.content

    resp = api_client.patch(url, {"definition": option_definition_no_vendor.pk, "data": "text"}, format="json")
    assert resp.status_code == 400, resp.content
    assert "Send an empty ip_sources list" in resp.json()["ip_sources"][0]

    resp = api_client.patch(
        url, {"definition": option_definition_no_vendor.pk, "ip_sources": [], "data": "text"}, format="json"
    )
    assert resp.status_code == 200, resp.content
    assert resp.json()["data"] == "text"


def test_value_and_ip_sources_together_are_refused(api_client, ipv4_definition, addresses):
    resp = api_client.post(
        reverse(DATA_LIST_URL),
        {
            "distinctive_name": "both",
            "definition": ipv4_definition.pk,
            "data": "192.0.2.50",
            "ip_sources": [_ipam(addresses[0])],
        },
        format="json",
    )

    assert resp.status_code == 400, resp.content
    assert "data" in resp.json()


def test_record_ip_sources_need_record_fields_from_the_ui(api_client, addresses):
    from netbox_dhcp_kea_plugin.models import OptionData, OptionDefinition

    definition = OptionDefinition.objects.create(
        name="test-record", code=242, option_type="record", record_types="uint8, ipv4-address"
    )
    payload = {"definition": definition.pk, "ip_sources": [_ipam(addresses[0])]}

    resp = api_client.post(reverse(DATA_LIST_URL), {**payload, "distinctive_name": "record-new"}, format="json")
    assert resp.status_code == 400, resp.content
    assert "set its fields in the UI first" in resp.json()["ip_sources"][0]

    # Once the record fields are there, the address can be written
    option_data = OptionData.objects.create(
        distinctive_name="record-set", definition=definition, record_manual_fields={"0": "5"}
    )
    resp = api_client.patch(reverse(DATA_DETAIL_URL, args=[option_data.pk]), payload, format="json")
    assert resp.status_code == 200, resp.content
    assert resp.json()["data"] == "5, 192.0.2.21"


# --- IP sources have to be of the option's address family ---------------------------------


@pytest.fixture
def ipv6_definition(db):
    from netbox_dhcp_kea_plugin.models import OptionDefinition

    return OptionDefinition.objects.create(
        name="test-v6-servers", code=243, option_type="ipv6-address", option_space="dhcp6", is_array=True
    )


def test_ipv6_address_in_an_ipv4_option_is_refused(api_client, ipv4_definition, addresses):
    from ipam.models import IPAddress

    v6 = IPAddress.objects.create(address="2001:db8::21/64")

    resp = api_client.post(
        reverse(DATA_LIST_URL),
        {"distinctive_name": "mixed", "definition": ipv4_definition.pk, "ip_sources": [_ipam(addresses[0]), _ipam(v6)]},
        format="json",
    )

    assert resp.status_code == 400, resp.content
    assert resp.json()["ip_sources"] == [
        "2001:db8::21/64 resolves to 2001:db8::21, but 'test-servers' takes IPv4 addresses."
    ]


def test_ipv4_address_in_an_ipv6_option_is_refused(api_client, ipv6_definition, addresses):
    from ipam.models import IPAddress

    v6 = IPAddress.objects.create(address="2001:db8::22/64")
    payload = {"distinctive_name": "v6-servers", "definition": ipv6_definition.pk, "option_space": "dhcp6"}

    resp = api_client.post(reverse(DATA_LIST_URL), {**payload, "ip_sources": [_ipam(addresses[0])]}, format="json")
    assert resp.status_code == 400, resp.content
    assert "takes IPv6 addresses" in resp.json()["ip_sources"][0]

    resp = api_client.post(reverse(DATA_LIST_URL), {**payload, "ip_sources": [_ipam(v6)]}, format="json")
    assert resp.status_code == 201, resp.content
    assert resp.json()["data"] == "2001:db8::22"


def test_dns_record_family_is_checked(api_client, ipv4_definition):
    aaaa = _dns_record("v6-host", "AAAA", "2001:db8::53")
    a = _dns_record("v4-host", "A", "192.0.2.53")
    cname_to_v6 = _dns_record("alias-v6", "CNAME", "v6-host.sources.example.net.")
    cname_to_v4 = _dns_record("alias-v4", "CNAME", "v4-host.sources.example.net.")
    payload = {"definition": ipv4_definition.pk}

    for name, record in (("aaaa", aaaa), ("cname-v6", cname_to_v6)):
        resp = api_client.post(
            reverse(DATA_LIST_URL),
            {
                **payload,
                "distinctive_name": name,
                "ip_sources": [{"object_type": "netbox_dns.record", "object_id": record.pk}],
            },
            format="json",
        )
        assert resp.status_code == 400, (name, resp.content)
        assert "2001:db8::53" in resp.json()["ip_sources"][0]

    resp = api_client.post(
        reverse(DATA_LIST_URL),
        {
            **payload,
            "distinctive_name": "v4-sources",
            "ip_sources": [
                {"object_type": "netbox_dns.record", "object_id": a.pk},
                {"object_type": "netbox_dns.record", "object_id": cname_to_v4.pk},
            ],
        },
        format="json",
    )
    assert resp.status_code == 201, resp.content


def test_definition_change_to_the_other_family_is_refused(api_client, ipv4_definition, ipv6_definition, addresses):
    from netbox_dhcp_kea_plugin.models import OptionData

    option_data = OptionData.objects.create(distinctive_name="family-move", definition=ipv4_definition)
    url = reverse(DATA_DETAIL_URL, args=[option_data.pk])
    resp = api_client.patch(url, {"ip_sources": [_ipam(addresses[0])]}, format="json")
    assert resp.status_code == 200, resp.content

    resp = api_client.patch(url, {"definition": ipv6_definition.pk, "option_space": "dhcp6"}, format="json")

    assert resp.status_code == 400, resp.content
    assert "takes IPv6 addresses" in resp.json()["ip_sources"][0]


def test_record_address_field_family_is_checked(api_client):
    from ipam.models import IPAddress

    from netbox_dhcp_kea_plugin.models import OptionData, OptionDefinition

    definition = OptionDefinition.objects.create(
        name="test-v4-record", code=244, option_type="record", record_types="uint8, ipv4-address"
    )
    option_data = OptionData.objects.create(
        distinctive_name="record-family", definition=definition, record_manual_fields={"0": "5"}
    )
    v6 = IPAddress.objects.create(address="2001:db8::44/64")

    resp = api_client.patch(reverse(DATA_DETAIL_URL, args=[option_data.pk]), {"ip_sources": [_ipam(v6)]}, format="json")

    assert resp.status_code == 400, resp.content
    assert "takes IPv4 addresses" in resp.json()["ip_sources"][0]
