"""Client class forms."""

from django import forms
from django.core.exceptions import ValidationError
from netbox.forms import (
    NetBoxModelFilterSetForm,
    NetBoxModelForm,
    NetBoxModelImportForm,
)
from utilities.forms.fields import (
    DynamicModelMultipleChoiceField,
    JSONField,
)
from utilities.forms.rendering import FieldSet

from ..models import (
    ClientClass,
    DHCPServer,
    OptionData,
)
from ..models.boot import BOOT_FIELDS
from .common import (
    NextServerFormMixin,
    ShownFieldSets,
    next_server_address_field,
    next_server_address_import_field,
    redirect_servers_to_ha_primary,
    validate_unique_option_data_space_code,
)


def validate_single_option43_space(option_data):
    """
    Validate that a client class's Option 43 option data all use one vendor option space.

    The class's option 43 definition encapsulates exactly one space, so suboptions from a
    second space would never be sent.

    Args:
        option_data: QuerySet or list of OptionData instances

    Raises:
        ValidationError: If Option 43 option data from more than one vendor space are found
    """
    if not option_data:
        return

    spaces = sorted(
        {
            opt.vendor_option_space.name
            for opt in option_data
            if opt.delivery_type == "option43" and opt.vendor_option_space
        }
    )
    if len(spaces) > 1:
        raise ValidationError(
            "A client class can deliver only one vendor option space through Option 43, but the "
            "selected option data use " + ", ".join(spaces) + ". Use a separate client class for each."
        )


class ClientClassForm(NextServerFormMixin, NetBoxModelForm):
    servers = DynamicModelMultipleChoiceField(
        queryset=DHCPServer.objects.all(),
        required=False,
        help_text="DHCP servers this client class applies to",
    )
    option_data = DynamicModelMultipleChoiceField(
        queryset=OptionData.objects.all(),
        required=False,
        help_text="Option data to send to clients matching this class",
    )
    next_server_address = next_server_address_field()

    class Meta:
        model = ClientClass
        # NetBox's JSON field: blank instead of "null" when empty, and a value
        # carried through an HTMX re-render is not quoted into a JSON string.
        field_classes = {"user_context": JSONField}
        fields = (
            "name",
            "test_expression",
            "template_test",
            "valid_lifetime",
            "user_context",
            "description",
            "servers",
            "option_data",
            "only_in_additional_list",
            *BOOT_FIELDS,
            "tags",
        )
        widgets = {
            "user_context": forms.Textarea(attrs={"class": "font-monospace", "rows": 5}),
        }
        help_texts = {
            "user_context": 'JSON object, e.g. {"limits": {"rate-limit": "10 packets per second"}}',
        }

    fieldsets = ShownFieldSets(
        FieldSet("name", "test_expression", "template_test", "description", "tags", name="Client Class"),
        FieldSet("valid_lifetime", name="Lease Timing"),
        FieldSet("user_context", name="User Context"),
        FieldSet("servers", "option_data", name="Assignments"),
        FieldSet("only_in_additional_list", name="Evaluation"),
        FieldSet(*BOOT_FIELDS, name="Boot Options"),
    )

    def __init__(self, *args, **kwargs):
        # Extract request if passed (NetBox pattern)
        request = kwargs.pop("request", None)

        super().__init__(*args, **kwargs)

        # Store request for later use in clean methods
        self.request = request

        # Initialize redirect flags
        self._redirected_to_primary = False
        self._redirected_server_names = []
        self._primary_server_names = []

    def clean_option_data(self):
        """Validate that no two option data entries have the same space and code."""
        option_data = self.cleaned_data.get("option_data")
        validate_unique_option_data_space_code(option_data)
        validate_single_option43_space(option_data)
        return option_data

    def clean_servers(self):
        """Handle HA redirect for servers - modify cleaned_data before save."""
        selected_servers = self.cleaned_data.get("servers", [])

        if not selected_servers:
            return selected_servers

        # Replace non-primary HA servers with their primaries, tracking redirects for messaging
        actual_servers, redirected_servers, primary_servers = redirect_servers_to_ha_primary(selected_servers)

        # Set flags for messaging if any redirects occurred
        if redirected_servers:
            self._redirected_to_primary = True
            self._redirected_server_names = redirected_servers
            self._primary_server_names = primary_servers

            # ALSO store on request so view can access them reliably
            if self.request:
                self.request._clientclass_redirected_to_primary = True
                self.request._clientclass_redirected_server_names = redirected_servers
                self.request._clientclass_primary_server_names = primary_servers

        # Return the modified server list
        return actual_servers


class ClientClassFilterForm(NetBoxModelFilterSetForm):
    model = ClientClass
    name = forms.CharField(required=False)
    only_in_additional_list = forms.NullBooleanField(
        required=False,
        label="Only in Additional List",
        widget=forms.Select(
            choices=[
                ("", "---------"),
                ("true", "Yes"),
                ("false", "No"),
            ]
        ),
    )


class ClientClassImportForm(NetBoxModelImportForm):
    next_server_address = next_server_address_import_field()

    class Meta:
        model = ClientClass
        fields = (
            "name",
            "test_expression",
            "description",
            "only_in_additional_list",
            *BOOT_FIELDS,
            "tags",
        )
