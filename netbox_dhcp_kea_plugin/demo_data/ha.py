"""HA relationships and their members."""

import secrets

from netbox_dhcp_kea_plugin.models import (
    DHCPHARelationship,
)


class HAMixin:
    """Mixed into the generate_kea_demo_data command; uses its stdout, style and rng."""

    def create_ha_relationships(self, count, demo_tag, dry_run=False):
        """Create HA relationships."""
        self.stdout.write(f"\nCreating {count} DHCPHARelationship objects...")

        ha_templates = [
            {
                "name": "Primary-DC-HA",
                "mode": "hot-standby",
                "description": "Primary datacenter HA cluster",
            },
            {
                "name": "Load-Balanced-Cluster",
                "mode": "load-balancing",
                "description": "Load balanced DHCP cluster",
            },
            {
                "name": "DR-Passive-Backup",
                "mode": "passive-backup",
                "description": "Disaster recovery passive backup",
            },
        ]

        created_relationships = []
        for template in ha_templates[:count]:
            if dry_run:
                self.stdout.write(f"  [DRY-RUN] Would create: {template['name']}")
                continue

            relationship, created = DHCPHARelationship.objects.get_or_create(
                name=template["name"],
                defaults={
                    "mode": template["mode"],
                    "description": template["description"],
                    # Authenticated HA channel; Kea reads the password from a file. Not from
                    # self.rng: that would shift the rest of the seeded demo data.
                    "ha_basic_auth_user": "kea-ha",
                    "ha_basic_auth_password": secrets.token_urlsafe(24),
                },
            )
            if created:
                self.tag_object(relationship, demo_tag)
            created_relationships.append(relationship)
            status = "Created" if created else "Already exists"
            self.stdout.write(f"  {status}: {relationship.name}")

        return created_relationships

    def assign_servers_to_ha(self, servers_with_roles, ha_relationships, dry_run=False):
        """Assign DHCP servers to HA relationships.

        Args:
            servers_with_roles: List of (server, role) tuples. Role=None means standalone.
            ha_relationships: List of HA relationships to assign servers to.
            dry_run: If True, only print what would be done.
        """
        if not servers_with_roles or not ha_relationships:
            return

        self.stdout.write("\nAssigning DHCP servers to HA relationships...")

        # Filter out standalone servers (role=None)
        ha_servers = [(s, r) for s, r in servers_with_roles if r is not None]
        standalone_servers = [(s, r) for s, r in servers_with_roles if r is None]

        if standalone_servers:
            for server, _ in standalone_servers:
                self.stdout.write(f"  Skipping {server.name} - standalone server (no HA)")

        # Assign first two HA servers to the first HA relationship
        ha_relationship = ha_relationships[0]
        for server, role in ha_servers[:2]:
            if dry_run:
                self.stdout.write(f"  [DRY-RUN] Would assign {server.name} to {ha_relationship.name} as {role}")
                continue

            server.refresh_from_db()
            server.ha_relationship = ha_relationship
            server.ha_role = role
            server.ha_address = str(server.ip_address.address.ip)
            server.ha_port = 8080
            server.ha_tls = False
            server.save()
            self.stdout.write(f"  Assigned {server.name} to {ha_relationship.name} as {role}")
