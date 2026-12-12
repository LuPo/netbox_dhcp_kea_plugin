"""DHCP servers, or the existing server or HA relationship given with --destination."""

from django.contrib.contenttypes.models import ContentType
from django.core.management.base import CommandError
from ipam.models import IPAddress
from virtualization.models import VirtualMachine, VMInterface

from netbox_dhcp_kea_plugin.models import (
    DHCPHARelationship,
    DHCPServer,
)


class ServersMixin:
    """Mixed into the generate_kea_demo_data command; uses its stdout, style and rng."""

    def create_dhcp_servers(
        self, count, cluster, mgmt_prefix, service_template, client_classes, demo_tag, dry_run=False
    ):
        """Create DHCP servers with associated VMs, interfaces, and IPs.

        For each server, creates:
        - A VirtualMachine in the demo cluster
        - A VMInterface on the VM
        - An IPAddress from the management prefix (192.0.2.0/24)
        - The DHCPServer linked to the IP
        """
        self.stdout.write(f"\nCreating {count} DHCPServer objects with VMs...")

        server_templates = [
            {"name": "kea-dhcp-primary", "role": "primary", "description": "Primary DHCP server", "ip_offset": 1},
            {"name": "kea-dhcp-secondary", "role": "standby", "description": "Standby DHCP server", "ip_offset": 2},
            {
                "name": "kea-dhcp-standalone",
                "role": None,
                "description": "Standalone DHCP server (no HA)",
                "ip_offset": 3,
            },
            {
                "name": "kea-dhcp-dc2-primary",
                "role": "primary",
                "description": "DC2 Primary DHCP server",
                "ip_offset": 4,
            },
            {
                "name": "kea-dhcp-dc2-secondary",
                "role": "secondary",
                "description": "DC2 Secondary server",
                "ip_offset": 5,
            },
        ]

        created_servers = []  # List of (server, role) tuples
        for template in server_templates[:count]:
            if dry_run:
                self.stdout.write(
                    f"  [DRY-RUN] Would create: {template['name']} with VM and IP 198.51.100.{template['ip_offset']}"
                )
                continue

            ip_address_str = f"198.51.100.{template['ip_offset']}/24"

            # Create or get the VirtualMachine
            vm, vm_created = VirtualMachine.objects.get_or_create(
                name=f"vm-{template['name']}",
                defaults={
                    "cluster": cluster,
                    "status": "active",
                    "description": f"Demo VM for {template['description']}",
                },
            )
            if vm_created:
                self.tag_object(vm, demo_tag)
                self.stdout.write(f"    Created VM: {vm.name}")

            # Create or get the VMInterface
            interface, iface_created = VMInterface.objects.get_or_create(
                virtual_machine=vm,
                name="eth0",
                defaults={
                    "enabled": True,
                    "description": "Management interface",
                },
            )
            if iface_created:
                self.tag_object(interface, demo_tag)
                self.stdout.write(f"    Created Interface: {interface.name}")

            # Create or get the IPAddress and assign to interface
            ip_address, ip_created = IPAddress.objects.get_or_create(
                address=ip_address_str,
                defaults={
                    "description": f"Management IP for {template['name']}",
                    "assigned_object_type": ContentType.objects.get_for_model(VMInterface),
                    "assigned_object_id": interface.pk,
                },
            )
            if ip_created:
                self.tag_object(ip_address, demo_tag)
                self.stdout.write(f"    Created IP: {ip_address.address}")
            elif ip_address.assigned_object_id != interface.pk:
                # Update assignment if IP exists but not assigned to this interface
                ip_address.assigned_object_type = ContentType.objects.get_for_model(VMInterface)
                ip_address.assigned_object_id = interface.pk
                ip_address.save()

            # Set as primary IP for the VM
            if vm.primary_ip4 != ip_address:
                vm.primary_ip4 = ip_address
                vm.save()
                self.stdout.write(f"    Set primary IP for {vm.name}: {ip_address.address}")

            # Create the DHCP Server
            server, created = DHCPServer.objects.get_or_create(
                name=template["name"],
                defaults={
                    "ip_address": ip_address,
                    "service_template": service_template,
                    "description": template["description"],
                    "status": "active",
                    # HTTP command channel on loopback, apart from the HA port (8080)
                    "ctrl_socket_type": "http",
                    "ctrl_socket_http_address": "127.0.0.1",
                    "ctrl_socket_http_port": 8000,
                    # Kea 3.2 refuses an HTTP socket without authentication. The
                    # password is generated on save; Kea reads both from files.
                    "ctrl_socket_auth_user": "stork-api",
                },
            )

            # Add client classes to the server (via ClientClass.servers reverse relation)
            if created:
                self.tag_object(server, demo_tag)
                if client_classes:
                    classes_to_add = self.rng.sample(client_classes, min(self.rng.randint(1, 3), len(client_classes)))
                    for client_class in classes_to_add:
                        client_class.servers.add(server)

            # Store server with its intended role (None means standalone/no HA)
            created_servers.append((server, template["role"]))
            status = "Created" if created else "Already exists"
            self.stdout.write(f"  {status}: {server.name} ({ip_address.address})")

        return created_servers

    def resolve_destination(self, name):
        """Return the existing DHCP server that --destination puts the demo data on.

        An HA relationship, or a non-primary member of one, resolves to its primary: the
        members of a relationship with a primary are configured from the primary's subnets,
        classes and global options.
        """
        server = DHCPServer.objects.filter(name=name).first()
        relationship = DHCPHARelationship.objects.filter(name=name).first()
        if server and relationship:
            raise CommandError(f"'{name}' is both a DHCP server and an HA relationship. Rename one of them.")

        if relationship:
            primary = relationship.servers.filter(ha_role="primary").first()
            if primary is None:
                members = ", ".join(relationship.servers.order_by("name").values_list("name", flat=True))
                raise CommandError(
                    f"HA relationship '{name}' has no primary, so each member is configured from its own "
                    f"subnets. Name one of its servers instead (members: {members or 'none'})."
                )
            self.stdout.write(f"  Destination: HA relationship '{name}', through its primary '{primary.name}'")
            return primary

        if server:
            primary = server.get_ha_primary()
            if primary is not None:
                self.stdout.write(
                    f"  Destination: '{name}' is the {server.ha_role} of HA relationship "
                    f"'{server.ha_relationship}', so the data goes to its primary '{primary.name}'"
                )
                return primary
            self.stdout.write(f"  Destination: DHCP server '{name}'")
            return server

        raise CommandError(f"No DHCP server or HA relationship is named '{name}'.")

    @staticmethod
    def serving_servers(servers_with_roles):
        """The servers configured from their own subnets, classes and global options."""
        return [server for server, _role in servers_with_roles if server.get_ha_primary() is None]
