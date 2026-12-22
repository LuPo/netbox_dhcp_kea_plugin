"""Reservation profiles: boot fields and client classes for the reservations of the hosts they match (#142).

A Kea reservation takes next-server, server-hostname, boot-file-name and
client-classes next to its address. A dhcpd host declaration that sets a filename
per host, such as a switch that fetches a configuration file named after its MAC
address, maps to a profile: it picks hosts as a config context does, and its boot
file name is a template rendered for each reservation.

The tests render real objects: subnets on prefixes, and devices and virtual
machines whose primary address gives each a reservation.
"""

import pytest
from dcim.models import Device, DeviceRole, DeviceType, Interface, MACAddress, Manufacturer, Platform, Site
from django.db import connection
from django.test.utils import CaptureQueriesContext
from extras.models import Tag
from ipam.models import VRF, IPAddress, Prefix
from tenancy.models import Tenant
from virtualization.models import Cluster, VirtualMachine, VMInterface

from netbox_dhcp_kea_plugin.models import (
    ClientClass,
    DHCPServer,
    OptionData,
    ReservationProfile,
    StaticReservation,
    Subnet,
)
from netbox_dhcp_kea_plugin.models.reservation_profiles import HostSandbox
from netbox_dhcp_kea_plugin.models.subnets import load_reservation_profiles
from tests.kea import dhcp4_refusal
from tests.test_kea_refused_values import errors_of

pytestmark = pytest.mark.django_db

PICKERS = ("manufacturers", "device_types", "roles", "platforms", "sites", "tenants", "host_tags")
PROFILE_KEYS = {"next-server", "server-hostname", "boot-file-name", "client-classes"}


@pytest.fixture
def subnet(subnet_factory, prefix_factory):
    return subnet_factory(prefix=prefix_factory("10.142.0.0/24"))


def make_profile(name="profile", client_classes=(), **fields):
    """A profile, its pickers and classes given as lists."""
    picked = {picker: fields.pop(picker) for picker in PICKERS if picker in fields}
    profile = ReservationProfile.objects.create(name=name, **fields)
    for picker, values in picked.items():
        getattr(profile, picker).set(values)
    profile.client_classes.set(client_classes)
    return profile


def reservations(subnet):
    """The subnet's reservations by hostname, as a fresh render gives them."""
    return {entry["hostname"]: entry for entry in Subnet.objects.get(pk=subnet.pk).get_kea_reservations()}


def dhcp4(subnet, problems=None):
    """The configuration of the subnet's server, as a fresh render gives it."""
    return DHCPServer.objects.get(pk=subnet.server_id).to_kea_dict(problems)["Dhcp4"]


def profile_problems(subnet):
    """The problems a render of the subnet's server finds with reservation profiles."""
    problems = []
    dhcp4(subnet, problems)
    return [problem for problem in problems if isinstance(problem.obj, ReservationProfile)]


def static(subnet, address, mac, profiles=(), hostname=""):
    """A static reservation of the subnet, for an address there already or a new one."""
    ip = IPAddress.objects.filter(address=address).first() or IPAddress.objects.create(address=address)
    reservation = StaticReservation.objects.create(
        subnet=subnet, ip_address=ip, mac_address=MACAddress.objects.create(mac_address=mac), hostname=hostname
    )
    reservation.profiles.set(profiles)
    return reservation


def queries(func):
    with CaptureQueriesContext(connection) as captured:
        result = func()
    return result, len(captured)


def device(name):
    return Device.objects.get(name=name)


def picking(*names):
    """Pickers that match the devices and virtual machines of these names: a tag they all get."""
    tag, _created = Tag.objects.get_or_create(name="profiled", slug="profiled")
    for host in (*Device.objects.filter(name__in=names), *VirtualMachine.objects.filter(name__in=names)):
        host.tags.add(tag)
    return {"host_tags": [tag]}


# --- Which hosts a profile matches ----------------------------------------------------------------


def test_a_profile_gives_the_reservations_of_its_hosts_its_boot_fields(subnet, hosts):
    hosts.device("switch", "10.142.0.10/24")
    hosts.vm("vm", "10.142.0.11/24")
    make_profile(
        next_server="192.0.2.20",
        server_hostname="boot.example.com",
        boot_file_name="pxelinux.0",
        **picking("switch", "vm"),
    )

    rendered = reservations(subnet)

    for name in ("switch", "vm"):
        assert rendered[name]["next-server"] == "192.0.2.20"
        assert rendered[name]["server-hostname"] == "boot.example.com"
        assert rendered[name]["boot-file-name"] == "pxelinux.0"


def test_a_profile_that_picks_nothing_matches_no_host(subnet, hosts):
    """It is for the static reservations it is attached to: matching every host would be a trap."""
    hosts.device("switch", "10.142.0.10/24")
    hosts.vm("vm", "10.142.0.11/24")
    make_profile(boot_file_name="pxelinux.0")

    rendered = reservations(subnet)

    assert not PROFILE_KEYS & set(rendered["switch"])
    assert not PROFILE_KEYS & set(rendered["vm"])


def other_manufacturer(host):
    manufacturer = Manufacturer.objects.create(name="other-maker", slug="other-maker")
    host.device_type = DeviceType.objects.create(manufacturer=manufacturer, model="other-made", slug="other-made")
    return manufacturer


def other_device_type(host):
    host.device_type = DeviceType.objects.create(
        manufacturer=host.device_type.manufacturer, model="other-model", slug="other-model"
    )
    return host.device_type


def other_role(host):
    host.role = DeviceRole.objects.create(name="other-role", slug="other-role")
    return host.role


def other_platform(host):
    host.platform = Platform.objects.create(name="other-platform", slug="other-platform")
    return host.platform


def other_site(host):
    host.site = Site.objects.create(name="other-site", slug="other-site")
    return host.site


def other_tenant(host):
    host.tenant = Tenant.objects.create(name="other-tenant", slug="other-tenant")
    return host.tenant


def tagged(host):
    tag = Tag.objects.create(name="picked", slug="picked")
    host.tags.add(tag)
    return tag


@pytest.mark.parametrize(
    ("picker", "pick"),
    [
        ("manufacturers", other_manufacturer),
        ("device_types", other_device_type),
        ("roles", other_role),
        ("platforms", other_platform),
        ("sites", other_site),
        ("tenants", other_tenant),
        ("host_tags", tagged),
    ],
)
def test_a_profile_matches_the_devices_that_have_a_picked_value(subnet, hosts, picker, pick):
    hosts.device("picked", "10.142.0.10/24")
    hosts.device("other", "10.142.0.11/24")
    host = device("picked")
    value = pick(host)
    host.save()
    make_profile(boot_file_name="pxelinux.0", **{picker: [value]})

    rendered = reservations(subnet)

    assert rendered["picked"]["boot-file-name"] == "pxelinux.0"
    assert not PROFILE_KEYS & set(rendered["other"])


def test_a_host_matches_when_it_has_any_value_of_a_picker(subnet, hosts):
    hosts.device("first", "10.142.0.10/24")
    hosts.device("second", "10.142.0.11/24")
    second = device("second")
    other = other_device_type(second)
    second.save()
    make_profile(boot_file_name="pxelinux.0", device_types=[device("first").device_type, other])

    rendered = reservations(subnet)

    assert rendered["first"]["boot-file-name"] == "pxelinux.0"
    assert rendered["second"]["boot-file-name"] == "pxelinux.0"


def test_a_host_must_match_every_picker_that_has_values(subnet, hosts):
    hosts.device("role-only", "10.142.0.10/24")
    hosts.device("role-and-tag", "10.142.0.11/24")
    tag = tagged(device("role-and-tag"))
    make_profile(boot_file_name="pxelinux.0", roles=[device("role-only").role], host_tags=[tag])

    rendered = reservations(subnet)

    assert rendered["role-and-tag"]["boot-file-name"] == "pxelinux.0"
    assert not PROFILE_KEYS & set(rendered["role-only"])


def test_a_profile_with_device_types_matches_no_virtual_machine(subnet, hosts):
    hosts.device("switch", "10.142.0.10/24")
    hosts.vm("vm", "10.142.0.11/24")
    make_profile(boot_file_name="pxelinux.0", device_types=[device("switch").device_type])

    rendered = reservations(subnet)

    assert rendered["switch"]["boot-file-name"] == "pxelinux.0"
    assert not PROFILE_KEYS & set(rendered["vm"])


def test_a_virtual_machine_matches_by_its_role(subnet, hosts):
    hosts.vm("vm", "10.142.0.10/24")
    hosts.vm("other-vm", "10.142.0.11/24")
    role = DeviceRole.objects.create(name="vm-role", slug="vm-role")
    VirtualMachine.objects.filter(name="vm").update(role=role)
    make_profile(boot_file_name="pxelinux.0", roles=[role])

    rendered = reservations(subnet)

    assert rendered["vm"]["boot-file-name"] == "pxelinux.0"
    assert not PROFILE_KEYS & set(rendered["other-vm"])


@pytest.mark.parametrize(
    ("picker", "attribute", "model"),
    [("roles", "role", DeviceRole), ("platforms", "platform", Platform)],
)
def test_a_picked_role_or_platform_matches_the_hosts_of_those_under_it(subnet, hosts, picker, attribute, model):
    """As a config context is assigned, and as NetBox's device list filters by a role."""
    hosts.device("under", "10.142.0.10/24")
    hosts.device("other", "10.142.0.11/24")
    parent = model.objects.create(name="parent", slug="parent")
    child = model.objects.create(name="child", slug="child", parent=parent)
    Device.objects.filter(name="under").update(**{attribute: child})
    make_profile(boot_file_name="pxelinux.0", **{picker: [parent]})

    rendered = reservations(subnet)

    assert rendered["under"]["boot-file-name"] == "pxelinux.0"
    assert not PROFILE_KEYS & set(rendered["other"])


def test_a_picked_child_role_does_not_match_the_hosts_of_its_parent(subnet, hosts):
    hosts.device("above", "10.142.0.10/24")
    parent = DeviceRole.objects.create(name="parent", slug="parent")
    child = DeviceRole.objects.create(name="child", slug="child", parent=parent)
    Device.objects.filter(name="above").update(role=parent)
    make_profile(boot_file_name="pxelinux.0", roles=[child])

    assert not PROFILE_KEYS & set(reservations(subnet)["above"])


# --- The boot file name, a template ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("template", "name"),
    [
        # As dhcpd's host declarations name a switch's configuration file
        ("cfg/{{ mac.format() }}.cfg", "cfg/02-00-00-00-AA-01.cfg"),
        ("{{ mac }}", "02:00:00:00:AA:01"),
        ("{{ mac | lower }}", "02:00:00:00:aa:01"),
        ("{{ hostname }}.cfg", "switch.cfg"),
        ("{{ device.name }}/{{ interface.name }}", "switch/eth0/1"),
        ("{{ ip.address.ip }}.cfg", "10.142.0.10.cfg"),
    ],
)
def test_the_boot_file_name_is_rendered_for_the_reservation(subnet, hosts, template, name):
    hosts.device("switch", "10.142.0.10/24", mac="02:00:00:00:AA:01")
    make_profile(boot_file_name=template, **picking("switch"))

    assert reservations(subnet)["switch"]["boot-file-name"] == name


def test_a_virtual_machine_is_the_templates_virtual_machine(subnet, hosts):
    hosts.vm("vm", "10.142.0.10/24")
    make_profile(boot_file_name="{{ virtual_machine.name }}.cfg", **picking("vm"))

    assert reservations(subnet)["vm"]["boot-file-name"] == "vm.cfg"


def test_primary_mac_is_the_mac_of_the_primary_address_on_an_out_of_band_reservation(subnet, hosts):
    """dhcpd named the file after the device's primary MAC address, whichever interface asked."""
    hosts.device("switch", "10.142.0.10/24", mac="02:00:00:00:AA:01")
    switch = device("switch")
    management = Interface.objects.create(device=switch, name="mgmt0", type="1000base-t")
    management.primary_mac_address = MACAddress.objects.create(
        mac_address="02:00:00:00:BB:02", assigned_object=management
    )
    management.save()
    switch.oob_ip = IPAddress.objects.create(address="10.142.0.20/24", assigned_object=management)
    switch.save()
    make_profile(boot_file_name="{{ primary_mac.format() }}/{{ mac.format() }}", **picking("switch"))

    rendered = reservations(subnet)

    assert rendered["switch"]["boot-file-name"] == "02-00-00-00-AA-01/02-00-00-00-AA-01"
    assert rendered["switch_mgmt0"]["boot-file-name"] == "02-00-00-00-AA-01/02-00-00-00-BB-02"


def test_a_template_that_renders_nothing_gives_no_boot_file_name(subnet, hosts):
    hosts.device("switch", "10.142.0.10/24")
    hosts.vm("vm", "10.142.0.11/24")
    make_profile(boot_file_name="{% if device %}pxelinux.0{% endif %}", **picking("switch", "vm"))

    rendered = reservations(subnet)

    assert rendered["switch"]["boot-file-name"] == "pxelinux.0"
    assert "boot-file-name" not in rendered["vm"]


def test_a_template_that_fails_gives_no_boot_file_name_and_one_problem(subnet, hosts):
    hosts.device("switch", "10.142.0.10/24")
    hosts.device("second", "10.142.0.11/24")
    profile = make_profile(
        boot_file_name="{{ serial_number }}.cfg", next_server="192.0.2.20", **picking("switch", "second")
    )

    rendered = reservations(subnet)
    problems = profile_problems(subnet)

    assert "boot-file-name" not in rendered["switch"]
    # What else the profile gives is still there
    assert rendered["switch"]["next-server"] == "192.0.2.20"
    # One for the profile, not one for each of its hosts
    assert [problem.obj for problem in problems] == [profile]
    assert problems[0].severity == "warning"
    assert "2 reservations" in problems[0].message
    assert "serial_number" in problems[0].message


def test_a_boot_file_name_over_127_bytes_is_left_out_with_a_problem(subnet, hosts):
    """The file field of a DHCP packet holds 128 bytes with its closing zero, and Kea refuses a longer name."""
    hosts.device("switch", "10.142.0.10/24")
    profile = make_profile(boot_file_name="{{ 'x' * 128 }}", **picking("switch"))

    rendered = reservations(subnet)
    problems = profile_problems(subnet)

    assert "boot-file-name" not in rendered["switch"]
    assert [problem.obj for problem in problems] == [profile]
    assert "127" in problems[0].message


def test_a_boot_file_name_of_127_bytes_is_rendered(subnet, hosts):
    hosts.device("switch", "10.142.0.10/24")
    make_profile(boot_file_name="{{ 'x' * 127 }}", **picking("switch"))

    assert reservations(subnet)["switch"]["boot-file-name"] == "x" * 127
    assert profile_problems(subnet) == []


def test_a_template_with_a_syntax_error_cannot_be_saved():
    profile = ReservationProfile(name="broken", boot_file_name="cfg/{{ mac.format() }.cfg")

    assert errors_of(profile, "boot_file_name")


def test_a_template_kea_could_not_hold_as_text_can_be_saved():
    """The template is longer than the name it renders: the 127 bytes are the name's."""
    profile = ReservationProfile(name="long", boot_file_name="{# " + "x" * 200 + " #}{{ mac }}")

    assert errors_of(profile, "boot_file_name") == []


def test_a_profile_takes_its_next_server_from_ipam_or_typed_not_both():
    profile = ReservationProfile(
        name="both", next_server="192.0.2.20", next_server_address=IPAddress.objects.create(address="192.0.2.10/24")
    )

    assert errors_of(profile, "next_server")


# --- Several profiles on one host -----------------------------------------------------------------


def test_the_higher_weight_wins_where_two_profiles_set_the_same(subnet, hosts):
    hosts.device("switch", "10.142.0.10/24")
    make_profile(
        "low",
        weight=1000,
        boot_file_name="low.cfg",
        next_server="192.0.2.1",
        server_hostname="low.example.com",
        **picking("switch"),
    )
    make_profile("high", weight=2000, boot_file_name="high.cfg", next_server="192.0.2.2", **picking("switch"))

    rendered = reservations(subnet)["switch"]

    assert rendered["boot-file-name"] == "high.cfg"
    assert rendered["next-server"] == "192.0.2.2"
    # The lower one still gives what the higher one leaves unset
    assert rendered["server-hostname"] == "low.example.com"


def test_a_reservation_names_the_classes_of_its_profiles_highest_weight_first(subnet, hosts, client_class_factory):
    """Kea sends an option from the first class that sets it, so the higher profile's class overrides."""
    hosts.device("switch", "10.142.0.10/24")
    family, pilot, shared = (client_class_factory(name) for name in ("firmware", "a-pilot-firmware", "shared"))
    make_profile("family", weight=2000, client_classes=[family, shared], **picking("switch"))
    make_profile("pilot", weight=3000, client_classes=[pilot, shared], **picking("switch"))
    make_profile("base", weight=1000, client_classes=[family], **picking("switch"))

    assert reservations(subnet)["switch"]["client-classes"] == ["a-pilot-firmware", "shared", "firmware"]


# --- The server's configuration -------------------------------------------------------------------


def test_a_server_defines_the_classes_its_reservations_name(subnet, hosts, client_class_factory):
    """Without the definition Kea knows no option for the class the reservation names."""
    hosts.device("switch", "10.142.0.10/24")
    firmware = client_class_factory("firmware")
    make_profile(client_classes=[firmware], **picking("switch"))

    config = dhcp4(subnet)

    assert firmware.servers.count() == 0
    assert [entry["name"] for entry in config["client-classes"]] == ["firmware"]
    assert config["subnet4"][0]["reservations"][0]["client-classes"] == ["firmware"]


def test_a_server_leaves_out_the_classes_of_a_profile_none_of_its_reservations_has(subnet, hosts, client_class_factory):
    hosts.device("switch", "10.142.0.10/24")
    make_profile(
        client_classes=[client_class_factory("elsewhere")], roles=[DeviceRole.objects.create(name="r", slug="r")]
    )

    assert "client-classes" not in dhcp4(subnet)


def test_a_class_named_by_a_reservation_brings_its_option_definitions(
    subnet, hosts, client_class_factory, option_definition
):
    """A firmware path in option 125: Kea refuses a sub-option it has no definition for."""
    hosts.device("switch", "10.142.0.10/24")
    firmware = client_class_factory("firmware")
    firmware.option_data.add(
        OptionData.objects.create(
            distinctive_name="firmware-path",
            definition=option_definition,
            option_space="dhcp4",
            vendor_option_space=option_definition.vendor_option_space,
            delivery_type="vivso",
            data="/fw/image-1.2.bin",
        )
    )
    make_profile(client_classes=[firmware], **picking("switch"))

    config = dhcp4(subnet)

    assert {"name": "test-option", "code": 1, "type": "string", "space": "vendor-12345"} in config["option-def"]
    class_options = config["client-classes"][0]["option-data"]
    assert {"name": "vivso-suboptions", "data": "12345"} in class_options
    assert [option["data"] for option in class_options if option.get("space") == "vendor-12345"] == [
        "/fw/image-1.2.bin"
    ]


@pytest.mark.kea
@pytest.mark.parametrize("reservations_global", [False, True])
def test_kea_accepts_reservations_with_what_a_profile_gives(
    subnet, hosts, option_definition, tmp_path, reservations_global
):
    """The boot fields, and a class without a test that carries an option 125 sub-option."""
    hosts.device("switch", "10.142.0.10/24", mac="02:00:00:00:AA:01")
    Subnet.objects.filter(pk=subnet.pk).update(reservations_global=reservations_global)
    firmware = ClientClass.objects.create(name="firmware", test_expression="")
    firmware.option_data.add(
        OptionData.objects.create(
            distinctive_name="firmware-path",
            definition=option_definition,
            option_space="dhcp4",
            vendor_option_space=option_definition.vendor_option_space,
            delivery_type="vivso",
            data="/fw/image-1.2.bin",
        )
    )
    make_profile(
        next_server="192.0.2.20",
        server_hostname="boot.example.com",
        boot_file_name="cfg/{{ mac.format() }}.cfg",
        client_classes=[firmware],
        **picking("switch"),
    )

    config = DHCPServer.objects.get(pk=subnet.server_id).to_kea_dict()
    reserved = config["Dhcp4"]["reservations"] if reservations_global else config["Dhcp4"]["subnet4"][0]["reservations"]
    failure = dhcp4_refusal(config, tmp_path, "profiled-reservation-dhcp4.json")

    assert reserved[0]["client-classes"] == ["firmware"]
    assert reserved[0]["boot-file-name"] == "cfg/02-00-00-00-AA-01.cfg"
    assert failure is None, failure


def test_global_reservations_keep_what_their_profiles_give(subnet, hosts, client_class_factory):
    hosts.device("switch", "10.142.0.10/24")
    Subnet.objects.filter(pk=subnet.pk).update(reservations_global=True)
    make_profile(boot_file_name="pxelinux.0", client_classes=[client_class_factory("firmware")], **picking("switch"))

    (reservation,) = dhcp4(subnet)["reservations"]

    assert reservation["boot-file-name"] == "pxelinux.0"
    assert reservation["client-classes"] == ["firmware"]


# --- Static reservations --------------------------------------------------------------------------


def test_a_static_reservation_gets_the_profiles_attached_to_it(subnet):
    """A host NetBox has no device for, such as a printer, matches no picker."""
    printers = make_profile("printers", boot_file_name="{{ hostname }}/{{ mac.format() }}", next_server="192.0.2.20")
    static(subnet, "10.142.0.50/24", "02:00:00:00:CC:03", profiles=[printers], hostname="printer")

    rendered = reservations(subnet)["printer"]

    assert rendered["boot-file-name"] == "printer/02-00-00-00-CC-03"
    assert rendered["next-server"] == "192.0.2.20"


def test_a_static_reservation_without_profiles_gets_nothing(subnet):
    make_profile("printers", boot_file_name="pxelinux.0")
    static(subnet, "10.142.0.50/24", "02:00:00:00:CC:03", hostname="printer")

    assert not PROFILE_KEYS & set(reservations(subnet)["printer"])


def test_a_static_reservation_on_a_hosts_address_gets_the_hosts_profiles_too(subnet, hosts):
    """The address is on an interface without a MAC address, and the static reservation only gives it one."""
    hosts.device("server", "10.142.0.10/24", mac=None)
    make_profile(
        "pxe", weight=1000, boot_file_name="{{ device.name }}.pxe", next_server="192.0.2.1", **picking("server")
    )
    attached = make_profile("attached", weight=2000, next_server="192.0.2.2")
    static(subnet, "10.142.0.10/24", "02:00:00:00:DD:04", profiles=[attached], hostname="server")

    rendered = reservations(subnet)["server"]

    assert rendered["hw-address"] == "02:00:00:00:dd:04"
    assert rendered["boot-file-name"] == "server.pxe"
    assert rendered["next-server"] == "192.0.2.2"


# --- What a render costs --------------------------------------------------------------------------


def test_profiles_take_the_same_queries_for_more_hosts(subnet, hosts, client_class_factory):
    profile = make_profile(
        boot_file_name="{{ primary_mac.format() }}.cfg", client_classes=[client_class_factory("firmware")]
    )
    for index in range(2):
        hosts.device(f"dev-{index}", f"10.142.0.{10 + index}/24")
        static(subnet, f"10.142.0.{100 + index}/24", f"02:00:00:00:EE:{index:02x}", profiles=[profile])
    picking("dev-0", "dev-1")
    profile.host_tags.set(picking()["host_tags"])
    few_reservations, few = queries(lambda: Subnet.objects.get(pk=subnet.pk).get_kea_reservations())

    for index in range(2, 8):
        hosts.device(f"dev-{index}", f"10.142.0.{10 + index}/24", oob=index % 2 == 0)
        static(subnet, f"10.142.0.{100 + index}/24", f"02:00:00:00:EE:{index:02x}", profiles=[profile])
    picking(*(f"dev-{index}" for index in range(8)))
    many_reservations, many = queries(lambda: Subnet.objects.get(pk=subnet.pk).get_kea_reservations())

    assert len(few_reservations) == 4
    assert len(many_reservations) == 16
    assert all("boot-file-name" in reservation for reservation in many_reservations)
    assert many == few


def test_profiles_cost_a_server_render_the_same_queries_however_many_subnets_it_has(
    dhcp_server, subnet_factory, prefix_factory, hosts
):
    def subnet_with_a_host(third):
        subnet_factory(server=dhcp_server, prefix=prefix_factory(f"10.143.{third}.0/24"))
        hosts.device(f"dev-{third}", f"10.143.{third}.10/24")
        return f"dev-{third}"

    def render():
        return queries(lambda: DHCPServer.objects.get(pk=dhcp_server.pk).to_kea_dict())

    def boot_files(config):
        return [subnet["reservations"][0].get("boot-file-name") for subnet in config["Dhcp4"]["subnet4"]]

    names = [subnet_with_a_host(third) for third in range(2)]
    _config, few_without = render()
    profile = make_profile(boot_file_name="{{ mac.format() }}.cfg", **picking(*names))
    few_config, few_with = render()

    names += [subnet_with_a_host(third) for third in range(2, 6)]
    picking(*names)
    many_config, many_with = render()
    profile.delete()
    _config, many_without = render()

    assert len(boot_files(few_config)) == 2
    assert len(boot_files(many_config)) == 6
    assert all(boot_files(many_config))
    assert many_with - many_without == few_with - few_without


def following_a_relation(subnet, hosts, template, add_host, addresses):
    """Renders of two and of eight hosts with this template: their reservations and query counts."""
    tenant = Tenant.objects.create(name="owner", slug="owner")
    profile = make_profile(boot_file_name=template)

    def render_with(first, last):
        for index in range(first, last):
            add_host(f"host-{index}", f"{addresses}.{10 + index}/24")
        IPAddress.objects.update(tenant=tenant)
        profile.host_tags.set(picking(*(f"host-{index}" for index in range(last)))["host_tags"])
        # Once before counting, for what a first render alone looks up
        Subnet.objects.get(pk=subnet.pk).get_kea_reservations()
        return queries(lambda: Subnet.objects.get(pk=subnet.pk).get_kea_reservations())

    return render_with(0, 2), render_with(2, 8)


@pytest.mark.parametrize(
    ("template", "name"),
    [
        ("{{ device.site.slug }}", "host-site"),
        ("{{ device.device_type.manufacturer.slug }}", "host-maker"),
        ("{{ interface.device.role.slug }}", "host-role"),
        ("{{ ip.tenant.slug }}", "owner"),
        # Two templates' worth in one: each relation is loaded once
        ("{{ device.site.slug }}-{{ device.device_type.model }}", "host-site-host-model"),
    ],
)
def test_a_template_that_follows_a_relation_takes_the_same_queries_for_more_devices(subnet, hosts, template, name):
    """What a template follows to is loaded for all its reservations at once, not for each."""
    (_few_reservations, few), (many_reservations, many) = following_a_relation(
        subnet, hosts, template, hosts.device, "10.142.0"
    )

    assert [reservation.get("boot-file-name") for reservation in many_reservations] == [name] * 8
    assert many == few


@pytest.mark.parametrize(
    "template", ["{{ virtual_machine.cluster.name }}", "{{ interface.virtual_machine.cluster.type.slug }}"]
)
def test_a_template_that_follows_a_relation_takes_the_same_queries_for_more_virtual_machines(subnet, hosts, template):
    (_few_reservations, few), (many_reservations, many) = following_a_relation(
        subnet, hosts, template, hosts.vm, "10.142.0"
    )

    assert len(many_reservations) == 8
    assert all(reservation.get("boot-file-name") for reservation in many_reservations)
    assert many == few


def test_a_template_follows_a_relation_of_devices_and_virtual_machines_alike(subnet, hosts):
    """One template for both kinds of host: each kind has its own relations."""
    hosts.device("switch", "10.142.0.10/24")
    hosts.vm("vm", "10.142.0.11/24")
    make_profile(
        boot_file_name="{{ device.site.slug if device else virtual_machine.cluster.name }}",
        **picking("switch", "vm"),
    )

    rendered = reservations(subnet)

    assert rendered["switch"]["boot-file-name"] == "host-site"
    assert rendered["vm"]["boot-file-name"] == "host-cluster"
    assert profile_problems(subnet) == []


@pytest.mark.parametrize(
    ("template", "name"),
    [
        # A foreign key's column is a number, with nothing to load
        ("{{ device.site_id is number }}", "True"),
        # What an address is assigned to is no foreign key: an interface of either kind
        ("{{ ip.assigned_object.name }}", "eth0/1"),
        # A method of the host
        ("{{ device.get_config_context() | length }}", "0"),
    ],
)
def test_a_template_reads_what_is_no_relation_to_load(subnet, hosts, template, name):
    hosts.device("switch", "10.142.0.10/24")
    make_profile(boot_file_name=template, **picking("switch"))

    assert reservations(subnet)["switch"]["boot-file-name"] == name


def test_a_stored_template_with_a_syntax_error_is_a_problem_and_the_render_goes_on(subnet, hosts):
    """One written past the form, which refuses it."""
    hosts.device("switch", "10.142.0.10/24")
    profile = make_profile(boot_file_name="cfg/{{ mac", **picking("switch"))

    rendered = reservations(subnet)

    assert "boot-file-name" not in rendered["switch"]
    assert [problem.obj for problem in profile_problems(subnet)] == [profile]


def test_a_server_render_builds_the_reservations_of_a_subnet_once(
    dhcp_server, subnet_factory, prefix_factory, hosts, monkeypatch
):
    """The profiles are matched against the reservations that the render then takes."""
    subnets = [subnet_factory(server=dhcp_server, prefix=prefix_factory(f"10.143.{third}.0/24")) for third in range(2)]
    for third in range(2):
        hosts.device(f"dev-{third}", f"10.143.{third}.10/24")
    make_profile(boot_file_name="{{ hostname }}.cfg", **picking("dev-0", "dev-1"))
    built = []
    plain_reservations = Subnet.plain_reservations

    def counted(subnet):
        built.append(subnet.pk)
        return plain_reservations(subnet)

    monkeypatch.setattr(Subnet, "plain_reservations", counted)

    config = DHCPServer.objects.get(pk=dhcp_server.pk).to_kea_dict()["Dhcp4"]

    names = [subnet["reservations"][0]["boot-file-name"] for subnet in config["subnet4"]]
    assert names == ["dev-0.cfg", "dev-1.cfg"]
    assert sorted(built) == sorted(subnet.pk for subnet in subnets)


def test_reservations_asked_for_again_are_built_again(subnet, hosts):
    """What the profiles were matched against is handed out once: the next caller gets its own."""
    hosts.device("switch", "10.142.0.10/24")
    make_profile(boot_file_name="{{ hostname }}.cfg", **picking("switch"))
    loaded = Subnet.objects.get(pk=subnet.pk)
    load_reservation_profiles([loaded])

    [(first, _first_metadata)] = loaded.get_reservations()
    first["boot-file-name"] = "changed by its caller"
    [(second, second_metadata)] = loaded.get_reservations()

    assert second is not first
    assert second["boot-file-name"] == "switch.cfg"
    assert [profile.name for profile in second_metadata["profiles"]] == ["profile"]


def test_a_template_has_the_filters_netbox_gives_its_own_templates(subnet, hosts, settings, monkeypatch):
    """NetBox's, those plugins register, and those of the configuration, which win over a plugin's."""
    import utilities.jinja2
    from netbox.registry import registry

    hosts.device("switch", "10.142.0.10/24")
    monkeypatch.setitem(registry["plugins"], "jinja_filters", {"shout": str.upper, "ending": lambda text: "plugin"})
    settings.JINJA_FILTERS = {"ending": lambda text: text[-2:]}
    # The table is put together from what NetBox has public: a private function of its can go
    monkeypatch.delattr(utilities.jinja2, "_jinja2_filters")
    make_profile(
        boot_file_name="{{ hostname | shout }}-{{ hostname | ending }}-{{ 'NO_SUCH_VARIABLE' | env }}",
        **picking("switch"),
    )

    rendered = reservations(subnet)

    assert rendered["switch"]["boot-file-name"] == "SWITCH-ch-None"


# --- What a template may reach --------------------------------------------------------------------


@pytest.mark.parametrize(
    "template",
    [
        "{{ device.interfaces.count() }}",
        "{{ device.interfaces.all() | length }}",
        "{% for row in device.interfaces.raw('select id from dcim_interface') %}{{ row.id }}{% endfor %}",
        "{{ (device.interfaces | attr('count'))() }}",
        # A queryset that a method of the host returns
        "{{ ip.get_duplicates().count() }}",
        # Nothing of one is read either, called or not
        "{{ ip.get_duplicates().ordered }}",
        # A manager is not even had
        "{{ device.interfaces }}",
        # The tags of a host are a manager too
        "{{ device.tags.names() | join('-') }}",
    ],
)
def test_a_template_cannot_use_a_manager_or_a_queryset(subnet, hosts, template):
    """They run any query, raw SQL included: a template reads its host, and what the host points at."""
    hosts.device("switch", "10.142.0.10/24")
    profile = make_profile(boot_file_name=template, **picking("switch"))

    rendered = reservations(subnet)

    assert "boot-file-name" not in rendered["switch"]
    assert [problem.obj for problem in profile_problems(subnet)] == [profile]


def test_the_problem_of_a_refused_template_reads_as_one_sentence(subnet, hosts):
    hosts.device("switch", "10.142.0.10/24")
    make_profile(boot_file_name="{{ device.interfaces }}", **picking("switch"))

    [problem] = profile_problems(subnet)

    assert "access to attribute 'interfaces' of 'Device' object is unsafe. They get no" in problem.message


def test_a_template_cannot_write_to_the_database(subnet, hosts):
    hosts.device("switch", "10.142.0.10/24")
    written = "update dcim_site set description = 'written' returning id"
    make_profile(
        boot_file_name=f'{{% for row in device.interfaces.raw("{written}") %}}{{{{ row.id }}}}{{% endfor %}}',
        **picking("switch"),
    )

    reservations(subnet)

    assert not Site.objects.filter(description="written").exists()


def test_a_template_reads_what_its_host_points_at(subnet, hosts):
    hosts.device("switch", "10.142.0.10/24")
    make_profile(
        boot_file_name="{{ device.site.slug }}/{{ device.device_type.manufacturer.slug }}/{{ device.get_status_display() }}",
        **picking("switch"),
    )

    assert reservations(subnet)["switch"]["boot-file-name"] == "host-site/host-maker/Active"


def test_a_name_that_cannot_be_encoded_is_left_out_with_a_problem(subnet, hosts):
    """A lone surrogate is a string Python cannot turn into bytes: the render goes on without the name."""
    hosts.device("switch", "10.142.0.10/24")
    profile = make_profile(boot_file_name='{{ "\\ud800" }}', next_server="192.0.2.20", **picking("switch"))

    rendered = reservations(subnet)

    assert "boot-file-name" not in rendered["switch"]
    assert rendered["switch"]["next-server"] == "192.0.2.20"
    assert [problem.obj for problem in profile_problems(subnet)] == [profile]


# --- The primary MAC address, and one address twice -------------------------------------------------


def with_management(name, address, mac):
    """Give the device an out-of-band address on an interface of its own."""
    host = device(name)
    management = Interface.objects.create(device=host, name="mgmt0", type="1000base-t")
    management.primary_mac_address = MACAddress.objects.create(mac_address=mac, assigned_object=management)
    management.save()
    host.oob_ip = IPAddress.objects.create(address=address, assigned_object=management)
    host.save()


def test_primary_mac_of_a_virtual_machine_is_its_own_primary_interfaces(subnet, hosts):
    """An interface and a virtual machine's interface can have one ID: the MAC address is not the device's."""
    hosts.device("switch", "10.142.0.10/24", mac="02:00:00:00:AA:01")
    with_management("switch", "10.142.0.20/24", "02:00:00:00:BB:02")
    device_port = Interface.objects.get(device__name="switch", name="eth0/1")

    machine = VirtualMachine.objects.create(name="vm", cluster=Cluster.objects.get(name="host-cluster"))
    primary = VMInterface.objects.create(pk=device_port.pk, virtual_machine=machine, name="eth0")
    primary.primary_mac_address = MACAddress.objects.create(mac_address="02:00:00:00:CC:03", assigned_object=primary)
    primary.save()
    machine.primary_ip4 = IPAddress.objects.create(address="10.142.0.30/24", assigned_object=primary)
    machine.save()
    second = VMInterface.objects.create(virtual_machine=machine, name="eth1")
    IPAddress.objects.create(address="10.142.0.31/24", assigned_object=second)

    profile = make_profile(boot_file_name="{{ primary_mac.format() }}/{{ mac.format() }}", **picking("switch"))
    static(subnet, "10.142.0.31/24", "02:00:00:00:CC:04", profiles=[profile], hostname="vm-second")

    rendered = reservations(subnet)

    assert rendered["switch_mgmt0"]["boot-file-name"] == "02-00-00-00-AA-01/02-00-00-00-BB-02"
    assert rendered["vm-second"]["boot-file-name"] == "02-00-00-00-CC-03/02-00-00-00-CC-04"


def test_the_primary_mac_addresses_take_the_same_queries_for_more_hosts(subnet, hosts):
    """Each out-of-band reservation names the file after another interface's MAC address."""

    def switch_with_management(index):
        hosts.device(f"dev-{index}", f"10.142.0.{10 + index}/24")
        with_management(f"dev-{index}", f"10.142.0.{100 + index}/24", f"02:00:00:00:BB:{index:02x}")
        return f"dev-{index}"

    names = [switch_with_management(index) for index in range(2)]
    profile = make_profile(boot_file_name="{{ primary_mac.format() }}.cfg", **picking(*names))
    _few_reservations, few = queries(lambda: Subnet.objects.get(pk=subnet.pk).get_kea_reservations())

    names += [switch_with_management(index) for index in range(2, 8)]
    profile.host_tags.set(picking(*names)["host_tags"])
    many_reservations, many = queries(lambda: Subnet.objects.get(pk=subnet.pk).get_kea_reservations())

    assert len(many_reservations) == 16
    # The out-of-band reservation has the file of the primary one
    names_of = {entry["hostname"]: entry["boot-file-name"] for entry in many_reservations}
    assert all(names_of[f"dev-{index}_mgmt0"] == names_of[f"dev-{index}"] for index in range(8))
    assert many == few


def test_one_address_in_two_vrfs_is_two_reservations(dhcp_server, subnet_factory, hosts):
    """10.150.0.10 in each of two VRFs: what one host's profile gives is not the other's."""
    red, blue = VRF.objects.create(name="red"), VRF.objects.create(name="blue")
    red_subnet = subnet_factory(server=dhcp_server, prefix=Prefix.objects.create(prefix="10.150.0.0/24", vrf=red))
    subnet_factory(server=dhcp_server, prefix=Prefix.objects.create(prefix="10.150.0.0/25", vrf=blue))
    hosts.device("red-host", "10.150.0.10/24")
    hosts.device("blue-host", "10.150.0.10/25")
    IPAddress.objects.filter(address="10.150.0.10/24").update(vrf=red)
    IPAddress.objects.filter(address="10.150.0.10/25").update(vrf=blue)
    make_profile(boot_file_name="{{ device.name }}.cfg", **picking("red-host"))

    config = dhcp4(red_subnet)
    rendered = {
        reservation["hostname"]: reservation
        for rendered_subnet in config["subnet4"]
        for reservation in rendered_subnet["reservations"]
    }

    assert rendered["red-host"]["boot-file-name"] == "red-host.cfg"
    assert "boot-file-name" not in rendered["blue-host"]


# --- A class that only a profile gives a server -----------------------------------------------------


@pytest.mark.parametrize("test_expression", ["option[60].hex == 'Switch'", "member('elsewhere')"])
def test_a_class_only_reservations_name_is_defined_without_its_test(
    subnet, hosts, client_class_factory, test_expression
):
    """With its test, every client of this server that matches it would get the class too,

    and a member() of a class this server lacks makes Kea refuse the configuration.
    """
    hosts.device("switch", "10.142.0.10/24")
    firmware = client_class_factory("firmware", test_expression)
    firmware.only_in_additional_list = True
    firmware.boot_file_name = "firmware.bin"
    firmware.save()
    make_profile(client_classes=[firmware], **picking("switch"))

    problems = []
    (entry,) = dhcp4(subnet, problems)["client-classes"]

    assert entry == {"name": "firmware", "boot-file-name": "firmware.bin"}
    assert [problem for problem in problems if problem.severity == "error"] == []


def test_a_class_of_the_server_keeps_its_test_when_a_profile_gives_it(subnet, hosts, client_class_factory):
    hosts.device("switch", "10.142.0.10/24")
    firmware = client_class_factory("firmware", "option[60].hex == 'Switch'")
    firmware.servers.add(subnet.server)
    make_profile(client_classes=[firmware], **picking("switch"))

    (entry,) = dhcp4(subnet)["client-classes"]

    assert entry["test"] == "option[60].hex == 'Switch'"


def class_problems(subnet):
    """The problems a server's checks find with its client classes."""
    server = DHCPServer.objects.get(pk=subnet.server_id)
    return [problem.message for problem in server.config_problems() if isinstance(problem.obj, ClientClass)]


def test_a_class_without_a_test_that_a_profile_gives_is_no_problem(subnet, hosts):
    """A reservation assigns it: Kea gives a class without a test to no other client."""
    hosts.device("switch", "10.142.0.10/24")
    firmware = ClientClass.objects.create(name="firmware", test_expression="")
    firmware.servers.add(subnet.server)
    unused = ClientClass.objects.create(name="unused", test_expression="")
    unused.servers.add(subnet.server)
    make_profile(client_classes=[firmware], **picking("switch"))

    problems = class_problems(subnet)

    # The class no profile gives still has its line
    assert len(problems) == 1


def test_a_class_only_in_additional_lists_that_a_profile_gives_is_not_unused(subnet, hosts, client_class_factory):
    """A reservation assigns a class whatever lists it."""
    hosts.device("switch", "10.142.0.10/24")
    firmware = client_class_factory("firmware")
    firmware.only_in_additional_list = True
    firmware.save()
    firmware.servers.add(subnet.server)
    make_profile(client_classes=[firmware], **picking("switch"))
    server = DHCPServer.objects.get(pk=subnet.server_id)

    assert server.get_unused_only_in_additional_list_classes() == []
    assert class_problems(subnet) == []


def test_the_sandbox_calls_no_method_of_a_manager_or_a_queryset():
    """Should one reach a template another way than as an attribute of its host."""
    sandbox = HostSandbox()

    assert not sandbox.is_safe_callable(Device.objects.raw)
    assert not sandbox.is_safe_callable(Device.objects.all().count)
    assert sandbox.is_safe_callable(Device().get_status_display)
