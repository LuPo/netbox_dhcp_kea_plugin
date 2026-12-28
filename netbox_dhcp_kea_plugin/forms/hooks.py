"""Hook and hook group forms."""

from django import forms
from django.core.exceptions import ValidationError
from netbox.forms import (
    NetBoxModelFilterSetForm,
    NetBoxModelForm,
    NetBoxModelImportForm,
)
from netbox.plugins.utils import get_plugin_config
from utilities.forms.fields import (
    DynamicModelMultipleChoiceField,
    JSONField,
)
from utilities.forms.rendering import FieldSet

from ..models import (
    D2Daemon,
    DHCPServer,
    Hook,
    HookGroup,
)
from .common import BootstrapCheckboxSelectMultiple, ImportModelDefaultsMixin, ShownFieldSets, shown_fieldsets


# Hook Forms
class HookForm(NetBoxModelForm):
    allowed_processes = forms.MultipleChoiceField(
        choices=Hook.PROCESS_CHOICES,
        widget=BootstrapCheckboxSelectMultiple(),
        help_text="Select which KEA processes can load this hook library",
        required=False,  # Required validation handled in clean_allowed_processes()
    )

    class Meta:
        model = Hook
        # NetBox's JSON field: blank instead of "null" when empty, and a value
        # carried through an HTMX re-render is not quoted into a JSON string.
        field_classes = {"parameters": JSONField}
        fields = (
            "name",
            "library_name",
            "description",
            "allowed_processes",
            "parameters",
            "tags",
        )
        widgets = {
            "parameters": forms.Textarea(attrs={"class": "font-monospace", "rows": 5}),
        }
        help_texts = {
            "parameters": 'Hook parameters as JSON object (e.g., {"max-threads": 4})',
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        # Set initial value for allowed_processes from instance
        if self.instance.pk and self.instance.allowed_processes:
            self.initial["allowed_processes"] = self.instance.allowed_processes

        # If editing a standard hook, only allow editing parameters and tags
        if self.instance.pk and self.instance.is_standard:
            # Make name, library_name, description read-only by disabling them
            # and marking them as not required (we'll restore values in clean)
            self.fields["name"].disabled = True
            self.fields["library_name"].disabled = True
            self.fields["description"].disabled = True
            # Disable allowed_processes checkboxes for standard hooks
            self.fields["allowed_processes"].widget.disabled = True
            self.fields["allowed_processes"].disabled = True

    @shown_fieldsets
    def fieldsets(self):
        # Dynamic fieldsets based on whether this is a standard hook
        if self.instance.pk and self.instance.is_standard:
            return (
                FieldSet("name", "library_name", "description", name="Hook Library (Read-Only)"),
                FieldSet("allowed_processes", name="Allowed Processes (Read-Only)"),
                FieldSet("parameters", name="Parameters"),
                FieldSet("tags", name="Tags"),
            )
        else:
            return (
                FieldSet("name", "library_name", "description", name="Hook Library"),
                FieldSet("allowed_processes", name="Allowed Processes"),
                FieldSet("parameters", name="Parameters"),
                FieldSet("tags", name="Tags"),
            )

    def clean(self):
        cleaned_data = super().clean()
        if cleaned_data is None:
            cleaned_data = self.cleaned_data

        # For standard hooks, preserve the original read-only field values
        # since disabled fields don't submit data
        if self.instance.pk and self.instance.is_standard:
            cleaned_data["name"] = self.instance.name
            cleaned_data["library_name"] = self.instance.library_name
            cleaned_data["description"] = self.instance.description
            cleaned_data["allowed_processes"] = self.instance.allowed_processes

    def clean_allowed_processes(self):
        """Validate allowed_processes for custom hooks."""
        # Skip validation for standard hooks (value will be preserved in clean())
        if self.instance.pk and self.instance.is_standard:
            return self.instance.allowed_processes

        allowed_processes = self.cleaned_data.get("allowed_processes")
        # For custom hooks, require at least one process
        if not allowed_processes:
            raise ValidationError("At least one process must be selected.")
        return list(allowed_processes)  # Ensure it's a list for ArrayField


class HookFilterForm(NetBoxModelFilterSetForm):
    model = Hook
    name = forms.CharField(required=False)
    is_standard = forms.NullBooleanField(
        required=False,
        widget=forms.Select(
            choices=[
                ("", "---------"),
                ("true", "Yes"),
                ("false", "No"),
            ]
        ),
    )
    allowed_processes = forms.MultipleChoiceField(
        choices=Hook.PROCESS_CHOICES,
        required=False,
        widget=BootstrapCheckboxSelectMultiple(),
    )


class HookImportForm(ImportModelDefaultsMixin, NetBoxModelImportForm):
    keep_required = ("allowed_processes",)

    class Meta:
        model = Hook
        # NetBox's JSON field: blank instead of "null" when empty, and a value
        # carried through an HTMX re-render is not quoted into a JSON string.
        field_classes = {"parameters": JSONField}
        # No is_standard: only the hooks the plugin ships are standard, so an import creates custom hooks.
        fields = (
            "name",
            "library_name",
            "description",
            "allowed_processes",
            "parameters",
            "tags",
        )


# HookGroup Forms
class HookGroupForm(NetBoxModelForm):
    hooks = DynamicModelMultipleChoiceField(
        queryset=Hook.objects.all(),
        required=False,
        help_text="Select hooks to include in this group",
    )
    servers = DynamicModelMultipleChoiceField(
        queryset=DHCPServer.objects.all(),
        required=False,
        help_text="Select DHCP servers that will use this hook group",
    )
    d2_daemons = DynamicModelMultipleChoiceField(
        queryset=D2Daemon.objects.all(),
        required=False,
        label="D2 daemons",
        help_text="D2 daemons that load this group's kea-dhcp-ddns hooks",
    )

    class Meta:
        model = HookGroup
        fields = (
            "name",
            "description",
            "library_path",
            "hooks",
            "servers",
            "d2_daemons",
            "tags",
        )

    fieldsets = ShownFieldSets(
        FieldSet("name", "description", "tags", name="Hook Group"),
        FieldSet("library_path", name="Library Path"),
        FieldSet("hooks", name="Hooks"),
        FieldSet("servers", name="DHCP Servers"),
        FieldSet("d2_daemons", name="D2 Daemons"),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not get_plugin_config("netbox_dhcp_kea_plugin", "enable_ddns"):
            self.fields.pop("d2_daemons", None)


class HookGroupFilterForm(NetBoxModelFilterSetForm):
    model = HookGroup
    name = forms.CharField(required=False)
    hooks = DynamicModelMultipleChoiceField(
        queryset=Hook.objects.all(),
        required=False,
    )
    servers = DynamicModelMultipleChoiceField(
        queryset=DHCPServer.objects.all(),
        required=False,
    )


class HookGroupImportForm(NetBoxModelImportForm):
    class Meta:
        model = HookGroup
        fields = (
            "name",
            "description",
            "library_path",
            "tags",
        )
