"""DHCPServer.service auto-linking — regression tests for the bug where the
back-reference FK was left null when a matching Application Service already
existed (or had been nulled via SET_NULL).
"""

import pytest

pytestmark = pytest.mark.django_db


@pytest.fixture
def vm_ip(db):
    """An IPAddress assigned to a VM interface (so it has a parent_object)."""
    from ipam.models import IPAddress
    from virtualization.models import Cluster, ClusterType, VirtualMachine, VMInterface

    ct = ClusterType.objects.create(name="svc-ct", slug="svc-ct")
    cluster = Cluster.objects.create(name="svc-cluster", type=ct)
    vm = VirtualMachine.objects.create(name="v-dhcp-test", cluster=cluster)
    iface = VMInterface.objects.create(virtual_machine=vm, name="eth0")
    return IPAddress.objects.create(address="10.50.0.10/24", assigned_object=iface)


@pytest.fixture
def service_template(db):
    from ipam.models import ServiceTemplate

    from netbox_dhcp_kea_plugin.compat import service_port_fields

    return ServiceTemplate.objects.create(name="KEA DHCP Server", **service_port_fields("udp", [67, 68]))


def _make_server(name, vm_ip, service_template):
    from netbox_dhcp_kea_plugin.models import DHCPServer

    return DHCPServer.objects.create(
        name=name,
        ip_address=vm_ip,
        service_template=service_template,
        status="active",
    )


def test_save_creates_and_links_service(vm_ip, service_template):
    server = _make_server("dhcp-create", vm_ip, service_template)
    server.refresh_from_db()
    assert server.service is not None
    assert server.service.name == "KEA DHCP Server"


def test_created_service_copies_template_ports(vm_ip, service_template):
    """Read back through protocol/ports, the read-only properties NetBox derives
    from port_mappings."""
    server = _make_server("dhcp-ports", vm_ip, service_template)
    server.refresh_from_db()
    assert server.service.protocol == "udp"
    assert server.service.ports == [67, 68]


def test_same_name_other_protocol_is_not_linked(vm_ip, service_template):
    """A Service with the template's name but another protocol is not this one."""
    from django.contrib.contenttypes.models import ContentType
    from ipam.models import Service

    from netbox_dhcp_kea_plugin.compat import service_port_fields

    parent = vm_ip.assigned_object.parent_object
    tcp = Service.objects.create(
        parent_object_type=ContentType.objects.get_for_model(parent),
        parent_object_id=parent.pk,
        name=service_template.name,
        **service_port_fields("tcp", [67]),
    )

    server = _make_server("dhcp-other-protocol", vm_ip, service_template)
    server.refresh_from_db()

    assert server.service_id != tcp.pk
    assert server.service.protocol == "udp"


def test_save_links_preexisting_service(vm_ip, service_template):
    """Regression: a matching Service already exists → FK must be linked,
    not left null, and no duplicate created."""
    from django.contrib.contenttypes.models import ContentType
    from ipam.models import Service

    from netbox_dhcp_kea_plugin.compat import port_fields_from

    parent = vm_ip.assigned_object.parent_object
    existing = Service.objects.create(
        parent_object_type=ContentType.objects.get_for_model(parent),
        parent_object_id=parent.pk,
        name=service_template.name,
        **port_fields_from(service_template),
    )

    server = _make_server("dhcp-preexisting", vm_ip, service_template)
    server.refresh_from_db()

    assert server.service_id == existing.pk
    assert Service.objects.filter(name=service_template.name, parent_object_id=parent.pk).count() == 1


def test_resave_relinks_after_set_null(vm_ip, service_template):
    """Deleting the Service nulls the FK (SET_NULL); re-saving must re-link."""
    from ipam.models import Service

    server = _make_server("dhcp-setnull", vm_ip, service_template)
    server.refresh_from_db()
    assert server.service is not None

    server.service.delete()
    server.refresh_from_db()
    assert server.service is None  # SET_NULL fired

    server.save()
    server.refresh_from_db()
    assert server.service is not None
    assert Service.objects.filter(name=service_template.name).count() == 1


def test_repeated_saves_are_idempotent(vm_ip, service_template):
    from ipam.models import Service

    server = _make_server("dhcp-idem", vm_ip, service_template)
    for _ in range(3):
        server.save()
    server.refresh_from_db()

    assert server.service is not None
    parent = vm_ip.assigned_object.parent_object
    assert Service.objects.filter(name=service_template.name, parent_object_id=parent.pk).count() == 1


def test_repair_command_links_null_fk(vm_ip, service_template):
    """The management command links a pre-existing Service for a server whose
    FK is null, without creating duplicates."""
    from django.contrib.contenttypes.models import ContentType
    from django.core.management import call_command
    from ipam.models import Service

    server = _make_server("dhcp-repair", vm_ip, service_template)

    # Force the broken state: a matching Service exists but the FK is null.
    parent = vm_ip.assigned_object.parent_object
    service = Service.objects.get(
        parent_object_type=ContentType.objects.get_for_model(parent),
        parent_object_id=parent.pk,
        name=service_template.name,
    )
    type(server).objects.filter(pk=server.pk).update(service=None)
    server.refresh_from_db()
    assert server.service is None

    call_command("repair_dhcp_services")

    server.refresh_from_db()
    assert server.service_id == service.pk
    assert Service.objects.filter(name=service_template.name, parent_object_id=parent.pk).count() == 1


@pytest.fixture
def unassigned_ip(db):
    """An IPAddress on no interface, so there is no parent object to hold a service."""
    from ipam.models import IPAddress

    return IPAddress.objects.create(address="192.0.2.20/24")


def _repair(*args):
    """Run the repair command and return what it printed."""
    from io import StringIO

    from django.core.management import call_command

    out = StringIO()
    call_command("repair_dhcp_services", *args, stdout=out)
    return out.getvalue()


def _service_count(service_template):
    from ipam.models import Service

    return Service.objects.filter(name=service_template.name).count()


@pytest.mark.parametrize("args", [(), ("--dry-run",)])
def test_repair_command_with_nothing_to_repair(vm_ip, service_template, args):
    _make_server("dhcp-linked", vm_ip, service_template)

    assert "Nothing to repair" in _repair(*args)


def test_repair_dry_run_would_link_the_existing_service(vm_ip, service_template):
    server = _make_server("dhcp-dry-link", vm_ip, service_template)
    type(server).objects.filter(pk=server.pk).update(service=None)

    output = _repair("--dry-run")

    assert "dhcp-dry-link" in output
    assert "would link existing Service 'KEA DHCP Server'" in output
    assert "[dry-run] Done. 1 repaired, 0 skipped." in output
    server.refresh_from_db()
    assert server.service is None


def test_repair_dry_run_would_create_a_deleted_service(vm_ip, service_template):
    server = _make_server("dhcp-dry-create", vm_ip, service_template)
    server.service.delete()

    output = _repair("--dry-run")

    assert "would create Service 'KEA DHCP Server'" in output
    assert "[dry-run] Done. 1 repaired, 0 skipped." in output
    assert _service_count(service_template) == 0


def test_repair_dry_run_would_skip_an_ip_without_parent(unassigned_ip, service_template):
    server = _make_server("dhcp-no-parent", unassigned_ip, service_template)
    assert server.service is None

    output = _repair("--dry-run")

    assert "dhcp-no-parent" in output
    assert "no parent object on IP — would skip" in output
    assert "[dry-run] Done. 0 repaired, 1 skipped." in output


def test_repair_creates_a_deleted_service_and_skips_an_ip_without_parent(vm_ip, unassigned_ip, service_template):
    repairable = _make_server("dhcp-recreate", vm_ip, service_template)
    repairable.service.delete()
    _make_server("dhcp-no-parent", unassigned_ip, service_template)

    output = _repair()

    repairable.refresh_from_db()
    assert repairable.service is not None
    assert repairable.service.parent == vm_ip.assigned_object.parent_object
    assert vm_ip in repairable.service.ipaddresses.all()
    assert f"dhcp-recreate (id={repairable.pk}): linked Service id={repairable.service_id}." in output
    assert "could not link a service (IP has no parent object). Skipped." in output
    assert "Done. 1 repaired, 1 skipped." in output
    # Running it again finds only the server it can't repair, and creates nothing new
    assert "Done. 0 repaired, 1 skipped." in _repair()
    assert _service_count(service_template) == 1


def _in_a_request():
    """NetBox logs a change only while it handles a request."""
    import uuid

    from django.contrib.auth import get_user_model
    from django.test import RequestFactory
    from netbox.context_managers import event_tracking

    request = RequestFactory().post("/")
    request.id = uuid.uuid4()
    request.user = get_user_model().objects.create_user(username=f"editor-{request.id.hex[:8]}")
    return event_tracking(request)


def _logged(obj):
    from core.models import ObjectChange, ObjectType

    return list(
        ObjectChange.objects.filter(
            changed_object_type=ObjectType.objects.get_for_model(type(obj)), changed_object_id=obj.pk
        ).order_by("pk")
    )


def test_the_change_log_holds_a_new_servers_service(vm_ip, service_template):
    """NetBox Branching merges a server by its logged data, without its save(), so a
    link left out of the entry does not reach main. The Service is logged first, so
    the merge creates it before the server that links it.
    """
    with _in_a_request():
        server = _make_server("dhcp-logged", vm_ip, service_template)

    (change,) = _logged(server)
    assert server.service_id is not None
    assert change.postchange_data["service"] == server.service_id
    assert _logged(server.service)[0].pk < change.pk


def test_the_change_log_holds_the_service_of_a_new_template(vm_ip, service_template):
    from ipam.models import ServiceTemplate

    from netbox_dhcp_kea_plugin.compat import service_port_fields

    server = _make_server("dhcp-new-template", vm_ip, service_template)
    relay = ServiceTemplate.objects.create(name="KEA DHCP Relay Listener", **service_port_fields("udp", [67]))

    with _in_a_request():
        server.snapshot()
        server.service_template = relay
        server.save()

    (change,) = _logged(server)
    assert server.service.name == "KEA DHCP Relay Listener"
    assert change.prechange_data["service"] != server.service_id
    assert change.postchange_data["service"] == server.service_id
