"""The server's global option data and client classes are tabs of the server page."""

import re

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from netbox_dhcp_kea_plugin.models import ClientClass, DHCPHARelationship

pytestmark = pytest.mark.django_db

URL = "plugins:netbox_dhcp_kea_plugin:dhcpserver{}"


def url(name, server):
    return reverse(URL.format(name), kwargs={"pk": server.pk})


@pytest.fixture
def logged_in(client):
    client.force_login(get_user_model().objects.create_superuser(username="server-tabs", password="x"))
    return client


@pytest.fixture
def server(dhcp_server, option_data, client_class):
    dhcp_server.option_data.add(option_data)
    dhcp_server.client_classes.add(client_class)
    return dhcp_server


def test_the_tabs_list_the_servers_objects(logged_in, server, option_data, client_class, client_class_factory):
    other = client_class_factory(name="not-on-this-server")

    option_page = logged_in.get(url("_option_data", server)).content.decode()
    class_page = logged_in.get(url("_client_classes", server)).content.decode()

    assert option_data.distinctive_name in option_page
    assert client_class.name in class_page
    assert other.name not in class_page


def test_the_server_page_links_the_tabs_instead_of_listing(logged_in, server, client_class):
    page = logged_in.get(url("", server)).content.decode()

    assert url("_option_data", server) in page
    assert url("_client_classes", server) in page
    # The class is only listed on its tab now
    assert client_class.name not in page


def test_a_standby_has_no_tabs(logged_in, dhcp_server_factory):
    relationship = DHCPHARelationship.objects.create(name="tabs-pair", mode="hot-standby")
    dhcp_server_factory(ha_relationship=relationship, ha_role="primary", ha_address="192.168.1.61")
    standby = dhcp_server_factory(ha_relationship=relationship, ha_role="standby", ha_address="192.168.1.62")

    page = logged_in.get(url("", standby)).content.decode()

    assert url("_option_data", standby) not in page
    assert url("_client_classes", standby) not in page


def test_add_client_class_selects_the_server(logged_in, server):
    page = logged_in.get(url("_client_classes", server)).content.decode()
    add_url = reverse("plugins:netbox_dhcp_kea_plugin:clientclass_add") + f"?servers={server.pk}"
    assert add_url in page

    form = logged_in.get(add_url).content.decode()
    servers_select = re.search(r'<select[^>]*name="servers".*?</select>', form, re.S).group(0)
    assert re.search(rf'<option value="{server.pk}"\s+selected\s*>', servers_select)


def test_the_warnings_name_the_classes(logged_in, server):
    unused = ClientClass.objects.create(
        name="never-evaluated", test_expression="option[60].hex == 'x'", only_in_additional_list=True
    )
    everyone = ClientClass.objects.create(name="matches-everyone", test_expression="")
    server.client_classes.add(unused, everyone)

    page = logged_in.get(url("", server)).content.decode()

    assert f'<a href="{unused.get_absolute_url()}">never-evaluated</a>' in page
    assert f'<a href="{everyone.get_absolute_url()}">matches-everyone</a>' in page


def test_reservation_defaults_are_on_the_right_and_there_is_no_summary():
    """The tabs show the counts the Configuration Summary panel repeated."""
    from netbox_dhcp_kea_plugin.views.servers import DHCPServerView

    left, right = DHCPServerView.layout.rows[1].columns
    left_titles = [str(getattr(panel, "title", "")) for panel in left.panels]
    right_titles = [str(getattr(panel, "title", "")) for panel in right.panels]

    assert "Configuration Summary" not in left_titles + right_titles
    assert "Reservation Mode Defaults" not in left_titles
    assert "Reservation Mode Defaults" in right_titles


def test_the_warnings_span_both_columns_above_the_panels():
    """In the right column they pushed the server's own panels down."""
    from netbox_dhcp_kea_plugin.views.servers import DHCPServerView

    warnings = "netbox_dhcp_kea_plugin/panels/server_class_warnings.html"

    def templates(row):
        return [getattr(panel, "template_name", None) for column in row.columns for panel in column.panels]

    top, *below = DHCPServerView.layout.rows

    assert len(top.columns) == 1
    assert warnings in templates(top)
    assert not any(warnings in templates(row) for row in below)


def test_the_server_page_does_not_render_the_configuration(logged_in, server, monkeypatch):
    """It did, to count five lists, which took seconds on a server with many reservations."""
    from netbox_dhcp_kea_plugin.models import DHCPServer

    def refuse(self):
        raise AssertionError("the server page rendered the whole configuration")

    monkeypatch.setattr(DHCPServer, "to_kea_dict", refuse)

    response = logged_in.get(url("", server))

    assert response.status_code == 200
    assert "Configuration Summary" not in response.content.decode()
