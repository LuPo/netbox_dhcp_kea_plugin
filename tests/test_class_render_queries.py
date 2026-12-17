"""Rendering client classes reads the options the render loaded, without a query per class."""

import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from netbox_dhcp_kea_plugin.models import (
    ClientClass,
    OptionData,
    OptionDataIPSource,
    OptionDefinition,
    VendorOptionSpace,
)

pytestmark = pytest.mark.django_db


def queries(func):
    with CaptureQueriesContext(connection) as captured:
        result = func()
    return result, len(captured)


def sub_option(space, name, code, data, delivery_type, **definition):
    definition = OptionDefinition.objects.create(name=name, code=code, vendor_option_space=space, **definition)
    return OptionData.objects.create(
        distinctive_name=f"{space.name}-{name}",
        definition=definition,
        vendor_option_space=space,
        delivery_type=delivery_type,
        data=data,
    )


@pytest.fixture
def vendor_class(client_class_factory, option_data_standard):
    """A factory of classes that each send option 43 and option 125 sub-options and a standard option."""
    from ipam.models import IPAddress

    # An option whose data comes from an address in IPAM
    OptionDataIPSource.objects.create(
        option_data=option_data_standard, ip_source=IPAddress.objects.create(address="192.0.2.53/24")
    )

    def create(index, extra_options=0):
        space = VendorOptionSpace.objects.create(name=f"example-vendor-{index}", enterprise_id=32473 + index)
        client_class = client_class_factory(name=f"example-class-{index}")
        client_class.option_data.add(
            option_data_standard,
            sub_option(space, f"tftp-servers-{index}", 1, "192.0.2.10, 192.0.2.11", "option43", is_array=True),
            sub_option(space, f"profile-{index}", 2, "https://example.com/profile", "vivso", option_type="string"),
            sub_option(space, f"token-{index}", 3, "example", "option43", option_type="string"),
        )
        for extra in range(extra_options):
            client_class.option_data.add(
                sub_option(space, f"extra-{index}-{extra}", 10 + extra, f"value-{extra}", "vivso", option_type="string")
            )
        return client_class

    return create


def test_a_server_render_takes_the_same_queries_for_more_classes(dhcp_server, vendor_class):
    dhcp_server.client_classes.add(vendor_class(1), vendor_class(2))
    _, few = queries(dhcp_server.to_kea_dict)
    dhcp_server.client_classes.add(vendor_class(3), vendor_class(4), vendor_class(5), vendor_class(6))
    config, many = queries(dhcp_server.to_kea_dict)

    assert len(config["Dhcp4"]["client-classes"]) == 6
    assert many == few


def test_a_server_renders_its_classes_as_they_render_on_their_own(dhcp_server, vendor_class):
    """What the render loaded gives the same entries as a class asking the database itself."""
    dhcp_server.client_classes.add(vendor_class(1), vendor_class(2, extra_options=3))

    dhcp4 = dhcp_server.to_kea_dict()["Dhcp4"]

    rendered = {entry["name"]: entry for entry in dhcp4["client-classes"]}
    own_definitions = []
    for client_class in ClientClass.objects.filter(name__startswith="example-class-"):
        assert rendered[client_class.name] == client_class.to_kea_dict()
        own_definitions += client_class.get_kea_option_defs()
    assert len(own_definitions) == 9
    for definition in own_definitions:
        assert definition in dhcp4["option-def"]


def test_loaded_options_give_what_the_database_gives(vendor_class):
    """Every method that reads the class's options, with them loaded and not."""
    from django.db.models import Prefetch, prefetch_related_objects

    plain = vendor_class(1, extra_options=2)
    loaded = ClientClass.objects.get(pk=plain.pk)
    prefetch_related_objects([loaded], Prefetch("option_data", queryset=OptionData.for_config()))

    def answers(client_class):
        return {
            "option43": client_class.has_option43_data(),
            "vivso": client_class.has_vivso_data(),
            "option43 spaces": [space.pk for space in client_class.get_option43_vendor_spaces()],
            "vivso spaces": [space.pk for space in client_class.get_vivso_vendor_spaces()],
            "sorted": [option.pk for option in client_class.get_option_data_sorted()],
            "definitions": client_class.get_kea_option_defs(),
            "option43 definition": client_class.get_kea_option43_def(),
            "hex": client_class.to_kea_dict(),
            "ascii": client_class.to_kea_dict(ascii_format=True),
        }

    expected = answers(plain)
    got, count = queries(lambda: answers(loaded))

    assert got == expected
    assert count == 0


def test_a_class_without_options_asks_nothing_when_loaded(client_class_factory):
    from django.db.models import Prefetch, prefetch_related_objects

    client_class = client_class_factory(name="example-plain")
    prefetch_related_objects([client_class], Prefetch("option_data", queryset=OptionData.for_config()))

    entry, count = queries(client_class.to_kea_dict)

    assert "option-data" not in entry
    assert client_class.get_kea_option_defs() == []
    assert count == 0


def test_the_class_page_takes_the_same_queries_for_more_options(client, vendor_class):
    """The page shows the class's entry twice, with hex and with ASCII data."""
    client.force_login(get_user_model().objects.create_superuser(username="su", password="x"))
    small = vendor_class(1)
    large = vendor_class(2, extra_options=8)

    def page(client_class):
        url = reverse("plugins:netbox_dhcp_kea_plugin:clientclass", args=[client_class.pk])
        response, count = queries(lambda: client.get(url))
        assert response.status_code == 200
        return response.content.decode(), count

    # Once each first: what NetBox looks up once per process counts for neither
    page(small)
    page(large)
    _, few = page(small)
    large_page, many = page(large)

    assert "extra-2-7" in large_page
    assert many == few


def test_options_loaded_without_their_definitions_are_loaded_again(vendor_class):
    """A plain prefetch has neither definitions nor IP sources: rendering from it would look each up."""
    client_class = ClientClass.objects.prefetch_related("option_data").get(pk=vendor_class(1, extra_options=3).pk)

    client_class.load_option_data()
    entry, count = queries(lambda: (client_class.to_kea_dict(), client_class.to_kea_dict(ascii_format=True)))

    assert len(entry[0]["option-data"]) == 9
    assert count == 0
