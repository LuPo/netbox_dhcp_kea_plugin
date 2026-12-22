"""Deletes the demo-tagged objects (--clear, --purge-demo-data)."""

from dcim.models import MACAddress
from extras.models import Tag
from ipam.models import IPAddress, IPRange, Prefix
from virtualization.models import Cluster, ClusterType, VirtualMachine, VMInterface

from netbox_dhcp_kea_plugin.models import (
    ClientClass,
    D2Daemon,
    DDNSDomain,
    DDNSPolicy,
    DHCPHARelationship,
    DHCPServer,
    HookGroup,
    OptionData,
    OptionDefinition,
    ReservationProfile,
    StaticReservation,
    StorkAgentGroup,
    StorkServer,
    Subnet,
    SubnetPool,
    TSIGKey,
    VendorOptionSpace,
)

from .common import (
    DEMO_TAG_SLUG,
)


class CleanupMixin:
    """Mixed into the generate_kea_demo_data command; uses its stdout, style and rng."""

    def clear_existing_data(self):
        """Clear only demo-generated plugin data (tagged with demo tag)."""
        self.stdout.write("Clearing demo-generated plugin data...")

        try:
            demo_tag = Tag.objects.get(slug=DEMO_TAG_SLUG)
        except Tag.DoesNotExist:
            self.stdout.write(self.style.WARNING("  No demo tag found - nothing to clear."))
            return

        # Delete in order to respect foreign key constraints

        # Static reservations hold IP and MAC addresses and belong to subnets
        count = StaticReservation.objects.filter(tags=demo_tag).count()
        StaticReservation.objects.filter(tags=demo_tag).delete()
        self.stdout.write(f"  - Deleted {count} StaticReservation objects")

        count = ReservationProfile.objects.filter(tags=demo_tag).count()
        ReservationProfile.objects.filter(tags=demo_tag).delete()
        self.stdout.write(f"  - Deleted {count} ReservationProfile objects")

        # DDNS domains protect their netbox-dns zone
        count = DDNSDomain.objects.filter(tags=demo_tag).count()
        DDNSDomain.objects.filter(tags=demo_tag).delete()
        self.stdout.write(f"  - Deleted {count} DDNSDomain objects")

        # Delete demo SubnetPools
        demo_subnets = Subnet.objects.filter(tags=demo_tag)
        count = SubnetPool.objects.filter(tags=demo_tag).count()
        count += SubnetPool.objects.filter(subnet__in=demo_subnets).exclude(tags=demo_tag).count()
        SubnetPool.objects.filter(tags=demo_tag).delete()
        SubnetPool.objects.filter(subnet__in=demo_subnets).delete()
        self.stdout.write(f"  - Deleted {count} SubnetPool objects")

        # Delete demo IP Ranges
        count = IPRange.objects.filter(tags=demo_tag).count()
        IPRange.objects.filter(tags=demo_tag).delete()
        self.stdout.write(f"  - Deleted {count} IPRange objects")

        # Delete demo HookGroups (clear M2M relations first)
        demo_hook_groups = HookGroup.objects.filter(tags=demo_tag)
        count = demo_hook_groups.count()
        for hg in list(demo_hook_groups):
            hg.hooks.clear()
            hg.servers.clear()
            hg.delete()
        self.stdout.write(f"  - Deleted {count} HookGroup objects")

        # First, delete Subnets that are tagged OR reference demo-tagged servers
        demo_servers = DHCPServer.objects.filter(tags=demo_tag)
        count = Subnet.objects.filter(tags=demo_tag).count()
        count += Subnet.objects.filter(server__in=demo_servers).exclude(tags=demo_tag).count()
        Subnet.objects.filter(tags=demo_tag).delete()
        Subnet.objects.filter(server__in=demo_servers).delete()
        self.stdout.write(f"  - Deleted {count} Subnet objects")

        # Clear HA relationships from demo servers before deleting
        demo_servers.update(ha_relationship=None, ha_role="", ha_address="", ha_port=8080, ha_tls=False)

        count = DHCPServer.objects.filter(tags=demo_tag).count()
        DHCPServer.objects.filter(tags=demo_tag).delete()
        self.stdout.write(f"  - Deleted {count} DHCPServer objects")

        count = DHCPHARelationship.objects.filter(tags=demo_tag).count()
        DHCPHARelationship.objects.filter(tags=demo_tag).delete()
        self.stdout.write(f"  - Deleted {count} DHCPHARelationship objects")

        # What demo servers and subnets pointed at; both are gone by now
        for model in (DDNSPolicy, D2Daemon, TSIGKey, StorkAgentGroup, StorkServer):
            count = model.objects.filter(tags=demo_tag).count()
            model.objects.filter(tags=demo_tag).delete()
            self.stdout.write(f"  - Deleted {count} {model.__name__} objects")

        # Clear M2M relations on ClientClass before deleting
        demo_client_classes = ClientClass.objects.filter(tags=demo_tag)
        count = demo_client_classes.count()
        for cc in list(demo_client_classes):  # Convert to list to avoid queryset caching issues
            cc.option_data.clear()
            cc.servers.clear()
            cc.delete()  # Delete each one individually
        self.stdout.write(f"  - Deleted {count} ClientClass objects")

        count = OptionData.objects.filter(tags=demo_tag).count()
        OptionData.objects.filter(tags=demo_tag).delete()
        self.stdout.write(f"  - Deleted {count} OptionData objects")

        count = OptionDefinition.objects.filter(tags=demo_tag, is_standard=False).count()
        OptionDefinition.objects.filter(tags=demo_tag, is_standard=False).delete()
        self.stdout.write(f"  - Deleted {count} custom OptionDefinition objects")

        count = VendorOptionSpace.objects.filter(tags=demo_tag).count()
        VendorOptionSpace.objects.filter(tags=demo_tag).delete()
        self.stdout.write(f"  - Deleted {count} VendorOptionSpace objects")

        # Delete demo IP addresses (must be before VMs/interfaces)
        count = IPAddress.objects.filter(tags=demo_tag).count()
        IPAddress.objects.filter(tags=demo_tag).delete()
        self.stdout.write(f"  - Deleted {count} IPAddress objects")

        # Delete demo VM interfaces
        count = VMInterface.objects.filter(tags=demo_tag).count()
        VMInterface.objects.filter(tags=demo_tag).delete()
        self.stdout.write(f"  - Deleted {count} VMInterface objects")

        # Delete demo VMs
        count = VirtualMachine.objects.filter(tags=demo_tag).count()
        VirtualMachine.objects.filter(tags=demo_tag).delete()
        self.stdout.write(f"  - Deleted {count} VirtualMachine objects")

        # Delete demo prefixes (server management network)
        count = Prefix.objects.filter(tags=demo_tag).count()
        Prefix.objects.filter(tags=demo_tag).delete()
        self.stdout.write(f"  - Deleted {count} Prefix objects")

        # Delete demo clusters
        count = Cluster.objects.filter(tags=demo_tag).count()
        Cluster.objects.filter(tags=demo_tag).delete()
        self.stdout.write(f"  - Deleted {count} Cluster objects")

        # Delete demo cluster types
        count = ClusterType.objects.filter(tags=demo_tag).count()
        ClusterType.objects.filter(tags=demo_tag).delete()
        self.stdout.write(f"  - Deleted {count} ClusterType objects")

        # Delete demo MAC addresses (their reservations are gone)
        count = MACAddress.objects.filter(tags=demo_tag).count()
        MACAddress.objects.filter(tags=demo_tag).delete()
        self.stdout.write(f"  - Deleted {count} MACAddress objects")

        self.clear_demo_dns_objects(demo_tag)

        self.stdout.write(self.style.SUCCESS("Demo-generated data cleared."))

    def clear_demo_dns_objects(self, demo_tag):
        """Delete the netbox-dns zone and name server of the DDNS demo, when netbox-dns is installed."""
        try:
            from netbox_dns.models import NameServer, Record, Zone
        except ImportError:
            return
        # Records go with their zone; the name server is protected while a zone names it
        for model in (Record, Zone, NameServer):
            count = model.objects.filter(tags=demo_tag).count()
            model.objects.filter(tags=demo_tag).delete()
            self.stdout.write(f"  - Deleted {count} netbox-dns {model.__name__} objects")
