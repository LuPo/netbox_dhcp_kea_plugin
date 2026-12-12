"""Vendor option spaces, option definitions and option data."""

from django.contrib.contenttypes.models import ContentType
from ipam.models import IPAddress

from netbox_dhcp_kea_plugin.models import (
    OptionData,
    OptionDataIPSource,
    OptionDefinition,
    VendorOptionSpace,
)

from .common import (
    DEMO_DNS_SERVER_IPS,
    DEMO_NTP_SERVER_IP,
)


class OptionsMixin:
    """Mixed into the generate_kea_demo_data command; uses its stdout, style and rng."""

    def create_vendor_option_spaces(self, count, manufacturer, demo_tag, dry_run=False):
        """Create vendor option spaces."""
        self.stdout.write(f"\nCreating {count} VendorOptionSpace objects...")

        vendor_data = [
            {"name": "hp-printers", "enterprise_id": 11, "description": "HP Printer options (Option 43 and VIVSO)"},
            {"name": "cisco-ucm", "enterprise_id": 9, "description": "Cisco Unified Communications Manager"},
            {"name": "microsoft-uc", "enterprise_id": 311, "description": "Microsoft Unified Communications"},
            {"name": "fortinet-fortigate", "enterprise_id": 12356, "description": "Fortinet FortiGate options"},
            {"name": "aruba-iap", "enterprise_id": 14823, "description": "Aruba Instant AP options"},
            {"name": "polycom-phones", "enterprise_id": 13885, "description": "Polycom VoIP phone options"},
            {"name": "yealink-phones", "enterprise_id": 52378, "description": "Yealink phone provisioning"},
            {"name": "ubiquiti-unifi", "enterprise_id": 41112, "description": "Ubiquiti UniFi options"},
            {"name": "hp-procurve", "enterprise_id": 11, "description": "HP ProCurve switch options"},
        ]

        created_spaces = []
        for data in vendor_data[:count]:
            if dry_run:
                self.stdout.write(f"  [DRY-RUN] Would create: {data['name']}")
                continue

            space, created = VendorOptionSpace.objects.get_or_create(
                name=data["name"],
                defaults={
                    "enterprise_id": data["enterprise_id"],
                    "manufacturer": manufacturer,
                    "description": data["description"],
                },
            )
            if created:
                self.tag_object(space, demo_tag)
            created_spaces.append(space)
            status = "Created" if created else "Already exists"
            self.stdout.write(f"  {status}: {space.name}")

        return created_spaces

    def create_option_definitions(self, vendor_spaces, per_space, demo_tag, dry_run=False):
        """Create option definitions for each vendor space."""
        self.stdout.write("\nCreating OptionDefinition objects...")

        # Vendor-specific option definitions
        vendor_option_definitions = {
            "microsoft-uc": [
                {
                    "name": "UCIdentifier",
                    "code": 1,
                    "option_type": "string",
                    "description": "UC client identifier (e.g., MS-UC-Client)",
                },
                {
                    "name": "URLScheme",
                    "code": 2,
                    "option_type": "string",
                    "description": "URL scheme (typically https)",
                },
                {
                    "name": "WebServerFqdn",
                    "code": 3,
                    "option_type": "string",
                    "description": "FQDN of the Lync/SfB Front End pool",
                },
                {
                    "name": "WebServerPort",
                    "code": 4,
                    "option_type": "uint16",
                    "description": "Web server port (standard 443)",
                },
                {
                    "name": "CertProvRelPath",
                    "code": 5,
                    "option_type": "string",
                    "description": "Relative path to the certificate service",
                },
            ],
            "cisco-ucm": [
                {
                    "name": "tftp-server",
                    "code": 1,
                    "option_type": "ipv4-address",
                    "description": "TFTP server address for phone configuration",
                },
                {
                    "name": "call-manager",
                    "code": 2,
                    "option_type": "ipv4-address",
                    "description": "Cisco Unified Communications Manager address",
                },
                {"name": "firmware-path", "code": 3, "option_type": "string", "description": "Firmware file path"},
                {"name": "vlan-id", "code": 4, "option_type": "uint16", "description": "Voice VLAN ID assignment"},
                {"name": "locale", "code": 5, "option_type": "string", "description": "Phone locale setting"},
            ],
            "fortinet-fortigate": [
                {
                    "name": "fortigate-ip",
                    "code": 1,
                    "option_type": "ipv4-address",
                    "description": "FortiGate management IP",
                },
                {
                    "name": "fortimanager-ip",
                    "code": 2,
                    "option_type": "ipv4-address",
                    "description": "FortiManager IP address",
                },
                {"name": "config-url", "code": 3, "option_type": "string", "description": "Configuration file URL"},
                {"name": "firmware-url", "code": 4, "option_type": "string", "description": "Firmware download URL"},
                {
                    "name": "registration-key",
                    "code": 5,
                    "option_type": "string",
                    "description": "Device registration key",
                },
            ],
            "aruba-iap": [
                {
                    "name": "aruba-controller",
                    "code": 1,
                    "option_type": "ipv4-address",
                    "description": "Aruba controller IP address",
                },
                {
                    "name": "aruba-master",
                    "code": 2,
                    "option_type": "ipv4-address",
                    "description": "Aruba master controller IP",
                },
                {"name": "ap-name", "code": 3, "option_type": "string", "description": "Access point name template"},
                {"name": "ap-group", "code": 4, "option_type": "string", "description": "AP group assignment"},
                {"name": "organization", "code": 5, "option_type": "string", "description": "Organization identifier"},
            ],
            "polycom-phones": [
                {
                    "name": "provisioning-server",
                    "code": 1,
                    "option_type": "ipv4-address",
                    "description": "Polycom provisioning server IP",
                },
                {"name": "config-path", "code": 2, "option_type": "string", "description": "Configuration file path"},
                {
                    "name": "app-server",
                    "code": 3,
                    "option_type": "ipv4-address",
                    "description": "Application server address",
                },
                {
                    "name": "log-server",
                    "code": 4,
                    "option_type": "ipv4-address",
                    "description": "Syslog server for phone logs",
                },
                {"name": "vlan-id", "code": 5, "option_type": "uint16", "description": "Voice VLAN ID"},
            ],
            "yealink-phones": [
                {
                    "name": "autoprov-server",
                    "code": 1,
                    "option_type": "string",
                    "description": "Auto-provisioning server URL",
                },
                {
                    "name": "config-server",
                    "code": 2,
                    "option_type": "ipv4-address",
                    "description": "Configuration server IP",
                },
                {
                    "name": "firmware-server",
                    "code": 3,
                    "option_type": "ipv4-address",
                    "description": "Firmware server IP",
                },
                {
                    "name": "ntp-server",
                    "code": 4,
                    "option_type": "ipv4-address",
                    "description": "NTP server for phone time sync",
                },
                {
                    "name": "syslog-server",
                    "code": 5,
                    "option_type": "ipv4-address",
                    "description": "Syslog server address",
                },
            ],
            "ubiquiti-unifi": [
                {
                    "name": "unifi-controller",
                    "code": 1,
                    "option_type": "ipv4-address",
                    "description": "UniFi controller IP address",
                },
                {"name": "inform-url", "code": 2, "option_type": "string", "description": "UniFi inform URL"},
                {
                    "name": "ssh-keys",
                    "code": 3,
                    "option_type": "string",
                    "description": "SSH public keys for device access",
                },
                {"name": "site-name", "code": 4, "option_type": "string", "description": "UniFi site name"},
                {"name": "firmware-url", "code": 5, "option_type": "string", "description": "Custom firmware URL"},
            ],
            "hp-procurve": [
                {
                    "name": "tftp-server",
                    "code": 1,
                    "option_type": "ipv4-address",
                    "description": "TFTP server for switch configs",
                },
                {"name": "config-file", "code": 2, "option_type": "string", "description": "Configuration file name"},
                {"name": "image-file", "code": 3, "option_type": "string", "description": "Software image file name"},
                {
                    "name": "manager-ip",
                    "code": 4,
                    "option_type": "ipv4-address",
                    "description": "Management station IP",
                },
                {
                    "name": "snmp-server",
                    "code": 5,
                    "option_type": "ipv4-address",
                    "description": "SNMP trap destination",
                },
            ],
            "hp-printers": [
                {
                    "name": "printer-name",
                    "code": 1,
                    "option_type": "string",
                    "description": "Printer device name",
                },
                {
                    "name": "print-server",
                    "code": 2,
                    "option_type": "ipv4-address",
                    "description": "Print server IP address",
                },
                {
                    "name": "config-url",
                    "code": 3,
                    "option_type": "string",
                    "description": "Configuration URL for printer",
                },
                {
                    "name": "firmware-url",
                    "code": 4,
                    "option_type": "string",
                    "description": "Firmware update URL",
                },
                {
                    "name": "snmp-community",
                    "code": 5,
                    "option_type": "string",
                    "description": "SNMP community string",
                },
            ],
        }

        created_definitions = []
        for space in vendor_spaces:
            # Get vendor-specific definitions or fall back to empty list
            definitions = vendor_option_definitions.get(space.name, [])

            for template in definitions[:per_space]:
                if dry_run:
                    self.stdout.write(f"  [DRY-RUN] Would create: {template['name']} in {space.name}")
                    continue

                definition, created = OptionDefinition.objects.get_or_create(
                    vendor_option_space=space,
                    code=template["code"],
                    defaults={
                        "name": template["name"],
                        "option_type": template["option_type"],
                        "description": template["description"],
                    },
                )
                if created:
                    self.tag_object(definition, demo_tag)
                created_definitions.append(definition)
                status = "Created" if created else "Already exists"
                self.stdout.write(f"  {status}: {definition.name} (code {definition.code}) in {space.name}")

        return created_definitions

    def create_option_data(self, count, definitions, vendor_spaces, demo_tag, dry_run=False):
        """Create option data instances - one per definition with realistic values."""
        self.stdout.write("\nCreating OptionData objects...")

        # Standard (builtin) DHCP options with realistic values
        standard_option_values = [
            {
                "distinctive_name": "demo-log-servers",
                "definition_name": "log-servers",
                "data": "198.51.100.50",
                "description": "Syslog server for network devices",
            },
            {
                "distinctive_name": "demo-domain-name",
                "definition_name": "domain-name",
                "data": "example.com",
                "description": "Default domain name",
            },
            {
                "distinctive_name": "demo-domain-name-servers",
                "definition_name": "domain-name-servers",
                "data": "198.51.100.53,198.51.100.54",
                "description": "DNS servers",
            },
            {
                "distinctive_name": "demo-ntp-servers",
                "definition_name": "ntp-servers",
                "data": "198.51.100.123",
                "description": "NTP server for time synchronization",
            },
            {
                "distinctive_name": "demo-tftp-server-name",
                "definition_name": "tftp-server-name",
                "data": "tftp.example.com",
                "description": "TFTP server hostname",
            },
        ]

        # Vendor-specific realistic data values for each option definition
        vendor_option_values = {
            "microsoft-uc": {
                "UCIdentifier": "MS-UC-Client",
                "URLScheme": "https",
                "WebServerFqdn": "lyncpool.example.com",
                "WebServerPort": "443",
                "CertProvRelPath": "/CertProv/CertProvisioningService.svc",
            },
            "cisco-ucm": {
                "tftp-server": "198.51.100.69",
                "call-manager": "198.51.100.70",
                "firmware-path": "/firmware/sip78xx.12-5-1SR3-1.loads",
                "vlan-id": "100",
                "locale": "en_US",
            },
            "fortinet-fortigate": {
                "fortigate-ip": "198.51.100.254",
                "fortimanager-ip": "198.51.100.99",
                "config-url": "https://fmg.example.com/config",
                "firmware-url": "https://fmg.example.com/firmware/fortigate.bin",
                "registration-key": "FGT-REG-KEY-2024",
            },
            "aruba-iap": {
                "aruba-controller": "198.51.100.80",
                "aruba-master": "198.51.100.81",
                "ap-name": "AP-%m",
                "ap-group": "default",
                "organization": "Example-Corp",
            },
            "polycom-phones": {
                "provisioning-server": "198.51.100.100",
                "config-path": "/polycom/config/",
                "app-server": "198.51.100.101",
                "log-server": "198.51.100.50",
                "vlan-id": "200",
            },
            "yealink-phones": {
                "autoprov-server": "http://prov.example.com/yealink/",
                "config-server": "198.51.100.102",
                "firmware-server": "198.51.100.103",
                "ntp-server": "198.51.100.123",
                "syslog-server": "198.51.100.50",
            },
            "ubiquiti-unifi": {
                "unifi-controller": "198.51.100.110",
                "inform-url": "http://198.51.100.110:8080/inform",
                "ssh-keys": "ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAABAQ...",
                "site-name": "default",
                "firmware-url": "https://dl.ui.com/unifi/firmware/",
            },
            "hp-procurve": {
                "tftp-server": "198.51.100.69",
                "config-file": "procurve-config.cfg",
                "image-file": "K_16_10_0011.swi",
                "manager-ip": "198.51.100.120",
                "snmp-server": "198.51.100.121",
            },
            "hp-printers": {
                "printer-name": "HP-LaserJet-Office",
                "print-server": "198.51.100.130",
                "config-url": "http://printserver.example.com/config",
                "firmware-url": "http://printserver.example.com/firmware",
                "snmp-community": "public",
            },
        }

        created_option_data = []

        # Create one OptionData per definition
        for definition in definitions:
            space = definition.vendor_option_space
            if not space:
                continue

            # Get the realistic value for this definition
            space_values = vendor_option_values.get(space.name, {})
            data = space_values.get(definition.name)

            if not data:
                # Fallback if no specific value defined
                if definition.option_type == "ipv4-address":
                    data = "198.51.100.200"
                elif definition.option_type in ("uint8", "uint16", "uint32"):
                    data = "1"
                else:
                    data = "default-value"

            distinctive_name = f"demo-{space.name}-{definition.name}"

            # Use option43 for vendor options (most common delivery type)
            delivery_type = "option43"

            if dry_run:
                self.stdout.write(f"  [DRY-RUN] Would create: {distinctive_name}")
                continue

            option_data, created = OptionData.objects.get_or_create(
                distinctive_name=distinctive_name,
                defaults={
                    "definition": definition,
                    "vendor_option_space": space,
                    "delivery_type": delivery_type,
                    "data": data,
                    "description": f"{definition.description}",
                },
            )
            if created:
                self.tag_object(option_data, demo_tag)
            created_option_data.append(option_data)
            status = "Created" if created else "Already exists"
            self.stdout.write(f"  {status}: {distinctive_name} = {data}")

            # For hp-printers, also create VIVSO variant
            if space.name == "hp-printers":
                distinctive_name_vivso = f"demo-{space.name}-{definition.name}-vivso"
                if not dry_run:
                    option_data_vivso, created = OptionData.objects.get_or_create(
                        distinctive_name=distinctive_name_vivso,
                        defaults={
                            "definition": definition,
                            "vendor_option_space": space,
                            "delivery_type": "vivso",
                            "data": data,
                            "description": f"{definition.description} (VIVSO)",
                        },
                    )
                    if created:
                        self.tag_object(option_data_vivso, demo_tag)
                    created_option_data.append(option_data_vivso)
                    status = "Created" if created else "Already exists"
                    self.stdout.write(f"  {status}: {distinctive_name_vivso} = {data} (VIVSO)")

        # Create standard (builtin) option data
        self.stdout.write("\n  Creating standard DHCP option data...")
        for std_opt in standard_option_values:
            if dry_run:
                self.stdout.write(f"  [DRY-RUN] Would create: {std_opt['distinctive_name']}")
                continue

            std_definition = OptionDefinition.objects.filter(
                name=std_opt["definition_name"],
                is_standard=True,
            ).first()

            if not std_definition:
                self.stdout.write(
                    self.style.WARNING(f"  Standard option '{std_opt['definition_name']}' not found, skipping")
                )
                continue

            option_data, created = OptionData.objects.get_or_create(
                distinctive_name=std_opt["distinctive_name"],
                defaults={
                    "definition": std_definition,
                    "vendor_option_space": None,
                    "delivery_type": "standard",
                    "data": std_opt["data"],
                    "description": std_opt["description"],
                },
            )
            if created:
                self.tag_object(option_data, demo_tag)
            created_option_data.append(option_data)
            status = "Created" if created else "Already exists"
            self.stdout.write(f"  {status}: {std_opt['distinctive_name']} = {std_opt['data']}")

        return created_option_data

    def create_server_option_data(self, servers, demo_tag, dry_run=False):
        """Create global option data whose addresses come from IPAM, and add it to the servers.

        Shows IP source linking: the DNS and NTP server addresses are IPAM objects, and the
        option follows them when they change. A server that already has an option with the
        same space and code keeps its own.
        """
        self.stdout.write("\nCreating global option data from IPAM addresses (IP sources)...")
        templates = [
            {
                "distinctive_name": "demo-dns-servers-from-ipam",
                "definition_name": "domain-name-servers",
                "addresses": DEMO_DNS_SERVER_IPS,
                "description": "DNS servers, taken from IPAM addresses",
            },
            {
                "distinctive_name": "demo-ntp-servers-from-ipam",
                "definition_name": "ntp-servers",
                "addresses": (DEMO_NTP_SERVER_IP,),
                "description": "NTP server, taken from an IPAM address",
            },
        ]
        if dry_run:
            for template in templates:
                self.stdout.write(f"  [DRY-RUN] Would create: {template['distinctive_name']}")
            for server in servers:
                self.stdout.write(f"  [DRY-RUN] Would add global option data to {server.name}")
            return []

        ipaddress_type = ContentType.objects.get_for_model(IPAddress)
        created_option_data = []
        for template in templates:
            definition = OptionDefinition.objects.filter(
                name=template["definition_name"], is_standard=True, vendor_option_space__isnull=True
            ).first()
            if definition is None:
                self.stdout.write(
                    self.style.WARNING(f"  Standard option '{template['definition_name']}' not found, skipping")
                )
                continue
            option_data, created = OptionData.objects.get_or_create(
                distinctive_name=template["distinctive_name"],
                defaults={
                    "definition": definition,
                    "delivery_type": "standard",
                    "data": "",
                    "description": template["description"],
                },
            )
            if created:
                self.tag_object(option_data, demo_tag)
                for ordinal, address in enumerate(template["addresses"]):
                    ip_address = self.get_or_create_demo_ip(address, f"Demo {definition.name}", demo_tag)
                    OptionDataIPSource.objects.create(
                        option_data=option_data,
                        content_type=ipaddress_type,
                        object_id=ip_address.pk,
                        ordinal=ordinal,
                    )
            created_option_data.append(option_data)
            status = "Created" if created else "Already exists"
            self.stdout.write(f"  {status}: {option_data.distinctive_name} = {option_data.to_kea_dict()['data']}")

        global_options = list(created_option_data)
        domain_name = OptionData.objects.filter(distinctive_name="demo-domain-name").first()
        if domain_name:
            global_options.append(domain_name)

        for server in servers:
            taken = {self.option_space_code(opt) for opt in server.option_data.all()}
            added = []
            for option_data in global_options:
                key = self.option_space_code(option_data)
                if key in taken:
                    self.stdout.write(
                        f"  {server.name} already has an option {key[1]} in {key[0]}; "
                        f"keeping it instead of {option_data.distinctive_name}"
                    )
                    continue
                server.option_data.add(option_data)
                taken.add(key)
                added.append(option_data.distinctive_name)
            if added:
                self.stdout.write(f"  Added global option data to {server.name}: {', '.join(added)}")
        return created_option_data
