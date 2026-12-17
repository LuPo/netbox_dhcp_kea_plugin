"""Rendering a configuration takes a number of queries that doesn't grow with its hosts (#92)."""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

pytestmark = pytest.mark.django_db


@pytest.fixture
def hosts():
    """A factory of devices and VMs whose primary or out-of-band IP yields a derived reservation."""
    from dcim.models import Device, DeviceRole, DeviceType, Interface, MACAddress, Manufacturer, Site
    from ipam.models import IPAddress
    from virtualization.models import Cluster, ClusterType, VirtualMachine, VMInterface

    site = Site.objects.create(name="rq-site", slug="rq-site")
    manufacturer = Manufacturer.objects.create(name="rq-maker", slug="rq-maker")
    device_type = DeviceType.objects.create(manufacturer=manufacturer, model="rq-model", slug="rq-model")
    role = DeviceRole.objects.create(name="rq-role", slug="rq-role")
    cluster_type = ClusterType.objects.create(name="rq-ct", slug="rq-ct")
    cluster = Cluster.objects.create(name="rq-cluster", type=cluster_type)
    counter = [0]

    def with_mac(interface):
        counter[0] += 1
        mac = MACAddress.objects.create(mac_address=f"02:00:00:00:10:{counter[0]:02x}", assigned_object=interface)
        interface.primary_mac_address = mac
        interface.save()
        return str(mac.mac_address).lower()

    def device(name, address, oob=False):
        device = Device.objects.create(name=name, site=site, device_type=device_type, role=role)
        interface = Interface.objects.create(device=device, name="eth0/1", type="1000base-t")
        mac = with_mac(interface)
        ip = IPAddress.objects.create(address=address, assigned_object=interface)
        if oob:
            device.oob_ip = ip
        else:
            device.primary_ip4 = ip
        device.save()
        return mac

    def vm(name, address):
        machine = VirtualMachine.objects.create(name=name, cluster=cluster)
        interface = VMInterface.objects.create(virtual_machine=machine, name="eth0")
        mac = with_mac(interface)
        machine.primary_ip4 = IPAddress.objects.create(address=address, assigned_object=interface)
        machine.save()
        return mac

    class Hosts:
        pass

    Hosts.device = staticmethod(device)
    Hosts.vm = staticmethod(vm)
    return Hosts


@pytest.fixture
def subnet(subnet_factory, prefix_factory):
    return subnet_factory(prefix=prefix_factory("10.92.0.0/24"))


def queries(func):
    with CaptureQueriesContext(connection) as captured:
        result = func()
    return result, len(captured)


def test_derived_reservations_name_the_host_and_its_mac(subnet, hosts):
    device_mac = hosts.device("rq-switch", "10.92.0.10/24")
    oob_mac = hosts.device("rq-router", "10.92.0.11/24", oob=True)
    vm_mac = hosts.vm("rq-vm", "10.92.0.12/24")

    reservations = subnet.get_kea_reservations()

    assert reservations == [
        {"ip-address": "10.92.0.10", "hw-address": device_mac, "hostname": "rq-switch"},
        # An out-of-band address is named after its interface too
        {"ip-address": "10.92.0.11", "hw-address": oob_mac, "hostname": "rq-router_eth0-1"},
        {"ip-address": "10.92.0.12", "hw-address": vm_mac, "hostname": "rq-vm"},
    ]


def test_an_address_that_is_not_primary_gives_no_reservation(subnet, hosts):
    from dcim.models import Interface
    from ipam.models import IPAddress

    hosts.device("rq-switch", "10.92.0.10/24")
    interface = Interface.objects.get(device__name="rq-switch")
    IPAddress.objects.create(address="10.92.0.20/24", assigned_object=interface)
    IPAddress.objects.create(address="10.92.0.21/24")

    assert [r["ip-address"] for r in subnet.get_kea_reservations()] == ["10.92.0.10"]


def test_reservations_take_the_same_queries_for_more_hosts(subnet, hosts):
    """Each address used to load its interface, device, MAC and primary IP one query at a time."""
    for index in range(2):
        hosts.device(f"rq-dev-{index}", f"10.92.0.{10 + index}/24")
        hosts.vm(f"rq-vm-{index}", f"10.92.0.{50 + index}/24")
    few_reservations, few = queries(subnet.get_kea_reservations)

    for index in range(2, 8):
        hosts.device(f"rq-dev-{index}", f"10.92.0.{10 + index}/24", oob=index % 2 == 0)
        hosts.vm(f"rq-vm-{index}", f"10.92.0.{50 + index}/24")
    many_reservations, many = queries(subnet.get_kea_reservations)

    assert len(few_reservations) == 4
    assert len(many_reservations) == 16
    assert many == few


@pytest.fixture
def network(hosts, option_data_standard, client_class_factory):
    """Builds subnets that use everything a render reads: options, classes, pools, reservations and hosts."""
    from dcim.models import MACAddress
    from ipam.models import IPAddress, IPRange, Prefix
    from netaddr import IPNetwork

    from netbox_dhcp_kea_plugin.models import OptionDataIPSource, StaticReservation, Subnet, SubnetPool

    restricting = client_class_factory(name="rq-restricting")
    additional = client_class_factory(name="rq-additional")
    additional.option_data.add(option_data_standard)
    # The option's data comes from an address, which a render has to look up
    OptionDataIPSource.objects.create(
        option_data=option_data_standard, ip_source=IPAddress.objects.create(address="192.0.2.53/24")
    )

    def furnish(subnet, step):
        """One more configured pool, static reservation and host in the subnet."""
        third = str(subnet.prefix.prefix).split(".")[2]
        net = f"10.93.{third}"
        ip_range = IPRange.objects.create(
            start_address=IPNetwork(f"{net}.{100 + 10 * step}/24"),
            end_address=IPNetwork(f"{net}.{105 + 10 * step}/24"),
        )
        pool = SubnetPool.objects.create(subnet=subnet, ip_range=ip_range, client_class=restricting)
        pool.evaluate_additional_classes.add(additional)
        pool.option_data.add(option_data_standard)
        StaticReservation.objects.create(
            subnet=subnet,
            ip_address=IPAddress.objects.create(address=f"{net}.{20 + step}/24"),
            mac_address=MACAddress.objects.create(mac_address=f"02:00:00:93:{int(third):02x}:{step:02x}"),
        )
        hosts.device(f"rq-host-{third}-{step}", f"{net}.{10 + step}/24")

    def subnet(server, third):
        subnet = Subnet.objects.create(
            prefix=Prefix.objects.create(prefix=f"10.93.{third}.0/24"),
            server=server,
            valid_lifetime=3600,
            max_lifetime=7200,
            routers_option_offset=1,
        )
        subnet.option_data.add(option_data_standard)
        subnet.evaluate_additional_classes.add(additional)
        furnish(subnet, 0)
        return subnet

    class Network:
        pass

    Network.subnet = staticmethod(subnet)
    Network.furnish = staticmethod(furnish)
    return Network


def test_a_server_renders_its_subnets_as_they_render_on_their_own(dhcp_server, network):
    """A server loads ahead what its subnets read; each subnet on its own looks it up itself."""
    from netbox_dhcp_kea_plugin.models import Subnet

    for third in range(3):
        network.furnish(network.subnet(dhcp_server, third), 1)

    rendered = dhcp_server.to_kea_dict()["Dhcp4"]["subnet4"]

    assert rendered == [subnet.to_kea_dict() for subnet in Subnet.objects.filter(server=dhcp_server)]
    first = rendered[0]
    assert first["subnet"] == "10.93.0.0/24"
    assert first["option-data"] == [
        {"space": "dhcp4", "name": "standard-option", "code": 100, "data": "192.0.2.53"},
        {"space": "dhcp4", "name": "routers", "code": 3, "data": "10.93.0.1"},
    ]
    assert first["evaluate-additional-classes"] == ["rq-additional"]
    assert first["pools"] == [
        {
            "pool": f"10.93.0.{start} - 10.93.0.{start + 5}",
            "client-classes": ["rq-restricting"],
            "evaluate-additional-classes": ["rq-additional"],
            "option-data": first["option-data"][:1],
        }
        for start in (100, 110)
    ]
    # Two hosts and two static reservations, in address order
    assert [reservation["ip-address"] for reservation in first["reservations"]] == [
        "10.93.0.10",
        "10.93.0.11",
        "10.93.0.20",
        "10.93.0.21",
    ]


def test_a_server_render_takes_the_same_queries_for_a_fuller_subnet(dhcp_server, network):
    """More pools, reservations and hosts in a subnet are more rows in the same queries."""
    subnet = network.subnet(dhcp_server, 0)
    _, sparse = queries(dhcp_server.to_kea_dict)

    for step in range(1, 6):
        network.furnish(subnet, step)
    config, full = queries(dhcp_server.to_kea_dict)

    rendered = config["Dhcp4"]["subnet4"][0]
    assert len(rendered["pools"]) == 6
    assert len(rendered["reservations"]) == 12
    assert full == sparse


def test_another_subnet_costs_a_server_render_two_queries(dhcp_server, network):
    """Its addresses and its IP ranges. Options, classes, pools and reservations load for all subnets at once."""
    for third in range(2):
        network.subnet(dhcp_server, third)
    _, two_subnets = queries(dhcp_server.to_kea_dict)

    for third in range(2, 6):
        network.subnet(dhcp_server, third)
    config, six_subnets = queries(dhcp_server.to_kea_dict)

    assert len(config["Dhcp4"]["subnet4"]) == 6
    assert six_subnets - two_subnets == 4 * 2
