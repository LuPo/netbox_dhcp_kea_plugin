"""Reservation profile forms."""

from collections import Counter

from django import forms
from netbox.forms import (
    NetBoxModelFilterSetForm,
    NetBoxModelForm,
    NetBoxModelImportForm,
)
from utilities.forms.fields import CSVModelMultipleChoiceField, DynamicModelMultipleChoiceField
from utilities.forms.rendering import FieldSet

from ..models import ClientClass, ReservationProfile
from ..models.boot import BOOT_FIELDS
from ..models.reservation_profiles import PICKERS
from .common import (
    ImportModelDefaultsMixin,
    NextServerFormMixin,
    ShownFieldSets,
    next_server_address_field,
    next_server_address_import_field,
)

PICKER_NAMES = tuple(picker.name for picker in PICKERS)

# What the last picker of the form says about all of them
MATCH_RULE = (
    "A host matches the profile when it has one of the picked values in every field of this section "
    "that has any. With nothing picked the profile matches no host: it applies to the static "
    "reservations it is attached to."
)


def _picker_model(name):
    return ReservationProfile._meta.get_field(name).related_model


def _picker_field(name, **kwargs):
    """The edit form's field of a picker, with the help text of its model field."""
    kwargs.setdefault("help_text", ReservationProfile._meta.get_field(name).help_text)
    return DynamicModelMultipleChoiceField(queryset=_picker_model(name).objects.all(), required=False, **kwargs)


class ReservationProfileForm(NextServerFormMixin, NetBoxModelForm):
    manufacturers = _picker_field("manufacturers")
    device_types = _picker_field("device_types")
    roles = _picker_field("roles")
    platforms = _picker_field("platforms")
    sites = _picker_field("sites")
    tenants = _picker_field("tenants")
    host_tags = _picker_field(
        "host_tags",
        label="Tags of hosts",
        help_text=f"Devices and virtual machines with one of these tags. {MATCH_RULE}",
    )
    client_classes = DynamicModelMultipleChoiceField(
        queryset=ClientClass.objects.all(),
        required=False,
        help_text=(
            "Client classes the reservations name, which carry the options for these hosts. "
            "A class needs no test expression for this: the reservation assigns it."
        ),
    )
    next_server_address = next_server_address_field()

    class Meta:
        model = ReservationProfile
        fields = (
            "name",
            "weight",
            "description",
            *PICKER_NAMES,
            *BOOT_FIELDS,
            "client_classes",
            "tags",
        )

    fieldsets = ShownFieldSets(
        FieldSet("name", "weight", "description", "tags", name="Reservation Profile"),
        FieldSet(*PICKER_NAMES, name="Hosts"),
        FieldSet(*BOOT_FIELDS, name="Boot Options"),
        FieldSet("client_classes", name="Options"),
    )


class ReservationProfileFilterForm(NetBoxModelFilterSetForm):
    model = ReservationProfile
    name = forms.CharField(required=False)
    client_class_id = DynamicModelMultipleChoiceField(
        queryset=ClientClass.objects.all(), required=False, label="Client class"
    )


class OneEachCSVModelMultipleChoiceField(CSVModelMultipleChoiceField):
    """Objects by a name that only one of them should have.

    NetBox keeps the slug of a device type, a role, a platform and a tenant
    unique within its manufacturer, parent or group only. A slug two objects
    share is refused here: taking both would match hosts the file never meant.
    """

    def clean(self, value):
        chosen = super().clean(value)
        counts = Counter(str(getattr(obj, self.to_field_name)) for obj in chosen)
        shared = sorted(name for name, count in counts.items() if count > 1)
        if shared:
            raise forms.ValidationError(
                f"More than one object has the {self.to_field_name} {', '.join(shared)}. "
                "Pick these in the profile's form, or set them by ID through the API."
            )
        return chosen


def _picker_import_field(name):
    """The import's column of a picker: slugs, separated by commas."""
    model = _picker_model(name)
    return OneEachCSVModelMultipleChoiceField(
        queryset=model.objects.all(),
        to_field_name="slug",
        required=False,
        help_text=f"Slugs of {model._meta.verbose_name_plural}, separated by commas",
    )


class ReservationProfileImportForm(ImportModelDefaultsMixin, NetBoxModelImportForm):
    manufacturers = _picker_import_field("manufacturers")
    device_types = _picker_import_field("device_types")
    roles = _picker_import_field("roles")
    platforms = _picker_import_field("platforms")
    sites = _picker_import_field("sites")
    tenants = _picker_import_field("tenants")
    host_tags = _picker_import_field("host_tags")
    client_classes = CSVModelMultipleChoiceField(
        queryset=ClientClass.objects.all(),
        to_field_name="name",
        required=False,
        help_text="Names of client classes, separated by commas",
    )
    next_server_address = next_server_address_import_field()

    class Meta:
        model = ReservationProfile
        fields = (
            "name",
            "weight",
            "description",
            *PICKER_NAMES,
            *BOOT_FIELDS,
            "client_classes",
            "tags",
        )
