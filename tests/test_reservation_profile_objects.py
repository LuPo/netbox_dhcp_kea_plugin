"""Reservation profiles as objects: their form, pages, list, REST API, GraphQL, search and import (#142).

What a profile does to the rendered configuration is in test_reservation_profiles.py.
"""

import html
import re
from urllib.parse import urlsplit

import pytest
from dcim.filtersets import DeviceFilterSet
from dcim.models import Device, DeviceRole, DeviceType, Manufacturer, Platform, Site
from django.contrib.auth import get_user_model
from django.db import connection
from django.db.models import ProtectedError
from django.http import QueryDict
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from extras.models import Tag
from ipam.models import IPAddress
from tenancy.models import Tenant
from virtualization.filtersets import VirtualMachineFilterSet
from virtualization.models import VirtualMachine

from netbox_dhcp_kea_plugin.models import ReservationProfile, StaticReservation
from tests.test_graphql import _gql
from tests.test_import_export import export, import_csv, rows
from tests.test_object_permissions import _grant
from tests.test_reservation_profiles import PICKERS, make_profile, picking, static

pytestmark = pytest.mark.django_db

APP = "plugins:netbox_dhcp_kea_plugin"
API = "plugins-api:netbox_dhcp_kea_plugin-api"
TEMPLATE = "cfg/{{ mac.format() }}.cfg"


@pytest.fixture
def subnet(subnet_factory, prefix_factory):
    return subnet_factory(prefix=prefix_factory("10.143.0.0/24"))


@pytest.fixture
def boot_server(db):
    return IPAddress.objects.create(address="192.0.2.10/24")


@pytest.fixture
def picked(db):
    """One value for each picker."""
    manufacturer = Manufacturer.objects.create(name="Example Switches", slug="example-switches")
    return {
        "manufacturers": manufacturer,
        "device_types": DeviceType.objects.create(manufacturer=manufacturer, model="EX-24", slug="ex-24"),
        "roles": DeviceRole.objects.create(name="Access Switch", slug="access-switch"),
        "platforms": Platform.objects.create(name="Example OS", slug="example-os"),
        "sites": Site.objects.create(name="Example Site", slug="example-site"),
        "tenants": Tenant.objects.create(name="Example Tenant", slug="example-tenant"),
        "host_tags": Tag.objects.create(name="Pilot", slug="pilot"),
    }


def with_all(picked):
    """The pickers as make_profile() takes them: every picker with its one value."""
    return {picker: [value] for picker, value in picked.items()}


def pks(picked):
    return {picker: [value.pk] for picker, value in picked.items()}


def page_of(client, obj):
    return client.get(obj.get_absolute_url()).content.decode()


def test_the_test_has_a_value_for_every_picker(picked):
    assert set(picked) == set(PICKERS)


# --- The model's own matching, which the page and the render share ---------------------------------


class TestMatching:
    def test_a_profile_gives_the_hosts_it_matches(self, subnet, hosts):
        hosts.device("switch-1", "10.143.0.10/24")
        hosts.device("switch-2", "10.143.0.11/24")
        hosts.device("other", "10.143.0.12/24")
        hosts.vm("vm-1", "10.143.0.13/24")
        hosts.vm("vm-2", "10.143.0.14/24")
        profile = make_profile(**picking("switch-1", "switch-2", "vm-1"))

        assert {device.name for device in profile.matching(Device)} == {"switch-1", "switch-2"}
        assert {vm.name for vm in profile.matching(VirtualMachine)} == {"vm-1"}

    def test_a_profile_that_picks_nothing_gives_none(self, hosts):
        hosts.device("switch-1", "10.143.0.10/24")
        hosts.vm("vm-1", "10.143.0.13/24")
        profile = make_profile()

        assert not profile.matching(Device).exists()
        assert not profile.matching(VirtualMachine).exists()

    def test_a_profile_of_device_types_gives_no_virtual_machine(self, hosts):
        hosts.device("switch-1", "10.143.0.10/24")
        hosts.vm("vm-1", "10.143.0.13/24")
        profile = make_profile(device_types=[Device.objects.get(name="switch-1").device_type])

        assert {device.name for device in profile.matching(Device)} == {"switch-1"}
        assert not profile.matching(VirtualMachine).exists()


# --- The edit form --------------------------------------------------------------------------------


class TestForm:
    def test_it_saves_a_profile_with_its_pickers_and_classes(self, admin_client, picked, client_class, boot_server):
        resp = admin_client.post(
            reverse(f"{APP}:reservationprofile_add"),
            {
                "name": "access-switches",
                "weight": 2000,
                "description": "Configuration file by MAC address",
                **pks(picked),
                "next_server_address": boot_server.pk,
                "server_hostname": "boot.example.com",
                "boot_file_name": TEMPLATE,
                "client_classes": [client_class.pk],
            },
        )

        assert resp.status_code == 302, resp.content.decode()
        profile = ReservationProfile.objects.get(name="access-switches")
        assert profile.weight == 2000
        for picker, value in picked.items():
            assert list(getattr(profile, picker).all()) == [value], picker
        assert profile.next_server_address == boot_server
        assert profile.server_hostname == "boot.example.com"
        assert profile.boot_file_name == TEMPLATE
        assert list(profile.client_classes.all()) == [client_class]

    def test_a_new_profile_has_the_default_weight(self, admin_client):
        page = admin_client.get(reverse(f"{APP}:reservationprofile_add")).content.decode()

        assert re.search(r'name="weight"[^>]*value="1000"', page)

    def test_it_refuses_a_template_with_a_syntax_error(self, admin_client):
        resp = admin_client.post(
            reverse(f"{APP}:reservationprofile_add"),
            {"name": "broken", "weight": 1000, "boot_file_name": "cfg/{{ mac"},
        )

        assert resp.status_code == 200
        assert resp.context["form"].errors["boot_file_name"]
        assert not ReservationProfile.objects.exists()

    def test_choosing_an_ipam_address_replaces_the_typed_next_server(self, admin_client, boot_server):
        profile = make_profile(next_server="192.0.2.20")

        resp = admin_client.post(
            reverse(f"{APP}:reservationprofile_edit", args=[profile.pk]),
            {"name": profile.name, "weight": 1000, "next_server_address": boot_server.pk, "next_server": "192.0.2.20"},
        )

        assert resp.status_code == 302, resp.content.decode()
        profile.refresh_from_db()
        assert profile.next_server_address == boot_server
        assert profile.next_server is None

    def test_it_offers_ipv4_next_servers_and_draws_again_when_one_is_chosen(self):
        from netbox_dhcp_kea_plugin.forms import ReservationProfileForm

        field = ReservationProfileForm().fields["next_server_address"]

        assert field.query_params == {"family": 4}
        assert field.widget.attrs["hx-get"] == "."
        assert field.widget.attrs["hx-target"] == "#form_fields"


# --- The pages ------------------------------------------------------------------------------------


def host_link(page, list_view):
    """The page's link to a list of hosts: its query and the count it shows."""
    path = re.escape(reverse(list_view))
    found = re.search(rf'href="({path}\?[^"]+)"[^>]*>\s*(\d+)\s*</a>', page)
    assert found, f"no link to {reverse(list_view)}"
    return urlsplit(html.unescape(found.group(1))).query, int(found.group(2))


def embedded_tables(page):
    """The tables a page loads by itself: (the list they are of, its filters)."""
    tables = []
    for raw in re.findall(r'hx-get="([^"]+embedded=True[^"]*)"', page):
        parts = urlsplit(html.unescape(raw))
        tables.append((parts.path, QueryDict(parts.query).dict()))
    return tables


def embeds(page, list_view, **filters):
    """Whether the page has a table of this list with these filters."""
    wanted = {name: str(value) for name, value in filters.items()}
    return any(path == reverse(list_view) and wanted.items() <= query.items() for path, query in embedded_tables(page))


class TestPages:
    def test_the_page_shows_what_the_profile_matches_and_gives(self, admin_client, picked, client_class, boot_server):
        profile = make_profile(
            "access-switches",
            weight=2000,
            client_classes=[client_class],
            next_server_address=boot_server,
            server_hostname="boot.example.com",
            boot_file_name=TEMPLATE,
            **with_all(picked),
        )

        page = page_of(admin_client, profile)

        assert "2000" in page
        for value in picked.values():
            assert html.escape(str(value)) in page, value
        assert "192.0.2.10/24" in page
        assert "boot.example.com" in page
        assert html.escape(TEMPLATE) in page
        assert client_class.get_absolute_url() in page

    def test_the_page_counts_the_hosts_the_profile_matches_and_links_to_them(self, admin_client, hosts):
        hosts.device("switch-1", "10.143.0.10/24")
        hosts.device("switch-2", "10.143.0.11/24")
        hosts.device("other", "10.143.0.12/24")
        hosts.vm("vm-1", "10.143.0.13/24")
        hosts.vm("vm-2", "10.143.0.14/24")
        profile = make_profile(**picking("switch-1", "switch-2", "vm-1"))

        page = page_of(admin_client, profile)
        devices, device_count = host_link(page, "dcim:device_list")
        machines, machine_count = host_link(page, "virtualization:virtualmachine_list")

        assert device_count == 2
        assert machine_count == 1
        # The lists the links open have the same hosts
        listed = DeviceFilterSet(QueryDict(devices), Device.objects.all()).qs
        assert {device.name for device in listed} == {"switch-1", "switch-2"}
        listed = VirtualMachineFilterSet(QueryDict(machines), VirtualMachine.objects.all()).qs
        assert {vm.name for vm in listed} == {"vm-1"}

    def test_the_links_open_the_hosts_of_every_picker(self, admin_client, picked, hosts):
        """Each picker has a filter of the device list, and two tags are either of them there as well."""
        hosts.device("switch-1", "10.143.0.10/24")
        hosts.device("switch-2", "10.143.0.11/24")
        hosts.device("other", "10.143.0.12/24")
        second = Tag.objects.create(name="Second", slug="second")
        first = Device.objects.get(name="switch-1")
        Device.objects.filter(pk=first.pk).update(
            device_type=picked["device_types"],
            role=picked["roles"],
            platform=picked["platforms"],
            site=picked["sites"],
            tenant=picked["tenants"],
        )
        # One device has both tags, and is still one device
        first.tags.add(picked["host_tags"], second)
        Device.objects.get(name="switch-2").tags.add(second)
        every = make_profile("every-picker", **with_all(picked))
        either = make_profile("either-tag", host_tags=[picked["host_tags"], second])

        for profile, names in ((every, {"switch-1"}), (either, {"switch-1", "switch-2"})):
            query, count = host_link(page_of(admin_client, profile), "dcim:device_list")
            listed = DeviceFilterSet(QueryDict(query), Device.objects.all()).qs

            assert {device.name for device in listed} == names
            assert count == len(names)

    def test_the_page_counts_only_the_hosts_the_user_may_view(self, client, hosts):
        hosts.device("switch-1", "10.143.0.10/24")
        hosts.device("switch-2", "10.143.0.11/24")
        profile = make_profile(**picking("switch-1", "switch-2"))
        user = get_user_model().objects.create_user(username="one-switch")
        _grant(user, ReservationProfile, "view")
        _grant(user, Device, "view", constraints={"name": "switch-1"})
        client.force_login(user)

        _query, count = host_link(page_of(client, profile), "dcim:device_list")

        assert count == 1

    def test_the_page_of_a_profile_that_picks_nothing_says_where_it_applies(self, admin_client, hosts):
        hosts.device("switch-1", "10.143.0.10/24")
        profile = make_profile()

        page = page_of(admin_client, profile)

        assert reverse("dcim:device_list") + "?" not in page
        assert "static reservations it is attached to" in page

    def test_the_page_lists_the_static_reservations_it_is_attached_to(self, admin_client, subnet):
        profile = make_profile()
        static(subnet, "10.143.0.40/24", "02:00:00:00:EE:01", profiles=[profile])

        assert embeds(page_of(admin_client, profile), f"{APP}:staticreservation_list", profile_id=profile.pk)

    def test_a_class_page_lists_the_profiles_that_give_it(self, admin_client, client_class):
        make_profile(client_classes=[client_class])

        page = page_of(admin_client, client_class)

        assert embeds(page, f"{APP}:reservationprofile_list", client_class_id=client_class.pk)

    def test_the_list_shows_the_profiles(self, admin_client):
        make_profile("access-switches", boot_file_name=TEMPLATE)

        page = admin_client.get(reverse(f"{APP}:reservationprofile_list")).content.decode()

        assert "access-switches" in page

    def test_the_list_can_show_what_a_profile_matches_and_gives(self):
        from netbox_dhcp_kea_plugin.tables import ReservationProfileTable

        assert {
            "name",
            "weight",
            *PICKERS,
            "next_server_address",
            "next_server",
            "server_hostname",
            "boot_file_name",
            "client_classes",
            "description",
        } <= set(ReservationProfileTable.base_columns)

    def test_the_menu_has_the_profiles(self):
        from netbox_dhcp_kea_plugin.navigation import _menu_groups

        links = {item.link for _label, items in _menu_groups for item in items}

        assert f"{APP}:reservationprofile_list" in links


# --- Static reservations and the subnet's reservations --------------------------------------------


def static_form_data(reservation, **changed):
    return {
        "subnet": reservation.subnet_id,
        "ip_address": reservation.ip_address_id,
        "mac_address": reservation.mac_address_id,
        **changed,
    }


class TestReservations:
    def test_the_static_reservation_form_attaches_profiles(self, admin_client, subnet):
        profile = make_profile()
        reservation = static(subnet, "10.143.0.40/24", "02:00:00:00:EE:01")

        resp = admin_client.post(
            reverse(f"{APP}:staticreservation_edit", args=[reservation.pk]),
            static_form_data(reservation, profiles=[profile.pk]),
        )

        assert resp.status_code == 302, resp.content.decode()
        assert list(reservation.profiles.all()) == [profile]

    def test_a_static_reservations_page_shows_its_profiles_and_what_they_give(self, admin_client, subnet):
        profile = make_profile("printers", boot_file_name=TEMPLATE)
        reservation = static(subnet, "10.143.0.40/24", "02:00:00:00:EE:01", profiles=[profile])

        page = page_of(admin_client, reservation)

        assert profile.get_absolute_url() in page
        assert "cfg/02-00-00-00-EE-01.cfg" in page

    def test_a_static_reservations_entry_has_what_the_profiles_of_its_host_give(self, subnet, hosts):
        hosts.device("server", "10.143.0.10/24", mac=None)
        make_profile(next_server="192.0.2.1", **picking("server"))
        reservation = static(subnet, "10.143.0.10/24", "02:00:00:00:EE:02")

        assert reservation.kea_reservation()["next-server"] == "192.0.2.1"

    def test_the_static_reservation_list_can_show_the_profiles(self):
        from netbox_dhcp_kea_plugin.tables import StaticReservationTable

        assert "profiles" in StaticReservationTable.base_columns

    def test_the_subnets_reservations_show_their_profiles_and_the_kea_entries_the_boot_file(
        self, admin_client, subnet, hosts
    ):
        hosts.device("switch", "10.143.0.10/24", mac="02:00:00:00:EE:03")
        profile = make_profile("access-switches", boot_file_name=TEMPLATE, **picking("switch"))

        page = admin_client.get(reverse(f"{APP}:subnet_reservations", args=[subnet.pk])).content.decode()
        start, end = page.index("<table"), page.index("</table>")
        table, after = page[start:end], page[end:]

        assert profile.get_absolute_url() in table
        assert "Boot File" not in table
        assert "cfg/02-00-00-00-EE-03.cfg" not in table
        assert "cfg/02-00-00-00-EE-03.cfg" in after

    def test_the_note_on_reservations_without_a_mac_address_is_above_both_columns(self, admin_client, subnet, hosts):
        hosts.device("switch", "10.143.0.10/24", mac=None)
        hosts.device("printer", "10.143.0.11/24", mac=None)

        page = admin_client.get(reverse(f"{APP}:subnet_reservations", args=[subnet.pk])).content.decode()
        note = page.index("2 reservations, highlighted in yellow, have no MAC address")

        # Before the first panel, in a row that ends before the row of the two columns
        assert "DHCP Reservations" not in page[:note]
        assert '<div class="row' in page[note : page.index("DHCP Reservations")]

    def test_one_reservation_without_a_mac_address_is_not_called_several(self, admin_client, subnet, hosts):
        hosts.device("switch", "10.143.0.10/24", mac=None)

        page = admin_client.get(reverse(f"{APP}:subnet_reservations", args=[subnet.pk])).content.decode()

        assert "1 reservation, highlighted in yellow, has no MAC address" in page

    def test_there_is_no_note_when_every_reservation_has_a_mac_address(self, admin_client, subnet, hosts):
        hosts.device("switch", "10.143.0.10/24", mac="02:00:00:00:EE:03")

        page = admin_client.get(reverse(f"{APP}:subnet_reservations", args=[subnet.pk])).content.decode()

        assert "highlighted in yellow" not in page

    def test_the_subnets_reservations_read_the_profiles_once(self, admin_client, subnet, hosts):
        """The list and its Kea entries are two renders of the same reservations."""
        hosts.device("switch", "10.143.0.10/24")
        make_profile("access-switches", boot_file_name=TEMPLATE, **picking("switch"))
        url = reverse(f"{APP}:subnet_reservations", args=[subnet.pk])
        profiles = f'FROM "{ReservationProfile._meta.db_table}"'

        with CaptureQueriesContext(connection) as captured:
            admin_client.get(url)

        assert len([query for query in captured if profiles in query["sql"]]) == 1


# --- The REST API ---------------------------------------------------------------------------------


class TestAPI:
    def test_it_creates_a_profile(self, api_client, picked, client_class, boot_server):
        resp = api_client.post(
            reverse(f"{API}:reservationprofile-list"),
            {
                "name": "access-switches",
                "weight": 2000,
                **pks(picked),
                "next_server_address": boot_server.pk,
                "boot_file_name": TEMPLATE,
                "client_classes": [client_class.pk],
            },
            format="json",
        )

        assert resp.status_code == 201, resp.data
        profile = ReservationProfile.objects.get(name="access-switches")
        for picker, value in picked.items():
            assert list(getattr(profile, picker).all()) == [value], picker
            assert [item["id"] for item in resp.data[picker]] == [value.pk], picker
        assert resp.data["next_server_address"]["address"] == "192.0.2.10/24"
        assert [item["name"] for item in resp.data["client_classes"]] == [client_class.name]
        assert list(profile.client_classes.all()) == [client_class]

    def test_it_replaces_and_clears_a_picker(self, api_client, picked):
        profile = make_profile(**with_all(picked))
        other = DeviceRole.objects.create(name="Core Switch", slug="core-switch")
        url = reverse(f"{API}:reservationprofile-detail", args=[profile.pk])

        resp = api_client.patch(url, {"roles": [other.pk]}, format="json")
        assert resp.status_code == 200, resp.data
        assert list(profile.roles.all()) == [other]

        resp = api_client.patch(url, {"roles": []}, format="json")
        assert resp.status_code == 200, resp.data
        assert not profile.roles.exists()
        # What the request leaves out stays
        assert list(profile.sites.all()) == [picked["sites"]]

    def test_it_refuses_a_template_with_a_syntax_error(self, api_client):
        resp = api_client.post(
            reverse(f"{API}:reservationprofile-list"),
            {"name": "broken", "boot_file_name": "cfg/{{ mac"},
            format="json",
        )

        assert resp.status_code == 400
        assert "boot_file_name" in resp.data

    def test_it_refuses_both_next_servers(self, api_client, boot_server):
        resp = api_client.post(
            reverse(f"{API}:reservationprofile-list"),
            {"name": "both", "next_server_address": boot_server.pk, "next_server": "192.0.2.20"},
            format="json",
        )

        assert resp.status_code == 400
        assert "not both" in str(resp.data)

    @pytest.mark.parametrize(
        "picker, parameter",
        [
            ("manufacturers", "manufacturer_id"),
            ("device_types", "device_type_id"),
            ("roles", "role_id"),
            ("platforms", "platform_id"),
            ("sites", "site_id"),
            ("tenants", "tenant_id"),
            ("host_tags", "host_tag_id"),
        ],
    )
    def test_it_filters_by_a_picked_value(self, api_client, picked, picker, parameter):
        with_it = make_profile("with-it", **{picker: [picked[picker]]})
        make_profile("without-it")

        resp = api_client.get(reverse(f"{API}:reservationprofile-list"), {parameter: picked[picker].pk})

        assert [row["id"] for row in resp.data["results"]] == [with_it.pk]

    def test_it_filters_by_class_next_server_and_text(self, api_client, client_class, boot_server):
        with_class = make_profile("with-class", client_classes=[client_class])
        booting = make_profile("booting", next_server_address=boot_server, boot_file_name=TEMPLATE)
        url = reverse(f"{API}:reservationprofile-list")

        def found(**query):
            return [row["id"] for row in api_client.get(url, query).data["results"]]

        assert found(client_class_id=client_class.pk) == [with_class.pk]
        assert found(next_server_address_id=boot_server.pk) == [booting.pk]
        assert found(q="mac.format") == [booting.pk]
        assert found(q="with-cl") == [with_class.pk]

    def test_a_static_reservations_profiles_are_read_and_set(self, api_client, subnet):
        profile = make_profile("printers")
        reservation = static(subnet, "10.143.0.40/24", "02:00:00:00:EE:01")
        url = reverse(f"{API}:staticreservation-detail", args=[reservation.pk])

        assert api_client.get(url).data["profiles"] == []

        resp = api_client.patch(url, {"profiles": [profile.pk]}, format="json")

        assert resp.status_code == 200, resp.data
        assert [item["name"] for item in resp.data["profiles"]] == ["printers"]
        assert list(reservation.profiles.all()) == [profile]

    def test_static_reservations_are_filtered_by_profile(self, api_client, subnet):
        profile = make_profile("printers")
        attached = static(subnet, "10.143.0.40/24", "02:00:00:00:EE:01", profiles=[profile])
        static(subnet, "10.143.0.41/24", "02:00:00:00:EE:02")

        resp = api_client.get(reverse(f"{API}:staticreservation-list"), {"profile_id": profile.pk})

        assert [row["id"] for row in resp.data["results"]] == [attached.pk]

    def test_classes_are_filtered_by_profile(self, api_client, client_class, client_class_factory):
        client_class_factory("elsewhere")
        profile = make_profile(client_classes=[client_class])

        resp = api_client.get(reverse(f"{API}:clientclass-list"), {"reservation_profile_id": profile.pk})

        assert [row["id"] for row in resp.data["results"]] == [client_class.pk]


# --- GraphQL --------------------------------------------------------------------------------------


class TestGraphQL:
    def test_a_profile_gives_what_it_matches_and_gives(self, gql_client, picked, client_class, boot_server, subnet):
        profile = make_profile(
            "access-switches",
            weight=2000,
            client_classes=[client_class],
            next_server_address=boot_server,
            boot_file_name=TEMPLATE,
            **with_all(picked),
        )
        reservation = static(subnet, "10.143.0.40/24", "02:00:00:00:EE:01", profiles=[profile])

        data = _gql(
            gql_client,
            """
            {
              netbox_dhcp_kea_reservation_profile_list(filters: {name: {exact: "access-switches"}}) {
                name weight boot_file_name
                manufacturers { name } device_types { model } roles { name } platforms { name }
                sites { name } tenants { name } host_tags { name }
                next_server_address { address }
                client_classes { name }
                static_reservations { id }
              }
            }
            """,
        )

        assert data["netbox_dhcp_kea_reservation_profile_list"] == [
            {
                "name": "access-switches",
                "weight": 2000,
                "boot_file_name": TEMPLATE,
                "manufacturers": [{"name": "Example Switches"}],
                "device_types": [{"model": "EX-24"}],
                "roles": [{"name": "Access Switch"}],
                "platforms": [{"name": "Example OS"}],
                "sites": [{"name": "Example Site"}],
                "tenants": [{"name": "Example Tenant"}],
                "host_tags": [{"name": "Pilot"}],
                "next_server_address": {"address": "192.0.2.10/24"},
                "client_classes": [{"name": client_class.name}],
                "static_reservations": [{"id": str(reservation.pk)}],
            }
        ]

    def test_a_static_reservation_and_a_class_give_their_profiles(self, gql_client, subnet, client_class):
        profile = make_profile("printers", client_classes=[client_class])
        static(subnet, "10.143.0.40/24", "02:00:00:00:EE:01", profiles=[profile])

        data = _gql(
            gql_client,
            "{ netbox_dhcp_kea_static_reservation_list { profiles { name } }"
            " netbox_dhcp_kea_client_class_list { reservation_profiles { name } } }",
        )

        assert data["netbox_dhcp_kea_static_reservation_list"] == [{"profiles": [{"name": "printers"}]}]
        assert data["netbox_dhcp_kea_client_class_list"] == [{"reservation_profiles": [{"name": "printers"}]}]


# --- Import and export ----------------------------------------------------------------------------


class TestImport:
    def test_an_import_creates_a_profile_by_slugs_and_names(self, admin_client, picked, client_class, boot_server):
        header = ["name", "weight", *PICKERS, "next_server_address", "boot_file_name", "client_classes"]
        row = [
            "access-switches",
            "2000",
            *(picked[picker].slug for picker in PICKERS),
            "192.0.2.10/24",
            TEMPLATE,
            client_class.name,
        ]

        errors = import_csv(admin_client, ReservationProfile, f"{','.join(header)}\n{','.join(row)}\n")

        assert errors == []
        profile = ReservationProfile.objects.get(name="access-switches")
        assert profile.weight == 2000
        for picker, value in picked.items():
            assert list(getattr(profile, picker).all()) == [value], picker
        assert profile.next_server_address == boot_server
        assert profile.boot_file_name == TEMPLATE
        assert list(profile.client_classes.all()) == [client_class]

    def test_an_import_that_leaves_out_the_weight_gives_the_default(self, admin_client):
        errors = import_csv(admin_client, ReservationProfile, "name\nplain\n")

        assert errors == []
        assert ReservationProfile.objects.get(name="plain").weight == 1000

    def test_the_export_is_what_the_import_reads(self, admin_client, picked, client_class):
        other = DeviceRole.objects.create(name="Core Switch", slug="core-switch")
        make_profile(
            "access-switches",
            client_classes=[client_class],
            boot_file_name=TEMPLATE,
            **{**with_all(picked), "roles": [picked["roles"], other]},
        )

        header, row = rows(export(admin_client, ReservationProfile))
        exported = dict(zip(header, row, strict=True))

        assert exported["name"] == "access-switches"
        assert exported["manufacturers"] == "example-switches"
        assert exported["device_types"] == "ex-24"
        assert exported["roles"] == "access-switch,core-switch"
        assert exported["host_tags"] == "pilot"
        assert exported["boot_file_name"] == TEMPLATE
        assert exported["client_classes"] == client_class.name

    def test_an_import_refuses_a_slug_two_objects_have(self, admin_client, picked):
        """NetBox keeps a device type's slug unique within its manufacturer only: taking both would match too much."""
        other = Manufacturer.objects.create(name="Other Switches", slug="other-switches")
        DeviceType.objects.create(manufacturer=other, model="EX-24", slug="ex-24")

        errors = import_csv(admin_client, ReservationProfile, "name,device_types\naccess-switches,ex-24\n")

        assert "ex-24" in " ".join(errors)
        assert not ReservationProfile.objects.exists()

    def test_an_import_refuses_a_template_with_a_syntax_error(self, admin_client):
        errors = import_csv(admin_client, ReservationProfile, 'name,boot_file_name\nbroken,"cfg/{{ mac"\n')

        assert errors
        assert not ReservationProfile.objects.exists()

    def test_a_static_reservation_import_attaches_profiles_and_the_export_has_them(self, admin_client, subnet):
        make_profile("printers")
        make_profile("label-printers")
        reservation = static(subnet, "10.143.0.40/24", "02:00:00:00:EE:01")

        errors = import_csv(
            admin_client, StaticReservation, f'id,profiles\n{reservation.pk},"printers,label-printers"\n'
        )

        assert errors == []
        assert {profile.name for profile in reservation.profiles.all()} == {"printers", "label-printers"}
        header, row = rows(export(admin_client, StaticReservation))
        assert row[header.index("profiles")] == "label-printers,printers"


# --- Deleting what a profile picks ----------------------------------------------------------------


class TestPickedObjects:
    """Without its tag, a profile of a device type and a tag would match every device of the type."""

    @pytest.mark.parametrize("picker", PICKERS)
    def test_an_object_a_profile_picks_cannot_be_deleted(self, picked, picker):
        value = picked[picker]
        profile = make_profile("pilot", **{picker: [value]})
        if picker == "manufacturers":
            # NetBox keeps a manufacturer that has device types, whoever picks it
            picked["device_types"].delete()

        with pytest.raises(ProtectedError) as refused:
            value.delete()

        assert set(refused.value.protected_objects) == {profile}
        assert list(getattr(profile, picker).all()) == [value]

    @pytest.mark.parametrize("picker", PICKERS)
    def test_it_can_be_deleted_once_no_profile_picks_it(self, picked, picker):
        value = picked[picker]
        profile = make_profile("pilot", **{picker: [value]})
        getattr(profile, picker).clear()
        if picker == "manufacturers":
            # NetBox keeps a manufacturer that has device types
            picked["device_types"].delete()

        value.delete()

        assert not type(value).objects.filter(pk=value.pk).exists()

    def test_a_role_cannot_be_deleted_with_a_picked_role_under_it(self, picked):
        parent = DeviceRole.objects.create(name="Switch", slug="switch")
        child = picked["roles"]
        child.parent = parent
        child.save()
        make_profile("pilot", roles=[child])

        with pytest.raises(ProtectedError):
            parent.delete()

        assert DeviceRole.objects.filter(pk=child.pk).exists()

    def test_the_delete_page_of_a_picked_tag_names_the_profile(self, admin_client, picked):
        tag = picked["host_tags"]
        profile = make_profile("pilot", host_tags=[tag])

        response = admin_client.post(reverse("extras:tag_delete", args=[tag.pk]), {"confirm": True}, follow=True)

        assert Tag.objects.filter(pk=tag.pk).exists()
        assert profile.get_absolute_url() in response.content.decode()

    def test_the_api_refuses_to_delete_a_picked_tag(self, api_client, picked):
        tag = picked["host_tags"]
        make_profile("pilot", host_tags=[tag])

        response = api_client.delete(reverse("extras-api:tag-detail", args=[tag.pk]))

        assert response.status_code == 409
        assert Tag.objects.filter(pk=tag.pk).exists()
