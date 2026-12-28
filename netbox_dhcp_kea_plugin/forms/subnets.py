"""Subnet, subnet pool and static reservation forms."""

from dcim.models import MACAddress
from django import forms
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils.html import format_html
from ipam.models import IPAddress, IPRange, Prefix
from netbox.forms import (
    NetBoxModelFilterSetForm,
    NetBoxModelForm,
    NetBoxModelImportForm,
)
from netbox.plugins.utils import get_plugin_config
from utilities.forms.fields import (
    CSVModelChoiceField,
    CSVModelMultipleChoiceField,
    DynamicModelChoiceField,
    DynamicModelMultipleChoiceField,
    JSONField,
)
from utilities.forms.rendering import FieldSet, InlineFields

from ..models import (
    ClientClass,
    DDNSPolicy,
    DHCPServer,
    OptionData,
    ReservationProfile,
    StaticReservation,
    Subnet,
    SubnetPool,
)
from ..models.boot import BOOT_FIELDS
from .common import (
    ImportModelDefaultsMixin,
    NextServerFormMixin,
    ShownFieldSets,
    next_server_address_field,
    next_server_address_import_field,
    redirect_servers_to_ha_primary,
    validate_unique_option_data_space_code,
)


class SubnetForm(NextServerFormMixin, NetBoxModelForm):
    prefix = DynamicModelChoiceField(queryset=Prefix.objects.all())  # type: ignore[assignment]
    server = DynamicModelChoiceField(queryset=DHCPServer.objects.all())  # type: ignore[assignment]
    option_data = DynamicModelMultipleChoiceField(
        queryset=OptionData.objects.all(),
        required=False,
        help_text="Option data for this subnet",
    )
    client_class = DynamicModelChoiceField(
        queryset=ClientClass.objects.all(),
        required=False,
        query_params={"server_id": "$server"},
        help_text="Client class that restricts which clients can use this subnet (KEA client-class)",
    )
    evaluate_additional_classes = DynamicModelMultipleChoiceField(
        queryset=ClientClass.objects.all(),
        required=False,
        query_params={
            "server_id": "$server",
            "only_in_additional_list": "True",
        },
        help_text="Additional client classes to evaluate for clients in this subnet (KEA evaluate-additional-classes)",
    )
    routers_option_offset = forms.IntegerField(
        required=False,
        min_value=0,
        initial=1,
        help_text="Offset from network address for router IP (e.g., 1 for .1, 254 for .254). Set to 0 to disable routers option.",
    )

    reservations_global = forms.NullBooleanField(
        required=False,
        label="Reservations Global",
        help_text="Look for host reservations in the global scope. Leave blank to inherit from server.",
    )
    reservations_in_subnet = forms.NullBooleanField(
        required=False,
        label="Reservations In-Subnet",
        help_text="Look for host reservations within this subnet. Leave blank to inherit from server.",
    )
    reservations_out_of_pool = forms.NullBooleanField(
        required=False,
        label="Reservations Out-of-Pool",
        help_text="Exclude reserved addresses from dynamic pool allocation. Leave blank to inherit from server.",
    )
    ddns_policy = DynamicModelChoiceField(
        queryset=DDNSPolicy.objects.all(),
        required=False,
        help_text="Subnet-level DDNS policy overrides (ddns-* tunables)",
    )
    next_server_address = next_server_address_field()

    fieldsets = ShownFieldSets(
        FieldSet("prefix", "server", name="Prefix Assignment"),
        FieldSet(
            InlineFields("valid_lifetime", "max_lifetime", label="Lifetime"),
            "min_valid_lifetime",
            InlineFields("allocator", "adaptive_lease_time_threshold", label="Adaptive Lease Times"),
            InlineFields("renew_timer", "rebind_timer", label="Timers (T1 / T2)"),
            name="Lease Timing",
        ),
        FieldSet("routers_option_offset", "option_data", name="DHCP Options"),
        FieldSet("client_class", "evaluate_additional_classes", name="Client Classes"),
        FieldSet(*BOOT_FIELDS, name="Boot Options"),
        FieldSet(
            InlineFields(
                "reservations_global",
                "reservations_in_subnet",
                "reservations_out_of_pool",
                label="Reservation Modes",
            ),
            "reservations_only",
            "auto_reservations",
            name="Reservations",
        ),
        FieldSet("user_context", name="User Context"),
        FieldSet("ddns_policy", name="DDNS"),
    )

    class Meta:
        model = Subnet
        # NetBox's JSON field: blank instead of "null" when empty, and a value
        # carried through an HTMX re-render is not quoted into a JSON string.
        field_classes = {"user_context": JSONField}
        fields = (
            "prefix",
            "server",
            "valid_lifetime",
            "max_lifetime",
            "min_valid_lifetime",
            "allocator",
            "adaptive_lease_time_threshold",
            "renew_timer",
            "rebind_timer",
            "routers_option_offset",
            "option_data",
            "client_class",
            "evaluate_additional_classes",
            *BOOT_FIELDS,
            "reservations_global",
            "reservations_in_subnet",
            "reservations_out_of_pool",
            "reservations_only",
            "auto_reservations",
            "user_context",
            "ddns_policy",
            "tags",
        )
        widgets = {
            "user_context": forms.Textarea(attrs={"class": "font-monospace", "rows": 5}),
        }
        help_texts = {
            "user_context": 'JSON object, e.g. {"limits": {"address-limit": 50}}',
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Relabel NullBooleanSelect "Unknown" → "Inherit from Server"
        inherit_label = [("unknown", "Inherit from Server"), ("true", "Yes"), ("false", "No")]
        for field_name in ("reservations_global", "reservations_in_subnet", "reservations_out_of_pool"):
            self.fields[field_name].widget.choices = inherit_label

        # Hide DDNS fields when DDNS is disabled in plugin settings
        if not get_plugin_config("netbox_dhcp_kea_plugin", "enable_ddns"):
            if "ddns_policy" in self.fields:
                del self.fields["ddns_policy"]

        # Track if server was redirected to primary (for messaging)
        self._redirected_to_primary = False
        self._original_server_name = None

        # Set initial lifetime values from plugin config for new objects
        if not self.instance.pk:
            from netbox_dhcp_kea_plugin.models import get_model_default

            valid_lifetime = get_model_default("Subnet", "valid_lifetime")
            if valid_lifetime is not None:
                self.initial["valid_lifetime"] = valid_lifetime
            max_lifetime = get_model_default("Subnet", "max_lifetime")
            if max_lifetime is not None:
                self.initial["max_lifetime"] = max_lifetime
            reservations_only = get_model_default("Subnet", "reservations_only")
            if reservations_only is not None:
                self.initial["reservations_only"] = reservations_only

    def clean_option_data(self):
        """Validate that no two option data entries have the same space and code."""
        option_data = self.cleaned_data.get("option_data")
        validate_unique_option_data_space_code(option_data)
        return option_data

    def clean_prefix(self):
        """Say which server already serves the prefix.

        Same text as Subnet.unique_error_message(), which the API and CSV import
        reach, but with the existing subnet linked.
        """
        prefix = self.cleaned_data.get("prefix")
        if prefix is None:
            return prefix
        existing = self.instance.subnet_holding_prefix(prefix)
        if existing is not None:
            linked = Subnet.PREFIX_TAKEN_MESSAGE.replace("subnet ID {pk}", '<a href="{url}">subnet ID {pk}</a>')
            # format_html escapes the values and marks the result safe, so the
            # field's error renders the link instead of its markup.
            raise ValidationError(
                format_html(
                    linked,
                    prefix=prefix,
                    server=existing.server.name if existing.server_id else "no server",
                    url=existing.get_absolute_url(),
                    pk=existing.pk,
                )
            )
        return prefix

    # The client class rules are in Subnet.clean(), which the API and CSV import
    # reach too. It sees the classes this form is about to save (_m2m_values).

    def clean_server(self):
        """Redirect non-primary HA servers to their primary.

        When a user selects a server that is part of an HA relationship but
        is not the primary (e.g., secondary, standby, backup), automatically
        redirect the assignment to the primary server.
        """
        server = self.cleaned_data.get("server")
        if not server:
            return server

        # Check if this server is part of an HA relationship but not primary
        primary = server.get_ha_primary()
        if primary:
            # Store original server name for messaging
            self._original_server_name = server.name
            self._redirected_to_primary = True
            return primary

        return server


class SubnetFilterForm(NetBoxModelFilterSetForm):
    model = Subnet
    client_class = DynamicModelChoiceField(queryset=ClientClass.objects.all(), required=False)
    server = DynamicModelChoiceField(queryset=DHCPServer.objects.all(), required=False)


class SubnetImportForm(ImportModelDefaultsMixin, NetBoxModelImportForm):
    prefix = CSVModelChoiceField(  # type: ignore[assignment]
        queryset=Prefix.objects.all(),
        to_field_name="prefix",
        help_text="Prefix in CIDR notation",
    )
    vrf = forms.CharField(
        required=False,
        help_text="VRF name (leave empty for global)",
    )

    @staticmethod
    def export_vrf(subnet):
        """The export's vrf column: the prefix's VRF, empty for global."""
        return subnet.prefix.vrf.name if subnet.prefix.vrf_id else ""

    server = CSVModelChoiceField(
        queryset=DHCPServer.objects.all(),
        to_field_name="name",
        help_text="DHCP server name",
    )
    client_class = CSVModelChoiceField(
        queryset=ClientClass.objects.all(),
        to_field_name="name",
        required=False,
        help_text="Restricting client class name (KEA client-class)",
    )
    next_server_address = next_server_address_import_field()

    class Meta:
        model = Subnet
        fields = (
            "prefix",
            "server",
            "client_class",
            "valid_lifetime",
            "max_lifetime",
            "min_valid_lifetime",
            "allocator",
            "adaptive_lease_time_threshold",
            "renew_timer",
            "rebind_timer",
            "routers_option_offset",
            "reservations_global",
            "reservations_in_subnet",
            "reservations_out_of_pool",
            "reservations_only",
            "auto_reservations",
            *BOOT_FIELDS,
            "tags",
        )

    def clean_server(self):
        """Assign to the HA primary, as the edit form does: HA members serve the primary's subnets."""
        server = self.cleaned_data.get("server")
        if not server:
            return server
        servers, _redirected_names, _primary_names = redirect_servers_to_ha_primary([server])
        return servers[0]

    def clean(self):
        super().clean()
        # Handle VRF lookup for prefix disambiguation
        vrf_name = self.cleaned_data.get("vrf")
        prefix = self.cleaned_data.get("prefix")

        if prefix and vrf_name:
            # Re-lookup prefix with VRF filter
            from ipam.models import VRF

            try:
                vrf = VRF.objects.get(name=vrf_name)
                prefix_with_vrf = Prefix.objects.filter(prefix=prefix.prefix, vrf=vrf).first()
                if prefix_with_vrf:
                    self.cleaned_data["prefix"] = prefix_with_vrf
                else:
                    raise forms.ValidationError({"prefix": f"Prefix {prefix.prefix} not found in VRF {vrf_name}."})
            except VRF.DoesNotExist as err:
                raise forms.ValidationError({"vrf": f"VRF {vrf_name} does not exist."}) from err

        return self.cleaned_data


class SubnetPoolForm(NetBoxModelForm):
    subnet = DynamicModelChoiceField(queryset=Subnet.objects.all())
    ip_range = DynamicModelChoiceField(
        queryset=IPRange.objects.all(),
        help_text="IP Range that defines this pool's address boundaries",
    )
    client_class = DynamicModelChoiceField(
        queryset=ClientClass.objects.all(),
        required=False,
        query_params={"subnet_id": "$subnet"},
        help_text="Client class that restricts which clients can use this pool (KEA client-class)",
    )
    evaluate_additional_classes = DynamicModelMultipleChoiceField(
        queryset=ClientClass.objects.all(),
        required=False,
        query_params={
            "subnet_id": "$subnet",
            "only_in_additional_list": "True",
        },
        help_text="Additional client classes to evaluate for clients in this pool (KEA evaluate-additional-classes)",
    )
    option_data = DynamicModelMultipleChoiceField(
        queryset=OptionData.objects.all(),
        required=False,
        help_text="DHCP options specific to this pool",
    )
    ddns_policy = DynamicModelChoiceField(
        queryset=DDNSPolicy.objects.all(),
        required=False,
        help_text="Pool-level DDNS policy overrides (ddns-* tunables)",
    )

    fieldsets = ShownFieldSets(
        FieldSet("subnet", "ip_range", name="Pool Assignment"),
        FieldSet("client_class", "evaluate_additional_classes", name="Client Classes"),
        FieldSet("option_data", name="DHCP Options"),
        FieldSet("ddns_policy", name="DDNS"),
        FieldSet("description", "tags", name="Metadata"),
    )

    class Meta:
        model = SubnetPool
        fields = (
            "subnet",
            "ip_range",
            "client_class",
            "evaluate_additional_classes",
            "option_data",
            "ddns_policy",
            "description",
            "tags",
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        # Hide DDNS fields when DDNS is disabled in plugin settings
        if not get_plugin_config("netbox_dhcp_kea_plugin", "enable_ddns"):
            self.fields.pop("ddns_policy", None)

        # Determine the subnet from existing instance or initial data (query params)
        subnet_obj = None
        if self.instance and self.instance.subnet_id:
            subnet_obj = self.instance.subnet
        elif self.initial.get("subnet"):
            try:
                subnet_obj = Subnet.objects.get(pk=self.initial["subnet"])
            except (Subnet.DoesNotExist, ValueError):
                pass

        # Filter ip_range to only the child ranges of the subnet's prefix —
        # both the validating queryset and the API-backed dropdown (via the
        # IPRange `parent` filter), so the picker never lists ranges from
        # other subnets/prefixes.
        if subnet_obj:
            self.fields["ip_range"].queryset = IPRange.objects.filter(  # type: ignore[attr-defined]
                pk__in=subnet_obj.prefix.get_child_ranges().values_list("pk", flat=True)
            )
            self.fields["ip_range"].widget.add_query_param("parent", str(subnet_obj.prefix.prefix))

    def clean_option_data(self):
        """Validate that no two option data entries have the same space and code."""
        option_data = self.cleaned_data.get("option_data")
        validate_unique_option_data_space_code(option_data)
        return option_data

    # The range and client class rules are in SubnetPool.clean(), which the API and
    # CSV import reach too. It sees the classes this form is about to save (_m2m_values).


class SubnetPoolFilterForm(NetBoxModelFilterSetForm):
    model = SubnetPool
    subnet = DynamicModelChoiceField(queryset=Subnet.objects.all(), required=False)
    client_class = DynamicModelChoiceField(queryset=ClientClass.objects.all(), required=False)


class SubnetPoolImportForm(NetBoxModelImportForm):
    subnet = CSVModelChoiceField(
        queryset=Subnet.objects.all(),
        to_field_name="pk",
        help_text="Subnet ID",
    )
    ip_range = CSVModelChoiceField(
        queryset=IPRange.objects.all(),
        to_field_name="pk",
        help_text="IP Range ID",
    )
    client_class = CSVModelChoiceField(
        queryset=ClientClass.objects.all(),
        to_field_name="name",
        required=False,
        help_text="Restricting client class name",
    )

    class Meta:
        model = SubnetPool
        fields = (
            "subnet",
            "ip_range",
            "client_class",
            "description",
            "tags",
        )


# StaticReservation Forms
class StaticReservationForm(NetBoxModelForm):
    subnet = DynamicModelChoiceField(
        queryset=Subnet.objects.all(),
        help_text="Subnet this reservation belongs to (Kea subnets only)",
    )
    ip_address = DynamicModelChoiceField(
        queryset=IPAddress.objects.all(),
        quick_add=True,
        # Dynamically restricted to the selected subnet's prefix via a plugin
        # endpoint keyed on the subnet's id (data-url set in __init__).
        query_params={"subnet_id": "$subnet"},
        help_text="Reserved IP address (restricted to the selected subnet's prefix)",
    )
    mac_address = DynamicModelChoiceField(
        queryset=MACAddress.objects.all(),
        quick_add=True,
        label="MAC address",
        help_text="Client hardware (MAC) address",
    )
    profiles = DynamicModelMultipleChoiceField(
        queryset=ReservationProfile.objects.all(),
        required=False,
        label="Reservation profiles",
        help_text=StaticReservation._meta.get_field("profiles").help_text,
    )

    fieldsets = ShownFieldSets(
        FieldSet("subnet", "ip_address", "mac_address", "hostname", "profiles", name="Reservation"),
        FieldSet("source", "external_id", "description", "tags", name="Metadata"),
    )

    class Meta:
        model = StaticReservation
        fields = (
            "subnet",
            "ip_address",
            "mac_address",
            "hostname",
            "profiles",
            "source",
            "external_id",
            "description",
            "tags",
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Point the IP picker at the plugin endpoint that returns only the IPs
        # contained in the selected subnet's prefix (keyed on ?subnet_id=).
        self.fields["ip_address"].widget.attrs["data-url"] = reverse(
            "plugins-api:netbox_dhcp_kea_plugin-api:subnet-ip-choices"
        )


class StaticReservationFilterForm(NetBoxModelFilterSetForm):
    model = StaticReservation
    subnet = DynamicModelChoiceField(queryset=Subnet.objects.all(), required=False)
    mac_address = DynamicModelChoiceField(queryset=MACAddress.objects.all(), required=False, label="MAC address")
    profile_id = DynamicModelMultipleChoiceField(
        queryset=ReservationProfile.objects.all(), required=False, label="Reservation profile"
    )
    source = forms.CharField(required=False)


class StaticReservationImportForm(NetBoxModelImportForm):
    subnet = CSVModelChoiceField(queryset=Subnet.objects.all(), to_field_name="pk")
    ip_address = CSVModelChoiceField(queryset=IPAddress.objects.all(), to_field_name="address")
    mac_address = CSVModelChoiceField(queryset=MACAddress.objects.all(), to_field_name="mac_address")
    profiles = CSVModelMultipleChoiceField(
        queryset=ReservationProfile.objects.all(),
        to_field_name="name",
        required=False,
        help_text="Names of reservation profiles, separated by commas",
    )

    class Meta:
        model = StaticReservation
        fields = (
            "subnet",
            "ip_address",
            "mac_address",
            "hostname",
            "profiles",
            "source",
            "external_id",
            "description",
        )
