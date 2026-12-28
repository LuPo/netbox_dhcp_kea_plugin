"""DDNS forms: TSIG keys, D2 daemons, DDNS domains, server overrides and policies."""

from django import forms
from django.core.exceptions import ValidationError
from ipam.models import IPAddress
from netbox.forms import (
    NetBoxModelBulkEditForm,
    NetBoxModelFilterSetForm,
    NetBoxModelForm,
    NetBoxModelImportForm,
)
from netbox.plugins.utils import get_plugin_config
from utilities.forms.constants import BOOLEAN_WITH_BLANK_CHOICES
from utilities.forms.fields import (
    CSVModelChoiceField,
    DynamicModelChoiceField,
    DynamicModelMultipleChoiceField,
    JSONField,
)
from utilities.forms.rendering import FieldSet, InlineFields
from utilities.forms.utils import get_field_value
from utilities.forms.widgets import BulkEditNullBooleanSelect, HTMXSelect

from ..models import (
    D2Daemon,
    DDNSDomain,
    DDNSPolicy,
    DDNSServerOverride,
    DHCPHARelationship,
    DHCPServer,
    Subnet,
    SubnetPool,
    TSIGKey,
)
from .common import (
    ImportModelDefaultsMixin,
    ShownFieldSets,
    StoredSecretFormMixin,
    _secret_password_input,
    log_import_fields,
)

try:
    from netbox_dns.models import Zone as _DNSZone
except ImportError:  # netbox_dns is optional unless enable_ddns=True
    _DNSZone = None


try:
    from netbox_dns.models import NameServer as _DNSNameServer
except ImportError:  # netbox_dns is optional unless enable_ddns=True
    _DNSNameServer = None


class TSIGKeyForm(StoredSecretFormMixin, NetBoxModelForm):
    fieldsets = ShownFieldSets(
        FieldSet("name", "description", "tags", name="General"),
        FieldSet("algorithm", "digest_bits", name="Algorithm"),
        FieldSet("secret_backend", "secret_plaintext", "secret_ref", name="Secret"),
    )

    class Meta:
        model = TSIGKey
        fields = (
            "name",
            "description",
            "algorithm",
            "digest_bits",
            "secret_backend",
            "secret_plaintext",
            "secret_ref",
            "tags",
        )
        widgets = {
            "secret_backend": HTMXSelect(),
            # A saved password substituted here would break DDNS just as quietly.
            "secret_plaintext": _secret_password_input(),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        # Show only the secret field relevant to the selected backend.
        secret_backend = get_field_value(self, "secret_backend")
        if secret_backend != "plaintext":
            del self.fields["secret_plaintext"]
        if secret_backend != "vault":
            del self.fields["secret_ref"]


class TSIGKeyFilterForm(NetBoxModelFilterSetForm):
    model = TSIGKey
    name = forms.CharField(required=False)
    algorithm = forms.ChoiceField(
        choices=[("", "---------")] + list(TSIGKey._meta.get_field("algorithm").choices or []),
        required=False,
    )
    secret_backend = forms.ChoiceField(
        choices=[("", "---------")] + list(TSIGKey._meta.get_field("secret_backend").choices or []),
        required=False,
    )


class TSIGKeyImportForm(ImportModelDefaultsMixin, NetBoxModelImportForm):
    # The export writes the secret only for a user who may see it
    export_secrets = {"secret_plaintext": "netbox_dhcp_kea_plugin.view_secret_tsigkey"}

    class Meta:
        model = TSIGKey
        fields = (
            "name",
            "description",
            "algorithm",
            "digest_bits",
            "secret_backend",
            "secret_plaintext",
            "secret_ref",
        )


class D2DaemonForm(NetBoxModelForm):
    ip_address = DynamicModelChoiceField(
        queryset=IPAddress.objects.all(),
        required=False,
        help_text="Listener IP for NameChangeRequests from kea-dhcp4/6 (only when mode is 'remote')",
    )

    fieldsets = ShownFieldSets(
        FieldSet("name", "description", "tags", name="General"),
        FieldSet(
            "listener_mode",
            InlineFields("ip_address", "port", label="Listener"),
            name="NCR Listener",
        ),
        FieldSet("ncr_protocol", "ncr_format", "dns_server_timeout", name="NCR Transport"),
        FieldSet("control_socket_path", name="Control Socket"),
        FieldSet(
            InlineFields("log_to_file", "log_to_stdout", label="Outputs"),
            InlineFields("log_severity", "log_debuglevel", label="Severity"),
            name="Logging",
        ),
    )

    class Meta:
        model = D2Daemon
        fields = (
            "name",
            "description",
            "listener_mode",
            "ip_address",
            "port",
            "ncr_protocol",
            "ncr_format",
            "dns_server_timeout",
            "control_socket_path",
            "log_to_file",
            "log_to_stdout",
            "log_severity",
            "log_debuglevel",
            "tags",
        )
        widgets = {
            "listener_mode": HTMXSelect(),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Default the control socket path from plugin config when creating
        # a new D2Daemon (existing rows keep whatever they were saved with).
        # Set form.initial (not field.initial) — ModelForm populates initial
        # from the empty model instance and that wins over field.initial.
        if not self.instance.pk and not self.initial.get("control_socket_path"):
            self.initial["control_socket_path"] = get_plugin_config(
                "netbox_dhcp_kea_plugin", "d2_default_control_socket_path"
            )
        # Hide ip_address and port when the daemon is in local-listener mode —
        # each peer runs its own D2 on 127.0.0.1 with the model default port.
        if get_field_value(self, "listener_mode") == D2Daemon.LISTENER_MODE_LOCAL:
            for fname in ("ip_address", "port"):
                self.fields.pop(fname, None)


class D2DaemonFilterForm(NetBoxModelFilterSetForm):
    model = D2Daemon
    name = forms.CharField(required=False)
    ip_address = DynamicModelChoiceField(queryset=IPAddress.objects.all(), required=False)


class D2DaemonImportForm(ImportModelDefaultsMixin, NetBoxModelImportForm):
    log_severity, log_debuglevel = log_import_fields()

    ip_address = CSVModelChoiceField(
        queryset=IPAddress.objects.all(),
        to_field_name="address",
        required=False,
    )

    class Meta:
        model = D2Daemon
        fields = (
            "name",
            "description",
            "listener_mode",
            "ip_address",
            "port",
            "ncr_protocol",
            "ncr_format",
            "dns_server_timeout",
            "control_socket_path",
            "log_to_file",
            "log_to_stdout",
            "log_severity",
            "log_debuglevel",
        )


class DDNSDomainForm(NetBoxModelForm):
    dhcp_server = DynamicModelChoiceField(
        queryset=DHCPServer.objects.all(),
        required=False,
        label="DHCP server",
        help_text="Limit to one DHCP server. Leave both scope fields blank for every server.",
    )
    ha_relationship = DynamicModelChoiceField(
        queryset=DHCPHARelationship.objects.all(),
        required=False,
        label="HA relationship",
        help_text="Limit to the members of one HA relationship, e.g. to give a pair its own key.",
    )
    tsig_key = DynamicModelChoiceField(
        queryset=TSIGKey.objects.all(),
        required=False,
        quick_add=True,
        help_text="TSIG key for authenticating updates to this zone (optional)",
    )

    fieldsets = ShownFieldSets(
        FieldSet("zone", "tsig_key", "tags", name="General"),
        FieldSet("dhcp_server", "ha_relationship", "always_include", name="Scope"),
        FieldSet("user_context", name="User Context"),
    )

    class Meta:
        model = DDNSDomain
        # NetBox's JSON field: blank instead of "null" when empty, and a value
        # carried through an HTMX re-render is not quoted into a JSON string.
        field_classes = {"user_context": JSONField}
        fields = ("zone", "tsig_key", "dhcp_server", "ha_relationship", "always_include", "user_context", "tags")
        widgets = {"user_context": forms.Textarea(attrs={"class": "font-monospace", "rows": 4})}

    def __init__(self, *args, **kwargs):
        if _DNSZone is None:
            raise RuntimeError("DDNSDomainForm requires netbox-plugin-dns to be installed.")
        super().__init__(*args, **kwargs)
        if self.instance.pk is None:
            # Create mode: pick any number of zones (forward and/or reverse).
            # One DDNSDomain row will be created per selected zone; direction
            # is derived from each zone's name at config-emission time.
            self.fields["zone"] = DynamicModelMultipleChoiceField(
                queryset=_DNSZone.objects.all(),
                label="Zones",
                help_text=(
                    "Select one or more forward and/or reverse zones. One DDNS "
                    "Domain row is created per selected zone, all with the "
                    "same key and scope."
                ),
            )
        else:
            # Edit mode: a row binds exactly one zone.
            self.fields["zone"] = DynamicModelChoiceField(
                queryset=_DNSZone.objects.all(),
                help_text=(
                    "Forward or reverse zone D2 updates. Authoritative DNS "
                    "servers are taken from the zone's nameservers."
                ),
            )

    def clean(self):
        super().clean()
        if self.instance.pk is None:
            self._refuse_zones_with_a_domain()

    def _refuse_zones_with_a_domain(self):
        """Creating is not changing: a zone that has a domain in this scope is refused.

        The form asks for the add permission only, and what it would replace has a
        key, a user context and tags of its own.
        """
        zones = self.cleaned_data.get("zone")
        if not zones or isinstance(zones, _DNSZone):
            return
        taken = DDNSDomain.objects.filter(
            zone__in=zones,
            dhcp_server=self.cleaned_data.get("dhcp_server"),
            ha_relationship=self.cleaned_data.get("ha_relationship"),
        ).select_related("zone")
        if taken:
            names = ", ".join(sorted(domain.zone.name for domain in taken))
            self.add_error(
                "zone",
                f"Already has a DDNS domain in this scope: {names}. Change that domain on its own page.",
            )

    def _post_clean(self):
        # In create mode, ``zone`` is a queryset of multiple Zones — Django's
        # ModelForm._post_clean() would try to assign it to the single-FK
        # ``instance.zone`` and ValueError. Temporarily swap in the first
        # selected zone so model-level validation has a real instance, then
        # restore the queryset for our save() override.
        zones = self.cleaned_data.get("zone")
        if self.instance.pk is None and zones is not None and not isinstance(zones, _DNSZone):
            zone_list = list(zones)
            if zone_list:
                self.cleaned_data["zone"] = zone_list[0]
                try:
                    super()._post_clean()
                finally:
                    self.cleaned_data["zone"] = zone_list
                self._clean_remaining_zones(zone_list[1:])
                return
        super()._post_clean()

    def _clean_remaining_zones(self, zones):
        """Run model validation for every zone after the first.

        _post_clean() validates one instance, and save() creates the rest without
        clean() — so without this a second zone whose nameservers resolve to
        nothing would render an empty dns-servers list that KEA refuses.
        """
        for zone in zones:
            candidate = DDNSDomain(
                dhcp_server=self.cleaned_data.get("dhcp_server"),
                ha_relationship=self.cleaned_data.get("ha_relationship"),
                always_include=self.cleaned_data.get("always_include") or False,
                zone=zone,
                tsig_key=self.cleaned_data.get("tsig_key"),
                user_context=self.cleaned_data.get("user_context"),
            )
            try:
                candidate.clean()
            except ValidationError as exc:
                zone_errors = exc.message_dict.get("zone") if hasattr(exc, "error_dict") else None
                self.add_error("zone", zone_errors or exc.messages)

    def save(self, commit=True):
        # Edit path: standard single-instance save.
        if self.instance.pk:
            return super().save(commit=commit)

        zones_or_one = self.cleaned_data.get("zone")
        zones = [zones_or_one] if isinstance(zones_or_one, _DNSZone) else list(zones_or_one or [])
        tsig_key = self.cleaned_data.get("tsig_key")
        user_context = self.cleaned_data.get("user_context")
        always_include = self.cleaned_data.get("always_include") or False
        tags = self.cleaned_data.get("tags") or []

        created = []
        for z in zones:
            # clean() refused the zones that have a domain in this scope. The scope is
            # part of the identity: one zone can have an entry for every server and
            # narrower ones for some.
            obj = DDNSDomain.objects.create(
                dhcp_server=self.cleaned_data.get("dhcp_server"),
                ha_relationship=self.cleaned_data.get("ha_relationship"),
                zone=z,
                tsig_key=tsig_key,
                user_context=user_context,
                always_include=always_include,
            )
            if tags:
                obj.tags.set(tags)
            created.append(obj)

        # Point self.instance at one of the new rows so the view's success
        # message and redirect have something to chew on.
        self.instance = created[0] if created else self.instance
        return self.instance


class DDNSDomainFilterForm(NetBoxModelFilterSetForm):
    model = DDNSDomain
    scope = forms.ChoiceField(
        choices=(("", "---------"), *DDNSDomain.SCOPE_CHOICES),
        required=False,
    )
    dhcp_server = DynamicModelChoiceField(queryset=DHCPServer.objects.all(), required=False, label="DHCP server")
    ha_relationship = DynamicModelChoiceField(
        queryset=DHCPHARelationship.objects.all(), required=False, label="HA relationship"
    )
    always_include = forms.NullBooleanField(required=False, widget=forms.Select(choices=BOOLEAN_WITH_BLANK_CHOICES))
    tsig_key = DynamicModelChoiceField(queryset=TSIGKey.objects.all(), required=False)


class DDNSDomainImportForm(NetBoxModelImportForm):
    dhcp_server = CSVModelChoiceField(
        queryset=DHCPServer.objects.all(),
        to_field_name="name",
        required=False,
        help_text="Name of the DHCP server this entry is limited to",
    )
    ha_relationship = CSVModelChoiceField(
        queryset=DHCPHARelationship.objects.all(),
        to_field_name="name",
        required=False,
        help_text="Name of the HA relationship this entry is limited to",
    )
    tsig_key = CSVModelChoiceField(
        queryset=TSIGKey.objects.all(),
        to_field_name="name",
        required=False,
    )

    class Meta:
        model = DDNSDomain
        fields = ("zone", "tsig_key", "dhcp_server", "ha_relationship", "always_include")


class DDNSDomainBulkEditForm(NetBoxModelBulkEditForm):
    tsig_key = DynamicModelChoiceField(queryset=TSIGKey.objects.all(), required=False)
    always_include = forms.NullBooleanField(required=False, widget=BulkEditNullBooleanSelect())

    model = DDNSDomain
    fieldsets = ShownFieldSets(
        FieldSet("tsig_key", "always_include"),
    )
    nullable_fields = ("tsig_key",)


class DDNSServerOverrideForm(NetBoxModelForm):
    ddns_domain = DynamicModelChoiceField(queryset=DDNSDomain.objects.all(), label="DDNS domain")
    tsig_key = DynamicModelChoiceField(
        queryset=TSIGKey.objects.all(),
        required=False,
        quick_add=True,
        help_text="TSIG key for updates sent to this server, replacing the domain's key. Leave blank to keep it.",
    )

    fieldsets = ShownFieldSets(
        FieldSet("ddns_domain", "nameserver", "description", "tags", name="General"),
        FieldSet("port", "tsig_key", name="DNS Server Entry"),
    )

    class Meta:
        model = DDNSServerOverride
        fields = ("ddns_domain", "nameserver", "port", "tsig_key", "description", "tags")

    def __init__(self, *args, **kwargs):
        if _DNSNameServer is None:
            raise RuntimeError("DDNSServerOverrideForm requires netbox-plugin-dns to be installed.")
        super().__init__(*args, **kwargs)
        self.fields["nameserver"] = DynamicModelChoiceField(
            queryset=_DNSNameServer.objects.all(),
            help_text="One of the domain's zone nameservers",
        )
        # Offer only the selected domain's nameservers once one is chosen.
        ddns_domain = get_field_value(self, "ddns_domain")
        if ddns_domain:
            domain = DDNSDomain.objects.filter(pk=ddns_domain).select_related("zone").first()
            if domain is not None:
                self.fields["nameserver"].widget.add_query_param("zone_id", str(domain.zone_id))


class DDNSServerOverrideFilterForm(NetBoxModelFilterSetForm):
    model = DDNSServerOverride
    ddns_domain = DynamicModelChoiceField(queryset=DDNSDomain.objects.all(), required=False)
    tsig_key = DynamicModelChoiceField(queryset=TSIGKey.objects.all(), required=False)


class DDNSPolicyForm(NetBoxModelForm):
    ddns_send_updates = forms.NullBooleanField(required=False)
    ddns_override_no_update = forms.NullBooleanField(required=False)
    ddns_override_client_update = forms.NullBooleanField(required=False)
    ddns_update_on_renew = forms.NullBooleanField(required=False)

    fieldsets = ShownFieldSets(
        FieldSet("name", "description", "tags", name="General"),
        FieldSet(
            "ddns_send_updates",
            "ddns_override_no_update",
            "ddns_override_client_update",
            "ddns_update_on_renew",
            "ddns_replace_client_name",
            name="Override Flags",
        ),
        FieldSet(
            "ddns_generated_prefix",
            "ddns_qualifying_suffix",
            "hostname_char_set",
            "hostname_char_replacement",
            name="Hostname",
        ),
        FieldSet(
            "ddns_conflict_resolution_mode",
            name="Conflict Resolution",
        ),
        FieldSet(
            "ddns_ttl_percent",
            InlineFields("ddns_ttl", "ddns_ttl_min", "ddns_ttl_max", label="TTL (abs / min / max)"),
            name="TTL",
        ),
    )

    class Meta:
        model = DDNSPolicy
        fields = (
            "name",
            "description",
            "ddns_send_updates",
            "ddns_override_no_update",
            "ddns_override_client_update",
            "ddns_replace_client_name",
            "ddns_generated_prefix",
            "ddns_qualifying_suffix",
            "hostname_char_set",
            "hostname_char_replacement",
            "ddns_update_on_renew",
            "ddns_conflict_resolution_mode",
            "ddns_ttl_percent",
            "ddns_ttl",
            "ddns_ttl_min",
            "ddns_ttl_max",
            "tags",
        )


class DDNSPolicyFilterForm(NetBoxModelFilterSetForm):
    model = DDNSPolicy
    name = forms.CharField(required=False)
    server = DynamicModelChoiceField(
        queryset=DHCPServer.objects.all(),
        required=False,
        label="DHCP Server",
    )
    subnet = DynamicModelChoiceField(
        queryset=Subnet.objects.all(),
        required=False,
    )
    pool = DynamicModelChoiceField(
        queryset=SubnetPool.objects.all(),
        required=False,
    )


class DDNSPolicyImportForm(NetBoxModelImportForm):
    class Meta:
        model = DDNSPolicy
        fields = (
            "name",
            "description",
            "ddns_send_updates",
            "ddns_override_no_update",
            "ddns_override_client_update",
            "ddns_replace_client_name",
            "ddns_generated_prefix",
            "ddns_qualifying_suffix",
            "hostname_char_set",
            "hostname_char_replacement",
            "ddns_update_on_renew",
            "ddns_conflict_resolution_mode",
            "ddns_ttl_percent",
            "ddns_ttl",
            "ddns_ttl_min",
            "ddns_ttl_max",
        )
