"""Helpers every step uses: the demo tag, saving and validating, IP addresses."""

import netaddr
from django.core.exceptions import ValidationError
from extras.models import CustomField, Tag
from ipam.models import IPAddress

# Tag name used to identify demo-generated data
DEMO_TAG_NAME = "dhcp-kea-demo-data"
DEMO_TAG_SLUG = "dhcp-kea-demo-data"

# Addresses in the demo management network (198.51.100.0/24, TEST-NET-2)
DEMO_DNS_SERVER_IPS = ("198.51.100.53/24", "198.51.100.54/24")
DEMO_NTP_SERVER_IP = "198.51.100.123/24"
DEMO_STORK_SERVER_IP = "198.51.100.20/24"
# The next server a demo reservation profile gives, typed and not in IPAM
DEMO_PROVISIONING_SERVER_IP = "198.51.100.69"

# Demo subnets: /26 blocks of the other two IPv4 documentation networks (RFC 5737)
DEMO_SUBNET_NETWORKS = tuple(
    str(block) for network in ("192.0.2.0/24", "203.0.113.0/24") for block in netaddr.IPNetwork(network).subnet(26)
)

# MAC addresses for static reservations come from the documentation range (RFC 7042)
DEMO_MAC_PREFIX = "00:00:5E:00:53"

# Host offsets inside a subnet for static reservations: below the pools, which start at +10
DEMO_RESERVATION_OFFSETS = (5, 6)

# netbox-dns zone the DDNS demo updates
DEMO_DDNS_ZONE = "ddns-demo.example.com"


class DemoDataHelpers:
    """Mixed into the generate_kea_demo_data command; uses its stdout, style and rng."""

    def get_or_create_demo_tag(self):
        """Get or create the demo data tag."""
        tag, created = Tag.objects.get_or_create(
            slug=DEMO_TAG_SLUG,
            defaults={
                "name": DEMO_TAG_NAME,
                "description": "Auto-generated demo data for DHCP KEA plugin. Safe to delete.",
                "color": "ff9800",  # Orange color to indicate demo/test data
            },
        )
        if created:
            self.stdout.write(f"  Created demo tag: {tag.name}")
        return tag

    def tag_object(self, obj, tag):
        """Add the demo tag to an object."""
        if hasattr(obj, "tags"):
            obj.tags.add(tag)

    def get_or_create_demo_ip(self, address, description, demo_tag):
        """Return the IPAM address, creating and tagging it when missing."""
        ip_address, created = IPAddress.objects.get_or_create(address=address, defaults={"description": description})
        if created:
            self.tag_object(ip_address, demo_tag)
        return ip_address

    @staticmethod
    def option_space_code(option_data):
        """The (space, code) pair Kea knows an option by."""
        if option_data.vendor_option_space:
            return option_data.vendor_option_space.name, option_data.code
        return option_data.option_space, option_data.code

    @staticmethod
    def apply_custom_field_defaults(obj):
        """Fill in the defaults of custom fields the object has no value for.

        NetBox adds them in save(), after the full_clean() that netbox-dns and some plugin
        models run first, so a required custom field with a default would still be missing.
        """
        if not hasattr(obj, "custom_field_data"):
            return
        for name, default in CustomField.objects.get_defaults_for_model(obj).items():
            obj.custom_field_data.setdefault(name, default)

    def get_or_create_demo_object(self, model, lookup, demo_tag, **defaults):
        """Return the object matching `lookup`, creating and tagging it when missing.

        Raises ValidationError naming the object when NetBox refuses it.
        """
        obj = model.objects.filter(**lookup).first()
        if obj is not None:
            return obj, False
        obj = model(**lookup, **defaults)
        self.apply_custom_field_defaults(obj)
        try:
            obj.save()
        except ValidationError as error:
            raise ValidationError(f"{model._meta.verbose_name} {obj}: {'; '.join(error.messages)}") from error
        self.tag_object(obj, demo_tag)
        return obj, True

    def save_validated(self, obj, label):
        """Validate and save an object; report and skip it when the plugin's rules refuse it."""
        self.apply_custom_field_defaults(obj)
        try:
            obj.full_clean()
        except ValidationError as error:
            self.stdout.write(self.style.WARNING(f"  Skipped {label}: {'; '.join(error.messages)}"))
            return False
        obj.save()
        return True
