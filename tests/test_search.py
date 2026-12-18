"""The plugin's objects are in NetBox's global search."""

import pytest
from django.apps import apps
from django.contrib.auth import get_user_model
from django.urls import reverse
from netbox.registry import registry
from netbox.search.backends import search_backend

from netbox_dhcp_kea_plugin import models

pytestmark = pytest.mark.django_db

APP_LABEL = "netbox_dhcp_kea_plugin"

# Model: why it has no search index
NOT_INDEXED = {
    "OptionDataIPSource": "one row of an option's data, with no page of its own",
}


def plugin_indexes():
    return [index for label, index in registry["search"].items() if label.startswith(f"{APP_LABEL}.")]


def test_every_model_is_indexed():
    indexed = {index.model for index in plugin_indexes()}
    plugin_models = list(apps.get_app_config(APP_LABEL).get_models())

    missing = [model.__name__ for model in plugin_models if model not in indexed and model.__name__ not in NOT_INDEXED]

    assert not missing, f"Not in the search: {', '.join(missing)}. Add an index in search.py, or to NOT_INDEXED."
    assert set(NOT_INDEXED) <= {model.__name__ for model in plugin_models}
    assert not [model.__name__ for model in indexed if model.__name__ in NOT_INDEXED]


def test_every_indexed_name_exists_and_every_displayed_one_is_a_field():
    """NetBox looks display attributes up with _meta.get_field(), so a property would break the results page.

    What it indexes may be a property: it reads a name that is no field as an attribute.
    """
    for index in plugin_indexes():
        for name, _weight in index.fields:
            assert hasattr(index.model, name), f"{index.model.__name__}.{name}"
        for name in index.display_attrs:
            index.model._meta.get_field(name)


def test_secrets_are_not_indexed():
    secrets = {
        models.TSIGKey: {"secret_plaintext", "secret_ref"},
        models.DHCPHARelationship: {
            "ha_basic_auth_user",
            "ha_basic_auth_password",
            "ha_basic_auth_password_ref",
        },
        models.StorkServer: {"db_host", "db_name", "db_user"},
    }
    for index in plugin_indexes():
        names = {name for name, _weight in index.fields} | set(index.display_attrs)
        assert not names & secrets.get(index.model, set()), index.model.__name__


def test_the_search_page_finds_a_server_and_its_ha_relationship(client, dhcp_server_factory):
    relationship = models.DHCPHARelationship.objects.create(name="DHCP-EXAMPLE-SITE", mode="hot-standby")
    server = dhcp_server_factory(
        name="DHCP-EXAMPLE-SITE-01",
        ha_relationship=relationship,
        ha_role="primary",
        ha_address="192.168.1.71",
    )
    # NetBox indexes saves after the transaction commits, which a test never does.
    # One call per model: cache() uses the first object's index for all of them.
    search_backend.cache(relationship)
    search_backend.cache(server)
    client.force_login(get_user_model().objects.create_superuser(username="search", password="x"))

    found = {result.object for result in search_backend.search("DHCP-EXAMPLE-SITE")}
    page = client.get(reverse("search"), {"q": "DHCP-EXAMPLE-SITE"})

    assert found == {relationship, server}
    assert page.status_code == 200
    content = page.content.decode()
    assert server.get_absolute_url() in content
    assert relationship.get_absolute_url() in content


def found(text):
    return {result.object for result in search_backend.search(text)}


def test_a_subnet_is_found_by_its_prefix_and_by_an_address_in_it(subnet_factory, prefix_factory):
    subnet = subnet_factory(prefix=prefix_factory("10.77.0.0/24"))
    other = subnet_factory(prefix=prefix_factory("10.78.0.0/24"))
    search_backend.cache([subnet, other])

    assert subnet in found("10.77.0.0/24")
    assert other not in found("10.77.0.0/24")
    # As NetBox finds the prefix itself: by an address inside it
    assert subnet in found("10.77.0.25")
    assert other not in found("10.77.0.25")


def test_a_pool_is_found_by_either_end_of_its_range_and_by_its_description(subnet_factory, prefix_factory):
    from ipam.models import IPRange
    from netaddr import IPNetwork

    subnet = subnet_factory(prefix=prefix_factory("10.77.0.0/24"))
    ip_range = IPRange.objects.create(
        start_address=IPNetwork("10.77.0.100/24"), end_address=IPNetwork("10.77.0.149/24")
    )
    pool = models.SubnetPool.objects.create(subnet=subnet, ip_range=ip_range, description="Phones of the west wing")
    search_backend.cache(pool)

    assert pool in found("10.77.0.100")
    assert pool in found("10.77.0.149")
    assert pool in found("west wing")


def test_a_ddns_domain_and_a_server_override_are_found_by_zone_and_name_server():
    from netbox_dns.models import NameServer

    from tests.test_ddns_models import _make_zone

    domain = models.DDNSDomain.objects.create(zone=_make_zone("dhcp.example.com"))
    override = models.DDNSServerOverride.objects.create(
        ddns_domain=domain,
        nameserver=NameServer.objects.create(name="ns7.example.net"),
        description="Updates go to the hidden primary",
    )
    search_backend.cache(domain)
    search_backend.cache(override)

    assert domain in found("dhcp.example.com")
    assert override in found("ns7.example.net")
    assert override in found("hidden primary")


def test_the_search_page_shows_a_subnet_and_a_pool(client, subnet_factory, prefix_factory):
    from ipam.models import IPRange
    from netaddr import IPNetwork

    subnet = subnet_factory(prefix=prefix_factory("10.77.0.0/24"))
    ip_range = IPRange.objects.create(
        start_address=IPNetwork("10.77.0.100/24"), end_address=IPNetwork("10.77.0.149/24")
    )
    pool = models.SubnetPool.objects.create(subnet=subnet, ip_range=ip_range)
    search_backend.cache(subnet)
    search_backend.cache(pool)
    client.force_login(get_user_model().objects.create_superuser(username="search", password="x"))

    page = client.get(reverse("search"), {"q": "10.77.0.100"})

    assert page.status_code == 200
    content = page.content.decode()
    assert subnet.get_absolute_url() in content
    assert pool.get_absolute_url() in content
