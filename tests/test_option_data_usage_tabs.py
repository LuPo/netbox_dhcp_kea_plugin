"""An option data's page has a tab for each kind of object that uses it."""

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from netaddr import IPNetwork

pytestmark = pytest.mark.django_db

APP = "plugins:netbox_dhcp_kea_plugin"
# (the tab's view name, its label, what its row shows)
TABS = [
    ("dhcp_servers", "DHCP Servers", "kea-uses-it"),
    ("subnets", "Subnets", "10.77.0.0/24"),
    ("pools", "Pools", "10.77.0.100"),
    ("client_classes", "Client Classes", "class-uses-it"),
]


@pytest.fixture
def used(option_data_standard, dhcp_server_factory, client_class_factory):
    """An option data used once in each of the four places."""
    from ipam.models import IPRange, Prefix

    from netbox_dhcp_kea_plugin.models import Subnet, SubnetPool

    server = dhcp_server_factory(name="kea-uses-it")
    server.option_data.add(option_data_standard)

    subnet = Subnet.objects.create(
        prefix=Prefix.objects.create(prefix="10.77.0.0/24"), server=server, valid_lifetime=3600, max_lifetime=7200
    )
    subnet.option_data.add(option_data_standard)

    ip_range = IPRange.objects.create(
        start_address=IPNetwork("10.77.0.100/24"), end_address=IPNetwork("10.77.0.150/24")
    )
    pool = SubnetPool.objects.create(subnet=subnet, ip_range=ip_range)
    pool.option_data.add(option_data_standard)

    client_class = client_class_factory(name="class-uses-it")
    client_class.option_data.add(option_data_standard)
    return option_data_standard


@pytest.fixture
def unused(option_definition_no_vendor):
    from netbox_dhcp_kea_plugin.models import OptionData

    return OptionData.objects.create(
        distinctive_name="nobody-uses-it", definition=option_definition_no_vendor, delivery_type="standard", data="x"
    )


def _tab_url(option, tab):
    return reverse(f"{APP}:optiondata_{tab}", args=[option.pk])


@pytest.mark.parametrize("tab, label, _row", TABS)
def test_the_page_links_each_tab_with_its_count(admin_client, used, tab, label, _row):
    page = admin_client.get(used.get_absolute_url()).content.decode()

    link = page.split(f'href="{_tab_url(used, tab)}"', 1)
    assert len(link) == 2, f"no {label} tab"
    tab_html = link[1].split("</a>", 1)[0]
    assert label in tab_html
    assert ">1<" in tab_html


@pytest.mark.parametrize("tab, _label, row", TABS)
def test_each_tab_lists_what_uses_the_option_data(admin_client, used, unused, tab, _label, row):
    listed = admin_client.get(_tab_url(used, tab))
    empty = admin_client.get(_tab_url(unused, tab))

    assert listed.status_code == 200
    assert row in listed.content.decode()
    assert empty.status_code == 200
    assert row not in empty.content.decode()


@pytest.mark.parametrize("tab, _label, row", TABS)
def test_a_tab_lists_only_what_the_user_may_view(client, used, tab, _label, row):
    from core.models import ObjectType
    from users.models import ObjectPermission

    from netbox_dhcp_kea_plugin.models import OptionData

    user = get_user_model().objects.create_user(username="options-only", password="x")
    permission = ObjectPermission.objects.create(name="view option data", actions=["view"])
    permission.users.add(user)
    permission.object_types.add(ObjectType.objects.get_for_model(OptionData))
    client.force_login(user)

    response = client.get(_tab_url(used, tab))

    assert response.status_code == 200
    assert row not in response.content.decode()
