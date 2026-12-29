"""Hook groups and their servers."""

from netbox_dhcp_kea_plugin.models import (
    Hook,
    HookGroup,
)


class HooksMixin:
    """Mixed into the generate_kea_demo_data command; uses its stdout, style and rng."""

    def create_hook_groups(self, servers, demo_tag, dry_run=False):
        """Create demo HookGroups with standard hooks and assign to servers.

        Creates sample hook groups that demonstrate common KEA hook configurations:
        - A "Basic DHCP4 Hooks" group with essential hooks for DHCPv4
        - An "Extended DHCP4 Hooks" group with more commands

        The HA library is in neither: the plugin gives it to the members of an HA relationship.
        """
        self.stdout.write("\nCreating HookGroup objects...")

        # Define hook group configurations. No library_path: Kea then loads the
        # libraries from its own hooks directory, whatever the platform.
        hook_group_configs = [
            {
                "name": "Basic DHCP4 Hooks",
                "description": "Essential hooks for DHCPv4 operations including lease commands and statistics",
                "hook_names": ["Lease Commands", "Statistics Commands"],
            },
            {
                "name": "Extended DHCP4 Hooks",
                "description": "Additional hooks for advanced DHCPv4 features",
                # Open source hooks only, so Kea accepts the demo configuration on a plain install
                "hook_names": ["Host Commands", "Subnet Commands", "Class Commands"],
            },
        ]

        created_groups = []
        for config in hook_group_configs:
            if dry_run:
                self.stdout.write(f"  [DRY-RUN] Would create HookGroup: {config['name']}")
                continue

            hook_group, created = HookGroup.objects.get_or_create(
                name=config["name"],
                defaults={"description": config["description"]},
            )

            if created:
                self.tag_object(hook_group, demo_tag)

                # Add standard hooks to the group
                for hook_name in config["hook_names"]:
                    hook = Hook.objects.get(name=hook_name)
                    hook_group.hooks.add(hook)
                    self.stdout.write(f"    Added hook '{hook_name}' to '{config['name']}'")

                self.stdout.write(f"  Created: {hook_group.name}")
            else:
                self.stdout.write(f"  Already exists: {hook_group.name}")

            created_groups.append(hook_group)

        # Assign first hook group to the first server (if any)
        if created_groups and servers and not dry_run:
            first_group = created_groups[0]
            # servers is a list of (server, role) tuples
            first_server = servers[0][0] if isinstance(servers[0], tuple) else servers[0]
            first_group.servers.add(first_server)
            self.stdout.write(f"  Assigned '{first_group.name}' to server '{first_server.name}'")

            # If we have a second group and more servers, assign it to another server
            if len(created_groups) > 1 and len(servers) > 1:
                second_group = created_groups[1]
                second_server = servers[1][0] if isinstance(servers[1], tuple) else servers[1]
                second_group.servers.add(second_server)
                self.stdout.write(f"  Assigned '{second_group.name}' to server '{second_server.name}'")

        return created_groups
