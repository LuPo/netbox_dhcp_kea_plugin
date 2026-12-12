"""The NetBox objects the demo data builds on: tag, manufacturer, cluster, prefixes."""

from dcim.models import Manufacturer
from ipam.models import Prefix, ServiceTemplate
from virtualization.models import Cluster, ClusterType

from netbox_dhcp_kea_plugin.compat import service_port_fields
from netbox_dhcp_kea_plugin.models import (
    Subnet,
)

from .common import (
    DEMO_SUBNET_NETWORKS,
    DEMO_TAG_SLUG,
)


class PrerequisitesMixin:
    """Mixed into the generate_kea_demo_data command; uses its stdout, style and rng."""

    def get_or_create_prerequisites(self, subnet_count):
        """Ensure required NetBox objects exist for demo data."""
        prerequisites = {}

        # Get or create the demo tag first (needed for tagging prerequisites)
        demo_tag = self.get_or_create_demo_tag()
        prerequisites["demo_tag"] = demo_tag

        # Get or create a manufacturer for vendor option spaces
        manufacturer, created = Manufacturer.objects.get_or_create(
            name="Demo Manufacturer",
            defaults={"slug": "demo-manufacturer"},
        )
        prerequisites["manufacturer"] = manufacturer
        if created:
            self.stdout.write(f"  Created Manufacturer: {manufacturer.name}")

        # Get or create a cluster type for demo VMs
        cluster_type, created = ClusterType.objects.get_or_create(
            name="Demo DHCP Cluster Type",
            defaults={"slug": "demo-dhcp-cluster-type"},
        )
        if created:
            self.tag_object(cluster_type, demo_tag)
            self.stdout.write(f"  Created ClusterType: {cluster_type.name}")
        prerequisites["cluster_type"] = cluster_type

        # Get or create a cluster for demo VMs
        cluster, created = Cluster.objects.get_or_create(
            name="Demo DHCP Cluster",
            defaults={
                "type": cluster_type,
            },
        )
        if created:
            self.tag_object(cluster, demo_tag)
            self.stdout.write(f"  Created Cluster: {cluster.name}")
        prerequisites["cluster"] = cluster

        # Create a management prefix for DHCP server IPs (from IPv4 documentation space 198.51.100.0/24)
        mgmt_prefix, created = Prefix.objects.get_or_create(
            prefix="198.51.100.0/24",
            defaults={
                "description": "Demo DHCP Server Management Network (TEST-NET-2)",
            },
        )
        if created:
            self.tag_object(mgmt_prefix, demo_tag)
            self.stdout.write(f"  Created management Prefix: {mgmt_prefix.prefix}")
        prerequisites["mgmt_prefix"] = mgmt_prefix

        prerequisites["prefixes"] = self.get_or_create_demo_prefixes(subnet_count, demo_tag)

        # Get or create a service template for DHCP
        service_template, created = ServiceTemplate.objects.get_or_create(
            name="KEA DHCP Server",
            defaults={
                **service_port_fields("udp", [67]),
                "description": "KEA DHCP Server service template for demo data",
            },
        )
        prerequisites["service_template"] = service_template
        if created:
            self.stdout.write(f"  Created ServiceTemplate: {service_template.name}")

        return prerequisites

    def get_or_create_demo_prefixes(self, count, demo_tag):
        """Return the prefixes for the demo subnets, from the documentation networks.

        Creates and tags the ones IPAM doesn't have yet. A prefix that already is a DHCP
        subnet that is not demo data is skipped, so the demo data never changes a real one.
        """
        if count > len(DEMO_SUBNET_NETWORKS):
            self.stdout.write(
                self.style.WARNING(
                    f"  {count} subnets asked for, but there are {len(DEMO_SUBNET_NETWORKS)} demo subnet "
                    f"prefixes; creating {len(DEMO_SUBNET_NETWORKS)}"
                )
            )
        prefixes = []
        for network in DEMO_SUBNET_NETWORKS:
            if len(prefixes) >= count:
                break
            prefix = Prefix.objects.filter(prefix=network, vrf__isnull=True).first()
            if prefix is None:
                prefix = Prefix.objects.create(prefix=network, description="Demo DHCP subnet (documentation range)")
                self.tag_object(prefix, demo_tag)
            else:
                subnet = Subnet.objects.filter(prefix=prefix).first()
                if subnet is not None and not subnet.tags.filter(slug=DEMO_TAG_SLUG).exists():
                    self.stdout.write(f"  Skipping {network}: already a DHCP subnet of {subnet.server}")
                    continue
            prefixes.append(prefix)
        return prefixes
