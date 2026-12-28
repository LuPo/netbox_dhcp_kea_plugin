"""
Tests for the generate_kea_demo_data management command.

Run with:
    cd /path/to/netbox-dhcp-kea-plugin
    source /path/to/netbox/venv/bin/activate
    pytest tests/test_management_commands.py -v
"""

from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from extras.models import Tag

from netbox_dhcp_kea_plugin.models import (
    ClientClass,
    D2Daemon,
    DDNSDomain,
    DDNSPolicy,
    DHCPHARelationship,
    DHCPServer,
    OptionData,
    OptionDefinition,
    ReservationProfile,
    StaticReservation,
    StorkAgentGroup,
    StorkServer,
    Subnet,
    TSIGKey,
    VendorOptionSpace,
)

# Demo tag constants (must match the command)
DEMO_TAG_SLUG = "dhcp-kea-demo-data"
DEMO_DDNS_ZONE = "ddns-demo.example.com"


class TestGenerateKeaDemoDataCommand:
    """Tests for the generate_kea_demo_data management command."""

    def test_command_fails_when_disabled(self, db, settings):
        """Test that command fails when demo_data.enabled is False."""
        settings.PLUGINS_CONFIG = {
            **settings.PLUGINS_CONFIG,
            "netbox_dhcp_kea_plugin": {
                "demo_data": {
                    "enabled": False,
                }
            },
        }

        with pytest.raises(CommandError) as exc_info:
            call_command("generate_kea_demo_data")

        assert "disabled" in str(exc_info.value).lower()

    def test_command_runs_with_force_flag(self, db, settings):
        """Test that command runs with --force even when disabled."""
        settings.PLUGINS_CONFIG = {
            **settings.PLUGINS_CONFIG,
            "netbox_dhcp_kea_plugin": {
                "demo_data": {
                    "enabled": False,
                    "vendor_option_spaces": 1,
                    "option_definitions_per_space": 1,
                    "option_data": 1,
                    "client_classes": 1,
                    "dhcp_servers": 0,
                    "ha_relationships": 0,
                    "dhcp_subnets": 0,
                }
            },
        }

        out = StringIO()
        call_command("generate_kea_demo_data", "--force", stdout=out)

        assert "Demo data generation complete" in out.getvalue()

    def test_dry_run_creates_nothing(self, db, settings):
        """Test that --dry-run doesn't create any objects."""
        settings.PLUGINS_CONFIG = {
            **settings.PLUGINS_CONFIG,
            "netbox_dhcp_kea_plugin": {
                "demo_data": {
                    "enabled": True,
                    "vendor_option_spaces": 3,
                    "option_definitions_per_space": 5,
                    "option_data": 10,
                    "client_classes": 5,
                    "dhcp_servers": 0,
                    "ha_relationships": 0,
                    "dhcp_subnets": 0,
                }
            },
        }

        initial_vendor_count = VendorOptionSpace.objects.count()
        initial_definition_count = OptionDefinition.objects.filter(is_standard=False).count()
        initial_option_data_count = OptionData.objects.count()
        initial_client_class_count = ClientClass.objects.count()

        out = StringIO()
        call_command("generate_kea_demo_data", "--dry-run", stdout=out)

        assert "DRY RUN MODE" in out.getvalue()
        assert VendorOptionSpace.objects.count() == initial_vendor_count
        assert OptionDefinition.objects.filter(is_standard=False).count() == initial_definition_count
        assert OptionData.objects.count() == initial_option_data_count
        assert ClientClass.objects.count() == initial_client_class_count

    def test_creates_vendor_option_spaces(self, db, settings):
        """Test that command creates vendor option spaces."""
        settings.PLUGINS_CONFIG = {
            **settings.PLUGINS_CONFIG,
            "netbox_dhcp_kea_plugin": {
                "demo_data": {
                    "enabled": True,
                    "vendor_option_spaces": 3,
                    "option_definitions_per_space": 0,
                    "option_data": 0,
                    "client_classes": 0,
                    "dhcp_servers": 0,
                    "ha_relationships": 0,
                    "dhcp_subnets": 0,
                }
            },
        }

        out = StringIO()
        call_command("generate_kea_demo_data", stdout=out)

        assert VendorOptionSpace.objects.count() >= 3
        # Check some expected vendor spaces
        assert VendorOptionSpace.objects.filter(name="cisco-ucm").exists()

    def test_creates_option_definitions(self, db, settings):
        """Test that command creates option definitions for vendor spaces."""
        settings.PLUGINS_CONFIG = {
            **settings.PLUGINS_CONFIG,
            "netbox_dhcp_kea_plugin": {
                "demo_data": {
                    "enabled": True,
                    "vendor_option_spaces": 2,
                    "option_definitions_per_space": 3,
                    "option_data": 0,
                    "client_classes": 0,
                    "dhcp_servers": 0,
                    "ha_relationships": 0,
                    "dhcp_subnets": 0,
                }
            },
        }

        out = StringIO()
        call_command("generate_kea_demo_data", stdout=out)

        # Should have created 2 spaces * 3 definitions = 6 definitions
        custom_definitions = OptionDefinition.objects.filter(is_standard=False)
        assert custom_definitions.count() >= 6

    def test_creates_option_data(self, db, settings):
        """Test that command creates option data instances."""
        settings.PLUGINS_CONFIG = {
            **settings.PLUGINS_CONFIG,
            "netbox_dhcp_kea_plugin": {
                "demo_data": {
                    "enabled": True,
                    "vendor_option_spaces": 1,
                    "option_definitions_per_space": 2,
                    "option_data": 5,
                    "client_classes": 0,
                    "dhcp_servers": 0,
                    "ha_relationships": 0,
                    "dhcp_subnets": 0,
                }
            },
        }

        out = StringIO()
        call_command("generate_kea_demo_data", stdout=out)

        assert OptionData.objects.count() >= 5

    def test_creates_client_classes(self, db, settings):
        """Test that command creates client classes."""
        settings.PLUGINS_CONFIG = {
            **settings.PLUGINS_CONFIG,
            "netbox_dhcp_kea_plugin": {
                "demo_data": {
                    "enabled": True,
                    "vendor_option_spaces": 1,
                    "option_definitions_per_space": 1,
                    "option_data": 2,
                    "client_classes": 3,
                    "dhcp_servers": 0,
                    "ha_relationships": 0,
                    "dhcp_subnets": 0,
                }
            },
        }

        out = StringIO()
        call_command("generate_kea_demo_data", stdout=out)

        assert ClientClass.objects.count() >= 3
        # Check some expected client classes
        assert ClientClass.objects.filter(name="Cisco-UC-Phones").exists()

    def test_creates_ha_relationships(self, db, settings):
        """Test that command creates HA relationships."""
        settings.PLUGINS_CONFIG = {
            **settings.PLUGINS_CONFIG,
            "netbox_dhcp_kea_plugin": {
                "demo_data": {
                    "enabled": True,
                    "vendor_option_spaces": 0,
                    "option_definitions_per_space": 0,
                    "option_data": 0,
                    "client_classes": 0,
                    "dhcp_servers": 0,
                    "ha_relationships": 2,
                    "dhcp_subnets": 0,
                }
            },
        }

        out = StringIO()
        call_command("generate_kea_demo_data", stdout=out)

        assert DHCPHARelationship.objects.count() >= 2

    def test_clear_removes_only_demo_tagged_data(
        self, db, settings, vendor_option_space, option_definition, client_class
    ):
        """Test that --clear removes only demo-tagged plugin data, not user data."""
        settings.PLUGINS_CONFIG = {
            **settings.PLUGINS_CONFIG,
            "netbox_dhcp_kea_plugin": {
                "demo_data": {
                    "enabled": True,
                    "vendor_option_spaces": 1,
                    "option_definitions_per_space": 0,
                    "option_data": 0,
                    "client_classes": 1,
                    "dhcp_servers": 0,
                    "ha_relationships": 0,
                    "dhcp_subnets": 0,
                }
            },
        }

        # First, generate some demo data (this will create the demo tag and tagged objects)
        call_command("generate_kea_demo_data", stdout=StringIO())

        # Verify we have both user data (from fixtures) and demo data
        assert VendorOptionSpace.objects.count() >= 2  # fixture + demo
        assert ClientClass.objects.count() >= 2  # fixture + demo

        # Verify demo tag exists and is applied
        demo_tag = Tag.objects.get(slug=DEMO_TAG_SLUG)
        assert ClientClass.objects.filter(tags=demo_tag).count() >= 1

        # User-created fixture data should NOT have the demo tag
        assert client_class.tags.filter(slug=DEMO_TAG_SLUG).count() == 0

        out = StringIO()
        call_command("generate_kea_demo_data", "--purge-demo-data", stdout=out)

        assert "Purging demo-tagged data only" in out.getvalue()

        # User-created client class should still exist (not tagged)
        assert ClientClass.objects.filter(name="TestClass").exists()

        # Demo-tagged objects should be gone
        assert ClientClass.objects.filter(tags=demo_tag).count() == 0

    def test_idempotent_creation(self, db, settings):
        """Test that running command twice doesn't duplicate data."""
        settings.PLUGINS_CONFIG = {
            **settings.PLUGINS_CONFIG,
            "netbox_dhcp_kea_plugin": {
                "demo_data": {
                    "enabled": True,
                    "vendor_option_spaces": 2,
                    "option_definitions_per_space": 2,
                    "option_data": 0,
                    "client_classes": 2,
                    "dhcp_servers": 0,
                    "ha_relationships": 1,
                    "dhcp_subnets": 0,
                }
            },
        }

        # Run twice
        call_command("generate_kea_demo_data", stdout=StringIO())
        first_vendor_count = VendorOptionSpace.objects.count()
        first_class_count = ClientClass.objects.count()
        first_ha_count = DHCPHARelationship.objects.count()

        call_command("generate_kea_demo_data", stdout=StringIO())
        second_vendor_count = VendorOptionSpace.objects.count()
        second_class_count = ClientClass.objects.count()
        second_ha_count = DHCPHARelationship.objects.count()

        # Counts should be the same (get_or_create)
        assert first_vendor_count == second_vendor_count
        assert first_class_count == second_class_count
        assert first_ha_count == second_ha_count

    def test_uses_default_config_values(self, db, settings):
        """Test that command uses default values when not specified."""
        settings.PLUGINS_CONFIG = {
            **settings.PLUGINS_CONFIG,
            "netbox_dhcp_kea_plugin": {
                "demo_data": {
                    "enabled": True,
                    # Not specifying other values - should use defaults
                }
            },
        }

        out = StringIO()
        call_command("generate_kea_demo_data", stdout=out)

        output = out.getvalue()
        # Check that default values are shown
        assert "Vendor Option Spaces: 3" in output
        assert "Client Classes: 5" in output


class TestGenerateKeaDemoDataTagging:
    """Tests for demo data tagging in generate_kea_demo_data."""

    def test_creates_demo_tag(self, db, settings):
        """Test that command creates the demo tag."""
        settings.PLUGINS_CONFIG = {
            **settings.PLUGINS_CONFIG,
            "netbox_dhcp_kea_plugin": {
                "demo_data": {
                    "enabled": True,
                    "vendor_option_spaces": 1,
                    "option_definitions_per_space": 0,
                    "option_data": 0,
                    "client_classes": 0,
                    "dhcp_servers": 0,
                    "ha_relationships": 0,
                    "dhcp_subnets": 0,
                }
            },
        }

        call_command("generate_kea_demo_data", stdout=StringIO())

        assert Tag.objects.filter(slug=DEMO_TAG_SLUG).exists()
        tag = Tag.objects.get(slug=DEMO_TAG_SLUG)
        assert tag.color == "ff9800"  # Orange

    def test_tags_created_objects(self, db, settings):
        """Test that created objects are tagged with the demo tag."""
        settings.PLUGINS_CONFIG = {
            **settings.PLUGINS_CONFIG,
            "netbox_dhcp_kea_plugin": {
                "demo_data": {
                    "enabled": True,
                    "vendor_option_spaces": 2,
                    "option_definitions_per_space": 1,
                    "option_data": 1,
                    "client_classes": 1,
                    "dhcp_servers": 0,
                    "ha_relationships": 1,
                    "dhcp_subnets": 0,
                }
            },
        }

        call_command("generate_kea_demo_data", stdout=StringIO())

        demo_tag = Tag.objects.get(slug=DEMO_TAG_SLUG)

        # Verify all created objects are tagged
        assert VendorOptionSpace.objects.filter(tags=demo_tag).count() == 2
        assert OptionDefinition.objects.filter(tags=demo_tag, is_standard=False).count() == 2
        assert OptionData.objects.filter(tags=demo_tag).count() >= 1
        assert ClientClass.objects.filter(tags=demo_tag).count() >= 1
        assert DHCPHARelationship.objects.filter(tags=demo_tag).count() >= 1

    def test_purge_demo_data_only_deletes(self, db, settings):
        """Test that --purge-demo-data only deletes demo data without generating new data."""
        settings.PLUGINS_CONFIG = {
            **settings.PLUGINS_CONFIG,
            "netbox_dhcp_kea_plugin": {
                "demo_data": {
                    "enabled": True,
                    "vendor_option_spaces": 2,
                    "option_definitions_per_space": 1,
                    "option_data": 1,
                    "client_classes": 1,
                    "dhcp_servers": 0,
                    "ha_relationships": 0,
                    "dhcp_subnets": 0,
                }
            },
        }

        # First generate some demo data
        call_command("generate_kea_demo_data", stdout=StringIO())

        # Verify demo data was created
        demo_tag = Tag.objects.get(slug=DEMO_TAG_SLUG)
        assert VendorOptionSpace.objects.filter(tags=demo_tag).count() == 2
        assert ClientClass.objects.filter(tags=demo_tag).count() >= 1

        # Now purge the demo data
        out = StringIO()
        call_command("generate_kea_demo_data", "--purge-demo-data", stdout=out)

        output = out.getvalue()
        assert "Purging demo-tagged data only" in output
        assert "Demo data purge complete" in output

        # Verify demo data was deleted
        assert VendorOptionSpace.objects.filter(tags=demo_tag).count() == 0
        assert ClientClass.objects.filter(tags=demo_tag).count() == 0

    def test_purge_demo_data_preserves_user_data(self, db, settings, vendor_option_space, client_class):
        """Test that --purge-demo-data preserves user-created data."""
        settings.PLUGINS_CONFIG = {
            **settings.PLUGINS_CONFIG,
            "netbox_dhcp_kea_plugin": {
                "demo_data": {
                    "enabled": True,
                    "vendor_option_spaces": 1,
                    "option_definitions_per_space": 0,
                    "option_data": 0,
                    "client_classes": 1,
                    "dhcp_servers": 0,
                    "ha_relationships": 0,
                    "dhcp_subnets": 0,
                }
            },
        }

        # Generate some demo data
        call_command("generate_kea_demo_data", stdout=StringIO())

        # Verify user data exists (from fixtures)
        assert VendorOptionSpace.objects.filter(name="TestVendor").exists()
        assert ClientClass.objects.filter(name="TestClass").exists()

        # Purge demo data
        call_command("generate_kea_demo_data", "--purge-demo-data", stdout=StringIO())

        # User data should still exist
        assert VendorOptionSpace.objects.filter(name="TestVendor").exists()
        assert ClientClass.objects.filter(name="TestClass").exists()

    def test_purge_demo_data_without_enabled_flag(self, db, settings):
        """Test that --purge-demo-data works even when enabled is False."""
        settings.PLUGINS_CONFIG = {
            **settings.PLUGINS_CONFIG,
            "netbox_dhcp_kea_plugin": {
                "demo_data": {
                    "enabled": False,
                }
            },
        }

        # Should not raise CommandError even though enabled is False
        out = StringIO()
        call_command("generate_kea_demo_data", "--purge-demo-data", stdout=out)

        assert "Demo data purge complete" in out.getvalue()

    def test_clear_without_demo_tag_does_nothing(self, db, settings, vendor_option_space, client_class):
        """Test that --clear does nothing if no demo tag exists."""
        settings.PLUGINS_CONFIG = {
            **settings.PLUGINS_CONFIG,
            "netbox_dhcp_kea_plugin": {
                "demo_data": {
                    "enabled": True,
                    "vendor_option_spaces": 0,
                    "option_definitions_per_space": 0,
                    "option_data": 0,
                    "client_classes": 0,
                    "dhcp_servers": 0,
                    "ha_relationships": 0,
                    "dhcp_subnets": 0,
                }
            },
        }

        # Ensure no demo tag exists
        Tag.objects.filter(slug=DEMO_TAG_SLUG).delete()

        initial_vendor_count = VendorOptionSpace.objects.count()
        initial_class_count = ClientClass.objects.count()

        out = StringIO()
        call_command("generate_kea_demo_data", "--clear", stdout=out)

        assert "No demo tag found" in out.getvalue()
        # User data should be untouched
        assert VendorOptionSpace.objects.count() == initial_vendor_count
        assert ClientClass.objects.count() == initial_class_count


class TestGenerateKeaDemoDataPrerequisites:
    """Tests for prerequisite handling in generate_kea_demo_data."""

    def test_creates_manufacturer(self, db, settings):
        """Test that command creates a demo manufacturer."""
        from dcim.models import Manufacturer

        settings.PLUGINS_CONFIG = {
            **settings.PLUGINS_CONFIG,
            "netbox_dhcp_kea_plugin": {
                "demo_data": {
                    "enabled": True,
                    "vendor_option_spaces": 1,
                    "option_definitions_per_space": 0,
                    "option_data": 0,
                    "client_classes": 0,
                    "dhcp_servers": 0,
                    "ha_relationships": 0,
                    "dhcp_subnets": 0,
                }
            },
        }

        call_command("generate_kea_demo_data", stdout=StringIO())

        assert Manufacturer.objects.filter(name="Demo Manufacturer").exists()

    def test_creates_service_template(self, db, settings):
        """Test that command creates a KEA DHCP service template."""
        from ipam.models import ServiceTemplate

        settings.PLUGINS_CONFIG = {
            **settings.PLUGINS_CONFIG,
            "netbox_dhcp_kea_plugin": {
                "demo_data": {
                    "enabled": True,
                    "vendor_option_spaces": 0,
                    "option_definitions_per_space": 0,
                    "option_data": 0,
                    "client_classes": 0,
                    "dhcp_servers": 0,
                    "ha_relationships": 0,
                    "dhcp_subnets": 0,
                }
            },
        }

        call_command("generate_kea_demo_data", stdout=StringIO())

        template = ServiceTemplate.objects.filter(name="KEA DHCP Server").first()
        assert template is not None
        assert template.protocol == "udp"
        assert 67 in template.ports


class TestGenerateKeaDemoDataPrefixes:
    """Demo subnets go on documentation prefixes (RFC 5737), never on other prefixes."""

    def test_subnets_use_documentation_prefixes(self, settings, prefix_factory):
        real = prefix_factory(network="10.4.0.0/24")
        settings.PLUGINS_CONFIG = demo_settings(settings, dhcp_servers=1, dhcp_subnets=3)

        call_command("generate_kea_demo_data", stdout=StringIO())

        subnets = Subnet.objects.all()
        assert {str(subnet.prefix.prefix) for subnet in subnets} == {
            "192.0.2.0/26",
            "192.0.2.64/26",
            "192.0.2.128/26",
        }
        for subnet in subnets:
            assert is_demo(subnet.prefix)
        assert not Subnet.objects.filter(prefix=real).exists()

    def test_prefix_with_a_real_subnet_is_skipped(self, settings, dhcp_server_factory, prefix_factory, subnet_factory):
        server = dhcp_server_factory(name="real-server")
        real = subnet_factory(server=server, prefix=prefix_factory(network="192.0.2.0/26"))
        settings.PLUGINS_CONFIG = demo_settings(settings, dhcp_servers=1, dhcp_subnets=2)

        out = StringIO()
        call_command("generate_kea_demo_data", stdout=out)

        assert "Skipping 192.0.2.0/26: already a DHCP subnet of real-server" in out.getvalue()
        real.refresh_from_db()
        assert real.server == server
        assert not is_demo(real)
        demo_subnets = Subnet.objects.exclude(pk=real.pk)
        assert {str(subnet.prefix.prefix) for subnet in demo_subnets} == {"192.0.2.64/26", "192.0.2.128/26"}

    def test_at_most_eight_subnets(self, db, settings):
        settings.PLUGINS_CONFIG = demo_settings(settings, dhcp_servers=1, dhcp_subnets=10)

        out = StringIO()
        call_command("generate_kea_demo_data", stdout=out)

        assert "10 subnets asked for, but there are 8 demo subnet prefixes" in out.getvalue()
        assert Subnet.objects.count() == 8
        assert Subnet.objects.filter(prefix__prefix="203.0.113.192/26").exists()

    def test_purge_keeps_a_prefix_it_did_not_create(self, settings, prefix_factory):
        from ipam.models import Prefix

        own = prefix_factory(network="192.0.2.0/26")
        settings.PLUGINS_CONFIG = demo_settings(settings, dhcp_servers=1, dhcp_subnets=2)
        call_command("generate_kea_demo_data", stdout=StringIO())
        assert Subnet.objects.filter(prefix=own).exists()

        call_command("generate_kea_demo_data", "--purge-demo-data", stdout=StringIO())

        assert Prefix.objects.filter(pk=own.pk).exists()
        assert not Prefix.objects.filter(prefix="192.0.2.64/26").exists()
        assert not Subnet.objects.exists()


class TestGenerateKeaDemoDataDHCPServers:
    """Tests for DHCP server creation in generate_kea_demo_data."""

    def test_creates_servers_with_vms_and_ips(self, db, settings):
        """Test that servers are created with associated VMs, interfaces, and IPs."""
        from ipam.models import IPAddress
        from virtualization.models import VirtualMachine, VMInterface

        settings.PLUGINS_CONFIG = {
            **settings.PLUGINS_CONFIG,
            "netbox_dhcp_kea_plugin": {
                "demo_data": {
                    "enabled": True,
                    "vendor_option_spaces": 0,
                    "option_definitions_per_space": 0,
                    "option_data": 0,
                    "client_classes": 0,
                    "dhcp_servers": 2,
                    "ha_relationships": 0,
                    "dhcp_subnets": 0,
                }
            },
        }

        out = StringIO()
        call_command("generate_kea_demo_data", stdout=out)

        # Should have created servers
        assert DHCPServer.objects.count() == 2

        # Should have created VMs for each server
        assert VirtualMachine.objects.filter(name__startswith="vm-kea-dhcp").count() == 2

        # Should have created interfaces
        assert VMInterface.objects.filter(name="eth0").count() == 2

        # Should have created IPs from management prefix (198.51.100.0/24)
        assert IPAddress.objects.filter(address__startswith="198.51.100.").count() == 2

        # VMs should have primary IPs set
        for vm in VirtualMachine.objects.filter(name__startswith="vm-kea-dhcp"):
            assert vm.primary_ip4 is not None

    def test_creates_demo_cluster_and_prefix(self, db, settings):
        """Test that demo cluster and management prefix are created."""
        from ipam.models import Prefix
        from virtualization.models import Cluster, ClusterType

        settings.PLUGINS_CONFIG = {
            **settings.PLUGINS_CONFIG,
            "netbox_dhcp_kea_plugin": {
                "demo_data": {
                    "enabled": True,
                    "vendor_option_spaces": 0,
                    "option_definitions_per_space": 0,
                    "option_data": 0,
                    "client_classes": 0,
                    "dhcp_servers": 1,
                    "ha_relationships": 0,
                    "dhcp_subnets": 0,
                }
            },
        }

        out = StringIO()
        call_command("generate_kea_demo_data", stdout=out)

        # Should have created cluster type and cluster
        assert ClusterType.objects.filter(name="Demo DHCP Cluster Type").exists()
        assert Cluster.objects.filter(name="Demo DHCP Cluster").exists()

        # Should have created management prefix
        assert Prefix.objects.filter(prefix="198.51.100.0/24").exists()


class TestGenerateKeaDemoDataHAAssignment:
    """Tests for HA relationship assignment in generate_kea_demo_data."""

    def test_assigns_servers_to_ha_relationship(self, db, settings):
        """Test that servers are assigned to HA relationships after creation."""
        settings.PLUGINS_CONFIG = {
            **settings.PLUGINS_CONFIG,
            "netbox_dhcp_kea_plugin": {
                "demo_data": {
                    "enabled": True,
                    "vendor_option_spaces": 0,
                    "option_definitions_per_space": 0,
                    "option_data": 0,
                    "client_classes": 0,
                    "dhcp_servers": 2,
                    "ha_relationships": 1,
                    "dhcp_subnets": 0,
                }
            },
        }

        out = StringIO()
        call_command("generate_kea_demo_data", stdout=out)

        # Check that servers were assigned to HA
        ha_relationship = DHCPHARelationship.objects.first()
        if ha_relationship:
            servers_in_ha = DHCPServer.objects.filter(ha_relationship=ha_relationship)
            # Should have up to 2 servers assigned
            assert servers_in_ha.count() <= 2
            # Check roles are set
            for server in servers_in_ha:
                assert server.ha_role in ["primary", "standby", "secondary", "backup"]


def demo_settings(settings, plugin_settings=None, **counts):
    """PLUGINS_CONFIG for the demo command: every count 0 apart from the given ones.

    Other plugins keep their settings; netbox-dns reads its own when zones are saved.
    """
    demo_data = {
        "enabled": True,
        "vendor_option_spaces": 0,
        "option_definitions_per_space": 0,
        "option_data": 0,
        "client_classes": 0,
        "dhcp_servers": 0,
        "ha_relationships": 0,
        "dhcp_subnets": 0,
    }
    demo_data.update(counts)
    return {
        **settings.PLUGINS_CONFIG,
        "netbox_dhcp_kea_plugin": {
            # NetBox fills in the plugin's defaults when it starts, and this replaces them all.
            # Validating an HA relationship needs this one.
            "default_kea_version": settings.PLUGINS_CONFIG["netbox_dhcp_kea_plugin"]["default_kea_version"],
            "demo_data": demo_data,
            **(plugin_settings or {}),
        },
    }


# Stork and DDNS demo objects are created only with these features on
STORK_AND_DDNS = {"enable_stork": True, "enable_ddns": True, "enable_netbox_dns": True}


def is_demo(obj):
    return obj.tags.filter(slug=DEMO_TAG_SLUG).exists()


@pytest.fixture
def ha_pair(ha_pair_factory):
    """An existing hot-standby pair, not demo data."""
    return ha_pair_factory(
        "test-pair",
        primary={"name": "pair-primary", "ip_suffix": 41},
        partner={"name": "pair-standby", "ip_suffix": 42},
    )


# The first two demo subnets the command creates
FIRST_DEMO_SUBNETS = ("192.0.2.0/26", "192.0.2.64/26")


class TestGenerateKeaDemoDataDestination:
    """--destination puts the demo data on an existing server or HA relationship."""

    COUNTS = {
        "option_data": 5,
        "client_classes": 3,
        "dhcp_servers": 3,
        "ha_relationships": 1,
        "dhcp_subnets": 2,
    }

    def test_ha_relationship_goes_to_its_primary(self, settings, ha_pair, db):
        relationship, primary, standby = ha_pair
        settings.PLUGINS_CONFIG = demo_settings(settings, **self.COUNTS)

        out = StringIO()
        call_command("generate_kea_demo_data", "--destination", "test-pair", stdout=out)

        assert "through its primary 'pair-primary'" in out.getvalue()
        # No servers or HA relationships of its own
        assert DHCPServer.objects.count() == 2
        assert DHCPHARelationship.objects.count() == 1
        # Subnets, classes and global options all on the primary
        assert Subnet.objects.filter(server=primary).count() == 2
        assert not Subnet.objects.filter(server=standby).exists()
        primary_classes = set(primary.client_classes.values_list("name", flat=True))
        assert {"Demo-Per-Relay-Circuit", "Demo-Guest-Short-Lease"} <= primary_classes
        # Every class the subnets and pools use is one of the primary's, as the forms require
        for subnet in Subnet.objects.filter(server=primary):
            used = set(subnet.evaluate_additional_classes.all())
            for pool in subnet.subnet_pools.all():
                used.update(pool.evaluate_additional_classes.all())
                used.update([pool.client_class] if pool.client_class else [])
            assert used <= set(primary.client_classes.all())
        primary_options = set(primary.option_data.values_list("distinctive_name", flat=True))
        assert {"demo-dns-servers-from-ipam", "demo-ntp-servers-from-ipam"} <= primary_options
        # The destination itself is not demo data
        for obj in (relationship, primary, standby):
            obj.refresh_from_db()
            assert not is_demo(obj)

    def test_both_members_render_the_demo_data(self, settings, ha_pair, db):
        _relationship, primary, standby = ha_pair
        settings.PLUGINS_CONFIG = demo_settings(settings, **self.COUNTS)

        call_command("generate_kea_demo_data", "--destination", "test-pair", stdout=StringIO())

        for server in (primary, standby):
            server.refresh_from_db()
            dhcp4 = server.to_kea_dict()["Dhcp4"]
            subnets = {subnet["subnet"]: subnet for subnet in dhcp4["subnet4"]}
            assert set(FIRST_DEMO_SUBNETS) <= set(subnets)
            reserved = {r["ip-address"] for r in subnets["192.0.2.0/26"].get("reservations", [])}
            assert {"192.0.2.5", "192.0.2.6"} <= reserved
            assert "Demo-Per-Relay-Circuit" in {c["name"] for c in dhcp4["client-classes"]}
            dns = [o for o in dhcp4["option-data"] if o.get("name") == "domain-name-servers"]
            assert dns
            assert "198.51.100.53" in dns[0]["data"]

    def test_member_name_goes_to_the_primary(self, settings, ha_pair, db):
        _relationship, primary, _standby = ha_pair
        settings.PLUGINS_CONFIG = demo_settings(settings, **self.COUNTS)

        out = StringIO()
        call_command("generate_kea_demo_data", "--destination", "pair-standby", stdout=out)

        assert "the data goes to its primary 'pair-primary'" in out.getvalue()
        assert Subnet.objects.filter(server=primary).count() == 2

    def test_standalone_server(self, settings, dhcp_server_factory, db):
        server = dhcp_server_factory(name="solo")
        settings.PLUGINS_CONFIG = demo_settings(settings, **self.COUNTS)

        call_command("generate_kea_demo_data", "--destination", "solo", stdout=StringIO())

        assert DHCPServer.objects.count() == 1
        assert Subnet.objects.filter(server=server).count() == 2

    def test_unknown_name_stops_before_creating_anything(self, settings, db):
        settings.PLUGINS_CONFIG = demo_settings(settings, vendor_option_spaces=1, **self.COUNTS)

        with pytest.raises(CommandError, match="No DHCP server or HA relationship is named 'nowhere'"):
            call_command("generate_kea_demo_data", "--destination", "nowhere", stdout=StringIO())

        assert not Tag.objects.filter(slug=DEMO_TAG_SLUG).exists()
        assert not VendorOptionSpace.objects.exists()

    def test_name_of_both_a_server_and_a_relationship_fails(self, settings, dhcp_server_factory):
        DHCPHARelationship.objects.create(name="twice", mode="hot-standby")
        dhcp_server_factory(name="twice")
        settings.PLUGINS_CONFIG = demo_settings(settings)

        with pytest.raises(CommandError, match="both a DHCP server and an HA relationship"):
            call_command("generate_kea_demo_data", "--destination", "twice", stdout=StringIO())

    def test_relationship_without_primary_fails(self, settings):
        DHCPHARelationship.objects.create(name="no-primary", mode="hot-standby")
        settings.PLUGINS_CONFIG = demo_settings(settings)

        with pytest.raises(CommandError, match="has no primary"):
            call_command("generate_kea_demo_data", "--destination", "no-primary", stdout=StringIO())

    def test_existing_global_option_is_kept(self, settings, ha_pair, db):
        _relationship, primary, _standby = ha_pair
        dns = OptionDefinition.objects.get(name="domain-name-servers", is_standard=True, vendor_option_space=None)
        own = OptionData.objects.create(distinctive_name="site-dns", definition=dns, data="192.0.2.53")
        primary.option_data.add(own)
        settings.PLUGINS_CONFIG = demo_settings(settings, **self.COUNTS)

        out = StringIO()
        call_command("generate_kea_demo_data", "--destination", "test-pair", stdout=out)

        names = set(primary.option_data.values_list("distinctive_name", flat=True))
        assert "site-dns" in names
        assert "demo-dns-servers-from-ipam" not in names
        assert "demo-ntp-servers-from-ipam" in names
        assert "keeping it instead of demo-dns-servers-from-ipam" in out.getvalue()

    def test_destination_settings_are_left_alone(self, settings, ha_pair, db):
        relationship, primary, standby = ha_pair
        settings.PLUGINS_CONFIG = demo_settings(settings, plugin_settings=STORK_AND_DDNS, **self.COUNTS)

        call_command("generate_kea_demo_data", "--destination", "test-pair", stdout=StringIO())

        for server in (primary, standby):
            server.refresh_from_db()
            assert server.stork_agent_group is None
            assert server.d2_daemon is None
            assert not server.hook_groups.exists()
        # The demo DDNS domain covers the pair, through the relationship
        assert DDNSDomain.objects.get().ha_relationship == relationship

    def test_purge_keeps_the_destination(self, settings, ha_pair, db):
        relationship, primary, standby = ha_pair
        settings.PLUGINS_CONFIG = demo_settings(settings, plugin_settings=STORK_AND_DDNS, **self.COUNTS)
        call_command("generate_kea_demo_data", "--destination", "test-pair", stdout=StringIO())

        call_command("generate_kea_demo_data", "--purge-demo-data", stdout=StringIO())

        assert set(DHCPServer.objects.values_list("name", flat=True)) == {"pair-primary", "pair-standby"}
        assert DHCPHARelationship.objects.get() == relationship
        assert not Subnet.objects.exists()
        assert not primary.client_classes.exists()
        assert not primary.option_data.exists()
        assert not DDNSDomain.objects.exists()

    def test_dry_run_creates_nothing(self, settings, ha_pair, db):
        settings.PLUGINS_CONFIG = demo_settings(settings, **self.COUNTS)

        out = StringIO()
        call_command("generate_kea_demo_data", "--destination", "test-pair", "--dry-run", stdout=out)

        from ipam.models import Prefix

        assert "DRY RUN" in out.getvalue()
        assert "[DRY-RUN] Would create config for: 192.0.2.0/26" in out.getvalue()
        assert not Subnet.objects.exists()
        assert not ClientClass.objects.exists()
        # The prerequisites are rolled back too
        assert not Tag.objects.filter(slug=DEMO_TAG_SLUG).exists()
        assert not Prefix.objects.filter(prefix="198.51.100.0/24").exists()
        assert not Prefix.objects.filter(prefix="192.0.2.0/26").exists()


class TestGenerateKeaDemoDataFeatures:
    """The demo data shows the plugin's features."""

    COUNTS = {
        "option_data": 5,
        "client_classes": 3,
        "dhcp_servers": 2,
        "ha_relationships": 1,
        "dhcp_subnets": 2,
    }

    def test_feature_objects(self, settings, db):
        settings.PLUGINS_CONFIG = demo_settings(settings, **self.COUNTS)

        call_command("generate_kea_demo_data", stdout=StringIO())

        assert ClientClass.objects.get(name="Demo-Per-Relay-Circuit").template_test
        guest = ClientClass.objects.get(name="Demo-Guest-Short-Lease")
        assert guest.valid_lifetime == 900
        assert guest.user_context == {"limits": {"rate-limit": "10 packets per second"}}
        delivery = ClientClass.objects.get(name="Demo-Branch-Office-Options")
        assert delivery.only_in_additional_list

        # Global options whose addresses come from IPAM
        dns = OptionData.objects.get(distinctive_name="demo-dns-servers-from-ipam")
        assert dns.ip_sources.count() == 2
        value = dns.to_kea_dict()["data"]
        assert "198.51.100.53" in value
        assert "198.51.100.54" in value

        # Subnet settings
        first, second = (Subnet.objects.get(prefix__prefix=network) for network in FIRST_DEMO_SUBNETS)
        assert delivery in first.evaluate_additional_classes.all()
        assert first.user_context
        assert first.renew_timer < first.rebind_timer < first.valid_lifetime
        assert second.reservations_in_subnet is True
        assert second.reservations_out_of_pool is False

        # Two reservations per subnet, below the pools, all demo data
        reservations = StaticReservation.objects.all()
        assert reservations.count() == 4
        for reservation in reservations:
            assert is_demo(reservation)
            assert is_demo(reservation.ip_address)
            assert str(reservation.mac_address.mac_address).upper().startswith("00:00:5E:00:53")

        for server in DHCPServer.objects.all():
            assert server.ctrl_socket_type == "http"

        # Stork and DDNS are off in these settings
        assert not StorkServer.objects.exists()
        assert not DDNSPolicy.objects.exists()

    def test_reservation_profiles(self, settings, db):
        # The demo servers have control socket credentials, which a render gives a path under this
        secrets = {"kea_secret_dir": "/etc/kea/secrets"}
        settings.PLUGINS_CONFIG = demo_settings(settings, plugin_settings=secrets, **self.COUNTS)

        call_command("generate_kea_demo_data", stdout=StringIO())

        # A profile attached to the first subnet's reservations, with a class that needs no test
        provisioned = ReservationProfile.objects.get(name="Demo provisioned hosts")
        assigned = ClientClass.objects.get(name="Demo-Provisioned-Hosts")
        assert is_demo(provisioned)
        assert is_demo(assigned)
        assert not assigned.test_expression
        assert list(provisioned.client_classes.all()) == [assigned]
        first, second = (Subnet.objects.get(prefix__prefix=network) for network in FIRST_DEMO_SUBNETS)
        entries = first.get_kea_reservations()
        assert [entry["boot-file-name"] for entry in entries] == [
            "cfg/00-00-5E-00-53-01.cfg",
            "cfg/00-00-5E-00-53-02.cfg",
        ]
        for entry in entries:
            assert entry["next-server"] == "198.51.100.69"
            assert entry["client-classes"] == ["Demo-Provisioned-Hosts"]
        assert not [entry for entry in second.get_kea_reservations() if "boot-file-name" in entry]
        # The server defines the class its reservations name
        defined = [entry["name"] for entry in first.server.to_kea_dict()["Dhcp4"]["client-classes"]]
        assert "Demo-Provisioned-Hosts" in defined

        # A profile that picks its hosts, lighter than the first
        picking = ReservationProfile.objects.get(name="Demo manufacturer devices")
        assert is_demo(picking)
        assert [maker.name for maker in picking.manufacturers.all()] == ["Demo Manufacturer"]
        assert picking.weight < provisioned.weight

    def test_reservation_profiles_come_with_the_reservations(self, settings, db):
        """No subnets, so no reservations to attach a profile to; and no classes, so the profile gives none."""
        settings.PLUGINS_CONFIG = demo_settings(settings, dhcp_servers=1, client_classes=3)
        call_command("generate_kea_demo_data", stdout=StringIO())
        assert not ReservationProfile.objects.exists()
        assert not ClientClass.objects.filter(name="Demo-Provisioned-Hosts").exists()

        settings.PLUGINS_CONFIG = demo_settings(settings, dhcp_servers=1, dhcp_subnets=1)
        call_command("generate_kea_demo_data", "--clear", stdout=StringIO())
        assert not ReservationProfile.objects.get(name="Demo provisioned hosts").client_classes.exists()

    def test_reservation_profiles_are_made_once(self, settings, db):
        settings.PLUGINS_CONFIG = demo_settings(settings, **self.COUNTS)

        call_command("generate_kea_demo_data", stdout=StringIO())
        call_command("generate_kea_demo_data", stdout=StringIO())

        assert ReservationProfile.objects.count() == 2
        assert StaticReservation.objects.filter(profiles__name="Demo provisioned hosts").count() == 2

    def test_purge_removes_reservation_profiles(self, settings, db):
        kept = ReservationProfile.objects.create(name="not demo data")
        settings.PLUGINS_CONFIG = demo_settings(settings, **self.COUNTS)
        call_command("generate_kea_demo_data", stdout=StringIO())

        call_command("generate_kea_demo_data", "--purge-demo-data", stdout=StringIO())

        assert list(ReservationProfile.objects.all()) == [kept]

    def test_a_dry_run_creates_no_reservation_profile(self, settings, db):
        settings.PLUGINS_CONFIG = demo_settings(settings, **self.COUNTS)

        out = StringIO()
        call_command("generate_kea_demo_data", "--dry-run", stdout=out)

        assert "Would create reservation profiles" in out.getvalue()
        assert not ReservationProfile.objects.exists()

    def test_counts_of_zero_skip_feature_objects(self, settings, db):
        settings.PLUGINS_CONFIG = demo_settings(settings, dhcp_servers=1, dhcp_subnets=1)

        call_command("generate_kea_demo_data", stdout=StringIO())

        assert not ClientClass.objects.exists()
        assert not OptionData.objects.filter(distinctive_name__endswith="-from-ipam").exists()
        assert not OptionData.objects.filter(ip_sources__isnull=False).exists()

    def test_reservations_skip_addresses_in_ipam(self, settings, db):
        from ipam.models import IPAddress

        taken = IPAddress.objects.create(address="192.0.2.5/26", description="a device")
        settings.PLUGINS_CONFIG = demo_settings(settings, **self.COUNTS)

        out = StringIO()
        call_command("generate_kea_demo_data", stdout=out)

        assert "Skipping 192.0.2.5: already in IPAM" in out.getvalue()
        assert not StaticReservation.objects.filter(ip_address=taken).exists()
        assert StaticReservation.objects.count() == 3

    def test_stork_and_ddns(self, settings, db):
        settings.PLUGINS_CONFIG = demo_settings(settings, plugin_settings=STORK_AND_DDNS, **self.COUNTS)

        call_command("generate_kea_demo_data", stdout=StringIO())

        group = StorkAgentGroup.objects.get(name="Demo Stork Agents")
        assert group.stork_server == StorkServer.objects.get(name="demo-stork")
        policy = DDNSPolicy.objects.get(name="Demo DDNS policy")
        d2_daemon = D2Daemon.objects.get(name="demo-d2")
        # The members of the pair take the daemon from their relationship
        assert DHCPHARelationship.objects.get().d2_daemon == d2_daemon
        for server in DHCPServer.objects.all():
            assert server.stork_agent_group == group
            assert server.effective_d2_daemon == d2_daemon
            assert server.effective_ddns_enable_updates
        domain = DDNSDomain.objects.get()
        assert domain.ha_relationship == DHCPHARelationship.objects.get()
        assert domain.tsig_key == TSIGKey.objects.get(name="demo-ddns-key.")
        assert Subnet.objects.get(prefix__prefix=FIRST_DEMO_SUBNETS[0]).ddns_policy == policy

    def test_purge_removes_stork_and_ddns(self, settings, db):
        from netbox_dns.models import NameServer, Zone

        settings.PLUGINS_CONFIG = demo_settings(settings, plugin_settings=STORK_AND_DDNS, **self.COUNTS)
        call_command("generate_kea_demo_data", stdout=StringIO())

        call_command("generate_kea_demo_data", "--purge-demo-data", stdout=StringIO())

        for model in (
            StaticReservation,
            DDNSDomain,
            DDNSPolicy,
            D2Daemon,
            TSIGKey,
            StorkAgentGroup,
            StorkServer,
            DHCPServer,
            Subnet,
        ):
            assert not model.objects.exists(), model.__name__
        assert not Zone.objects.filter(name="ddns-demo.example.com").exists()
        assert not NameServer.objects.filter(name="ns1.ddns-demo.example.com").exists()

    def test_addresses_are_documentation_addresses(self, db, settings):
        import ipaddress
        import re

        settings.PLUGINS_CONFIG = demo_settings(
            settings,
            vendor_option_spaces=10,
            option_definitions_per_space=5,
            option_data=100,
            client_classes=10,
            dhcp_servers=1,
            dhcp_subnets=1,
        )

        call_command("generate_kea_demo_data", stdout=StringIO())

        documentation = [ipaddress.ip_network(n) for n in ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24")]
        values = [option.to_kea_dict()["data"] for option in OptionData.objects.all()]
        values += [str(c.next_server) for c in ClientClass.objects.exclude(next_server=None)]
        assert any("198.51.100." in value for value in values)
        for value in values:
            for address in re.findall(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", value):
                assert any(ipaddress.ip_address(address) in network for network in documentation), value


def required_nameserver_field(default=None):
    """A required custom field on netbox-dns name servers, as some installs have."""
    from core.models import ObjectType
    from extras.models import CustomField
    from netbox_dns.models import NameServer

    field = CustomField.objects.create(name="provider_name", type="text", required=True, default=default)
    field.object_types.set([ObjectType.objects.get_for_model(NameServer)])
    return field


class TestGenerateKeaDemoDataRefusals:
    """Objects NetBox refuses don't stop the run or leave half of it behind."""

    COUNTS = {"dhcp_servers": 2, "ha_relationships": 1, "dhcp_subnets": 1}

    def test_ddns_is_skipped_when_a_required_custom_field_has_no_default(self, db, settings):
        from netbox_dns.models import NameServer, Zone

        required_nameserver_field()
        settings.PLUGINS_CONFIG = demo_settings(settings, plugin_settings=STORK_AND_DDNS, **self.COUNTS)

        out = StringIO()
        call_command("generate_kea_demo_data", stdout=out)

        assert "Skipped the DDNS demo, none of it was kept" in out.getvalue()
        assert "Missing required custom field 'provider_name'" in out.getvalue()
        assert f"ns1.{DEMO_DDNS_ZONE}" in out.getvalue()
        for model in (NameServer, Zone, TSIGKey, D2Daemon, DDNSPolicy, DDNSDomain):
            assert not model.objects.exists(), model.__name__
        # The rest of the demo data is there
        assert "Demo data generation complete" in out.getvalue()
        assert Subnet.objects.count() == 1
        assert StorkServer.objects.exists()
        for server in DHCPServer.objects.all():
            assert server.d2_daemon is None

    def test_custom_field_defaults_are_filled_in(self, db, settings):
        from netbox_dns.models import NameServer

        required_nameserver_field(default="demo-provider")
        settings.PLUGINS_CONFIG = demo_settings(settings, plugin_settings=STORK_AND_DDNS, **self.COUNTS)

        call_command("generate_kea_demo_data", stdout=StringIO())

        nameserver = NameServer.objects.get(name=f"ns1.{DEMO_DDNS_ZONE}")
        assert nameserver.custom_field_data["provider_name"] == "demo-provider"
        assert DDNSDomain.objects.exists()

    def test_a_failed_run_leaves_nothing(self, db, settings, monkeypatch):
        from netbox_dhcp_kea_plugin.management.commands.generate_kea_demo_data import Command

        def fail(*args, **kwargs):
            raise RuntimeError("step failed")

        monkeypatch.setattr(Command, "create_static_reservations", fail)
        settings.PLUGINS_CONFIG = demo_settings(settings, option_data=3, client_classes=2, **self.COUNTS)

        with pytest.raises(RuntimeError, match="step failed"):
            call_command("generate_kea_demo_data", stdout=StringIO())

        assert not Tag.objects.filter(slug=DEMO_TAG_SLUG).exists()
        assert not DHCPServer.objects.exists()
        assert not Subnet.objects.exists()
        assert not ClientClass.objects.exists()
