"""The DDNS demo: netbox-dns zone and TSIG key, D2 daemon, policy and domain."""

import importlib.util

from django.core.exceptions import ValidationError
from django.db import transaction
from netbox.plugins.utils import get_plugin_config

from netbox_dhcp_kea_plugin.models import (
    D2Daemon,
    DDNSDomain,
    DDNSPolicy,
    DHCPHARelationship,
    DHCPServer,
    TSIGKey,
)

from .common import (
    DEMO_DDNS_ZONE,
    DEMO_DNS_SERVER_IPS,
)


class DDNSMixin:
    """Mixed into the generate_kea_demo_data command; uses its stdout, style and rng."""

    def create_ddns_demo(self, servers, domain_scope, demo_tag, dry_run=False):
        """Create a DDNS setup: a netbox-dns zone, a TSIG key, a D2 daemon, a policy and a domain.

        Only with enable_ddns. The domain is limited to `domain_scope` (a DHCP server or an HA
        relationship) so it never reaches other servers. `servers` get the D2 daemon and DDNS
        updates turned on. Returns the DDNS policy, for a subnet.

        When NetBox refuses one of the objects, for example for a required custom field without
        a default, none of them is kept and the rest of the demo data goes ahead.
        """
        if not get_plugin_config("netbox_dhcp_kea_plugin", "enable_ddns"):
            return None
        self.stdout.write("\nCreating DDNS objects...")
        if dry_run:
            self.stdout.write(f"  [DRY-RUN] Would create the zone {DEMO_DDNS_ZONE}, a TSIG key, a D2 daemon,")
            self.stdout.write("            a DDNS policy and a DDNS domain")
            return None
        if importlib.util.find_spec("netbox_dns") is None:
            self.stdout.write(self.style.WARNING("  netbox-dns is not installed, skipping DDNS"))
            return None

        try:
            with transaction.atomic():
                return self.create_ddns_objects(servers, domain_scope, demo_tag)
        except ValidationError as error:
            self.stdout.write(
                self.style.WARNING(f"  Skipped the DDNS demo, none of it was kept: {'; '.join(error.messages)}")
            )
            return None

    def create_ddns_objects(self, servers, domain_scope, demo_tag):
        """The objects of create_ddns_demo(); raises ValidationError naming an object NetBox refuses."""
        from netbox_dns.models import NameServer, Record, View, Zone

        nameserver, _ = self.get_or_create_demo_object(NameServer, {"name": f"ns1.{DEMO_DDNS_ZONE}"}, demo_tag)
        view = View.get_default_view()
        zone, created = self.get_or_create_demo_object(
            Zone,
            {"name": DEMO_DDNS_ZONE, "view": view},
            demo_tag,
            soa_mname=nameserver,
            soa_rname=f"hostmaster.{DEMO_DDNS_ZONE}",
            description="Demo zone for DHCP DDNS updates",
        )
        if created:
            zone.nameservers.add(nameserver)
            self.stdout.write(f"  Created: zone {zone.name}")
        # The DDNS domain needs an address for the zone's name server
        self.get_or_create_demo_object(
            Record,
            {"zone": zone, "name": "ns1", "type": "A"},
            demo_tag,
            value=DEMO_DNS_SERVER_IPS[0].split("/")[0],
        )

        tsig_key, created = self.get_or_create_demo_object(
            TSIGKey,
            {"name": "demo-ddns-key."},
            demo_tag,
            algorithm="HMAC-SHA256",
            description="Demo TSIG key, secret generated on save",
        )
        if created:
            self.stdout.write(f"  Created: TSIG key {tsig_key.name}")

        d2_daemon, created = self.get_or_create_demo_object(
            D2Daemon,
            {"name": "demo-d2"},
            demo_tag,
            listener_mode="local",
            description="Demo D2 daemon, one per DHCP host on 127.0.0.1",
        )
        if created:
            self.stdout.write(f"  Created: D2 daemon {d2_daemon.name}")

        policy, created = self.get_or_create_demo_object(
            DDNSPolicy,
            {"name": "Demo DDNS policy"},
            demo_tag,
            description=f"Register clients in {DEMO_DDNS_ZONE}",
            ddns_send_updates=True,
            ddns_qualifying_suffix=f"{DEMO_DDNS_ZONE}.",
            ddns_generated_prefix="host",
            ddns_replace_client_name="when-not-present",
            ddns_conflict_resolution_mode="check-with-dhcid",
        )
        if created:
            self.stdout.write(f"  Created: DDNS policy {policy.name}")

        scope = {"dhcp_server": None, "ha_relationship": None}
        if isinstance(domain_scope, DHCPHARelationship):
            scope["ha_relationship"] = domain_scope
        elif isinstance(domain_scope, DHCPServer):
            scope["dhcp_server"] = domain_scope
        if not DDNSDomain.objects.filter(zone=zone, **scope).exists():
            domain = DDNSDomain(zone=zone, tsig_key=tsig_key, **scope)
            if self.save_validated(domain, f"DDNS domain {zone.name}"):
                self.tag_object(domain, demo_tag)
                self.stdout.write(f"  Created: DDNS domain {zone.name} for {domain_scope or 'every server'}")

        # The members of an HA relationship take the daemon and the switch from the relationship
        owners = {}
        for server in servers:
            owner = server.ha_relationship if server.ha_relationship_id else server
            owners.setdefault((type(owner), owner.pk), owner)
        for owner in owners.values():
            owner.d2_daemon = d2_daemon
            owner.ddns_enable_updates = True
            if self.save_validated(owner, f"DDNS settings of {owner.name}"):
                self.stdout.write(f"  DDNS updates on for {owner.name} through {d2_daemon.name}")
        return policy
