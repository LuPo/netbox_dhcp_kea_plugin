"""Vendor option spaces, option definitions and option data."""

from dcim.models import Manufacturer
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import models
from django.urls import reverse
from ipam.models import IPAddress
from netbox.models import NetBoxModel

from .common import kea_name_validator

# dhcp4 codes Kea defines itself that have no standard definition here: the protocol
# options Kea sets on its own (50, 51, 53, 55, 58, 59, 61) and options such as 81
# (client FQDN) and 82 (relay agent information). Kea 3.0 and 3.2 refuse another
# definition of any of them: "unable to override definition of option '53' in standard
# option space 'dhcp4'".
KEA_DHCP4_CODES_WITHOUT_DEFINITION = frozenset(
    (1, 12, 50, 51, 53, 55, 58, 59, 61, 79, 81, 82, 88, 90, 91, 92, 118, 124, 141, 143, 146)
    + tuple(range(151, 158))
    + (159, 212)
)


class VendorOptionSpace(NetBoxModel):
    """Vendor Option Space for managing vendor-specific DHCP options

    In KEA, vendor option spaces define custom options that can be delivered via:
    - Option 43 (Vendor-Encapsulated-Options): Legacy, widely supported
    - Option 125 (VIVSO): Newer, supports multiple vendors

    The delivery method is chosen at the OptionData level, not here.
    Enterprise ID is optional but recommended for VIVSO delivery.
    """

    name = models.CharField(
        max_length=100,
        unique=True,
        validators=[kea_name_validator],
        help_text="Name of the vendor option space (e.g., 'cisco-options', 'fortinet-space')",
    )
    enterprise_id = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="IANA Enterprise ID (e.g., 9 for Cisco, 12356 for Fortinet) - required for VIVSO delivery",
    )
    manufacturer = models.ForeignKey(
        Manufacturer,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="vendor_option_spaces",
        help_text="Manufacturer/vendor associated with this option space",
    )
    description = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ("enterprise_id", "name")
        verbose_name = "Vendor Option Space"
        verbose_name_plural = "Vendor Option Spaces"

    def __str__(self):
        if self.manufacturer:
            return f"{self.name} ({self.manufacturer.name})"
        if self.enterprise_id:
            return f"{self.name} (EID: {self.enterprise_id})"
        return self.name

    def get_absolute_url(self):
        return reverse("plugins:netbox_dhcp_kea_plugin:vendoroptionspace", args=[self.pk])

    @property
    def vivso_space(self):
        """The option space Kea reads this enterprise's option 125 sub-options from: ``vendor-<enterprise id>``."""
        return f"vendor-{self.enterprise_id}"


class OptionDefinition(NetBoxModel):
    """DHCP Option Definition (KEA option-def)

    Defines the structure/schema of custom DHCP options. Standard DHCP options
    (like option 66, 67, etc.) are built into KEA and don't need definitions.
    Custom vendor options MUST be defined before they can be used in option-data.
    """

    OPTION_SPACE_CHOICES = (
        ("dhcp4", "DHCPv4"),
        ("dhcp6", "DHCPv6"),
        (
            "vendor-encapsulated-options-space",
            "Vendor-Encapsulated-Options (Option 43)",
        ),
    )

    OPTION_TYPE_CHOICES = (
        ("string", "String"),
        ("binary", "Binary"),
        ("boolean", "Boolean"),
        ("empty", "Empty"),
        ("fqdn", "FQDN"),
        ("ipv4-address", "IPv4 Address"),
        ("ipv6-address", "IPv6 Address"),
        ("ipv6-prefix", "IPv6 Prefix"),
        ("psid", "PSID"),
        ("record", "Record"),
        ("tuple", "Tuple"),
        ("int8", "Signed Integer 8-bit"),
        ("int16", "Signed Integer 16-bit"),
        ("int32", "Signed Integer 32-bit"),
        ("uint8", "Unsigned Integer 8-bit"),
        ("uint16", "Unsigned Integer 16-bit"),
        ("uint32", "Unsigned Integer 32-bit"),
    )

    name = models.CharField(
        max_length=100,
        validators=[kea_name_validator],
        help_text="Option name (e.g., 'UCIdentifier')",
    )
    code = models.PositiveIntegerField(help_text="Option code within the space")
    option_type = models.CharField(
        max_length=20,
        choices=OPTION_TYPE_CHOICES,
        default="string",
        help_text="Data type of the option",
    )
    option_space = models.CharField(
        max_length=50,
        choices=OPTION_SPACE_CHOICES,
        default="dhcp4",
        help_text="Base option space (used when not in a vendor space)",
    )
    vendor_option_space = models.ForeignKey(
        VendorOptionSpace,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="option_definitions",
        help_text="Vendor option space this definition belongs to",
    )
    is_array = models.BooleanField(default=False, help_text="Whether this option contains an array of values")
    encapsulate = models.CharField(
        max_length=100,
        blank=True,
        validators=[kea_name_validator],
        help_text="Name of option space to encapsulate (for container options)",
    )
    record_types = models.CharField(
        max_length=500,
        blank=True,
        help_text="Comma-separated list of types for record options (e.g., 'uint8, string, ipv4-address')",
    )
    description = models.CharField(max_length=200, blank=True)
    is_standard = models.BooleanField(
        default=False,
        help_text="Standard DHCP option (read-only, auto-populated from RFC specifications)",
    )

    class Meta:
        ordering = ("vendor_option_space", "code", "name")
        verbose_name = "Option Definition"
        verbose_name_plural = "Option Definitions"
        unique_together = ("vendor_option_space", "code")

    def __str__(self):
        if self.vendor_option_space:
            return f"{self.name} (code {self.code}, {self.vendor_option_space.name})"
        return f"{self.name} (code {self.code}, {self.get_option_space_display()})"

    def get_absolute_url(self):
        return reverse("plugins:netbox_dhcp_kea_plugin:optiondefinition", args=[self.pk])

    # What the plugin ships with a standard definition. Only its tags and custom fields can change.
    STANDARD_FIELDS = (
        "name",
        "code",
        "option_type",
        "option_space",
        "vendor_option_space_id",
        "is_array",
        "encapsulate",
        "record_types",
        "description",
        "is_standard",
    )

    def clean(self):
        super().clean()
        # The form drops the field for other types, so a type changed from record would keep them
        if self.option_type != "record":
            self.record_types = ""
        self._validate_standard_fields()
        problems = self.kea_problems()
        if problems:
            raise ValidationError(problems)
        # Not tied to the code field: an import row that updates a definition may leave the column out.
        if (
            self.vendor_option_space_id is None
            and self.option_space == "dhcp4"
            and self.code in KEA_DHCP4_CODES_WITHOUT_DEFINITION
        ):
            raise ValidationError(f"Kea defines dhcp4 option {self.code} itself and refuses another definition of it.")

    def _validate_standard_fields(self):
        """Hold every write path (form, API, CSV import) to the rule of the edit page.

        The plugin ships the standard definitions: they are the options of the RFCs
        as KEA has them. The errors name no field, since an import row that updates
        a definition has only the fields of its columns.
        """
        stored = None
        if self.pk:
            stored = OptionDefinition.objects.filter(pk=self.pk).values(*self.STANDARD_FIELDS).first()
        if stored is None or not stored["is_standard"]:
            if self.is_standard:
                raise ValidationError("Only the option definitions the plugin ships are standard.")
            return
        changed = [field for field in self.STANDARD_FIELDS if getattr(self, field) != stored[field]]
        if changed:
            fields = ", ".join(field.removesuffix("_id") for field in changed)
            raise ValidationError(
                f"Standard DHCP options cannot be modified: {stored['name']} (code {stored['code']}) keeps its {fields}."
            )

    # Kea refuses an array of these
    NO_ARRAY_TYPES = {"string", "binary", "empty"}
    # The types a record field can have
    RECORD_FIELD_TYPES = {value for value, _label in OPTION_TYPE_CHOICES} - {"empty", "record"}

    def kea_problems(self):
        """What Kea 3.0 and 3.2 refuse in this definition, as messages.

        The messages name no field: an import row that updates a definition may leave any column out.
        """
        problems = []
        dhcp4_space = self.vendor_option_space_id is None and self.option_space == "dhcp4"
        if dhcp4_space and self.code in (0, 255):
            problems.append(
                f"Kea refuses dhcp4 option code {self.code}: it is reserved for {'PAD' if self.code == 0 else 'END'}."
            )
        elif self.option_space != "dhcp6" and self.code is not None and self.code > 255:
            problems.append(f"Kea refuses option code {self.code}: a DHCPv4 option code has one byte, so 255 at most.")
        if self.is_array and self.option_type in self.NO_ARRAY_TYPES:
            problems.append(f"Kea has no array of {self.option_type} options.")
        if self.is_array and self.encapsulate:
            problems.append("Kea refuses an array option that encapsulates an option space.")
        if self.option_type == "record":
            fields = self.parsed_record_types()
            unknown = [field for field in fields if field not in self.RECORD_FIELD_TYPES]
            if len(fields) < 2:
                problems.append("A record has at least two fields: list their types, separated by commas.")
            elif unknown:
                listed = ", ".join(f"'{field}'" for field in unknown)
                problems.append(
                    f"Kea refuses the record field types {listed}. "
                    "A field takes any option type except empty and record."
                )
        return problems

    IP_TYPES = {"ipv4-address", "ipv6-address"}

    @property
    def space_name(self):
        """Return the effective space name for KEA config"""
        if self.vendor_option_space:
            return self.vendor_option_space.name
        return self.option_space

    def parsed_record_types(self):
        """Return a list of type strings from the comma-separated record_types field."""
        if not self.record_types:
            return []
        return [t.strip() for t in self.record_types.split(",")]

    def record_ip_field_index(self):
        """Return the index of the first IP-type field in record_types, or None."""
        for i, t in enumerate(self.parsed_record_types()):
            if t in self.IP_TYPES:
                return i
        return None

    IP_FAMILIES = {"ipv4-address": 4, "ipv6-address": 6}

    def ip_family(self):
        """Return 4 or 6 for the addresses this option carries (in a record, its address field), else None."""
        if self.option_type == "record":
            index = self.record_ip_field_index()
            return None if index is None else self.IP_FAMILIES[self.parsed_record_types()[index]]
        return self.IP_FAMILIES.get(self.option_type)

    def to_kea_dict(self):
        """Return a dictionary representation for KEA option-def configuration.

        Returns:
            Dictionary with KEA option-def format:
            {
                "name": "option-name",
                "code": 123,
                "type": "string",
                "space": "dhcp4",  # or vendor space name
                ...
            }
        """
        result = {
            "name": self.name,
            "code": self.code,
            "type": self.option_type,
            "space": self.space_name,
        }

        if self.is_array:
            result["array"] = True
        if self.encapsulate:
            result["encapsulate"] = self.encapsulate
        if self.record_types:
            result["record-types"] = self.record_types

        return result


class OptionData(NetBoxModel):
    """DHCP Option Data/Value (KEA option-data)

    Represents actual option values that can be assigned to client classes,
    subnets/prefixes, or globally. Can reference a custom OptionDefinition
    or use standard DHCP option names/codes.
    """

    OPTION_SPACE_CHOICES = (
        ("dhcp4", "DHCPv4"),
        ("dhcp6", "DHCPv6"),
    )

    DELIVERY_TYPE_CHOICES = (
        ("standard", "Standard (direct option)"),
        ("option43", "Option 43 (Vendor-Encapsulated-Options)"),
        ("vivso", "Option 125 (VIVSO)"),
    )

    definition = models.ForeignKey(
        OptionDefinition,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="option_data_instances",
        help_text="Reference to custom option definition (leave blank for standard options)",
    )
    distinctive_name = models.CharField(
        max_length=100,
        unique=True,
        verbose_name="Distinctive Name",
        help_text="Unique identifier for this option data instance (KEA name/code comes from definition)",
    )
    option_space = models.CharField(
        max_length=50,
        choices=OPTION_SPACE_CHOICES,
        default="dhcp4",
        help_text="Option space for standard options",
    )
    vendor_option_space = models.ForeignKey(
        VendorOptionSpace,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="option_data_instances",
        help_text="Vendor option space (for vendor-specific option data)",
    )
    delivery_type = models.CharField(
        max_length=20,
        choices=DELIVERY_TYPE_CHOICES,
        default="standard",
        help_text="How to deliver this option: standard (direct), Option 43, or VIVSO (Option 125)",
    )
    data = models.TextField(blank=True, default="", help_text="Option value/data")
    record_manual_fields = models.JSONField(
        blank=True,
        null=True,
        help_text="For record-type options with IP sources: JSON dict mapping field positions to manual values.",
    )
    always_send = models.BooleanField(
        default=False,
        help_text="Always send this option even if not requested by client",
    )
    csv_format = models.BooleanField(default=True, help_text="Data is in CSV format (KEA default)")
    description = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = (
            "delivery_type",
            "vendor_option_space",
            "option_space",
            "distinctive_name",
        )
        verbose_name = "Option Data"
        verbose_name_plural = "Option Data"

    def clean(self):
        super().clean()
        # Standard delivery should not have a vendor_option_space
        if self.delivery_type == "standard" and self.vendor_option_space:
            raise ValidationError(
                {
                    "vendor_option_space": "Vendor Option Space should not be set for standard (direct) option delivery. "
                    "Use Option 43 or VIVSO delivery type for vendor-specific options."
                }
            )
        # VIVSO requires enterprise_id on the vendor_option_space
        if self.delivery_type == "vivso":
            if not self.vendor_option_space:
                raise ValidationError({"vendor_option_space": "Vendor Option Space is required for VIVSO delivery."})
            if not self.vendor_option_space.enterprise_id:
                raise ValidationError(
                    {
                        "vendor_option_space": "Selected Vendor Option Space must have an Enterprise ID for VIVSO delivery."
                    }
                )
        # Option 43 requires a vendor_option_space
        if self.delivery_type == "option43" and not self.vendor_option_space:
            raise ValidationError({"vendor_option_space": "Vendor Option Space is required for Option 43 delivery."})
        # If csv_format is False, data must be valid hexadecimal
        if not self.csv_format and self.data:
            # Remove any spaces or colons that might be used as separators
            hex_data = self.data.replace(" ", "").replace(":", "").replace("-", "")
            # Check if it's valid hexadecimal
            try:
                if hex_data:
                    int(hex_data, 16)
                    # Check for even number of characters (complete bytes)
                    if len(hex_data) % 2 != 0:
                        raise ValidationError(
                            {"data": "Hexadecimal data must have an even number of characters (complete bytes)."}
                        )
            except ValueError as err:
                raise ValidationError(
                    {
                        "data": 'When CSV format is disabled, data must be a valid hexadecimal string (e.g., "48656C6C6F" or "48:65:6C:6C:6F").'
                    }
                ) from err
        # If referencing a definition, sync the space info
        if self.definition:
            if self.definition.vendor_option_space and not self.vendor_option_space:
                self.vendor_option_space = self.definition.vendor_option_space

        # Type-based validation of data against definition's option_type
        # For record types with IP sources, validate only the manual fields — IP
        # positions are filled from validated NetBox objects and need no re-checking.
        if self.record_manual_fields and self.definition and self.definition.option_type == "record":
            record_types = self.definition.parsed_record_types()
            ip_index = self.definition.record_ip_field_index()
            for idx_str, val in self.record_manual_fields.items():
                i = int(idx_str)
                if i == ip_index or not val or i >= len(record_types):
                    continue
                self._validate_typed_value(val, record_types[i])
        elif self.csv_format and self.data and self.definition:
            values = [v.strip() for v in self.data.split(",")] if self.definition.is_array else [self.data.strip()]
            # Single-value options must not contain commas, unless the definition
            # is a "record" type where commas separate fields within a single value
            # (e.g., slp-service-scope: "true, FPSLP, Unscoped").
            if not self.definition.is_array and self.definition.option_type != "record" and "," in self.data:
                raise ValidationError(
                    {"data": "This option does not accept multiple values (definition is not an array)."}
                )
            for val in values:
                if val:
                    self._validate_typed_value(val, self.definition.option_type)

    @staticmethod
    def _validate_typed_value(value, option_type):
        """Validate a single value against the expected KEA option type."""
        import ipaddress as ipaddress_mod

        validators = {
            "ipv4-address": (ipaddress_mod.IPv4Address, "Must be a valid IPv4 address (e.g., 192.168.1.1)."),
            "ipv6-address": (ipaddress_mod.IPv6Address, "Must be a valid IPv6 address (e.g., 2001:db8::1)."),
            "ipv6-prefix": (ipaddress_mod.IPv6Network, "Must be a valid IPv6 prefix (e.g., 2001:db8::/32)."),
        }
        if option_type in validators:
            cls, msg = validators[option_type]
            try:
                cls(value)
            except (ValueError, ipaddress_mod.AddressValueError, ipaddress_mod.NetmaskValueError):
                raise ValidationError({"data": f"'{value}': {msg}"}) from None
            return

        if option_type == "boolean":
            if value.lower() not in ("true", "false", "0", "1"):
                raise ValidationError({"data": f"'{value}': Must be true, false, 0, or 1."})
            return

        int_ranges = {
            "uint8": (0, 255),
            "uint16": (0, 65535),
            "uint32": (0, 4294967295),
            "int8": (-128, 127),
            "int16": (-32768, 32767),
            "int32": (-2147483648, 2147483647),
        }
        if option_type in int_ranges:
            lo, hi = int_ranges[option_type]
            try:
                n = int(value)
            except ValueError:
                raise ValidationError({"data": f"'{value}': Must be an integer."}) from None
            if not (lo <= n <= hi):
                raise ValidationError({"data": f"'{value}': Must be between {lo} and {hi} for {option_type}."})
            return

        if option_type == "fqdn":
            import re

            if not re.match(r"^(?!-)[A-Za-z0-9-]{1,63}(?<!-)(\.[A-Za-z0-9-]{1,63})*\.?$", value):
                raise ValidationError({"data": f"'{value}': Must be a valid FQDN."})
            return

        # string, binary, empty, record, tuple, psid — no extra validation

    def __str__(self):
        if self.vendor_option_space:
            return f"{self.distinctive_name} ({self.vendor_option_space.name})"
        return self.distinctive_name

    def get_absolute_url(self):
        return reverse("plugins:netbox_dhcp_kea_plugin:optiondata", args=[self.pk])

    @property
    def name(self):
        """Return the KEA option name from the definition"""
        if self.definition:
            return self.definition.name
        return None

    @property
    def code(self):
        """Return the KEA option code from the definition"""
        if self.definition:
            return self.definition.code
        return None

    @property
    def ascii_data(self):
        """Return hex data converted to ASCII, or resolved IP sources if linked."""
        # Resolve from IP sources if any are linked
        # In ordinal order, the model's own. all() reads what for_config() loaded.
        ip_sources = list(self.ip_sources.all()) if self.pk else []
        if ip_sources:
            resolved = [self._resolve_ip(src.ip_source) for src in ip_sources]
            resolved_ips = [ip for ip in resolved if ip]
            if resolved_ips:
                return ", ".join(resolved_ips)
        if self.csv_format or not self.data:
            return self.data
        try:
            # Remove any separators
            hex_data = self.data.replace(" ", "").replace(":", "").replace("-", "")
            # Convert hex to bytes, then to ASCII
            bytes_data = bytes.fromhex(hex_data)
            # Replace non-printable characters with dots
            ascii_str = "".join(chr(b) if 32 <= b < 127 else "." for b in bytes_data)
            return ascii_str
        except (ValueError, TypeError):
            return self.data

    @property
    def kea_space(self):
        """The option space Kea gets this option in.

        Sent in option 125 (VIVSO), it is the enterprise's space. Otherwise it is
        the vendor option space when the option has one, and its own space when not.
        """
        if self.delivery_type == "vivso" and self.vendor_option_space:
            return self.vendor_option_space.vivso_space
        if self.vendor_option_space:
            return self.vendor_option_space.name
        return self.option_space

    def vivso_definition(self):
        """This option's definition in the space Kea reads the enterprise's option 125 from, or None.

        It is the definition of the vendor's own space under another space name,
        so it says the same: array, record-types and encapsulate included.
        """
        if self.delivery_type != "vivso" or self.definition is None or self.vendor_option_space is None:
            return None
        if not self.vendor_option_space.enterprise_id:
            return None
        return {**self.definition.to_kea_dict(), "space": self.vendor_option_space.vivso_space}

    def to_kea_dict(self):
        """Return a dictionary representation for KEA option-data configuration"""
        result = {"space": self.kea_space}

        # Add name and code
        result["name"] = self.name
        if self.code:
            result["code"] = self.code

        result["data"] = self.kea_data()

        # Add optional fields
        if self.always_send:
            result["always-send"] = True
        if not self.csv_format:
            result["csv-format"] = False

        return result

    @classmethod
    def for_config(cls):
        """Option data with what rendering reads from each: vendor option space, definition and IP sources."""
        return cls.objects.select_related(
            "vendor_option_space", "definition", "definition__vendor_option_space"
        ).prefetch_related("ip_sources__ip_source")

    @classmethod
    def for_lists(cls):
        """Option data with what a row of its table and of the REST API reads.

        That is what rendering reads, since both show the data Kea gets, the
        manufacturer a vendor option space is named with, and the content type the
        API gives for each IP source.
        """
        return (
            cls.for_config()
            .select_related("vendor_option_space__manufacturer")
            .prefetch_related("ip_sources__content_type")
        )

    def kea_data(self):
        """The data Kea gets: assembled from the record fields and IP sources when the option has them."""
        # In ordinal order, the model's own. all() reads what for_config() loaded; order_by() would query again.
        ip_sources = self.ip_sources.all()

        if self.record_manual_fields and self.definition and self.definition.option_type == "record":
            # Record-type with IP sources: assemble from manual fields + resolved IPs
            record_types = self.definition.parsed_record_types()
            ip_index = self.definition.record_ip_field_index()
            parts = []
            for i, _type_name in enumerate(record_types):
                if i == ip_index:
                    # Resolve IP sources for this position
                    resolved = [self._resolve_ip(src.ip_source) for src in ip_sources]
                    seen = set()
                    for entry in resolved:
                        if not entry:
                            continue
                        for ip in entry.split(", "):
                            if ip not in seen:
                                seen.add(ip)
                                parts.append(ip)
                else:
                    parts.append(self.record_manual_fields.get(str(i), ""))
            return ", ".join(parts)
        if ip_sources.exists():
            resolved = [self._resolve_ip(src.ip_source) for src in ip_sources]
            # Flatten (CNAME sources may resolve to multiple comma-separated IPs)
            # and deduplicate while preserving order.
            seen = set()
            unique_ips = []
            for entry in resolved:
                if not entry:
                    continue
                for ip in entry.split(", "):
                    if ip not in seen:
                        seen.add(ip)
                        unique_ips.append(ip)
            if unique_ips:
                return ", ".join(unique_ips)
            return self.data  # fallback if all sources deleted
        return self.data

    @staticmethod
    def _resolve_ip(obj):
        """Extract IP string from an IPAddress or DNS Record object.

        For A records, returns the record value (an IP address).
        For CNAME records, follows the chain to the target A records and
        returns their IPs as a comma-separated string.
        """
        if obj is None:
            return None

        if isinstance(obj, IPAddress):
            return str(obj.address.ip)
        # Check for DNS Record without hard import
        try:
            from netbox_dns.models import Record as DNSRecord

            if isinstance(obj, DNSRecord):
                if obj.type in ("A", "AAAA"):
                    return obj.value
                if obj.type == "CNAME":
                    ips = OptionData._resolve_cname_chain(obj.value, DNSRecord)
                    return ", ".join(ips) if ips else None
                return obj.value
        except ImportError:
            pass
        return None

    @staticmethod
    def _resolve_cname_chain(fqdn, DNSRecord, max_depth=10):
        """Follow a CNAME chain until A/AAAA records are reached.

        Returns a list of IP address strings. Stops after *max_depth* hops
        to guard against circular CNAME references.
        """
        visited = set()
        current = fqdn
        for __ in range(max_depth):
            if current in visited:
                break
            visited.add(current)
            # Look for A/AAAA records at this name
            addresses = list(DNSRecord.objects.filter(fqdn=current, type__in=("A", "AAAA")))
            if addresses:
                return [record.value for record in addresses]
            # Follow one more CNAME hop
            cname = DNSRecord.objects.filter(fqdn=current, type="CNAME").first()
            if cname is None:
                break
            current = cname.value
        return []


class OptionDataIPSource(NetBoxModel):
    """Links an OptionData to an IP source (IPAddress or DNS Record) via GenericFK.

    When IP sources are linked, OptionData.to_kea_dict() resolves current IPs
    from the linked objects instead of using the manual ``data`` field.
    Multiple sources are ordered by ``ordinal`` for array-type options.
    """

    option_data = models.ForeignKey(
        to="OptionData",
        on_delete=models.CASCADE,
        related_name="ip_sources",
    )
    content_type = models.ForeignKey(
        to=ContentType,
        on_delete=models.CASCADE,
        limit_choices_to=models.Q(app_label="ipam", model="ipaddress"),
    )
    object_id = models.PositiveBigIntegerField()
    ip_source = GenericForeignKey("content_type", "object_id")
    ordinal = models.PositiveSmallIntegerField(
        default=0,
        help_text="Order of this IP source within the option data value list.",
    )

    class Meta:
        ordering = ("ordinal",)
        verbose_name = "IP Source"
        verbose_name_plural = "IP Sources"

    def __str__(self):
        return f"{self.option_data} → {self.ip_source}"

    def get_absolute_url(self):
        return self.option_data.get_absolute_url()
