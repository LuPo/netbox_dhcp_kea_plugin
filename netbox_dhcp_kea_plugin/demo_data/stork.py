"""The Stork server and agent group."""

from netbox.plugins.utils import get_plugin_config

from netbox_dhcp_kea_plugin.models import (
    StorkAgentGroup,
    StorkServer,
)

from .common import (
    DEMO_STORK_SERVER_IP,
)


class StorkMixin:
    """Mixed into the generate_kea_demo_data command; uses its stdout, style and rng."""

    def create_stork_demo(self, servers, demo_tag, dry_run=False):
        """Create a Stork server and agent group and link the servers. Only with enable_stork."""
        if not get_plugin_config("netbox_dhcp_kea_plugin", "enable_stork"):
            return []
        self.stdout.write("\nCreating Stork objects...")
        if dry_run:
            self.stdout.write("  [DRY-RUN] Would create a Stork server and an agent group")
            return []

        stork_server = StorkServer.objects.filter(name="demo-stork").first()
        if stork_server is None:
            stork_server = StorkServer(
                name="demo-stork",
                ip_address=self.get_or_create_demo_ip(DEMO_STORK_SERVER_IP, "Demo Stork server", demo_tag),
                endpoint_type="dns",
                endpoint_fqdn="stork.demo.example.com",
                description="Demo Stork monitoring server",
            )
            if not self.save_validated(stork_server, "Stork server"):
                return []
            self.tag_object(stork_server, demo_tag)
            self.stdout.write(f"  Created: Stork server {stork_server.name}")

        group = StorkAgentGroup.objects.filter(name="Demo Stork Agents").first()
        if group is None:
            group = StorkAgentGroup(
                name="Demo Stork Agents",
                stork_server=stork_server,
                operating_mode="both",
                # Apart from the HA port (8080) and the control socket (8000) on the same host
                agent_port=8081,
                prometheus_exporter_address="0.0.0.0",
                prometheus_exporter_port=9547,
                description="Demo Stork agents with the Prometheus exporter",
            )
            if not self.save_validated(group, "Stork agent group"):
                return [stork_server]
            self.tag_object(group, demo_tag)
            self.stdout.write(f"  Created: Stork agent group {group.name}")

        for server in servers:
            server.stork_agent_group = group
            if self.save_validated(server, f"Stork agent group of {server.name}"):
                self.stdout.write(f"  Linked {server.name} to {group.name}")
        return [stork_server, group]
