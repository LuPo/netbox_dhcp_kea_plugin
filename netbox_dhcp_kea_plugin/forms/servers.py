"""DHCP server forms."""

from dcim.choices import DeviceStatusChoices
from django import forms
from django.core.exceptions import ValidationError
from django.db.models import Q
from ipam.models import IPAddress, ServiceTemplate
from netbox.forms import (
    NetBoxModelBulkEditForm,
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
    JSONField,
)
from utilities.forms.rendering import FieldSet, InlineFields
from utilities.forms.utils import get_field_value
from utilities.forms.widgets import BulkEditNullBooleanSelect, HTMXSelect

from ..models import (
    ClientClass,
    D2Daemon,
    DDNSPolicy,
    DHCPHARelationship,
    DHCPServer,
    HookGroup,
    OptionData,
    StorkAgentGroup,
    pki_allowed_zone_suffixes,
)
from ..models.boot import BOOT_FIELDS
from ..models.common import BINDABLE_RECORD_TYPES, bindable_records
from ..models.loggers import LOG_SEVERITY_CHOICES
from .common import (
    ImportModelDefaultsMixin,
    NextServerFormMixin,
    ShownFieldSets,
    StoredSecretFormMixin,
    _secret_password_input,
    _secret_text_input,
    log_import_fields,
    next_server_address_field,
    next_server_address_import_field,
    shown_fieldsets,
    validate_unique_option_data_space_code,
)


class DHCPServerForm(NextServerFormMixin, StoredSecretFormMixin, NetBoxModelForm):
    ip_address = DynamicModelChoiceField(
        queryset=IPAddress.objects.all(),
        help_text="IP address of the DHCP server (from NetBox IPAM)",
        # NetBox's quick-add: a "+" beside the selector that creates the IP
        # inline, so defining a server does not mean leaving for IPAM first.
        quick_add=True,
    )

    service_template = DynamicModelChoiceField(
        queryset=ServiceTemplate.objects.all(),
        query_params={
            "tag": "dhcp",
        },
        help_text="Application service template (must have 'dhcp' tag)",
    )
    option_data = DynamicModelMultipleChoiceField(
        queryset=OptionData.objects.all(),
        required=False,
        help_text="Global option data for this DHCP server",
    )
    client_classes = DynamicModelMultipleChoiceField(
        queryset=ClientClass.objects.all(),
        required=False,
        help_text="Client classes associated with this DHCP server",
    )
    next_server_address = next_server_address_field()
    ha_relationship = DynamicModelChoiceField(
        queryset=DHCPHARelationship.objects.all(),
        required=False,
        label="HA Relationship",
        help_text="The HA relationship this server belongs to (optional)",
    )
    hook_groups = DynamicModelMultipleChoiceField(
        queryset=HookGroup.objects.all(),
        required=False,
        help_text="Hook groups to apply to this DHCP server",
    )
    stork_agent_group = DynamicModelChoiceField(
        queryset=StorkAgentGroup.objects.all(),
        required=False,
        help_text="Stork agent group configuration for this DHCP server",
    )
    d2_daemon = DynamicModelChoiceField(
        queryset=D2Daemon.objects.all(),
        required=False,
        label="D2 daemon",
        help_text=(
            "Kea D2 daemon to send NCRs to. Ignored when the server is in an HA relationship with D2 daemon set."
        ),
    )
    ddns_policy = DynamicModelChoiceField(
        queryset=DDNSPolicy.objects.all(),
        required=False,
        help_text="Server-level DDNS policy (ddns-* tunables)",
    )

    @shown_fieldsets
    def fieldsets(self):
        # Build Control Sockets fieldset dynamically based on which fields exist
        ctrl_socket_items: list = ["ctrl_socket_type"]
        if "ctrl_socket_http_address" in self.fields:
            ctrl_socket_items.append(
                InlineFields("ctrl_socket_http_address", "ctrl_socket_http_port", label="HTTP Socket")
            )
            ctrl_socket_items.append("ctrl_socket_proxy_enabled")
            if "ctrl_socket_proxy_path" in self.fields:
                ctrl_socket_items.append("ctrl_socket_proxy_path")
            ctrl_socket_items += [
                name
                for name in (
                    "ctrl_socket_auth_user",
                    "ctrl_socket_auth_password_backend",
                    "ctrl_socket_auth_password",
                    "ctrl_socket_auth_password_ref",
                )
                if name in self.fields
            ]
        if "ctrl_socket_unix_path" in self.fields:
            ctrl_socket_items.append("ctrl_socket_unix_path")

        return (
            FieldSet(
                "name",
                "description",
                "ip_address",
                "status",
                "kea_version",
                "service_template",
                "tags",
                name="General",
            ),
            FieldSet("option_data", "client_classes", name="DHCP Configuration"),
            FieldSet(*BOOT_FIELDS, name="Boot Options"),
            FieldSet(
                InlineFields("valid_lifetime", "max_valid_lifetime", label="Lifetime"),
                "min_valid_lifetime",
                InlineFields("allocator", "adaptive_lease_time_threshold", label="Adaptive Lease Times"),
                InlineFields("renew_timer", "rebind_timer", label="Timers (T1 / T2)"),
                "decline_probation_period",
                name="Lease Handling",
            ),
            FieldSet(
                InlineFields(
                    "reservations_global",
                    "reservations_in_subnet",
                    "reservations_out_of_pool",
                    label="Reservation Mode Defaults",
                ),
                name="Reservations",
            ),
            FieldSet("hook_groups", name="Hook Libraries"),
            FieldSet(
                *ctrl_socket_items,
                name="Control Sockets",
            ),
            FieldSet(
                "stork_agent_group",
                "stork_proxy_enabled",
                *[name for name in ("stork_proxy_path",) if name in self.fields],
                name="Stork Monitoring",
            ),
            *[FieldSet(name, name="Reverse Proxy") for name in ("proxy_path_port",) if name in self.fields],
            FieldSet(
                InlineFields("log_to_file", "log_to_stdout", label="Outputs"),
                InlineFields("log_severity", "log_debuglevel", label="Severity"),
                name="Logging",
            ),
            FieldSet(
                "ddns_enable_updates",
                "d2_daemon",
                "ddns_policy",
                InlineFields("ddns_sender_ip", "ddns_sender_port", label="Sender"),
                "ddns_max_queue_size",
                "ddns_user_context",
                name="DDNS",
            ),
            FieldSet(
                "ha_relationship",
                "ha_role",
                InlineFields("ha_address", "ha_port", label="HA Peer"),
                InlineFields("ha_tls", "ha_auto_failover", label="HA Options"),
                "ha_egress_base_port",
                name="High Availability",
            ),
            # Exactly one of these exists at a time: the picker when
            # netbox-plugin-dns is installed, the text field otherwise.
            FieldSet(
                "pki_record",
                "pki_fqdn",
                name="PKI Identity",
            ),
        )

    class Meta:
        model = DHCPServer
        # NetBox's JSON field: blank instead of "null" when empty, and a value
        # carried through an HTMX re-render is not quoted into a JSON string.
        field_classes = {"ddns_user_context": JSONField}
        fields = (
            "name",
            "description",
            "ip_address",
            "status",
            "kea_version",
            "service_template",
            "option_data",
            *BOOT_FIELDS,
            "reservations_global",
            "reservations_in_subnet",
            "reservations_out_of_pool",
            "stork_agent_group",
            "d2_daemon",
            "ddns_enable_updates",
            "ddns_sender_ip",
            "ddns_sender_port",
            "ddns_policy",
            "ddns_max_queue_size",
            "ddns_user_context",
            "ctrl_socket_type",
            "ctrl_socket_http_address",
            "ctrl_socket_http_port",
            "ctrl_socket_unix_path",
            "ctrl_socket_auth_user",
            "ctrl_socket_auth_password",
            "ctrl_socket_auth_password_backend",
            "ctrl_socket_auth_password_ref",
            "ha_relationship",
            "ha_role",
            "ha_address",
            "ha_port",
            "ha_tls",
            "ha_auto_failover",
            "ha_egress_base_port",
            "valid_lifetime",
            "max_valid_lifetime",
            "min_valid_lifetime",
            "allocator",
            "adaptive_lease_time_threshold",
            "renew_timer",
            "rebind_timer",
            "decline_probation_period",
            "pki_fqdn",
            "ctrl_socket_proxy_enabled",
            "stork_proxy_enabled",
            "proxy_path_port",
            "ctrl_socket_proxy_path",
            "stork_proxy_path",
            "log_to_file",
            "log_to_stdout",
            "log_severity",
            "log_debuglevel",
            "tags",
        )
        widgets = {
            "ctrl_socket_type": HTMXSelect(),
            "ctrl_socket_auth_user": _secret_text_input(),
            "ctrl_socket_auth_password": _secret_password_input(),
            # Re-renders the form, so only the field for the chosen backend is shown.
            "ctrl_socket_auth_password_backend": HTMXSelect(),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        # Hide stork_agent_group when Stork is disabled in plugin settings
        if not get_plugin_config("netbox_dhcp_kea_plugin", "enable_stork"):
            if "stork_agent_group" in self.fields:
                del self.fields["stork_agent_group"]

        # Hide DDNS fields when DDNS is disabled in plugin settings
        if not get_plugin_config("netbox_dhcp_kea_plugin", "enable_ddns"):
            for fname in (
                "d2_daemon",
                "ddns_enable_updates",
                "ddns_sender_ip",
                "ddns_sender_port",
                "ddns_policy",
            ):
                if fname in self.fields:
                    del self.fields[fname]

        # PKI identity. netbox_dns is optional, so pki_fqdn is always a plain
        # text field; when the DNS plugin is present we add a record picker in
        # front of it so the name is chosen from DNS rather than retyped.
        self._add_pki_record_picker()

        # Determine the selected control socket type
        ctrl_socket_type = get_field_value(self, "ctrl_socket_type")

        # Delete control socket fields which are not relevant for the selected type
        if ctrl_socket_type not in ("http", "both"):
            del self.fields["ctrl_socket_http_address"]
            del self.fields["ctrl_socket_http_port"]
            for fname in (
                "ctrl_socket_auth_user",
                "ctrl_socket_auth_password",
                "ctrl_socket_auth_password_backend",
                "ctrl_socket_auth_password_ref",
            ):
                del self.fields[fname]
        else:
            # Stork's agent picks a user starting with "stork"
            if not self.instance.pk:
                self.fields["ctrl_socket_auth_user"].initial = "stork-api"
            # A stored password or an OpenBao reference, never both.
            if get_field_value(self, "ctrl_socket_auth_password_backend") == "vault":
                del self.fields["ctrl_socket_auth_password"]
            else:
                del self.fields["ctrl_socket_auth_password_ref"]
        if ctrl_socket_type not in ("unix", "both"):
            del self.fields["ctrl_socket_unix_path"]
        self._show_proxy_fields(
            ctrl_socket_http=ctrl_socket_type in ("http", "both"),
            request_values=kwargs.get("initial") or {},
        )

        # Populate client_classes from reverse relation
        if self.instance.pk:
            self.initial["client_classes"] = self.instance.client_classes.all()
            self.initial["hook_groups"] = self.instance.hook_groups.all()

        # Hide option_data, client_classes and the boot fields if this is a non-primary HA server
        if self.instance.pk and not self.instance.configures_itself():
            # Remove these fields from the form as they should only be managed on the primary
            for name in ("option_data", "client_classes", *BOOT_FIELDS):
                self.fields.pop(name, None)

    def _show_proxy_fields(self, ctrl_socket_http, request_values):
        """Offer the shared proxy port and the path of a service once its proxy is on.

        The switches draw the form again when they change.
        """
        for name in ("ctrl_socket_proxy_enabled", "stork_proxy_enabled"):
            self.fields[name].widget.attrs.update(
                {
                    "hx-get": ".",
                    "hx-include": "#form_fields",
                    "hx-target": "#form_fields",
                }
            )

        # Drawing the form again passes every value in it, the name too, but a browser leaves an
        # unticked box out. Without this the stored value would tick the box again.
        if "name" in request_values:
            for name in ("ctrl_socket_proxy_enabled", "stork_proxy_enabled"):
                self.initial[name] = bool(request_values.get(name))

        control = ctrl_socket_http and bool(self["ctrl_socket_proxy_enabled"].value())
        exporter = bool(self["stork_proxy_enabled"].value())
        for name, shown in (
            ("proxy_path_port", control or exporter),
            ("ctrl_socket_proxy_path", control),
            ("stork_proxy_path", exporter),
        ):
            if not shown:
                del self.fields[name]
            elif self.is_bound and self.add_prefix(name) not in self.data:
                # Saved after ticking the switch, before the form was drawn again: keep what is stored
                stored = getattr(self.instance, name)
                self.data = self.data.copy()
                self.data[self.add_prefix(name)] = "" if stored is None else stored

    def _add_pki_record_picker(self):
        """Swap the PKI identity text field for a netbox_dns record picker.

        With the DNS plugin installed the identity is *bound* to a record rather
        than typed: the record cannot then be deleted out from under the
        certificate, and renaming it re-derives the name. Without the plugin the
        plain ``pki_fqdn`` text field stays, which is the supported way to run
        this without netbox-plugin-dns.
        """
        if not get_plugin_config("netbox_dhcp_kea_plugin", "enable_netbox_dns"):
            return
        try:
            from netbox_dns.models import Zone as DNSZone
        except ImportError:
            return

        # Managed records are regenerated from IPAM, so they are the wrong thing
        # to name a certificate after; the PKI name is a deliberate service record.
        # Inactive records are excluded too: PKI onboarding resolves the name
        # before minting a certificate and refuses one that does not resolve.
        queryset = bindable_records()
        query_params = {"type": list(BINDABLE_RECORD_TYPES), "managed": False, "status": "active"}
        help_text = (
            "The DNS record naming this host in the PKI. The PKI FQDN is derived from it, "
            "the record cannot be deleted while bound, and deleting this server deletes it."
        )

        suffixes = pki_allowed_zone_suffixes()
        if suffixes:
            # Restrict to what the CA will actually sign, so the picker cannot
            # offer a name that clean() then rejects.
            #
            # The queryset filters on the record's own FQDN, which is what is
            # validated. The dropdown is populated over the REST API, which has
            # no suffix lookup, so it filters by zone instead — every record in a
            # matching zone also matches by FQDN, making the offered set a subset
            # of the valid one.
            fqdn_filter = Q()
            for suffix in suffixes:
                fqdn_filter |= Q(fqdn__iendswith=f".{suffix}.") | Q(fqdn__iexact=f"{suffix}.")
            queryset = queryset.filter(fqdn_filter)

            zone_filter = Q()
            for suffix in suffixes:
                zone_filter |= Q(name__iendswith=f".{suffix}") | Q(name__iexact=suffix)
            query_params["zone_id"] = list(DNSZone.objects.filter(zone_filter).values_list("pk", flat=True)) or [
                0
            ]  # no matching zone: offer nothing rather than everything

            help_text += " Restricted to the zones in pki_allowed_zone_suffixes."

        self.fields["pki_record"] = DynamicModelChoiceField(
            queryset=queryset,
            query_params=query_params,
            required=False,
            label="PKI DNS record",
            help_text=help_text,
            initial=self.instance.pki_record_id if self.instance.pk else None,
        )
        # The name is derived from the record now, so drop the free-text field.
        self.fields.pop("pki_fqdn", None)

    def clean_option_data(self):
        """As for a subnet, a pool and a class: one value per option, by space and code."""
        option_data = self.cleaned_data.get("option_data")
        validate_unique_option_data_space_code(option_data)
        return option_data

    def clean(self):
        # NetBoxModelForm.clean() ends in CheckLastUpdatedMixin.clean(), which
        # returns None on every path, so the return value of super().clean() is
        # not usable here. Django's contract is that clean() may return None and
        # the form falls back to self.cleaned_data — read that instead.
        super().clean()
        cleaned_data = self.cleaned_data

        if "pki_record" in self.fields:
            # Picker present: the record is the identity, bound and derived.
            record = cleaned_data.get("pki_record")
            self.instance.pki_record_id = record.pk if record is not None else None
            cleaned_data["pki_fqdn"] = DHCPServer.normalize_pki_fqdn(record.fqdn) if record is not None else ""
            self.instance.pki_fqdn = cleaned_data["pki_fqdn"]
        elif cleaned_data.get("pki_fqdn"):
            cleaned_data["pki_fqdn"] = DHCPServer.normalize_pki_fqdn(cleaned_data["pki_fqdn"])

        # The hidden password field is not submitted, so clear its stored value here:
        # switching to OpenBao drops the password NetBox held, and back drops the reference.
        if "ctrl_socket_auth_password_backend" in self.fields:
            if cleaned_data.get("ctrl_socket_auth_password_backend") == "vault":
                self.instance.ctrl_socket_auth_password = ""
            else:
                self.instance.ctrl_socket_auth_password_ref = ""
        return cleaned_data

    def _update_errors(self, errors):
        # The record picker stands in for the typed identity, so what the model says about
        # the identity is shown on the picker: this form has no pki_fqdn field to show it on.
        problems = getattr(errors, "error_dict", {})
        if "pki_fqdn" in problems and "pki_record" in self.fields:
            moved = {name: messages for name, messages in problems.items() if name != "pki_fqdn"}
            moved["pki_record"] = [*moved.get("pki_record", []), *problems["pki_fqdn"]]
            errors = ValidationError(moved)
        super()._update_errors(errors)

    def _post_clean(self):
        super()._post_clean()
        # NetBox saves the reverse many-to-many fields too. An HA standby takes its client
        # classes from the primary, so keep them off the standby: save() moves them there.
        if not self.instance.configures_itself():
            self.instance._m2m_values.pop("client_classes", None)
            # Set here, not in save(): the edit view validates the submission again for its message
            if self.cleaned_data.get("client_classes") and self.instance.get_ha_primary():
                self._redirected_to_primary = True
                self._original_server_name = self.instance.name

    def save(self, *args, **kwargs):
        instance = super().save(*args, **kwargs)
        # Handle hook_groups (reverse ManyToMany relation from HookGroup)
        if "hook_groups" in self.cleaned_data:
            selected_groups = self.cleaned_data["hook_groups"]
            current_groups = set(instance.hook_groups.all())
            selected_set = set(selected_groups)

            # Remove server from groups that were deselected
            for group in current_groups - selected_set:
                group.servers.remove(instance)

            # Add server to newly selected groups
            for group in selected_set - current_groups:
                group.servers.add(instance)

        # Handle client_classes (reverse ManyToMany relation)
        if "client_classes" in self.cleaned_data:
            # Get the selected client classes
            selected_classes = self.cleaned_data["client_classes"]
            # Get current client classes linked to this server
            current_classes = set(instance.client_classes.all())
            selected_set = set(selected_classes)

            # If this server is not primary in HA, redirect to primary
            actual_server = instance
            redirected = False
            if not instance.configures_itself():
                actual_server = instance.config_source()
                redirected = True

            # Remove server from classes that were deselected
            for cc in current_classes - selected_set:
                cc.servers.remove(actual_server)

            # Add server to newly selected classes
            classes_added = selected_set - current_classes
            for cc in classes_added:
                cc.servers.add(actual_server)

            # Set flag for messaging only if we redirected AND added classes
            if redirected and classes_added:
                self._redirected_to_primary = True
                self._original_server_name = instance.name

        return instance


class DHCPServerFilterForm(NetBoxModelFilterSetForm):
    model = DHCPServer
    name = forms.CharField(required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not get_plugin_config("netbox_dhcp_kea_plugin", "enable_stork"):
            if "stork_agent_group" in self.fields:
                del self.fields["stork_agent_group"]

    status = forms.MultipleChoiceField(
        choices=DeviceStatusChoices,
        required=False,
    )
    ha_relationship = DynamicModelChoiceField(
        queryset=DHCPHARelationship.objects.all(),
        required=False,
        label="HA Relationship",
    )
    ha_role = forms.ChoiceField(
        choices=[("", "---------")] + list(DHCPServer.HA_ROLE_CHOICES),
        required=False,
        label="HA Role",
    )
    ha_auto_failover = forms.NullBooleanField(
        required=False,
        label="HA Auto Failover",
        widget=forms.Select(
            choices=[
                ("", "---------"),
                ("true", "Yes"),
                ("false", "No"),
            ]
        ),
    )
    stork_agent_group = DynamicModelChoiceField(
        queryset=StorkAgentGroup.objects.all(),
        required=False,
        label="Stork Agent Group",
    )
    ctrl_socket_type = forms.ChoiceField(
        choices=[("", "---------")] + list(DHCPServer.CTRL_SOCKET_TYPE_CHOICES),
        required=False,
        label="Control Socket Type",
    )


class DHCPServerImportForm(ImportModelDefaultsMixin, NetBoxModelImportForm):
    keep_required = ("status",)

    log_severity, log_debuglevel = log_import_fields()
    next_server_address = next_server_address_import_field()

    # The export writes the password only for a user who may see it
    export_secrets = {"ctrl_socket_auth_password": "netbox_dhcp_kea_plugin.view_secret_dhcpserver"}

    stork_agent_group = CSVModelChoiceField(
        queryset=StorkAgentGroup.objects.all(),
        to_field_name="name",
        required=False,
        help_text="Name of the Stork Agent Group (optional)",
    )
    ip_address = CSVModelChoiceField(
        queryset=IPAddress.objects.all(),
        to_field_name="address",
        help_text="IP address of the DHCP server",
    )
    service_template = CSVModelChoiceField(
        queryset=ServiceTemplate.objects.all(),
        help_text="Service template ID",
    )
    ha_relationship = CSVModelChoiceField(
        queryset=DHCPHARelationship.objects.all(),
        to_field_name="name",
        required=False,
        help_text="Name of the HA relationship (optional)",
    )
    ha_role = CSVChoiceField(
        choices=[("", "")] + list(DHCPServer.HA_ROLE_CHOICES),
        required=False,
        help_text="Role in the HA relationship: primary, secondary, standby, or backup",
    )
    ha_address = forms.CharField(
        max_length=255,
        required=False,
        help_text="IP address for HA communication (e.g., 192.168.1.1)",
    )
    ha_port = forms.IntegerField(
        required=False,
        help_text="Port for HA communication (default: 8080)",
    )
    ha_tls = forms.BooleanField(
        required=False,
        help_text="Use TLS (HTTPS) for HA communication",
    )
    ctrl_socket_type = CSVChoiceField(
        choices=[("", "")] + list(DHCPServer.CTRL_SOCKET_TYPE_CHOICES),
        required=False,
        help_text="Control socket type: http, unix, or both",
    )
    ctrl_socket_http_address = forms.CharField(
        max_length=255,
        required=False,
        help_text="HTTP socket address (e.g., 127.0.0.1)",
    )
    ctrl_socket_http_port = forms.IntegerField(
        required=False,
        help_text="HTTP socket port (e.g., 8000)",
    )

    ctrl_socket_unix_path = forms.CharField(
        max_length=255,
        required=False,
        help_text="Unix socket path (e.g., /var/run/kea/kea-dhcp4-socket)",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not get_plugin_config("netbox_dhcp_kea_plugin", "enable_stork"):
            if "stork_agent_group" in self.fields:
                del self.fields["stork_agent_group"]

    class Meta:
        model = DHCPServer
        fields = (
            "name",
            "description",
            "ip_address",
            "status",
            "kea_version",
            "service_template",
            "ha_relationship",
            "ha_role",
            "ha_address",
            "ha_port",
            "ha_tls",
            "ha_auto_failover",
            "stork_agent_group",
            "ctrl_socket_type",
            "ctrl_socket_http_address",
            "ctrl_socket_http_port",
            "ctrl_socket_unix_path",
            "ctrl_socket_auth_user",
            "ctrl_socket_auth_password",
            "ctrl_socket_auth_password_backend",
            "ctrl_socket_auth_password_ref",
            "log_to_file",
            "log_to_stdout",
            "log_severity",
            "log_debuglevel",
            *BOOT_FIELDS,
            "tags",
        )


class DHCPServerBulkEditForm(NetBoxModelBulkEditForm):
    """Bulk edit for DHCP servers.

    Only fields that can sensibly hold the same value across several servers
    appear here. Name, IP address, HA address and PKI FQDN are each unique to
    one host, so setting them in bulk could only ever produce a collision.
    """

    description = forms.CharField(max_length=200, required=False)
    status = forms.ChoiceField(choices=[("", "---------")] + list(DeviceStatusChoices), required=False)
    kea_version = forms.CharField(max_length=20, required=False, label="Kea version")
    service_template = DynamicModelChoiceField(
        queryset=ServiceTemplate.objects.all(), required=False, query_params={"tag": "dhcp"}
    )
    ha_relationship = DynamicModelChoiceField(queryset=DHCPHARelationship.objects.all(), required=False)
    ha_role = forms.ChoiceField(choices=[("", "---------")] + list(DHCPServer.HA_ROLE_CHOICES), required=False)
    ha_port = forms.IntegerField(required=False)
    ha_tls = forms.NullBooleanField(required=False, widget=BulkEditNullBooleanSelect())
    ha_auto_failover = forms.NullBooleanField(required=False, widget=BulkEditNullBooleanSelect())
    ha_egress_base_port = forms.IntegerField(required=False)
    stork_agent_group = DynamicModelChoiceField(queryset=StorkAgentGroup.objects.all(), required=False)
    stork_proxy_enabled = forms.NullBooleanField(required=False, widget=BulkEditNullBooleanSelect())
    ctrl_socket_type = forms.ChoiceField(
        choices=[("", "---------")] + list(DHCPServer.CTRL_SOCKET_TYPE_CHOICES), required=False
    )
    ctrl_socket_http_port = forms.IntegerField(required=False)
    ctrl_socket_proxy_enabled = forms.NullBooleanField(required=False, widget=BulkEditNullBooleanSelect())
    proxy_path_port = forms.IntegerField(required=False, min_value=1, max_value=65535, label="Shared proxy port")
    reservations_global = forms.NullBooleanField(required=False, widget=BulkEditNullBooleanSelect())
    reservations_in_subnet = forms.NullBooleanField(required=False, widget=BulkEditNullBooleanSelect())
    reservations_out_of_pool = forms.NullBooleanField(required=False, widget=BulkEditNullBooleanSelect())
    log_to_file = forms.NullBooleanField(required=False, widget=BulkEditNullBooleanSelect())
    log_to_stdout = forms.NullBooleanField(required=False, widget=BulkEditNullBooleanSelect())
    log_severity = forms.ChoiceField(
        choices=[("", "---------")] + list(LOG_SEVERITY_CHOICES), required=False, label="Log severity"
    )
    log_debuglevel = forms.IntegerField(required=False, min_value=0, max_value=99, label="Log debug level")

    model = DHCPServer
    fieldsets = ShownFieldSets(
        FieldSet("status", "kea_version", "description", "service_template", name="General"),
        FieldSet(
            "ha_relationship",
            "ha_role",
            "ha_port",
            "ha_tls",
            "ha_auto_failover",
            "ha_egress_base_port",
            name="High Availability",
        ),
        FieldSet("stork_agent_group", "stork_proxy_enabled", name="Stork Monitoring"),
        FieldSet(
            "ctrl_socket_type",
            "ctrl_socket_http_port",
            "ctrl_socket_proxy_enabled",
            name="Control Sockets",
        ),
        FieldSet("proxy_path_port", name="Reverse Proxy"),
        FieldSet(
            "reservations_global",
            "reservations_in_subnet",
            "reservations_out_of_pool",
            name="Reservations",
        ),
        FieldSet("log_to_file", "log_to_stdout", "log_severity", "log_debuglevel", name="Logging"),
    )
    nullable_fields = (
        "description",
        "kea_version",
        "service_template",
        "ha_relationship",
        "stork_agent_group",
        "proxy_path_port",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not get_plugin_config("netbox_dhcp_kea_plugin", "enable_stork"):
            for fname in ("stork_agent_group", "stork_proxy_enabled"):
                self.fields.pop(fname, None)
