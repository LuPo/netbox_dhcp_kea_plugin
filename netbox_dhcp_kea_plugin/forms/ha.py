"""High availability relationship forms."""

from django import forms
from netbox.forms import (
    NetBoxModelFilterSetForm,
    NetBoxModelForm,
    NetBoxModelImportForm,
)
from netbox.plugins.utils import get_plugin_config
from utilities.forms import ConfirmationForm
from utilities.forms.fields import (
    CSVChoiceField,
    DynamicModelChoiceField,
)
from utilities.forms.rendering import FieldSet, InlineFields
from utilities.forms.utils import get_field_value
from utilities.forms.widgets import HTMXSelect

from ..models import (
    D2Daemon,
    DDNSPolicy,
    DHCPHARelationship,
    DHCPServer,
)
from .common import (
    ImportModelDefaultsMixin,
    ShownFieldSets,
    StoredSecretFormMixin,
    _secret_password_input,
    _secret_text_input,
    keep_stored_when_missing,
    redraw_on_change,
)


# DHCPHARelationship Forms
class HAChangePrimaryForm(ConfirmationForm):
    """Confirm handing an HA relationship's primary role to another member."""

    new_primary = forms.ModelChoiceField(
        queryset=DHCPServer.objects.none(),
        label="New primary",
        help_text="The member that takes over as primary. The current primary takes this member's role.",
    )

    def __init__(self, *args, relationship, **kwargs):
        super().__init__(*args, **kwargs)
        candidates = relationship.primary_candidates()
        self.fields["new_primary"].queryset = candidates
        # A two-member relationship leaves one choice
        if candidates.count() == 1:
            self.fields["new_primary"].initial = candidates.first()


class DHCPHARelationshipForm(StoredSecretFormMixin, NetBoxModelForm):
    d2_daemon = DynamicModelChoiceField(
        queryset=D2Daemon.objects.all(),
        required=False,
        label="D2 daemon",
        help_text=(
            "Shared Kea D2 daemon for all member servers. When set, each member's standalone D2 daemon is ignored."
        ),
    )
    ddns_policy = DynamicModelChoiceField(
        queryset=DDNSPolicy.objects.all(),
        required=False,
        label="DDNS policy",
        help_text=(
            "Shared DDNS policy for all member servers. When set, each member's standalone DDNS policy is ignored."
        ),
    )

    fieldsets = ShownFieldSets(
        FieldSet("name", "mode", "kea_version", "description", "tags", name="General"),
        FieldSet(
            InlineFields("heartbeat_delay", "max_response_delay", label="Heartbeat / Response Delay"),
            InlineFields("max_ack_delay", "max_unacked_clients", label="Ack Delay / Unacked Clients"),
            "max_rejected_lease_updates",
            name="Timing Parameters",
        ),
        FieldSet(
            "enable_multi_threading",
            "http_dedicated_listener",
            "restrict_commands",
            InlineFields("http_listener_threads", "http_client_threads", label="Thread Counts"),
            name="Multi-Threading",
        ),
        FieldSet(
            "ha_proxy_enabled",
            "proxy_path_port",
            name="Reverse Proxy",
        ),
        FieldSet(
            "ha_basic_auth_user",
            "ha_basic_auth_password_backend",
            "ha_basic_auth_password",
            "ha_basic_auth_password_ref",
            name="HA Authentication",
        ),
        FieldSet(
            "ddns_enable_updates",
            "d2_daemon",
            "ddns_policy",
            name="DDNS",
        ),
    )

    class Meta:
        model = DHCPHARelationship
        fields = (
            "name",
            "mode",
            "kea_version",
            "heartbeat_delay",
            "max_response_delay",
            "max_ack_delay",
            "max_unacked_clients",
            "max_rejected_lease_updates",
            "enable_multi_threading",
            "http_dedicated_listener",
            "restrict_commands",
            "http_listener_threads",
            "http_client_threads",
            "ha_proxy_enabled",
            "proxy_path_port",
            "ha_basic_auth_user",
            "ha_basic_auth_password",
            "ha_basic_auth_password_backend",
            "ha_basic_auth_password_ref",
            "description",
            "d2_daemon",
            "ddns_enable_updates",
            "ddns_policy",
            "tags",
        )
        widgets = {
            "ha_basic_auth_user": _secret_text_input(),
            "ha_basic_auth_password": _secret_password_input(),
            # Re-renders the form, so only the field for the chosen backend is shown.
            "ha_basic_auth_password_backend": HTMXSelect(),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not get_plugin_config("netbox_dhcp_kea_plugin", "enable_ddns"):
            for fname in ("d2_daemon", "ddns_enable_updates", "ddns_policy"):
                if fname in self.fields:
                    del self.fields[fname]
        # A stored password or an OpenBao reference, never both.
        if get_field_value(self, "ha_basic_auth_password_backend") == "vault":
            self.fields.pop("ha_basic_auth_password", None)
        else:
            self.fields.pop("ha_basic_auth_password_ref", None)
        # The shared port is the reverse proxy's, so it is offered while the proxy is on
        redraw_on_change(self, "ha_proxy_enabled", request_values=kwargs.get("initial") or {})
        if self["ha_proxy_enabled"].value():
            keep_stored_when_missing(self, "proxy_path_port")
        else:
            del self.fields["proxy_path_port"]

    def clean(self):
        super().clean()
        # The hidden field is not submitted, so clear its stored value here: switching to
        # OpenBao drops the password NetBox held, and back to plaintext drops the reference.
        if self.cleaned_data.get("ha_basic_auth_password_backend") == "vault":
            self.instance.ha_basic_auth_password = ""
        else:
            self.instance.ha_basic_auth_password_ref = ""
        return self.cleaned_data


class DHCPHARelationshipFilterForm(NetBoxModelFilterSetForm):
    model = DHCPHARelationship
    name = forms.CharField(required=False)
    mode = forms.ChoiceField(
        choices=[("", "---------")] + list(DHCPHARelationship.HA_MODE_CHOICES),
        required=False,
    )
    enable_multi_threading = forms.NullBooleanField(
        required=False,
        widget=forms.Select(
            choices=[
                ("", "---------"),
                ("true", "Yes"),
                ("false", "No"),
            ]
        ),
    )


class DHCPHARelationshipImportForm(ImportModelDefaultsMixin, NetBoxModelImportForm):
    keep_required = ("mode",)

    # The export writes the password only for a user who may see it
    export_secrets = {"ha_basic_auth_password": "netbox_dhcp_kea_plugin.view_secret_dhcpharelationship"}

    mode = CSVChoiceField(
        choices=DHCPHARelationship.HA_MODE_CHOICES,
        help_text="HA mode: hot-standby, load-balancing, or passive-backup",
    )

    class Meta:
        model = DHCPHARelationship
        fields = (
            "name",
            "mode",
            "kea_version",
            "heartbeat_delay",
            "max_response_delay",
            "max_ack_delay",
            "max_unacked_clients",
            "max_rejected_lease_updates",
            "enable_multi_threading",
            "http_dedicated_listener",
            "restrict_commands",
            "http_listener_threads",
            "http_client_threads",
            "ha_proxy_enabled",
            "proxy_path_port",
            "ha_basic_auth_user",
            "ha_basic_auth_password",
            "ha_basic_auth_password_backend",
            "ha_basic_auth_password_ref",
            "description",
            "tags",
        )
