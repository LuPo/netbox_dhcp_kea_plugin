"""Subnet and subnet pool REST API — client classes and option data can be written, pools created."""

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework.test import APIClient

pytestmark = pytest.mark.django_db

SUBNET_LIST_URL = "plugins-api:netbox_dhcp_kea_plugin-api:subnet-list"
SUBNET_DETAIL_URL = "plugins-api:netbox_dhcp_kea_plugin-api:subnet-detail"
POOL_LIST_URL = "plugins-api:netbox_dhcp_kea_plugin-api:subnetpool-list"
POOL_DETAIL_URL = "plugins-api:netbox_dhcp_kea_plugin-api:subnetpool-detail"


@pytest.fixture
def api_client(db):
    user = get_user_model().objects.create_superuser(username="admin", email="admin@example.com", password="x")
    client = APIClient()
    client.force_authenticate(user=user)
    return client


@pytest.fixture
def subnet(subnet_factory):
    return subnet_factory()


@pytest.fixture
def client_class(client_class, subnet):
    """The conftest class, assigned to the subnet's server: a subnet uses its server's classes."""
    client_class.servers.add(subnet.server)
    return client_class


@pytest.fixture
def delivery_class(client_class_factory, subnet):
    """A class evaluated only where a subnet or pool lists it, assigned to the subnet's server."""
    cc = client_class_factory(name="delivery-class")
    cc.only_in_additional_list = True
    cc.save()
    cc.servers.add(subnet.server)
    return cc


@pytest.fixture
def ip_range(subnet):
    """An IP range inside the subnet's prefix."""
    from ipam.models import IPRange
    from netaddr import IPNetwork

    # Still the string it was created from until the prefix is reloaded
    network = IPNetwork(str(subnet.prefix.prefix))
    return IPRange.objects.create(
        start_address=IPNetwork(f"{network[10]}/{network.prefixlen}"),
        end_address=IPNetwork(f"{network[50]}/{network.prefixlen}"),
    )


@pytest.fixture
def pool(subnet, ip_range):
    """A pool configuration on the IP range."""
    from netbox_dhcp_kea_plugin.models import SubnetPool

    return SubnetPool.objects.create(subnet=subnet, ip_range=ip_range)


@pytest.fixture
def same_code_option_data(option_data_standard):
    """A second option data with the space and code of option_data_standard."""
    from netbox_dhcp_kea_plugin.models import OptionData

    return OptionData.objects.create(
        distinctive_name="same-code-option-data",
        definition=option_data_standard.definition,
        option_space="dhcp4",
        delivery_type="standard",
        data="other-value",
    )


def names(items):
    return [item["name"] for item in items]


# --- Subnet ---


def test_subnet_create_sets_both_class_fields(
    api_client, dhcp_server_factory, prefix_factory, client_class, delivery_class
):
    from netbox_dhcp_kea_plugin.models import Subnet

    server = dhcp_server_factory()
    client_class.servers.add(server)
    delivery_class.servers.add(server)
    resp = api_client.post(
        reverse(SUBNET_LIST_URL),
        {
            "prefix": prefix_factory().pk,
            "server": server.pk,
            "client_class": client_class.pk,
            "evaluate_additional_classes": [delivery_class.pk],
        },
        format="json",
    )

    assert resp.status_code == 201, resp.content
    body = resp.json()
    # Read back as brief objects, as before the fields became writable
    assert body["client_class"]["name"] == "TestClass"
    assert names(body["evaluate_additional_classes"]) == ["delivery-class"]

    created = Subnet.objects.get(pk=body["id"])
    assert created.client_class == client_class
    assert list(created.evaluate_additional_classes.all()) == [delivery_class]


def test_subnet_update_sets_replaces_and_clears_additional_classes(
    api_client, subnet, delivery_class, client_class_factory
):
    other = client_class_factory(name="other-delivery-class")
    other.servers.add(subnet.server)
    url = reverse(SUBNET_DETAIL_URL, args=[subnet.pk])

    resp = api_client.patch(url, {"evaluate_additional_classes": [delivery_class.pk]}, format="json")
    assert resp.status_code == 200, resp.content
    assert names(resp.json()["evaluate_additional_classes"]) == ["delivery-class"]
    assert subnet.to_kea_dict()["evaluate-additional-classes"] == ["delivery-class"]

    resp = api_client.patch(url, {"evaluate_additional_classes": [other.pk]}, format="json")
    assert resp.status_code == 200, resp.content
    assert list(subnet.evaluate_additional_classes.all()) == [other]

    resp = api_client.patch(url, {"evaluate_additional_classes": []}, format="json")
    assert resp.status_code == 200, resp.content
    assert not subnet.evaluate_additional_classes.exists()


def test_subnet_update_sets_and_clears_client_class(api_client, subnet, client_class):
    url = reverse(SUBNET_DETAIL_URL, args=[subnet.pk])

    resp = api_client.patch(url, {"client_class": client_class.pk}, format="json")
    assert resp.status_code == 200, resp.content
    assert resp.json()["client_class"]["name"] == "TestClass"
    subnet.refresh_from_db()
    assert subnet.client_class == client_class

    resp = api_client.patch(url, {"client_class": None}, format="json")
    assert resp.status_code == 200, resp.content
    assert resp.json()["client_class"] is None
    subnet.refresh_from_db()
    assert subnet.client_class is None


def test_subnet_update_without_class_fields_keeps_them(api_client, subnet, client_class, delivery_class):
    subnet.client_class = client_class
    subnet.save()
    subnet.evaluate_additional_classes.add(delivery_class)

    resp = api_client.patch(reverse(SUBNET_DETAIL_URL, args=[subnet.pk]), {"valid_lifetime": 1800}, format="json")

    assert resp.status_code == 200, resp.content
    subnet.refresh_from_db()
    assert subnet.client_class == client_class
    assert list(subnet.evaluate_additional_classes.all()) == [delivery_class]


def test_subnet_refuses_restricting_class_among_additional_classes(api_client, subnet, client_class):
    resp = api_client.patch(
        reverse(SUBNET_DETAIL_URL, args=[subnet.pk]),
        {"client_class": client_class.pk, "evaluate_additional_classes": [client_class.pk]},
        format="json",
    )

    assert resp.status_code == 400, resp.content
    assert "should not also appear" in str(resp.json()["client_class"])
    assert not subnet.evaluate_additional_classes.exists()


def test_subnet_refuses_additional_class_that_is_already_the_restricting_class(api_client, subnet, client_class):
    """Only one of the two fields is sent: it is checked against the stored other one."""
    subnet.client_class = client_class
    subnet.save()

    resp = api_client.patch(
        reverse(SUBNET_DETAIL_URL, args=[subnet.pk]),
        {"evaluate_additional_classes": [client_class.pk]},
        format="json",
    )

    assert resp.status_code == 400, resp.content
    assert not subnet.evaluate_additional_classes.exists()


def test_subnet_refuses_only_in_additional_list_restricting_class(api_client, subnet, delivery_class):
    resp = api_client.patch(
        reverse(SUBNET_DETAIL_URL, args=[subnet.pk]), {"client_class": delivery_class.pk}, format="json"
    )

    assert resp.status_code == 400, resp.content
    assert "only in additional list" in str(resp.json()["client_class"]).lower()


# --- Subnet pool ---


def test_pool_update_sets_and_clears_both_class_fields(api_client, pool, client_class, delivery_class):
    url = reverse(POOL_DETAIL_URL, args=[pool.pk])

    resp = api_client.patch(
        url,
        {"client_class": client_class.pk, "evaluate_additional_classes": [delivery_class.pk]},
        format="json",
    )
    assert resp.status_code == 200, resp.content
    assert resp.json()["client_class"]["name"] == "TestClass"
    assert names(resp.json()["evaluate_additional_classes"]) == ["delivery-class"]
    pool.refresh_from_db()
    assert pool.client_class == client_class
    assert list(pool.evaluate_additional_classes.all()) == [delivery_class]

    resp = api_client.patch(url, {"client_class": None, "evaluate_additional_classes": []}, format="json")
    assert resp.status_code == 200, resp.content
    pool.refresh_from_db()
    assert pool.client_class is None
    assert not pool.evaluate_additional_classes.exists()


def test_pool_refuses_restricting_class_among_additional_classes(api_client, pool, client_class):
    resp = api_client.patch(
        reverse(POOL_DETAIL_URL, args=[pool.pk]),
        {"client_class": client_class.pk, "evaluate_additional_classes": [client_class.pk]},
        format="json",
    )

    assert resp.status_code == 400, resp.content
    assert "should not also appear" in str(resp.json()["client_class"])


def test_pool_restricting_class_needs_the_subnet_to_evaluate_it(api_client, subnet, pool, delivery_class):
    url = reverse(POOL_DETAIL_URL, args=[pool.pk])

    resp = api_client.patch(url, {"client_class": delivery_class.pk}, format="json")
    assert resp.status_code == 400, resp.content
    assert "only in additional list" in str(resp.json()["client_class"]).lower()

    # Once the subnet lists the class, the same write goes through
    resp = api_client.patch(
        reverse(SUBNET_DETAIL_URL, args=[subnet.pk]),
        {"evaluate_additional_classes": [delivery_class.pk]},
        format="json",
    )
    assert resp.status_code == 200, resp.content

    resp = api_client.patch(url, {"client_class": delivery_class.pk}, format="json")
    assert resp.status_code == 200, resp.content
    pool.refresh_from_db()
    assert pool.client_class == delivery_class


# --- Moving a class from one field to the other in a single save ---


def test_subnet_class_moves_from_additional_to_restricting_in_one_request(api_client, subnet, client_class):
    subnet.evaluate_additional_classes.add(client_class)

    resp = api_client.patch(
        reverse(SUBNET_DETAIL_URL, args=[subnet.pk]),
        {"client_class": client_class.pk, "evaluate_additional_classes": []},
        format="json",
    )

    assert resp.status_code == 200, resp.content
    subnet.refresh_from_db()
    assert subnet.client_class == client_class
    assert not subnet.evaluate_additional_classes.exists()


def test_pool_class_moves_from_additional_to_restricting_in_one_request(api_client, pool, client_class):
    pool.evaluate_additional_classes.add(client_class)

    resp = api_client.patch(
        reverse(POOL_DETAIL_URL, args=[pool.pk]),
        {"client_class": client_class.pk, "evaluate_additional_classes": []},
        format="json",
    )

    assert resp.status_code == 200, resp.content
    pool.refresh_from_db()
    assert pool.client_class == client_class
    assert not pool.evaluate_additional_classes.exists()


def test_subnet_form_moves_class_from_additional_to_restricting(subnet, client_class):
    """The form reaches the same model check with the classes it is about to save."""
    from netbox_dhcp_kea_plugin.forms import SubnetForm

    subnet.evaluate_additional_classes.add(client_class)
    form = SubnetForm(
        data={
            "prefix": subnet.prefix.pk,
            "server": subnet.server.pk,
            "valid_lifetime": subnet.valid_lifetime,
            "max_lifetime": subnet.max_lifetime,
            "routers_option_offset": subnet.routers_option_offset,
            "client_class": client_class.pk,
            "evaluate_additional_classes": [],
        },
        instance=subnet,
    )

    assert form.is_valid(), form.errors
    form.save()
    subnet.refresh_from_db()
    assert subnet.client_class == client_class
    assert not subnet.evaluate_additional_classes.exists()


def test_subnet_form_still_refuses_class_in_both_fields(subnet, client_class):
    from netbox_dhcp_kea_plugin.forms import SubnetForm

    form = SubnetForm(
        data={
            "prefix": subnet.prefix.pk,
            "server": subnet.server.pk,
            "valid_lifetime": subnet.valid_lifetime,
            "max_lifetime": subnet.max_lifetime,
            "routers_option_offset": subnet.routers_option_offset,
            "client_class": client_class.pk,
            "evaluate_additional_classes": [client_class.pk],
        },
        instance=subnet,
    )

    assert not form.is_valid()
    assert "client_class" in form.errors


# --- Option data ---


def test_subnet_update_sets_replaces_and_clears_option_data(api_client, subnet, option_data, option_data_standard):
    url = reverse(SUBNET_DETAIL_URL, args=[subnet.pk])

    resp = api_client.patch(url, {"option_data": [option_data.pk]}, format="json")
    assert resp.status_code == 200, resp.content
    # Read back as full objects, as before the field became writable
    assert [item["distinctive_name"] for item in resp.json()["option_data"]] == ["test-option-data"]

    resp = api_client.patch(url, {"option_data": [option_data_standard.pk]}, format="json")
    assert resp.status_code == 200, resp.content
    assert list(subnet.option_data.all()) == [option_data_standard]

    resp = api_client.patch(url, {"valid_lifetime": 1800}, format="json")
    assert resp.status_code == 200, resp.content
    assert list(subnet.option_data.all()) == [option_data_standard]

    resp = api_client.patch(url, {"option_data": []}, format="json")
    assert resp.status_code == 200, resp.content
    assert not subnet.option_data.exists()


def test_subnet_refuses_option_data_with_same_space_and_code(
    api_client, subnet, option_data_standard, same_code_option_data
):
    resp = api_client.patch(
        reverse(SUBNET_DETAIL_URL, args=[subnet.pk]),
        {"option_data": [option_data_standard.pk, same_code_option_data.pk]},
        format="json",
    )

    assert resp.status_code == 400, resp.content
    assert "same space and code" in str(resp.json()["option_data"])
    assert not subnet.option_data.exists()


def test_pool_update_sets_and_clears_option_data(api_client, pool, option_data_standard):
    url = reverse(POOL_DETAIL_URL, args=[pool.pk])

    resp = api_client.patch(url, {"option_data": [option_data_standard.pk]}, format="json")
    assert resp.status_code == 200, resp.content
    assert [item["distinctive_name"] for item in resp.json()["option_data"]] == ["standard-option-data"]
    assert list(pool.option_data.all()) == [option_data_standard]

    resp = api_client.patch(url, {"option_data": []}, format="json")
    assert resp.status_code == 200, resp.content
    assert not pool.option_data.exists()


def test_pool_refuses_option_data_with_same_space_and_code(
    api_client, pool, option_data_standard, same_code_option_data
):
    resp = api_client.patch(
        reverse(POOL_DETAIL_URL, args=[pool.pk]),
        {"option_data": [option_data_standard.pk, same_code_option_data.pk]},
        format="json",
    )

    assert resp.status_code == 400, resp.content
    assert "same space and code" in str(resp.json()["option_data"])


# --- Creating a pool ---


def test_pool_create(api_client, subnet, ip_range, client_class, option_data_standard):
    from netbox_dhcp_kea_plugin.models import SubnetPool

    resp = api_client.post(
        reverse(POOL_LIST_URL),
        {
            "subnet": subnet.pk,
            "ip_range": ip_range.pk,
            "client_class": client_class.pk,
            "option_data": [option_data_standard.pk],
        },
        format="json",
    )

    assert resp.status_code == 201, resp.content
    assert resp.json()["ip_range"]["id"] == ip_range.pk

    created = SubnetPool.objects.get(pk=resp.json()["id"])
    assert created.subnet == subnet
    assert created.ip_range == ip_range
    assert created.client_class == client_class
    assert list(created.option_data.all()) == [option_data_standard]


def test_pool_create_refuses_ip_range_outside_the_subnet(api_client, subnet):
    from ipam.models import IPRange
    from netaddr import IPNetwork

    outside = IPRange.objects.create(
        start_address=IPNetwork("192.0.2.10/24"),
        end_address=IPNetwork("192.0.2.20/24"),
    )

    resp = api_client.post(reverse(POOL_LIST_URL), {"subnet": subnet.pk, "ip_range": outside.pk}, format="json")

    assert resp.status_code == 400, resp.content
    assert "child of this subnet's prefix" in str(resp.json()["ip_range"])


def test_pool_create_refuses_ip_range_that_already_has_a_pool(api_client, subnet, pool):
    resp = api_client.post(reverse(POOL_LIST_URL), {"subnet": subnet.pk, "ip_range": pool.ip_range.pk}, format="json")

    assert resp.status_code == 400, resp.content
    assert "already has a pool" in str(resp.json()["ip_range"])


def test_pool_update_keeps_its_own_ip_range(api_client, pool):
    """Sending the pool's own IP range back is not a duplicate."""
    resp = api_client.patch(
        reverse(POOL_DETAIL_URL, args=[pool.pk]),
        {"ip_range": pool.ip_range.pk, "description": "same range"},
        format="json",
    )

    assert resp.status_code == 200, resp.content


# --- A subnet given to a non-primary HA member lands on the primary ---


@pytest.fixture
def ha_pair(dhcp_server_factory):
    """The primary and the standby of one HA relationship."""
    from netbox_dhcp_kea_plugin.models import DHCPHARelationship

    relationship = DHCPHARelationship.objects.create(name="subnet-ha", mode="hot-standby")
    primary = dhcp_server_factory(name="ha-primary", ha_relationship=relationship, ha_role="primary")
    standby = dhcp_server_factory(name="ha-standby", ha_relationship=relationship, ha_role="standby")
    return primary, standby


@pytest.fixture
def lonely_standby(dhcp_server_factory):
    """A standby whose HA relationship has no primary."""
    from netbox_dhcp_kea_plugin.models import DHCPHARelationship

    relationship = DHCPHARelationship.objects.create(name="subnet-ha-no-primary", mode="hot-standby")
    return dhcp_server_factory(name="lonely-standby", ha_relationship=relationship, ha_role="standby")


def test_subnet_create_on_standby_lands_on_primary(api_client, ha_pair, prefix_factory):
    from netbox_dhcp_kea_plugin.models import Subnet

    primary, standby = ha_pair

    resp = api_client.post(
        reverse(SUBNET_LIST_URL), {"prefix": prefix_factory().pk, "server": standby.pk}, format="json"
    )

    assert resp.status_code == 201, resp.content
    # The response names the server actually assigned
    assert resp.json()["server"]["name"] == "ha-primary"
    created = Subnet.objects.get(pk=resp.json()["id"])
    assert created.server == primary
    assert created in standby.get_effective_subnet_items()


def test_subnet_update_to_standby_lands_on_primary(api_client, subnet, ha_pair):
    primary, standby = ha_pair

    resp = api_client.patch(reverse(SUBNET_DETAIL_URL, args=[subnet.pk]), {"server": standby.pk}, format="json")

    assert resp.status_code == 200, resp.content
    subnet.refresh_from_db()
    assert subnet.server == primary


def test_subnet_on_primary_or_standalone_server_is_left_alone(api_client, subnet, ha_pair, dhcp_server_factory):
    primary, _standby = ha_pair
    standalone = dhcp_server_factory(name="standalone")
    url = reverse(SUBNET_DETAIL_URL, args=[subnet.pk])

    resp = api_client.patch(url, {"server": primary.pk}, format="json")
    assert resp.status_code == 200, resp.content
    subnet.refresh_from_db()
    assert subnet.server == primary

    resp = api_client.patch(url, {"server": standalone.pk}, format="json")
    assert resp.status_code == 200, resp.content
    subnet.refresh_from_db()
    assert subnet.server == standalone


def test_subnet_on_standby_without_primary_is_kept(api_client, subnet, lonely_standby):
    """With no primary to take it, the generator uses the standby's own subnets."""
    resp = api_client.patch(reverse(SUBNET_DETAIL_URL, args=[subnet.pk]), {"server": lonely_standby.pk}, format="json")

    assert resp.status_code == 200, resp.content
    subnet.refresh_from_db()
    assert subnet.server == lonely_standby
    assert subnet in lonely_standby.get_effective_subnet_items()


def test_subnet_csv_import_on_standby_lands_on_primary(ha_pair, prefix_factory):
    from netbox_dhcp_kea_plugin.forms import SubnetImportForm

    primary, standby = ha_pair
    prefix = prefix_factory()

    form = SubnetImportForm(
        data={
            "prefix": str(prefix.prefix),
            "server": standby.name,
            "valid_lifetime": 3600,
            "max_lifetime": 7200,
            "routers_option_offset": 1,
        }
    )

    assert form.is_valid(), form.errors
    assert form.cleaned_data["server"] == primary
    assert form.save().server == primary


def test_subnet_form_on_standby_lands_on_primary(ha_pair, prefix_factory):
    """The edit form's own redirect, which the API and the CSV import now follow."""
    from netbox_dhcp_kea_plugin.forms import SubnetForm

    primary, standby = ha_pair

    form = SubnetForm(
        data={
            "prefix": prefix_factory().pk,
            "server": standby.pk,
            "valid_lifetime": 3600,
            "max_lifetime": 7200,
            "routers_option_offset": 1,
        }
    )

    assert form.is_valid(), form.errors
    assert form.cleaned_data["server"] == primary


# --- A subnet or pool uses its server's classes ---


def test_subnet_refuses_additional_class_not_on_its_server(api_client, subnet, client_class_factory):
    elsewhere = client_class_factory(name="not-on-this-server")
    elsewhere.only_in_additional_list = True
    elsewhere.save()

    resp = api_client.patch(
        reverse(SUBNET_DETAIL_URL, args=[subnet.pk]),
        {"evaluate_additional_classes": [elsewhere.pk]},
        format="json",
    )

    assert resp.status_code == 400, resp.content
    message = str(resp.json()["evaluate_additional_classes"])
    assert "'not-on-this-server' is not assigned to DHCP server" in message
    assert subnet.server.name in message
    assert not subnet.evaluate_additional_classes.exists()

    # Assigned to the server, the same write goes through
    elsewhere.servers.add(subnet.server)
    resp = api_client.patch(
        reverse(SUBNET_DETAIL_URL, args=[subnet.pk]),
        {"evaluate_additional_classes": [elsewhere.pk]},
        format="json",
    )
    assert resp.status_code == 200, resp.content


def test_subnet_refuses_restricting_class_not_on_its_server(api_client, subnet, client_class_factory):
    elsewhere = client_class_factory(name="not-on-this-server")

    resp = api_client.patch(
        reverse(SUBNET_DETAIL_URL, args=[subnet.pk]),
        {"client_class": elsewhere.pk},
        format="json",
    )

    assert resp.status_code == 400, resp.content
    assert "is not assigned to DHCP server" in str(resp.json()["client_class"])


def test_subnet_create_refuses_class_not_on_its_server(api_client, dhcp_server_factory, prefix_factory, client_class):
    other_server = dhcp_server_factory()

    resp = api_client.post(
        reverse(SUBNET_LIST_URL),
        {"prefix": prefix_factory().pk, "server": other_server.pk, "client_class": client_class.pk},
        format="json",
    )

    assert resp.status_code == 400, resp.content
    assert "is not assigned to DHCP server" in str(resp.json()["client_class"])


def test_pool_refuses_classes_not_on_its_subnets_server(api_client, pool, client_class_factory):
    restricting = client_class_factory(name="restricting-elsewhere")
    additional = client_class_factory(name="additional-elsewhere")

    resp = api_client.patch(
        reverse(POOL_DETAIL_URL, args=[pool.pk]),
        {"client_class": restricting.pk, "evaluate_additional_classes": [additional.pk]},
        format="json",
    )

    assert resp.status_code == 400, resp.content
    assert "'restricting-elsewhere' is not assigned" in str(resp.json()["client_class"])
    assert "'additional-elsewhere' is not assigned" in str(resp.json()["evaluate_additional_classes"])


def test_subnet_on_an_ha_pair_uses_the_primarys_classes(api_client, ha_pair, prefix_factory, client_class):
    primary, standby = ha_pair
    client_class.servers.add(primary)

    resp = api_client.post(
        reverse(SUBNET_LIST_URL),
        {"prefix": prefix_factory().pk, "server": standby.pk, "client_class": client_class.pk},
        format="json",
    )

    assert resp.status_code == 201, resp.content
    assert resp.json()["server"]["id"] == primary.pk


def test_subnet_form_refuses_class_not_on_its_server(subnet, client_class_factory):
    from netbox_dhcp_kea_plugin.forms import SubnetForm

    elsewhere = client_class_factory(name="not-on-this-server")
    form = SubnetForm(
        data={
            "prefix": subnet.prefix.pk,
            "server": subnet.server.pk,
            "valid_lifetime": subnet.valid_lifetime,
            "max_lifetime": subnet.max_lifetime,
            "routers_option_offset": subnet.routers_option_offset,
            "evaluate_additional_classes": [elsewhere.pk],
        },
        instance=subnet,
    )

    assert not form.is_valid()
    assert "is not assigned to DHCP server" in str(form.errors["evaluate_additional_classes"])


def test_a_save_from_code_is_not_checked(subnet, client_class_factory):
    """Moving subnets to a new HA primary and the like save subnets without a form."""
    elsewhere = client_class_factory(name="not-on-this-server")

    subnet.client_class = elsewhere
    subnet.save()

    subnet.refresh_from_db()
    assert subnet.client_class == elsewhere


def test_class_filter_by_subnet_gives_the_servers_classes(subnet, client_class, client_class_factory):
    from netbox_dhcp_kea_plugin.filtersets import ClientClassFilterSet
    from netbox_dhcp_kea_plugin.models import ClientClass

    client_class_factory(name="not-on-this-server")

    found = ClientClassFilterSet({"subnet_id": subnet.pk}, queryset=ClientClass.objects.all()).qs

    assert list(found) == [client_class]
