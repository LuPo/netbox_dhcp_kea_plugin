"""Reservation profile views."""

from django.utils.translation import gettext_lazy as _
from extras.ui.panels import CustomFieldsPanel, TagsPanel
from netbox.ui import layout
from netbox.ui.panels import ObjectsTablePanel
from netbox.views import generic
from utilities.views import register_model_view

from .. import filtersets, forms, models, tables
from ..export import ImportReadyExportMixin
from ..models.reservation_profiles import PICKERS
from ..ui import panels as ui_panels


@register_model_view(models.ReservationProfile)
class ReservationProfileView(generic.ObjectView):
    # The page reads every picker, some of them twice
    queryset = models.ReservationProfile.objects.select_related("next_server_address").prefetch_related(
        *(picker.name for picker in PICKERS), "client_classes"
    )
    template_name = "generic/object.html"
    layout = layout.SimpleLayout(
        left_panels=[
            ui_panels.ReservationProfilePanel(),
            ui_panels.ReservationProfileHostsPanel(),
            TagsPanel(),
        ],
        right_panels=[
            ui_panels.ReservationProfileSettingsPanel(),
            CustomFieldsPanel(),
        ],
        bottom_panels=[
            ObjectsTablePanel(
                "netbox_dhcp_kea_plugin.StaticReservation",
                title=_("Static Reservations with this Profile"),
                filters={"profile_id": lambda ctx: ctx["object"].pk},
            ),
        ],
    )


@register_model_view(models.ReservationProfile, "list", path="", detail=False)
class ReservationProfileListView(ImportReadyExportMixin, generic.ObjectListView):
    import_form = forms.ReservationProfileImportForm
    queryset = models.ReservationProfile.objects.select_related("next_server_address")
    table = tables.ReservationProfileTable
    filterset = filtersets.ReservationProfileFilterSet
    filterset_form = forms.ReservationProfileFilterForm


@register_model_view(models.ReservationProfile, "add", detail=False)
@register_model_view(models.ReservationProfile, "edit")
class ReservationProfileEditView(generic.ObjectEditView):
    queryset = models.ReservationProfile.objects.all()
    form = forms.ReservationProfileForm


@register_model_view(models.ReservationProfile, "delete")
class ReservationProfileDeleteView(generic.ObjectDeleteView):
    queryset = models.ReservationProfile.objects.all()


@register_model_view(models.ReservationProfile, "bulk_delete", path="delete", detail=False)
class ReservationProfileBulkDeleteView(generic.BulkDeleteView):
    queryset = models.ReservationProfile.objects.all()
    filterset = filtersets.ReservationProfileFilterSet
    table = tables.ReservationProfileTable


@register_model_view(models.ReservationProfile, "bulk_import", path="import", detail=False)
class ReservationProfileImportView(generic.BulkImportView):
    queryset = models.ReservationProfile.objects.all()
    model_form = forms.ReservationProfileImportForm
