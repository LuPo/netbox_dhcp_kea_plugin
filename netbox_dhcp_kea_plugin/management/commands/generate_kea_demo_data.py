"""
Management command to generate demo data for the NetBox DHCP KEA Plugin.

This command creates demo/test data for all plugin models based on the
PLUGINS_CONFIG settings in NetBox's configuration.py.

Usage:
    python manage.py generate_kea_demo_data
    python manage.py generate_kea_demo_data --destination <server or HA relationship name>

Configuration in configuration.py:
    PLUGINS_CONFIG = {
        'netbox_dhcp_kea_plugin': {
            'demo_data': {
                'enabled': True,  # Must be True or use --force
                'vendor_option_spaces': 3,
                'option_definitions_per_space': 5,
                'option_data': 10,
                'client_classes': 5,
                'dhcp_servers': 3,
                'ha_relationships': 1,
                'dhcp_subnets': 5,
            }
        }
    }
"""

import random

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from netbox.plugins.utils import get_plugin_config

from netbox_dhcp_kea_plugin import DHCPKEAConfig
from netbox_dhcp_kea_plugin.demo_data.cleanup import CleanupMixin
from netbox_dhcp_kea_plugin.demo_data.client_classes import ClientClassesMixin
from netbox_dhcp_kea_plugin.demo_data.common import (
    DEMO_DDNS_ZONE,
    DemoDataHelpers,
)
from netbox_dhcp_kea_plugin.demo_data.ddns import DDNSMixin
from netbox_dhcp_kea_plugin.demo_data.ha import HAMixin
from netbox_dhcp_kea_plugin.demo_data.hooks import HooksMixin
from netbox_dhcp_kea_plugin.demo_data.options import OptionsMixin
from netbox_dhcp_kea_plugin.demo_data.prerequisites import PrerequisitesMixin
from netbox_dhcp_kea_plugin.demo_data.reservation_profiles import ReservationProfilesMixin
from netbox_dhcp_kea_plugin.demo_data.servers import ServersMixin
from netbox_dhcp_kea_plugin.demo_data.stork import StorkMixin
from netbox_dhcp_kea_plugin.demo_data.subnets import SubnetsMixin


class Command(
    CleanupMixin,
    PrerequisitesMixin,
    OptionsMixin,
    ClientClassesMixin,
    ServersMixin,
    HAMixin,
    HooksMixin,
    SubnetsMixin,
    ReservationProfilesMixin,
    StorkMixin,
    DDNSMixin,
    DemoDataHelpers,
    BaseCommand,
):
    help = "Generate demo data for the NetBox DHCP KEA Plugin"

    # Every random choice goes through this; handle() seeds it with --seed
    rng = random.Random()

    def add_arguments(self, parser):
        parser.add_argument(
            "--force",
            action="store_true",
            help="Generate demo data even if 'enabled' is False in config",
        )
        parser.add_argument(
            "--clear",
            action="store_true",
            help="Clear existing demo-tagged plugin data before generating new data",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Show what would be created without actually creating anything",
        )
        parser.add_argument(
            "--purge-demo-data",
            action="store_true",
            help="Only delete demo-tagged data without generating new data",
        )
        parser.add_argument(
            "--destination",
            metavar="NAME",
            help=(
                "Put the demo data on an existing DHCP server or HA relationship, by name, instead of "
                "creating servers and HA relationships. An HA relationship takes it on its primary. "
                "The destination itself is not changed or tagged, so --purge-demo-data leaves it in place."
            ),
        )
        parser.add_argument(
            "--seed",
            type=int,
            metavar="N",
            help=(
                "Seed the random choices (lifetimes, which options and classes go on which subnet and pool), "
                "so the same seed on an empty database creates the same demo data."
            ),
        )

    def get_config(self):
        """Get demo data configuration.

        NetBox's get_plugin_config() doesn't deep-merge nested dicts, so we need
        to manually merge user's demo_data settings with our defaults from PluginConfig.
        """
        # Get defaults from PluginConfig.default_settings
        defaults = DHCPKEAConfig.default_settings.get("demo_data", {})

        # Get user config (may be partial or None)
        user_config = get_plugin_config("netbox_dhcp_kea_plugin", "demo_data")

        if user_config is None:
            return defaults

        # Merge user config over defaults
        return {**defaults, **user_config}

    def handle(self, *args, **options):
        config = self.get_config()
        force = options["force"]
        clear = options["clear"]
        dry_run = options["dry_run"]
        purge_demo_data = options["purge_demo_data"]
        destination_name = options.get("destination")
        # None seeds from the system, as before
        self.rng = random.Random(options.get("seed"))

        self.stdout.write(self.style.MIGRATE_HEADING("NetBox DHCP KEA Plugin - Demo Data Generator"))
        self.stdout.write("")

        # Handle --purge-demo-data: only delete, don't generate
        if purge_demo_data:
            self.stdout.write("Purging demo-tagged data only (no generation)...\n")
            with transaction.atomic():
                self.clear_existing_data()
            self.stdout.write("")
            self.stdout.write(self.style.SUCCESS("Demo data purge complete!"))
            return

        # Check if enabled
        if not config["enabled"] and not force:
            raise CommandError(
                "Demo data generation is disabled in PLUGINS_CONFIG. "
                "Set 'enabled': True in the 'demo_data' config or use --force."
            )

        # A wrong name stops the run before anything is created
        destination = self.resolve_destination(destination_name) if destination_name else None

        if dry_run:
            self.stdout.write(self.style.WARNING("DRY RUN MODE - No changes will be made\n"))

        # Show configuration
        self.stdout.write("Configuration:")
        self.stdout.write(f"  - Vendor Option Spaces: {config['vendor_option_spaces']}")
        self.stdout.write(f"  - Option Definitions per Space: {config['option_definitions_per_space']}")
        self.stdout.write(f"  - Option Data: {config['option_data']}")
        self.stdout.write(f"  - Client Classes: {config['client_classes']}")
        if destination:
            self.stdout.write(f"  - Destination: {destination.name} (no servers or HA relationships created)")
        else:
            self.stdout.write(f"  - DHCP Servers: {config['dhcp_servers']}")
            self.stdout.write(f"  - HA Relationships: {config['ha_relationships']}")
        self.stdout.write(f"  - DHCP Subnets: {config['dhcp_subnets']}")
        self.stdout.write("")

        # One transaction: a run that fails half-way, on any error, leaves nothing behind, and a
        # dry run is rolled back as a whole (its prerequisites step still creates the demo tag, a
        # cluster and the management prefix)
        with transaction.atomic():
            self.generate(config, destination, clear=clear, dry_run=dry_run)
            if dry_run:
                transaction.set_rollback(True)
        if dry_run:
            self.stdout.write("Dry run: nothing was saved.")

    def generate(self, config, destination, clear=False, dry_run=False):
        """Create the demo data in dependency order, on `destination` when given."""
        # Clear existing data if requested
        if clear and not dry_run:
            self.clear_existing_data()

        # Check prerequisites
        self.stdout.write("Checking prerequisites...")
        prerequisites = self.get_or_create_prerequisites(config["dhcp_subnets"])

        # Get demo tag from prerequisites (already created there)
        demo_tag = prerequisites.get("demo_tag") if not dry_run else None

        # Create data in dependency order
        vendor_spaces = self.create_vendor_option_spaces(
            config["vendor_option_spaces"],
            prerequisites["manufacturer"],
            demo_tag,
            dry_run=dry_run,
        )

        definitions = self.create_option_definitions(
            vendor_spaces,
            config["option_definitions_per_space"],
            demo_tag,
            dry_run=dry_run,
        )

        option_data_list = self.create_option_data(
            config["option_data"],
            definitions,
            vendor_spaces,
            demo_tag,
            dry_run=dry_run,
        )

        client_classes = self.create_client_classes(
            config["client_classes"],
            option_data_list,
            demo_tag,
            dry_run=dry_run,
        )

        server_classes, delivery_class = [], None
        if config["client_classes"] > 0:
            server_classes, delivery_class = self.create_showcase_classes(option_data_list, demo_tag, dry_run=dry_run)

        if destination:
            servers = [(destination, destination.ha_role or None)]
            ha_relationships = []
            # Classes with "only in additional list" reach the server through subnets and pools
            global_classes = [c for c in client_classes if not c.only_in_additional_list] + server_classes
            if global_classes:
                self.stdout.write(f"\nAssigning client classes to {destination.name}...")
                self.assign_classes([destination], global_classes, dry_run=dry_run)
        else:
            servers = self.create_dhcp_servers(
                config["dhcp_servers"],
                prerequisites["cluster"],
                prerequisites["mgmt_prefix"],
                prerequisites["service_template"],
                client_classes,
                demo_tag,
                dry_run=dry_run,
            )

            ha_relationships = self.create_ha_relationships(
                config["ha_relationships"],
                demo_tag,
                dry_run=dry_run,
            )

            # Assign servers to HA relationships
            self.assign_servers_to_ha(servers, ha_relationships, dry_run=dry_run)

        # Servers configured from their own subnets, classes and global options
        serving = self.serving_servers(servers)
        if not destination and serving and server_classes:
            self.stdout.write("\nAssigning feature client classes to servers...")
            self.assign_classes(serving, server_classes, dry_run=dry_run)

        server_option_data = []
        if config["option_data"] > 0:
            server_option_data = self.create_server_option_data(serving, demo_tag, dry_run=dry_run)

        dhcp_subnets = self.create_dhcp_subnets(
            config["dhcp_subnets"],
            prerequisites["prefixes"],
            servers,
            option_data_list,
            client_classes,
            demo_tag,
            dry_run=dry_run,
        )

        # Create subnet pools with IP ranges and client class restrictions
        subnet_pools = self.create_subnet_pools(
            dhcp_subnets,
            client_classes,
            option_data_list,
            demo_tag,
            dry_run=dry_run,
        )

        # Stork and DDNS change server settings, so the destination is left out of both
        generated_servers = [] if destination else [server for server, _role in servers]
        stork_objects = self.create_stork_demo(generated_servers, demo_tag, dry_run=dry_run)

        if destination:
            # An HA pair shares its DDNS domains, so they go on the relationship
            domain_scope = destination.ha_relationship or destination
        elif ha_relationships and ha_relationships[0].servers.exists():
            domain_scope = ha_relationships[0]
        else:
            domain_scope = serving[0] if serving else None
        ddns_policy = self.create_ddns_demo(generated_servers, domain_scope, demo_tag, dry_run=dry_run)

        self.apply_subnet_features(dhcp_subnets, delivery_class, ddns_policy, demo_tag, dry_run=dry_run)
        reservations = self.create_static_reservations(dhcp_subnets, demo_tag, dry_run=dry_run)
        reservation_profiles = self.create_reservation_profiles(
            reservations,
            option_data_list,
            prerequisites["manufacturer"],
            demo_tag,
            with_class=config["client_classes"] > 0,
            dry_run=dry_run,
        )
        self.assign_subnet_classes_to_servers(dhcp_subnets, dry_run=dry_run)

        # Create hook groups; only generated servers get them, a destination keeps its own hooks
        hook_groups = self.create_hook_groups(
            [] if destination else servers,
            demo_tag,
            dry_run=dry_run,
        )

        # Summary
        self.stdout.write("")
        self.stdout.write(self.style.SUCCESS("Demo data generation complete!"))
        if not dry_run:
            self.stdout.write("")
            self.stdout.write("Summary:")
            self.stdout.write(f"  - Vendor Option Spaces: {len(vendor_spaces)}")
            self.stdout.write(f"  - Option Definitions: {len(definitions)}")
            self.stdout.write(f"  - Option Data: {len(option_data_list) + len(server_option_data)}")
            self.stdout.write(f"  - Client Classes: {len(client_classes) + len(server_classes) + bool(delivery_class)}")
            if destination:
                self.stdout.write(f"  - Destination: {destination.name}")
            else:
                self.stdout.write(f"  - DHCP Servers: {len(servers)}")
                self.stdout.write(f"  - HA Relationships: {len(ha_relationships)}")
            self.stdout.write(f"  - DHCP Subnets: {len(dhcp_subnets)}")
            self.stdout.write(f"  - Subnet Pools: {len(subnet_pools)}")
            self.stdout.write(f"  - Static Reservations: {len(reservations)}")
            self.stdout.write(f"  - Reservation Profiles: {len(reservation_profiles)}")
            self.stdout.write(f"  - Hook Groups: {len(hook_groups)}")
            if stork_objects:
                self.stdout.write(f"  - Stork: {', '.join(str(obj) for obj in stork_objects)}")
            if ddns_policy is not None:
                self.stdout.write(f"  - DDNS: zone {DEMO_DDNS_ZONE}, policy '{ddns_policy.name}'")
            if destination:
                self.stdout.write(
                    "  The destination's own settings (hook groups, Stork, DDNS switches) were not changed."
                )
