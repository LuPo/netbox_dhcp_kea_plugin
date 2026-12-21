"""Next server, server hostname and boot file name on a server and a subnet, and the next server from IPAM.

Kea takes the three globally and on a subnet as well as on a client class. A
dhcpd global stanza or subnet that sets next-server and filename for every
client maps to the server's or the subnet's own fields, without a class to carry
them. In HA the members render the primary's, as they do its global options. The
next server can be an address in IPAM, which the configuration follows when it
changes there, or it is typed: one, not both.
"""

import pytest
from django.db import connection
from django.db.models import ProtectedError
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from ipam.models import IPAddress

from netbox_dhcp_kea_plugin.models import ClientClass, DHCPServer, Subnet
from netbox_dhcp_kea_plugin.models.boot import BOOT_FIELDS
from tests.test_graphql import _gql
from tests.test_import_export import export, import_csv, rows
from tests.test_kea_refused_values import errors_of

pytestmark = pytest.mark.django_db

API = "plugins-api:netbox_dhcp_kea_plugin-api"
BOOT_KEYS = {"next-server", "server-hostname", "boot-file-name"}


@pytest.fixture
def boot_server(db):
    """The boot server's address in IPAM."""
    return IPAddress.objects.create(address="192.0.2.10/24")


@pytest.fixture
def subnet(subnet_factory):
    return subnet_factory()


def subnet_entry(subnet):
    return Subnet.objects.get(pk=subnet.pk).to_kea_dict()


def class_entry(client_class):
    return ClientClass.objects.get(pk=client_class.pk).to_kea_dict()


def boots_from(obj, address):
    obj.next_server_address = address
    obj.save()
    return obj


class TestRender:
    def test_a_subnet_renders_its_boot_fields(self, subnet):
        subnet.next_server = "192.0.2.20"
        subnet.server_hostname = "boot.example.com"
        subnet.boot_file_name = "pxelinux.0"
        subnet.save()

        entry = subnet_entry(subnet)

        assert entry["next-server"] == "192.0.2.20"
        assert entry["server-hostname"] == "boot.example.com"
        assert entry["boot-file-name"] == "pxelinux.0"

    def test_a_subnet_without_them_renders_none(self, subnet):
        assert not BOOT_KEYS & set(subnet_entry(subnet))

    def test_the_next_server_from_ipam_renders_without_its_mask(self, subnet, boot_server):
        boots_from(subnet, boot_server)

        assert subnet_entry(subnet)["next-server"] == "192.0.2.10"

    def test_a_class_renders_the_next_server_from_ipam(self, client_class, boot_server):
        boots_from(client_class, boot_server)

        assert class_entry(client_class)["next-server"] == "192.0.2.10"

    def test_a_class_still_renders_a_typed_next_server(self, client_class):
        client_class.next_server = "192.0.2.20"
        client_class.save()

        assert class_entry(client_class)["next-server"] == "192.0.2.20"

    def test_the_configuration_follows_the_address_in_ipam(self, subnet, client_class, boot_server):
        boots_from(subnet, boot_server)
        boots_from(client_class, boot_server)

        boot_server.address = "192.0.2.11/24"
        boot_server.save()

        assert subnet_entry(subnet)["next-server"] == "192.0.2.11"
        assert class_entry(client_class)["next-server"] == "192.0.2.11"

    def test_the_server_renders_its_subnets_boot_fields(self, subnet, boot_server):
        subnet.next_server_address = boot_server
        subnet.boot_file_name = "pxelinux.0"
        subnet.save()

        (entry,) = subnet.server.to_kea_dict()["Dhcp4"]["subnet4"]

        assert entry["next-server"] == "192.0.2.10"
        assert entry["boot-file-name"] == "pxelinux.0"


def queries(func):
    with CaptureQueriesContext(connection) as captured:
        result = func()
    return result, len(captured)


def test_linked_next_servers_add_no_query_per_subnet_or_class(
    dhcp_server_factory, subnet_factory, client_class_factory
):
    """What the render loaded gives each subnet and class its next server, not one query each.

    A render already reads each subnet's IP ranges and addresses itself, so this
    compares a render with the links to one without them.
    """
    addresses = (f"192.0.2.{n}/24" for n in range(1, 100))

    def server_with(count, linked):
        server = dhcp_server_factory()
        for _ in range(count):
            subnet = subnet_factory(server=server)
            client_class = client_class_factory()
            server.client_classes.add(client_class)
            if linked:
                address = IPAddress.objects.create(address=next(addresses))
                boots_from(subnet, address)
                boots_from(client_class, address)
        return server

    def render_queries(server):
        server.to_kea_dict()  # once first, so caches warmed by an earlier render don't count
        _, count = queries(server.to_kea_dict)
        return count

    for_two = render_queries(server_with(2, linked=True)) - render_queries(server_with(2, linked=False))
    for_six = render_queries(server_with(6, linked=True)) - render_queries(server_with(6, linked=False))

    assert for_six == for_two


@pytest.fixture(params=["dhcp_server", "subnet", "client_class"])
def booting(request):
    """A server, a subnet, then a client class: all take the boot fields."""
    return request.getfixturevalue(request.param)


class TestValidation:
    def test_a_next_server_from_ipam_and_typed_is_refused(self, booting, boot_server):
        booting.next_server_address = boot_server
        booting.next_server = "192.0.2.20"

        assert "not both" in " ".join(errors_of(booting, "next_server"))

    def test_an_ipv6_address_from_ipam_is_refused(self, booting):
        booting.next_server_address = IPAddress.objects.create(address="2001:db8::10/64")

        assert "IPv4" in " ".join(errors_of(booting, "next_server_address"))

    def test_a_subnets_boot_fields_hold_what_the_packet_holds(self, subnet):
        subnet.server_hostname = "a" * 64
        subnet.boot_file_name = "a" * 128

        assert errors_of(subnet, "server_hostname")
        assert errors_of(subnet, "boot_file_name")

    def test_an_address_something_boots_from_cannot_be_deleted(self, booting, boot_server):
        boots_from(booting, boot_server)

        with pytest.raises(ProtectedError):
            boot_server.delete()


class TestWritePaths:
    def test_the_api_sets_a_subnets_boot_fields(self, api_client, subnet, boot_server):
        resp = api_client.patch(
            reverse(f"{API}:subnet-detail", args=[subnet.pk]),
            {
                "next_server_address": boot_server.pk,
                "server_hostname": "boot.example.com",
                "boot_file_name": "pxelinux.0",
            },
            format="json",
        )

        assert resp.status_code == 200, resp.data
        assert resp.data["next_server_address"]["address"] == "192.0.2.10/24"
        subnet.refresh_from_db()
        assert subnet.next_server_address == boot_server
        assert subnet.server_hostname == "boot.example.com"
        assert subnet.boot_file_name == "pxelinux.0"

    def test_the_api_refuses_both_next_servers(self, api_client, client_class, boot_server):
        resp = api_client.patch(
            reverse(f"{API}:clientclass-detail", args=[client_class.pk]),
            {"next_server_address": boot_server.pk, "next_server": "192.0.2.20"},
            format="json",
        )

        assert resp.status_code == 400
        assert "not both" in str(resp.data)
        client_class.refresh_from_db()
        assert client_class.next_server_address is None

    @pytest.mark.parametrize("model", ["subnet", "clientclass"])
    def test_the_api_filters_by_the_address(self, api_client, model, subnet_factory, client_class_factory, boot_server):
        make = {"subnet": subnet_factory, "clientclass": client_class_factory}[model]
        booted = boots_from(make(), boot_server)
        make()

        resp = api_client.get(reverse(f"{API}:{model}-list"), {"next_server_address_id": boot_server.pk})

        assert [row["id"] for row in resp.data["results"]] == [booted.pk]

    def test_a_subnet_import_sets_them_and_the_export_has_them(self, admin_client, subnet, boot_server):
        errors = import_csv(
            admin_client,
            Subnet,
            f"id,next_server_address,server_hostname,boot_file_name\n"
            f"{subnet.pk},{boot_server.address},boot.example.com,pxelinux.0\n",
        )

        assert errors == []
        subnet.refresh_from_db()
        assert subnet.next_server_address == boot_server
        assert subnet.server_hostname == "boot.example.com"
        assert subnet.boot_file_name == "pxelinux.0"
        header, row = rows(export(admin_client, Subnet))
        assert row[header.index("next_server_address")] == "192.0.2.10/24"
        assert row[header.index("boot_file_name")] == "pxelinux.0"

    def test_a_class_import_sets_the_address_and_the_export_has_it(self, admin_client, client_class, boot_server):
        errors = import_csv(
            admin_client, ClientClass, f"id,next_server_address\n{client_class.pk},{boot_server.address}\n"
        )

        assert errors == []
        client_class.refresh_from_db()
        assert client_class.next_server_address == boot_server
        header, row = rows(export(admin_client, ClientClass))
        assert row[header.index("next_server_address")] == "192.0.2.10/24"

    def test_the_subnet_edit_form_sets_them(self, admin_client, subnet, boot_server):
        resp = admin_client.post(
            reverse("plugins:netbox_dhcp_kea_plugin:subnet_edit", args=[subnet.pk]),
            {
                "prefix": subnet.prefix.pk,
                "server": subnet.server.pk,
                "valid_lifetime": 3600,
                "max_lifetime": 7200,
                "routers_option_offset": 1,
                "auto_reservations": "on",
                "next_server_address": boot_server.pk,
                "boot_file_name": "pxelinux.0",
            },
        )

        assert resp.status_code == 302, resp.content.decode()
        subnet.refresh_from_db()
        assert subnet.next_server_address == boot_server
        assert subnet.boot_file_name == "pxelinux.0"

    def test_choosing_an_ipam_address_in_the_edit_form_replaces_the_typed_one(
        self, admin_client, client_class, boot_server
    ):
        client_class.next_server = "192.0.2.20"
        client_class.save()

        # The form leaves out the typed field once an address is chosen, so a stale value goes unseen
        resp = admin_client.post(
            reverse("plugins:netbox_dhcp_kea_plugin:clientclass_edit", args=[client_class.pk]),
            {
                "name": client_class.name,
                "test_expression": client_class.test_expression,
                "next_server_address": boot_server.pk,
                "next_server": "192.0.2.20",
            },
        )

        assert resp.status_code == 302, resp.content.decode()
        client_class.refresh_from_db()
        assert client_class.next_server_address == boot_server
        assert client_class.next_server is None

    @pytest.mark.parametrize("form_name", ["ClientClassForm", "SubnetForm", "DHCPServerForm"])
    def test_the_edit_forms_show_the_typed_next_server_only_without_an_ipam_address(
        self, form_name, client_class, subnet, dhcp_server, boot_server
    ):
        from netbox_dhcp_kea_plugin import forms

        form_class = getattr(forms, form_name)
        obj = {"ClientClassForm": client_class, "SubnetForm": subnet, "DHCPServerForm": dhcp_server}[form_name]

        assert "next_server" in form_class(instance=obj).fields
        boots_from(obj, boot_server)
        assert "next_server" not in form_class(instance=obj).fields
        # Chosen in the form, not saved yet: the form is drawn again with it
        obj.next_server_address = None
        obj.save()
        assert "next_server" not in form_class(instance=obj, data={"next_server_address": boot_server.pk}).fields

    def test_the_page_draws_the_form_again_without_the_typed_next_server(self, admin_client, subnet, boot_server):
        url = reverse("plugins:netbox_dhcp_kea_plugin:subnet_edit", args=[subnet.pk])

        # What the address picker's change sends: the form's values, as an HTMX request
        chosen = admin_client.get(url, {"next_server_address": boot_server.pk}, HTTP_HX_REQUEST="true")
        cleared = admin_client.get(url, {"next_server_address": ""}, HTTP_HX_REQUEST="true")

        assert 'name="next_server_address"' in chosen.content.decode()
        assert 'name="next_server"' not in chosen.content.decode()
        assert 'name="next_server"' in cleared.content.decode()

    @pytest.mark.parametrize("form_name", ["ClientClassForm", "SubnetForm", "DHCPServerForm"])
    def test_the_edit_forms_draw_again_when_the_address_changes(self, form_name):
        from netbox_dhcp_kea_plugin import forms

        field = getattr(forms, form_name)().fields["next_server_address"]

        assert field.widget.attrs["hx-get"] == "."
        assert field.widget.attrs["hx-target"] == "#form_fields"

    def test_the_edit_forms_offer_ipv4_addresses_only(self):
        from netbox_dhcp_kea_plugin.forms import ClientClassForm, DHCPServerForm, SubnetForm

        for form in (ClientClassForm, SubnetForm, DHCPServerForm):
            assert form.base_fields["next_server_address"].query_params == {"family": 4}


class TestReading:
    def test_graphql_has_them(self, gql_client, subnet, client_class, boot_server):
        boots_from(subnet, boot_server)
        boots_from(client_class, boot_server)
        Subnet.objects.filter(pk=subnet.pk).update(boot_file_name="pxelinux.0")

        data = _gql(
            gql_client,
            "{ netbox_dhcp_kea_subnet_list { next_server_address { address } boot_file_name }"
            " netbox_dhcp_kea_client_class_list { next_server_address { address } } }",
        )

        assert data["netbox_dhcp_kea_subnet_list"] == [
            {"next_server_address": {"address": "192.0.2.10/24"}, "boot_file_name": "pxelinux.0"}
        ]
        assert data["netbox_dhcp_kea_client_class_list"] == [{"next_server_address": {"address": "192.0.2.10/24"}}]

    def test_the_pages_show_them(self, admin_client, subnet, client_class, boot_server):
        boots_from(subnet, boot_server)
        boots_from(client_class, boot_server)
        Subnet.objects.filter(pk=subnet.pk).update(boot_file_name="pxelinux.0")

        subnet_page = admin_client.get(subnet.get_absolute_url()).content.decode()
        class_page = admin_client.get(client_class.get_absolute_url()).content.decode()

        assert "Next Server (IPAM)" in subnet_page
        assert "192.0.2.10/24" in subnet_page
        assert "pxelinux.0" in subnet_page
        assert "192.0.2.10/24" in class_page

    def test_the_lists_can_show_them(self):
        from netbox_dhcp_kea_plugin.tables import ClientClassTable, SubnetTable

        assert "next_server_address" in ClientClassTable.base_columns
        assert {"next_server_address", "next_server", "server_hostname", "boot_file_name"} <= set(
            SubnetTable.base_columns
        )


def fresh(server):
    return DHCPServer.objects.get(pk=server.pk)


class TestServer:
    def test_a_server_renders_them_globally(self, dhcp_server, boot_server):
        dhcp_server.next_server_address = boot_server
        dhcp_server.boot_file_name = "pxelinux.0"
        dhcp_server.save()

        dhcp4 = fresh(dhcp_server).to_kea_dict()["Dhcp4"]

        assert dhcp4["next-server"] == "192.0.2.10"
        assert dhcp4["boot-file-name"] == "pxelinux.0"
        assert "server-hostname" not in dhcp4

    def test_a_server_without_them_renders_none(self, dhcp_server):
        assert not BOOT_KEYS & set(dhcp_server.to_kea_dict()["Dhcp4"])

    def test_the_members_of_a_pair_render_the_primarys(self, ha_pair, boot_server):
        _, primary, standby = ha_pair
        boots_from(primary, boot_server)

        for member in (primary, standby):
            assert fresh(member).to_kea_dict()["Dhcp4"]["next-server"] == "192.0.2.10"

    def test_a_member_configured_from_its_primary_cannot_hold_them(self, ha_pair):
        _, _, standby = ha_pair
        standby.boot_file_name = "pxelinux.0"

        assert "set them on the primary" in " ".join(errors_of(standby))

    def test_a_server_holding_them_cannot_join_under_a_primary(self, ha_pair, dhcp_server_factory):
        relationship, _, _ = ha_pair
        joining = dhcp_server_factory(name="joining")
        DHCPServer.objects.filter(pk=joining.pk).update(boot_file_name="pxelinux.0")
        joining = fresh(joining)
        joining.ha_relationship = relationship
        joining.ha_role = "backup"
        joining.ha_address = "192.168.1.99"

        assert "boot" in " ".join(errors_of(joining))

    def test_change_primary_moves_them(self, ha_pair, boot_server):
        relationship, primary, standby = ha_pair
        primary.next_server_address = boot_server
        primary.boot_file_name = "pxelinux.0"
        primary.save()

        moved = relationship.change_primary(standby)

        assert moved["boot_fields"] is True
        assert fresh(standby).next_server_address == boot_server
        assert fresh(standby).boot_file_name == "pxelinux.0"
        assert not fresh(primary).has_boot_fields
        assert fresh(primary).to_kea_dict()["Dhcp4"]["next-server"] == "192.0.2.10"

    def test_the_api_sets_them(self, api_client, dhcp_server, boot_server):
        resp = api_client.patch(
            reverse(f"{API}:dhcpserver-detail", args=[dhcp_server.pk]),
            {"next_server_address": boot_server.pk, "boot_file_name": "pxelinux.0"},
            format="json",
        )

        assert resp.status_code == 200, resp.data
        assert resp.data["next_server_address"]["address"] == "192.0.2.10/24"
        assert fresh(dhcp_server).boot_file_name == "pxelinux.0"

    def test_the_api_refuses_them_on_a_member_configured_from_its_primary(self, api_client, ha_pair):
        _, _, standby = ha_pair

        resp = api_client.patch(
            reverse(f"{API}:dhcpserver-detail", args=[standby.pk]), {"boot_file_name": "pxelinux.0"}, format="json"
        )

        assert resp.status_code == 400
        assert "primary" in str(resp.data)
        assert not fresh(standby).has_boot_fields

    def test_the_edit_form_has_them_only_where_they_render(self, ha_pair):
        from netbox_dhcp_kea_plugin.forms import DHCPServerForm

        _, primary, standby = ha_pair

        assert set(BOOT_FIELDS) <= set(DHCPServerForm(instance=primary).fields)
        assert not set(BOOT_FIELDS) & set(DHCPServerForm(instance=standby).fields)

    def test_an_import_sets_them(self, admin_client, dhcp_server, boot_server):
        errors = import_csv(
            admin_client,
            DHCPServer,
            f"id,next_server_address,boot_file_name\n{dhcp_server.pk},{boot_server.address},pxelinux.0\n",
        )

        assert errors == []
        assert fresh(dhcp_server).next_server_address == boot_server
        assert fresh(dhcp_server).boot_file_name == "pxelinux.0"

    def test_the_page_shows_them(self, admin_client, dhcp_server, boot_server):
        boots_from(dhcp_server, boot_server)

        page = admin_client.get(dhcp_server.get_absolute_url()).content.decode()

        assert "Boot Options" in page
        assert "192.0.2.10/24" in page

    def test_the_page_has_no_boot_panel_without_them(self, admin_client, dhcp_server):
        page = admin_client.get(dhcp_server.get_absolute_url()).content.decode()

        assert "Boot Options" not in page

    def test_graphql_and_the_list_have_them(self, gql_client, dhcp_server, boot_server):
        from netbox_dhcp_kea_plugin.tables import DHCPServerTable

        boots_from(dhcp_server, boot_server)

        data = _gql(gql_client, "{ netbox_dhcp_kea_dhcp_server_list { next_server_address { address } } }")

        assert data["netbox_dhcp_kea_dhcp_server_list"] == [{"next_server_address": {"address": "192.0.2.10/24"}}]
        assert set(BOOT_FIELDS) <= set(DHCPServerTable.base_columns)
