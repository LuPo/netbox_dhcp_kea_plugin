"""Client classes, and their assignment to servers."""

from netbox_dhcp_kea_plugin.models import (
    ClientClass,
)


class ClientClassesMixin:
    """Mixed into the generate_kea_demo_data command; uses its stdout, style and rng."""

    def create_client_classes(self, count, option_data_list, demo_tag, dry_run=False):
        """Create client classes with consistent vendor option space assignments."""
        self.stdout.write(f"\nCreating {count} ClientClass objects...")

        # Map client classes to their corresponding vendor option spaces
        # Each class gets its vendor-specific options plus some standard options
        class_templates = [
            {
                "name": "HP-Printers-Option43",
                "test_expression": "substring(option[60].text, 0, 2) == 'HP'",
                "description": "HP printers using Option 43 (vendor-encapsulated-options)",
                "vendor_space": "hp-printers",
                "delivery_type": "option43",
                "standard_options": ["demo-log-servers", "demo-ntp-servers"],
                "only_in_additional_list": False,
            },
            {
                "name": "HP-Printers-VIVSO",
                "test_expression": "substring(option[60].text, 0, 2) == 'HP'",
                "description": "HP printers using Option 125 VIVSO (Vendor-Identifying Vendor-Specific Options)",
                "vendor_space": "hp-printers",
                "delivery_type": "vivso",
                "standard_options": ["demo-domain-name"],
                "only_in_additional_list": True,
            },
            {
                "name": "Cisco-UC-Phones",
                "test_expression": "option[60].text == 'Cisco UC Phone'",
                "description": "Cisco Unified Communications IP phones",
                "vendor_space": "cisco-ucm",
                "standard_options": ["demo-log-servers", "demo-domain-name", "demo-ntp-servers"],
            },
            {
                "name": "Microsoft-Lync-Clients",
                "test_expression": "option[60].text == 'MS-UC-Client'",
                "description": "Microsoft Lync/Skype for Business clients",
                "vendor_space": "microsoft-uc",
                "standard_options": ["demo-domain-name", "demo-domain-name-servers"],
            },
            {
                "name": "PXE-Boot-Clients",
                "test_expression": "option[60].text == 'PXEClient'",
                "description": "PXE boot clients for network installation",
                "next_server": "198.51.100.69",
                "boot_file_name": "pxelinux.0",
                "vendor_space": None,
                "standard_options": ["demo-tftp-server-name", "demo-domain-name"],
            },
            {
                "name": "Polycom-Phones",
                "test_expression": "option[60].text == 'Polycom'",
                "description": "Polycom VoIP phones",
                "vendor_space": "polycom-phones",
                "standard_options": ["demo-log-servers", "demo-ntp-servers", "demo-domain-name"],
            },
            {
                "name": "Yealink-Phones",
                "test_expression": "substring(option[60].text, 0, 7) == 'yealink'",
                "description": "Yealink IP phones",
                "vendor_space": "yealink-phones",
                "standard_options": ["demo-log-servers", "demo-ntp-servers"],
            },
            {
                "name": "Aruba-Access-Points",
                "test_expression": "option[60].text == 'ArubaAP'",
                "description": "Aruba wireless access points",
                "vendor_space": "aruba-iap",
                "standard_options": ["demo-log-servers", "demo-domain-name-servers"],
            },
            {
                "name": "Fortinet-Devices",
                "test_expression": "option[60].text == 'FortiGate'",
                "description": "Fortinet FortiGate devices",
                "vendor_space": "fortinet-fortigate",
                "standard_options": ["demo-ntp-servers", "demo-domain-name"],
            },
            {
                "name": "UniFi-Devices",
                "test_expression": "option[60].text == 'ubnt'",
                "description": "Ubiquiti UniFi devices",
                "vendor_space": "ubiquiti-unifi",
                "standard_options": ["demo-log-servers"],
            },
        ]

        # Build a lookup dict for option data by distinctive_name
        option_data_by_name = {opt.distinctive_name: opt for opt in option_data_list}

        created_classes = []
        for template in class_templates[:count]:
            if dry_run:
                self.stdout.write(f"  [DRY-RUN] Would create: {template['name']}")
                continue

            client_class, created = ClientClass.objects.get_or_create(
                name=template["name"],
                defaults={
                    "test_expression": template["test_expression"],
                    "description": template["description"],
                    "next_server": template.get("next_server"),
                    "server_hostname": template.get("server_hostname", ""),
                    "boot_file_name": template.get("boot_file_name", ""),
                    "only_in_additional_list": template.get("only_in_additional_list", False),
                },
            )

            # Add option data to the class
            if created:
                self.tag_object(client_class, demo_tag)

                options_to_add = []

                # Add vendor-specific options (all options from that vendor space)
                vendor_space_name = template.get("vendor_space")
                delivery_type = template.get("delivery_type")
                if vendor_space_name:
                    vendor_options = [
                        opt
                        for opt in option_data_list
                        if opt.vendor_option_space
                        and opt.vendor_option_space.name == vendor_space_name
                        and (delivery_type is None or opt.delivery_type == delivery_type)
                    ]
                    options_to_add.extend(vendor_options)

                # Add standard options specified in the template
                for std_opt_name in template.get("standard_options", []):
                    if std_opt_name in option_data_by_name:
                        options_to_add.append(option_data_by_name[std_opt_name])

                if options_to_add:
                    client_class.option_data.set(options_to_add)
                    self.stdout.write(f"    Added {len(options_to_add)} option data entries")

            created_classes.append(client_class)
            status = "Created" if created else "Already exists"
            self.stdout.write(f"  {status}: {client_class.name}")

        return created_classes

    def assign_classes(self, servers, classes, dry_run=False):
        """Make client classes server-level (global) classes of the given servers."""
        for server in servers:
            if dry_run:
                self.stdout.write(f"  [DRY-RUN] Would add {len(classes)} client classes to {server.name}")
                continue
            for client_class in classes:
                client_class.servers.add(server)
            if classes:
                names = ", ".join(c.name for c in classes)
                self.stdout.write(f"  Added client classes to {server.name}: {names}")

    def create_showcase_classes(self, option_data_list, demo_tag, dry_run=False):
        """Create client classes that show class features: template classes, lifetimes, delivery.

        Created when client_classes is above 0, on top of that count. Returns the classes
        meant for servers, and the delivery class a subnet lists in its additional classes.
        """
        self.stdout.write("\nCreating client classes that show class features...")
        option_data_by_name = {opt.distinctive_name: opt for opt in option_data_list}
        templates = [
            {
                "name": "Demo-Per-Relay-Circuit",
                "role": "server",
                "fields": {
                    "test_expression": "relay4[1].hex",
                    "template_test": True,
                    "description": (
                        "Template class: Kea spawns one subclass per relay agent circuit ID "
                        "(SPAWN_Demo-Per-Relay-Circuit_<value>), one class per access port"
                    ),
                },
            },
            {
                "name": "Demo-Guest-Short-Lease",
                "role": "server",
                "fields": {
                    "test_expression": "option[77].text == 'guest'",
                    "valid_lifetime": 900,
                    "user_context": {"limits": {"rate-limit": "10 packets per second"}},
                    "description": (
                        "Guests (user class 'guest'): 15-minute leases, and a rate limit in user-context "
                        "for libdhcp_limits.so"
                    ),
                },
            },
            {
                "name": "Demo-Branch-Office-Options",
                "role": "delivery",
                "option_data": ["demo-log-servers"],
                "fields": {
                    "test_expression": "",
                    "only_in_additional_list": True,
                    "description": (
                        "Delivery class: no test, evaluated only where a subnet lists it in its "
                        "additional classes, so its options reach that subnet's clients only"
                    ),
                },
            },
        ]

        server_classes = []
        delivery_class = None
        for template in templates:
            if dry_run:
                self.stdout.write(f"  [DRY-RUN] Would create: {template['name']}")
                continue
            client_class = ClientClass.objects.filter(name=template["name"]).first()
            if client_class is None:
                client_class = ClientClass(name=template["name"], **template["fields"])
                if not self.save_validated(client_class, template["name"]):
                    continue
                self.tag_object(client_class, demo_tag)
                options = [option_data_by_name[n] for n in template.get("option_data", []) if n in option_data_by_name]
                if options:
                    client_class.option_data.set(options)
                self.stdout.write(f"  Created: {client_class.name}")
            else:
                self.stdout.write(f"  Already exists: {client_class.name}")
            if template["role"] == "server":
                server_classes.append(client_class)
            else:
                delivery_class = client_class
        return server_classes, delivery_class
