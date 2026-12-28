"""Stork server and agent group forms."""

from dcim.choices import DeviceStatusChoices
from django import forms
from ipam.models import IPAddress
from netbox.forms import (
    NetBoxModelFilterSetForm,
    NetBoxModelForm,
    NetBoxModelImportForm,
)
from netbox.plugins.utils import get_plugin_config
from utilities.forms.fields import (
    DynamicModelChoiceField,
)
from utilities.forms.rendering import FieldSet, InlineFields

from ..models import (
    DHCPServer,
    StorkAgentGroup,
    StorkServer,
    normalize_fqdn,
)
from ..models.common import BINDABLE_RECORD_TYPES, bindable_records
from .common import ImportModelDefaultsMixin, ShownFieldSets, keep_stored_when_missing, redraw_on_change

# --- StorkServer Forms ---


class StorkServerForm(NetBoxModelForm):
    ip_address = DynamicModelChoiceField(
        queryset=IPAddress.objects.all(),
        help_text="IP address of the Stork server (from NetBox IPAM)",
    )

    fieldsets = ShownFieldSets(
        FieldSet(
            "name",
            "description",
            "ip_address",
            "status",
            InlineFields("stork_version", "log_level", label="Version / Log Level"),
            "tags",
            name="General",
        ),
        FieldSet(
            InlineFields("rest_port", "rest_base_url", label="Port / Base URL"),
            "use_tls",
            "endpoint_type",
            "endpoint_record",
            "endpoint_fqdn",
            name="REST API",
        ),
        FieldSet(
            InlineFields("db_host", "db_port", label="Host / Port"),
            InlineFields("db_name", "db_user", label="Database / User"),
            "db_ssl_mode",
            name="Database",
        ),
        FieldSet(
            "enable_metrics",
            "grafana_url",
            name="Monitoring & Integration",
        ),
        FieldSet(
            "default_agent_registration",
            name="Agent Registration",
        ),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._add_endpoint_record_picker()

    def _add_endpoint_record_picker(self):
        """Offer a netbox_dns record for the endpoint, when that plugin is present.

        Unlike DHCPServer's PKI picker this does *not* replace the text field.
        The Stork listener's name may legitimately be served by DNS that NetBox
        does not manage, and a server that cannot be named is unregisterable.
        """
        if not get_plugin_config("netbox_dhcp_kea_plugin", "enable_netbox_dns"):
            return
        try:
            queryset = bindable_records()
        except ImportError:
            return

        self.fields["endpoint_record"] = DynamicModelChoiceField(
            queryset=queryset,
            query_params={"type": list(BINDABLE_RECORD_TYPES), "managed": False, "status": "active"},
            required=False,
            label="Endpoint DNS record",
            help_text=(
                "The record agents dial. Fills the endpoint FQDN and binds it: the record cannot "
                "be deleted while bound, and renaming it updates the name here."
            ),
            initial=self.instance.endpoint_record_id if self.instance.pk else None,
        )

    def clean(self):
        # NetBoxModelForm.clean() ends in a mixin that returns None on every
        # path, so read self.cleaned_data rather than the return value.
        super().clean()
        cleaned_data = self.cleaned_data

        if "endpoint_record" in self.fields:
            record = cleaned_data.get("endpoint_record")
            self.instance.endpoint_record_id = record.pk if record is not None else None
            if record is not None:
                cleaned_data["endpoint_fqdn"] = normalize_fqdn(record.fqdn)
        cleaned_data["endpoint_fqdn"] = normalize_fqdn(cleaned_data.get("endpoint_fqdn"))
        self.instance.endpoint_fqdn = cleaned_data["endpoint_fqdn"]
        return cleaned_data

    class Meta:
        model = StorkServer
        fields = (
            "name",
            "description",
            "ip_address",
            "status",
            "rest_port",
            "rest_base_url",
            "use_tls",
            "endpoint_type",
            "endpoint_fqdn",
            "db_host",
            "db_port",
            "db_name",
            "db_user",
            "db_ssl_mode",
            "enable_metrics",
            "grafana_url",
            "default_agent_registration",
            "stork_version",
            "log_level",
            "tags",
        )


class StorkServerFilterForm(NetBoxModelFilterSetForm):
    model = StorkServer
    status = forms.ChoiceField(
        choices=[("", "---------")] + list(DeviceStatusChoices),
        required=False,
    )
    use_tls = forms.NullBooleanField(required=False)
    enable_metrics = forms.NullBooleanField(required=False)


class StorkServerImportForm(ImportModelDefaultsMixin, NetBoxModelImportForm):
    keep_required = ("status",)

    class Meta:
        model = StorkServer
        fields = (
            "name",
            "description",
            "ip_address",
            "status",
            "rest_port",
            "rest_base_url",
            "use_tls",
            "endpoint_type",
            "endpoint_fqdn",
            "db_host",
            "db_port",
            "db_name",
            "db_user",
            "db_ssl_mode",
            "enable_metrics",
            "grafana_url",
            "default_agent_registration",
            "stork_version",
            "log_level",
        )


# --- StorkAgentGroup Forms ---


class StorkAgentGroupForm(NetBoxModelForm):
    stork_server = DynamicModelChoiceField(
        queryset=StorkServer.objects.all(),
        required=False,
        help_text="Stork server these agents report to (required unless Prometheus-only mode)",
    )

    fieldsets = ShownFieldSets(
        FieldSet(
            "name",
            "description",
            "stork_server",
            "operating_mode",
            "tags",
            name="General",
        ),
        FieldSet(
            "agent_port",
            name="Agent gRPC Settings",
        ),
        FieldSet(
            "skip_tls_cert_verification",
            name="Kea Connection",
        ),
        FieldSet(
            InlineFields("prometheus_exporter_address", "prometheus_exporter_port", label="Address / Port"),
            "prometheus_per_subnet_stats",
            "prometheus_exporter_proxy_enabled",
            "prometheus_exporter_proxy_path",
            name="Prometheus Exporter",
        ),
        FieldSet(
            "log_level",
            name="Logging",
        ),
    )

    class Meta:
        model = StorkAgentGroup
        fields = (
            "name",
            "description",
            "stork_server",
            "operating_mode",
            "agent_port",
            "prometheus_exporter_address",
            "prometheus_exporter_port",
            "prometheus_per_subnet_stats",
            "prometheus_exporter_proxy_enabled",
            "prometheus_exporter_proxy_path",
            "skip_tls_cert_verification",
            "log_level",
            "tags",
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # The path is the proxied exporter's, so it is offered while the exporter's proxy is on
        redraw_on_change(self, "prometheus_exporter_proxy_enabled", request_values=kwargs.get("initial") or {})
        if self["prometheus_exporter_proxy_enabled"].value():
            keep_stored_when_missing(self, "prometheus_exporter_proxy_path")
        else:
            del self.fields["prometheus_exporter_proxy_path"]


class StorkAgentGroupFilterForm(NetBoxModelFilterSetForm):
    model = StorkAgentGroup
    stork_server = DynamicModelChoiceField(
        queryset=StorkServer.objects.all(),
        required=False,
    )
    operating_mode = forms.ChoiceField(
        choices=[("", "---------")] + list(StorkAgentGroup.OPERATING_MODE_CHOICES),
        required=False,
    )
    server = DynamicModelChoiceField(
        queryset=DHCPServer.objects.all(),
        required=False,
        label="DHCP Server",
    )


class StorkAgentGroupImportForm(ImportModelDefaultsMixin, NetBoxModelImportForm):
    class Meta:
        model = StorkAgentGroup
        fields = (
            "name",
            "description",
            "stork_server",
            "operating_mode",
            "agent_port",
            "prometheus_exporter_address",
            "prometheus_exporter_port",
            "prometheus_per_subnet_stats",
            "prometheus_exporter_proxy_enabled",
            "prometheus_exporter_proxy_path",
            "skip_tls_cert_verification",
            "log_level",
        )
