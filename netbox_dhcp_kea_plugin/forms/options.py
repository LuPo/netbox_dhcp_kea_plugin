"""Vendor option space, option definition and option data forms."""

import ipaddress

from dcim.models import Manufacturer
from django import forms
from ipam.models import IPAddress
from netbox.forms import (
    NetBoxModelFilterSetForm,
    NetBoxModelForm,
    NetBoxModelImportForm,
)
from netbox.plugins.utils import get_plugin_config
from utilities.forms.fields import (
    CSVChoiceField,
    CSVModelChoiceField,
    DynamicModelChoiceField,
    DynamicModelMultipleChoiceField,
)
from utilities.forms.rendering import FieldSet, InlineFields
from utilities.forms.utils import get_field_value
from utilities.forms.widgets import HTMXSelect

from ..models import (
    OptionData,
    OptionDefinition,
    VendorOptionSpace,
)
from .common import ImportModelDefaultsMixin, ShownFieldSets, shown_fieldsets


def standard_option_using_code(code, option_space, exclude_pk=None):
    """
    Return the standard option that already has this code in a base option space, or None.

    A definition outside a vendor option space cannot reuse such a code: the option is
    already defined, by the RFC and in KEA.
    """
    if not code:
        return None
    return (
        OptionDefinition.objects.filter(
            code=code,
            option_space=option_space,
            vendor_option_space__isnull=True,
            is_standard=True,
        )
        .exclude(pk=exclude_pk)
        .first()
    )


def ip_source_limit(definition):
    """
    Return how many IP sources an option data of this definition takes: None for any number, else 1 or 0.

    IP address options take sources, and so does a record with an address field. An option
    that is not an array takes one; in a record only the last field can be an array (KEA's rule).
    """
    if definition.option_type in OptionDefinition.IP_TYPES:
        return None if definition.is_array else 1
    ip_index = definition.record_ip_field_index() if definition.option_type == "record" else None
    if ip_index is None:
        return 0
    is_last = ip_index == len(definition.parsed_record_types()) - 1
    return None if definition.is_array and is_last else 1


def ip_source_family_errors(definition, sources):
    """
    Return a message for each IP source whose addresses are not of the definition's family.

    One IPv6 address in an ipv4-address option, or the reverse, makes KEA refuse the whole
    configuration. A source is checked by the addresses it resolves to now, as the
    configuration would get them, so a CNAME is checked by its A and AAAA records.
    """
    family = definition.ip_family() if definition is not None else None
    if family is None:
        return []
    errors = []
    for source in sources:
        resolved = OptionData._resolve_ip(source) or ""
        wrong = []
        for address in filter(None, resolved.split(", ")):
            try:
                if ipaddress.ip_address(address).version != family:
                    wrong.append(address)
            except ValueError:
                wrong.append(address)
        if wrong:
            errors.append(
                f"{source} resolves to {', '.join(wrong)}, but '{definition.name}' takes IPv{family} addresses."
            )
    return errors


class VendorOptionSpaceForm(NetBoxModelForm):
    manufacturer = DynamicModelChoiceField(
        queryset=Manufacturer.objects.all(),
        required=False,
        help_text="Manufacturer/vendor associated with this option space",
    )

    fieldsets = ShownFieldSets(
        FieldSet("name", "enterprise_id", "manufacturer", "description", "tags", name="Vendor Option Space"),
    )

    class Meta:
        model = VendorOptionSpace
        fields = ("name", "enterprise_id", "manufacturer", "description", "tags")


class VendorOptionSpaceFilterForm(NetBoxModelFilterSetForm):
    model = VendorOptionSpace
    name = forms.CharField(required=False)
    manufacturer = DynamicModelChoiceField(
        queryset=Manufacturer.objects.all(),
        required=False,
    )
    enterprise_id = forms.IntegerField(required=False)


class VendorOptionSpaceImportForm(NetBoxModelImportForm):
    manufacturer = CSVModelChoiceField(
        queryset=Manufacturer.objects.all(),
        required=False,
        to_field_name="name",
        help_text="Manufacturer/vendor name",
    )

    class Meta:
        model = VendorOptionSpace
        fields = ("name", "enterprise_id", "manufacturer", "description", "tags")


class OptionDefinitionForm(NetBoxModelForm):
    vendor_option_space = DynamicModelChoiceField(
        queryset=VendorOptionSpace.objects.all(),
        required=False,
        help_text="Vendor option space this definition belongs to",
    )

    class Meta:
        model = OptionDefinition
        fields = (
            "name",
            "code",
            "option_type",
            "option_space",
            "vendor_option_space",
            "is_array",
            "encapsulate",
            "record_types",
            "description",
            "tags",
        )
        widgets = {
            "option_type": HTMXSelect(),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        option_type = get_field_value(self, "option_type")
        if option_type != "record":
            self.fields.pop("record_types", None)

    @shown_fieldsets
    def fieldsets(self):
        advanced_fields = ["is_array", "encapsulate"]
        if "record_types" in self.fields:
            advanced_fields.append("record_types")
        return (
            FieldSet(
                "name",
                InlineFields("code", "option_type", label="Code & Type"),
                InlineFields("option_space", "vendor_option_space", label="Option Space"),
                "description",
                "tags",
                name="Option Definition",
            ),
            FieldSet(*advanced_fields, name="Advanced"),
        )

    def clean(self):
        super().clean()
        # Prevent creating definitions that would conflict with standard options
        code = self.cleaned_data.get("code")
        option_space = self.cleaned_data.get("option_space", "dhcp4")
        vendor_option_space = self.cleaned_data.get("vendor_option_space")

        if not vendor_option_space:
            existing = standard_option_using_code(
                code, option_space, exclude_pk=self.instance.pk if self.instance else None
            )
            if existing:
                raise forms.ValidationError(
                    f"Cannot create: option code {code} in {option_space} space is already a standard DHCP option ({existing.name})."
                )


class OptionDefinitionFilterForm(NetBoxModelFilterSetForm):
    model = OptionDefinition
    name = forms.CharField(required=False)
    code = forms.IntegerField(required=False)
    option_type = forms.ChoiceField(
        choices=[("", "---------")] + list(OptionDefinition.OPTION_TYPE_CHOICES),
        required=False,
    )
    option_space = forms.ChoiceField(
        choices=[("", "---------")] + list(OptionDefinition.OPTION_SPACE_CHOICES),
        required=False,
    )
    vendor_option_space = DynamicModelChoiceField(queryset=VendorOptionSpace.objects.all(), required=False)
    is_standard = forms.NullBooleanField(
        required=False,
        label="Standard Option",
        widget=forms.Select(
            choices=[
                ("", "---------"),
                ("true", "Yes"),
                ("false", "No"),
            ]
        ),
    )
    is_array = forms.NullBooleanField(
        required=False,
        widget=forms.Select(
            choices=[
                ("", "---------"),
                ("true", "Yes"),
                ("false", "No"),
            ]
        ),
    )


class OptionDefinitionImportForm(NetBoxModelImportForm):
    # Kea's names for option_type and option_space, which the export writes instead
    export_exclude = ("type", "space")

    # Model fields
    option_type = CSVChoiceField(
        choices=OptionDefinition.OPTION_TYPE_CHOICES,
        required=False,  # Made optional - can come from 'type' alias
        help_text="Data type (e.g., string, binary, boolean, ipv4-address)",
    )
    option_space = CSVChoiceField(
        choices=OptionDefinition.OPTION_SPACE_CHOICES,
        required=False,
        help_text="Option space (dhcp4 or dhcp6)",
    )
    vendor_option_space = CSVModelChoiceField(
        queryset=VendorOptionSpace.objects.all(),
        required=False,
        to_field_name="name",
        help_text="Vendor option space name",
    )
    # KEA JSON aliases - these translate to model fields
    type = CSVChoiceField(
        choices=OptionDefinition.OPTION_TYPE_CHOICES,
        required=False,
        help_text="KEA alias for option_type",
    )
    space = forms.CharField(
        required=False,
        help_text="KEA alias for option_space or vendor_option_space",
    )

    class Meta:
        model = OptionDefinition
        fields = (
            "name",
            "code",
            "option_type",
            "option_space",
            "vendor_option_space",
            "is_array",
            "encapsulate",
            "record_types",
            "description",
            "tags",
        )

    def clean(self):
        super().clean()

        # Translate KEA JSON field names to model field names
        # 'type' -> 'option_type'
        if not self.cleaned_data.get("option_type") and self.cleaned_data.get("type"):
            self.cleaned_data["option_type"] = self.cleaned_data["type"]

        # 'space' -> 'option_space' or 'vendor_option_space'
        space = self.cleaned_data.get("space")
        if space and not self.cleaned_data.get("option_space") and not self.cleaned_data.get("vendor_option_space"):
            if space in ("dhcp4", "dhcp6", "vendor-encapsulated-options-space"):
                self.cleaned_data["option_space"] = space
            else:
                # Any other space is a vendor option space; a typo must not land the definition in dhcp4
                vendor_space = VendorOptionSpace.objects.filter(name=space).first()
                if vendor_space is None:
                    raise forms.ValidationError({"space": f"No vendor option space is named '{space}'."})
                self.cleaned_data["vendor_option_space"] = vendor_space

        # The checks below use the values the definition will have: an update keeps what its row
        # leaves out (NetBox drops those fields), and a new definition without option_space gets
        # the default, dhcp4.
        def saved_value(name):
            if name in self.cleaned_data:
                return self.cleaned_data[name]
            return getattr(self.instance, name)

        # Ensure option_type is set
        if not saved_value("option_type"):
            raise forms.ValidationError({"option_type": "This field is required (or use 'type' for KEA JSON format)."})

        # Prevent importing definitions that would conflict with standard options
        code = saved_value("code")
        option_space = saved_value("option_space") or self.instance.option_space
        vendor_option_space = saved_value("vendor_option_space")

        if not vendor_option_space:
            existing = standard_option_using_code(code, option_space, exclude_pk=self.instance.pk)
            if existing:
                raise forms.ValidationError(
                    f"Cannot import: option code {code} in {option_space} space is a standard DHCP option ({existing.name})."
                )
        return self.cleaned_data


class OptionDataForm(NetBoxModelForm):
    vendor_option_space = DynamicModelChoiceField(
        queryset=VendorOptionSpace.objects.all(),
        required=False,
        null_option="None",
        help_text="Vendor option space (required for Option 43 and VIVSO delivery)",
    )
    definition = DynamicModelChoiceField(
        queryset=OptionDefinition.objects.all(),
        required=True,
        query_params={
            "vendor_option_space_id": "$vendor_option_space",
            "option_space": "$option_space",
        },
        help_text="Option definition - filtered by vendor option space, or by option space when no vendor is selected",
    )

    # IP source fields — conditionally shown when definition is ipv4-address type.
    # These are defined here and deleted in __init__ when not applicable.
    ipam_ip_sources = DynamicModelMultipleChoiceField(
        queryset=IPAddress.objects.all(),
        required=False,
        label="IPAM IP Addresses",
        help_text="Select IP addresses from NetBox IPAM. Overrides the Data field in KEA config output.",
    )

    class Meta:
        model = OptionData
        fields = (
            "distinctive_name",
            "delivery_type",
            "vendor_option_space",
            "definition",
            "option_space",
            "data",
            "always_send",
            "csv_format",
            "description",
            "tags",
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Ensure csv_format defaults to True (matching model default)
        if not self.instance.pk:
            self.fields["csv_format"].initial = True

        # Add HTMX attributes to the definition widget so the form reloads on change
        defn_widget = self.fields["definition"].widget
        defn_widget.attrs.update(
            {
                "hx-get": ".",
                "hx-include": "#form_fields",
                "hx-target": "#form_fields",
            }
        )

        # Determine form mode based on selected definition
        # Modes: "simple_ip" (plain ipv4/ipv6), "record" (individual fields per record type), "manual" (text data)
        self._record_mode = False
        self._record_types_list = []
        self._record_ip_index = None
        mode = "manual"
        is_array = True
        definition_id = get_field_value(self, "definition")
        defn = None
        if definition_id:
            try:
                defn = OptionDefinition.objects.get(pk=definition_id)
                is_array = defn.is_array
                if defn.option_type in OptionDefinition.IP_TYPES:
                    mode = "simple_ip"
                elif defn.option_type == "record" and defn.record_types:
                    mode = "record"
            except OptionDefinition.DoesNotExist:
                pass

        if mode == "manual":
            self.fields.pop("ipam_ip_sources", None)
            self.fields.pop("dns_record_sources", None)
        elif mode == "simple_ip":
            # Hide data field — IP sources replace manual data entry
            self.fields.pop("data", None)
            self._add_ip_source_fields(is_array)
            if self.instance.pk:
                self._populate_ip_source_fields()
        elif mode == "record":
            self._record_mode = True
            self._record_types_list = defn.parsed_record_types()
            self._record_ip_index = defn.record_ip_field_index()
            # Hide the plain data field — we build it from individual record fields
            self.fields.pop("data", None)
            # Add a field for each position in the record
            for i, type_name in enumerate(self._record_types_list):
                if type_name in OptionDefinition.IP_TYPES:
                    continue  # IP positions get source selectors below
                if type_name == "boolean":
                    self.fields[f"record_field_{i}"] = forms.ChoiceField(
                        choices=[("true", "True"), ("false", "False")],
                        label=f"Field {i + 1} ({type_name})",
                        required=False,
                        help_text=f"Record field {i + 1}: {type_name}",
                    )
                else:
                    self.fields[f"record_field_{i}"] = forms.CharField(
                        label=f"Field {i + 1} ({type_name})",
                        required=False,
                        help_text=f"Record field {i + 1}: {type_name}",
                    )
            # Add IP source selectors if the record has an IP-type field
            if self._record_ip_index is not None:
                # Only the last field in a record can be an array in KEA
                ip_is_array = is_array and self._record_ip_index == len(self._record_types_list) - 1
                self._add_ip_source_fields(ip_is_array)
            else:
                self.fields.pop("ipam_ip_sources", None)
                self.fields.pop("dns_record_sources", None)
            # Pre-populate for existing objects
            if self.instance.pk:
                self._populate_ip_source_fields()

    def _add_ip_source_fields(self, is_array):
        """Add IPAM and DNS IP source selector fields."""
        if not is_array:
            self.fields["ipam_ip_sources"] = DynamicModelChoiceField(
                queryset=IPAddress.objects.all(),
                required=False,
                label="IPAM IP Address",
                help_text="Select an IP address from NetBox IPAM.",
            )
        # (multi-select is already defined as a class field; only override for single)

        if get_plugin_config("netbox_dhcp_kea_plugin", "enable_netbox_dns"):
            try:
                from netbox_dns.models import Record as DNSRecord

                dns_query_params = {"type": ["A", "AAAA", "CNAME"]}
                if is_array:
                    self.fields["dns_record_sources"] = DynamicModelMultipleChoiceField(
                        queryset=DNSRecord.objects.all(),
                        query_params=dns_query_params,
                        required=False,
                        label="DNS Records",
                        help_text="Select DNS A/AAAA or CNAME records. IPs resolved at KEA config generation time.",
                    )
                else:
                    self.fields["dns_record_sources"] = DynamicModelChoiceField(
                        queryset=DNSRecord.objects.all(),
                        query_params=dns_query_params,
                        required=False,
                        label="DNS Record",
                        help_text="Select a DNS A/AAAA or CNAME record. IP resolved at KEA config generation time.",
                    )
            except ImportError:
                pass

    def _populate_ip_source_fields(self):
        """Set initial values for IP source fields from existing OptionDataIPSource entries."""
        from django.contrib.contenttypes.models import ContentType

        from netbox_dhcp_kea_plugin.models import OptionDataIPSource

        # Populate record manual fields from stored JSON
        if self._record_mode and self.instance.record_manual_fields:
            for idx_str, value in self.instance.record_manual_fields.items():
                field_name = f"record_field_{idx_str}"
                if field_name in self.fields:
                    self.initial[field_name] = value

        sources = OptionDataIPSource.objects.filter(option_data=self.instance).order_by("ordinal")
        if not sources.exists():
            return

        ipam_ct = ContentType.objects.get(app_label="ipam", model="ipaddress")
        ipam_ids = list(sources.filter(content_type=ipam_ct).values_list("object_id", flat=True))
        if ipam_ids and "ipam_ip_sources" in self.fields:
            self.initial["ipam_ip_sources"] = ipam_ids

        if "dns_record_sources" in self.fields:
            try:
                dns_ct = ContentType.objects.get(app_label="netbox_dns", model="record")
                dns_ids = list(sources.filter(content_type=dns_ct).values_list("object_id", flat=True))
                if dns_ids:
                    self.initial["dns_record_sources"] = dns_ids
            except ContentType.DoesNotExist:
                pass

    @shown_fieldsets
    def fieldsets(self):
        base = [
            FieldSet(
                "distinctive_name",
                "delivery_type",
                "vendor_option_space",
                "option_space",
                "definition",
                name="Option Selection",
            ),
        ]
        # Build value fieldset based on form mode
        if self._record_mode:
            # Record mode: individual fields for each record position + IP source selectors
            record_items = []
            for i, _type_name in enumerate(self._record_types_list):
                field_name = f"record_field_{i}"
                if field_name in self.fields:
                    record_items.append(field_name)
            if "ipam_ip_sources" in self.fields:
                record_items.append("ipam_ip_sources")
            if "dns_record_sources" in self.fields:
                record_items.append("dns_record_sources")
            record_items.append(InlineFields("always_send", "csv_format", label="Flags"))
            base.append(FieldSet(*record_items, name="Record Fields"))
        else:
            ip_source_items = []
            if "ipam_ip_sources" in self.fields:
                ip_source_items.append("ipam_ip_sources")
            if "dns_record_sources" in self.fields:
                ip_source_items.append("dns_record_sources")
            if ip_source_items:
                base.append(
                    FieldSet(
                        *ip_source_items, InlineFields("always_send", "csv_format", label="Flags"), name="IP Sources"
                    )
                )
            else:
                base.append(FieldSet("data", InlineFields("always_send", "csv_format", label="Flags"), name="Value"))
        base.append(FieldSet("description", "tags", name="Metadata"))
        return tuple(base)

    def clean(self):
        super().clean()
        # The selected IP sources have to give addresses of the option's family.
        sources = []
        for field_name in ("ipam_ip_sources", "dns_record_sources"):
            selection = self.cleaned_data.get(field_name)
            if not selection:
                continue
            # A single select gives one object, a multiple select a queryset
            sources.extend(selection if hasattr(selection, "__iter__") else [selection])
        definition = self.cleaned_data.get("definition")
        # Each selector takes one object for a non-array option, but both can be filled.
        if definition is not None and len(sources) > 1 and ip_source_limit(definition) == 1:
            raise forms.ValidationError(
                f"Option definition '{definition.name}' is not an array: choose an IPAM address or a DNS record, "
                "not both."
            )
        errors = ip_source_family_errors(definition, sources)
        if errors:
            raise forms.ValidationError(errors)
        return self.cleaned_data

    def save(self, *args, **kwargs):
        # Collect record manual fields into JSON before saving
        if self._record_mode:
            manual_fields = {}
            for i, _type_name in enumerate(self._record_types_list):
                field_name = f"record_field_{i}"
                if field_name in self.cleaned_data:
                    manual_fields[str(i)] = self.cleaned_data[field_name]
            self.instance.record_manual_fields = manual_fields or None
            if self._record_ip_index is not None:
                # Has IP sources — data will be assembled at config generation time
                self.instance.data = ""
            else:
                # No IP sources — assemble data now from manual fields
                parts = [manual_fields.get(str(i), "") for i in range(len(self._record_types_list))]
                self.instance.data = ", ".join(parts)
        instance = super().save(*args, **kwargs)
        self._save_ip_sources(instance)
        return instance

    def _save_ip_sources(self, instance):
        """Sync OptionDataIPSource entries from form selections."""
        from django.contrib.contenttypes.models import ContentType

        from netbox_dhcp_kea_plugin.models import OptionDataIPSource

        # Only process if IP source fields were present in the form
        if "ipam_ip_sources" not in self.fields and "dns_record_sources" not in self.fields:
            return

        # Clear existing sources and rebuild
        OptionDataIPSource.objects.filter(option_data=instance).delete()

        ordinal = 0

        # Add IPAM IP sources
        ipam_selection = self.cleaned_data.get("ipam_ip_sources")
        if ipam_selection:
            ipam_ct = ContentType.objects.get(app_label="ipam", model="ipaddress")
            # Handle both single and multi-select
            if not hasattr(ipam_selection, "__iter__"):
                ipam_selection = [ipam_selection]
            for ip_obj in ipam_selection:
                OptionDataIPSource.objects.create(
                    option_data=instance,
                    content_type=ipam_ct,
                    object_id=ip_obj.pk,
                    ordinal=ordinal,
                )
                ordinal += 1

        # Add DNS Record sources
        dns_selection = self.cleaned_data.get("dns_record_sources")
        if dns_selection:
            try:
                dns_ct = ContentType.objects.get(app_label="netbox_dns", model="record")
                if not hasattr(dns_selection, "__iter__"):
                    dns_selection = [dns_selection]
                for record_obj in dns_selection:
                    OptionDataIPSource.objects.create(
                        option_data=instance,
                        content_type=dns_ct,
                        object_id=record_obj.pk,
                        ordinal=ordinal,
                    )
                    ordinal += 1
            except ContentType.DoesNotExist:
                pass


class OptionDataFilterForm(NetBoxModelFilterSetForm):
    model = OptionData
    distinctive_name = forms.CharField(required=False, label="Distinctive Name")
    definition = DynamicModelChoiceField(queryset=OptionDefinition.objects.all(), required=False)
    vendor_option_space = DynamicModelChoiceField(queryset=VendorOptionSpace.objects.all(), required=False)
    delivery_type = forms.ChoiceField(
        choices=[("", "---------")] + list(OptionData.DELIVERY_TYPE_CHOICES),
        required=False,
    )
    always_send = forms.NullBooleanField(
        required=False,
        widget=forms.Select(
            choices=[
                ("", "---------"),
                ("true", "Yes"),
                ("false", "No"),
            ]
        ),
    )


class OptionDataImportForm(ImportModelDefaultsMixin, NetBoxModelImportForm):
    # The export writes the code next to the name it belongs to
    field_order = ("distinctive_name", "definition", "code")

    definition = CSVModelChoiceField(
        queryset=OptionDefinition.objects.all(),
        required=False,
        to_field_name="name",
        help_text=(
            "Option definition name; required unless code is given. Where several definitions have the name, "
            "it means the one in the row's vendor option space, or without one a standard definition"
        ),
    )
    code = forms.IntegerField(
        required=False,
        min_value=0,
        help_text="Option code of the definition: instead of its name, or with it to tell apart two of one name",
    )
    vendor_option_space = CSVModelChoiceField(
        queryset=VendorOptionSpace.objects.all(),
        required=False,
        to_field_name="name",
        help_text="Vendor option space name",
    )
    delivery_type = CSVChoiceField(
        choices=OptionData.DELIVERY_TYPE_CHOICES,
        required=False,
        help_text="Delivery method: standard, option43, or vivso",
    )

    class Meta:
        model = OptionData
        fields = (
            "distinctive_name",
            "definition",
            "option_space",
            "vendor_option_space",
            "delivery_type",
            "data",
            "always_send",
            "csv_format",
            "description",
            "tags",
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.is_bound:
            self.fields["definition"].queryset = self._row_definitions()

    def export_code(self, obj):
        return obj.code

    def _row_definitions(self):
        """The definitions this row can mean, narrowed only as far as it takes to leave one.

        A definition is unique by vendor option space and code, not by name. When the
        row's name and code fit several, its space picks among them as the edit form's
        selector does: the definitions of the row's vendor option space, or without
        one the standard definitions, of the row's option space.
        """
        definitions = OptionDefinition.objects.all()
        code = str(self.data.get("code") or "").strip()
        if code.isdigit():
            definitions = definitions.filter(code=int(code))
        if self.headers.get("definition"):
            # Named by another attribute, such as definition.id
            return definitions

        name = self.data.get("definition")

        def fitting(queryset):
            return queryset.filter(name=name).count() if name else queryset.count()

        if fitting(definitions) > 1:
            definitions = self._in_row_vendor_space(definitions)
        if fitting(definitions) > 1:
            definitions = definitions.filter(option_space=self.data.get("option_space") or self.instance.option_space)
        return definitions

    def _in_row_vendor_space(self, definitions):
        if "vendor_option_space" not in self.data:
            # An update that leaves the column out keeps the space it has; a new object has none
            return definitions.filter(vendor_option_space=self.instance.vendor_option_space)
        value = self.data["vendor_option_space"]
        if value in (None, ""):
            return definitions.filter(vendor_option_space__isnull=True)
        return definitions.filter(**self.get_related_filter("vendor_option_space", "vendor_option_space", value))

    def clean(self):
        super().clean()
        if "definition" not in self.fields and "code" not in self.fields:
            # An update that leaves the definition as it is
            return self.cleaned_data

        name = self.data.get("definition")
        if "definition" in self.errors:
            if name and self._row_definitions().filter(name=name).count() > 1:
                self.errors["definition"] = self.error_class(
                    [f'More than one option definition here is named "{name}": give its code as well.']
                )
            return self.cleaned_data
        if self.cleaned_data.get("definition") is not None or "code" in self.errors:
            return self.cleaned_data

        code = self.cleaned_data.get("code")
        if code is None:
            self.add_error(
                "definition" if "definition" in self.fields else "code",
                "Give the option definition's name, its code, or both.",
            )
            return self.cleaned_data
        found = list(self._row_definitions()[:2])
        if len(found) == 1:
            self.cleaned_data["definition"] = found[0]
        elif found:
            self.add_error("code", f"More than one option definition here has code {code}: give its name as well.")
        else:
            self.add_error("code", f"No option definition has code {code} in this row's option space.")
        return self.cleaned_data
