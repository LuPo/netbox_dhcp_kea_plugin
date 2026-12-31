"""Subnet, subnet pool and static reservation views."""

from django.contrib import messages
from django.db.models import Count
from django.utils.translation import gettext_lazy as _
from django.utils.translation import ngettext
from extras.ui.panels import CustomFieldsPanel, TagsPanel
from netbox.ui import layout
from netbox.ui.panels import ObjectsTablePanel, TemplatePanel
from netbox.views import generic
from utilities.views import ViewTab, register_model_view

from .. import filtersets, forms, models, tables
from ..export import ImportReadyExportMixin
from ..models import SubnetPool
from ..models.subnets import load_reservation_addresses, load_reservation_profiles
from ..ui import panels as ui_panels


# Subnet Views
@register_model_view(models.Subnet)
class SubnetView(generic.ObjectView):
    queryset = models.Subnet.objects.select_related(
        "prefix", "server", "client_class", "next_server_address"
    ).prefetch_related("option_data", "evaluate_additional_classes")
    template_name = "generic/object.html"
    layout = layout.SimpleLayout(
        left_panels=[
            ui_panels.SubnetPanel(),
            ui_panels.SubnetReservationModePanel(),
            ui_panels.SubnetClientClassesPanel(),
            ui_panels.RedundantEvaluationClassesPanel(),
            TagsPanel(),
        ],
        right_panels=[
            ui_panels.KeaJSONPanel(
                lambda subnet, _ctx: subnet.to_kea_dict(),
                title=_("KEA Subnet Configuration"),
                element_id="subnet-kea",
            ),
            CustomFieldsPanel(),
        ],
        bottom_panels=[
            ObjectsTablePanel(
                "netbox_dhcp_kea_plugin.OptionData",
                filters={"subnet_id": lambda ctx: ctx["object"].pk},
            ),
        ],
    )


@register_model_view(models.Subnet, "list", path="", detail=False)
class SubnetListView(ImportReadyExportMixin, generic.ObjectListView):
    import_form = forms.SubnetImportForm
    queryset = models.Subnet.objects.select_related("prefix", "server", "next_server_address").annotate(
        pool_count=Count("subnet_pools"),
    )
    table = tables.SubnetTable
    filterset = filtersets.SubnetFilterSet
    filterset_form = forms.SubnetFilterForm


@register_model_view(models.Subnet, "add", detail=False)
@register_model_view(models.Subnet, "edit")
class SubnetEditView(generic.ObjectEditView):
    queryset = models.Subnet.objects.all()
    form = forms.SubnetForm

    def post(self, request, *args, **kwargs):
        """Handle form submission with HA redirect notification."""
        response = super().post(request, *args, **kwargs)

        # Check if the form was valid and if server was redirected
        form = getattr(self, "_form", None)
        if form is None:
            # Try to get the form from the response context
            obj = self.get_object() if kwargs.get("pk") else None
            form = self.form(request.POST, instance=obj)
            if form.is_valid():
                form = form

        if hasattr(form, "_redirected_to_primary") and form._redirected_to_primary:
            original_name = getattr(form, "_original_server_name", "the selected server")
            primary_name = form.cleaned_data.get("server")
            if primary_name:
                messages.info(
                    request,
                    f"Note: '{original_name}' is not the primary in its HA relationship. "
                    f"The prefix has been assigned to the primary server '{primary_name.name}' instead. "
                    f"All HA peers will automatically serve this prefix.",
                )

        return response


@register_model_view(models.Subnet, "delete")
class SubnetDeleteView(generic.ObjectDeleteView):
    queryset = models.Subnet.objects.all()


@register_model_view(models.Subnet, "bulk_delete", path="delete", detail=False)
class SubnetBulkDeleteView(generic.BulkDeleteView):
    queryset = models.Subnet.objects.all()
    filterset = filtersets.SubnetFilterSet
    table = tables.SubnetTable


@register_model_view(models.Subnet, "bulk_import", path="import", detail=False)
class SubnetImportView(generic.BulkImportView):
    queryset = models.Subnet.objects.all()
    model_form = forms.SubnetImportForm


def get_reservation_count(obj):
    """The number of DHCP reservations for a Subnet, counted without deriving them: every page shows it."""
    return obj.reservation_count()


def get_pool_count(obj):
    """Calculate the number of configured SubnetPools for a Subnet."""
    return obj.subnet_pools.count()


@register_model_view(models.Subnet, name="pools", path="pools")
class SubnetPoolsView(generic.ObjectView):
    """The prefix's child IP ranges as pools, each with its optional pool settings."""

    queryset = models.Subnet.objects.select_related("prefix")
    template_name = "generic/object.html"
    tab = ViewTab(
        label=_("Pools"),
        badge=get_pool_count,
        permission="netbox_dhcp_kea_plugin.view_subnetpool",
    )
    layout = layout.Layout(
        layout.Row(layout.Column(TemplatePanel("netbox_dhcp_kea_plugin/panels/subnet_pools.html"))),
    )

    def get_extra_context(self, request, instance):
        subnet = instance
        # The pools and the table of ranges are built from the same IP ranges
        ip_ranges = subnet.pool_ip_ranges()
        pools = subnet.get_pools(ip_ranges=ip_ranges)

        # The IP ranges with the SubnetPool that configures each, as the template lists them
        entries = subnet.range_pool_entries(ip_ranges)
        pool_data = []
        for entry in entries:
            subnet_pool = entry.subnet_pool
            pool_data.append(
                {
                    "ip_range": entry.ip_range,
                    "pool_range": entry.pool_range,
                    "subnet_pool": subnet_pool,
                    "client_class": subnet_pool.client_class if subnet_pool else None,
                    "additional_classes": list(subnet_pool.evaluate_additional_classes.all()) if subnet_pool else [],
                    "option_data": list(subnet_pool.option_data.all()) if subnet_pool else [],
                }
            )

        # Also include computed pools (from available IPs) that don't have IP ranges
        has_ip_ranges = bool(ip_ranges)

        return {
            "pool_data": pool_data,
            "pools": pools,
            "has_ip_ranges": has_ip_ranges,
            "pool_config_count": sum(1 for entry in entries if entry.configured),
        }


@register_model_view(models.Subnet, name="reservations", path="reservations")
class SubnetReservationsView(generic.ObjectView):
    """Reservations derived from devices and VMs, plus static ones, and their KEA entries."""

    queryset = models.Subnet.objects.select_related("prefix")
    template_name = "generic/object.html"
    tab = ViewTab(
        label=_("Reservations"),
        badge=get_reservation_count,
        permission="netbox_dhcp_kea_plugin.view_subnet",
    )
    layout = layout.Layout(
        layout.Row(layout.Column(ui_panels.ContextAlertsPanel("skipped_notes"))),
        layout.Row(
            layout.Column(
                TemplatePanel("netbox_dhcp_kea_plugin/panels/subnet_reservations.html", title=_("DHCP Reservations")),
                width=8,
            ),
            layout.Column(
                ui_panels.KeaJSONPanel(
                    lambda _subnet, ctx: ctx["kea_reservations"],
                    title=_("KEA Reservations Configuration"),
                    element_id="subnet-reservations-kea",
                ),
                width=4,
            ),
        ),
    )

    def get_extra_context(self, request, instance):
        # The list and its KEA entries are derived from the same addresses, hosts and profiles
        load_reservation_addresses([instance])
        load_reservation_profiles([instance])
        reservations = instance.get_reservations()
        skipped = sum(1 for _kea, meta in reservations if not meta["has_hw_address"])
        return {
            "reservations": reservations,
            "reservation_count": len(reservations),
            "skipped_notes": [self.skipped_note(skipped)] if skipped else [],
            "kea_reservations": instance.get_kea_reservations(),
        }

    @staticmethod
    def skipped_note(count):
        return ngettext(
            "%(count)d reservation, highlighted in yellow, has no MAC address and is left out of the KEA "
            "configuration. To include it, assign a MAC address to its "
            "interface in NetBox.",
            "%(count)d reservations, highlighted in yellow, have no MAC address and are left out of the KEA "
            "configuration. To include them, assign a MAC address to their "
            "interfaces in NetBox.",
            count,
        ) % {"count": count}


# SubnetPool Views
@register_model_view(models.SubnetPool)
class SubnetPoolView(generic.ObjectView):
    queryset = SubnetPool.objects.select_related(
        "subnet__prefix", "ip_range", "client_class", "ddns_policy"
    ).prefetch_related("evaluate_additional_classes", "option_data")
    template_name = "generic/object.html"
    layout = layout.SimpleLayout(
        left_panels=[
            ui_panels.SubnetPoolPanel(),
            ui_panels.RedundantEvaluationClassesPanel(),
            TagsPanel(),
        ],
        right_panels=[
            ui_panels.KeaJSONPanel(
                lambda pool, _ctx: pool.to_kea_dict(),
                title=_("KEA Pool Configuration"),
                element_id="subnetpool-kea",
            ),
            CustomFieldsPanel(),
        ],
        bottom_panels=[
            ObjectsTablePanel(
                "netbox_dhcp_kea_plugin.OptionData",
                title=_("Pool Option Data"),
                filters={"pool_id": lambda ctx: ctx["object"].pk},
            ),
        ],
    )


@register_model_view(models.SubnetPool, "list", path="", detail=False)
class SubnetPoolListView(ImportReadyExportMixin, generic.ObjectListView):
    import_form = forms.SubnetPoolImportForm
    queryset = SubnetPool.objects.select_related("subnet__prefix", "ip_range", "client_class")
    table = tables.SubnetPoolTable
    filterset = filtersets.SubnetPoolFilterSet
    filterset_form = forms.SubnetPoolFilterForm


@register_model_view(models.SubnetPool, "add", detail=False)
@register_model_view(models.SubnetPool, "edit")
class SubnetPoolEditView(generic.ObjectEditView):
    queryset = SubnetPool.objects.all()
    form = forms.SubnetPoolForm


@register_model_view(models.SubnetPool, "delete")
class SubnetPoolDeleteView(generic.ObjectDeleteView):
    queryset = SubnetPool.objects.all()


@register_model_view(models.SubnetPool, "bulk_delete", path="delete", detail=False)
class SubnetPoolBulkDeleteView(generic.BulkDeleteView):
    queryset = SubnetPool.objects.all()
    filterset = filtersets.SubnetPoolFilterSet
    table = tables.SubnetPoolTable


@register_model_view(models.SubnetPool, "bulk_import", path="import", detail=False)
class SubnetPoolImportView(generic.BulkImportView):
    queryset = SubnetPool.objects.all()
    model_form = forms.SubnetPoolImportForm


# --- Static Reservation Views ---


@register_model_view(models.StaticReservation)
class StaticReservationView(generic.ObjectView):
    queryset = models.StaticReservation.objects.select_related("subnet__prefix", "ip_address", "mac_address")
    template_name = "generic/object.html"
    layout = layout.SimpleLayout(
        left_panels=[
            ui_panels.StaticReservationPanel(),
            TagsPanel(),
        ],
        right_panels=[
            ui_panels.StaticReservationSourcePanel(),
            ui_panels.KeaJSONPanel(
                lambda reservation, _ctx: reservation.kea_reservation(),
                title=_("Kea Reservation"),
                element_id="staticreservation-kea",
            ),
            CustomFieldsPanel(),
        ],
    )


@register_model_view(models.StaticReservation, "list", path="", detail=False)
class StaticReservationListView(ImportReadyExportMixin, generic.ObjectListView):
    import_form = forms.StaticReservationImportForm
    queryset = models.StaticReservation.objects.select_related("subnet__prefix", "ip_address", "mac_address")
    table = tables.StaticReservationTable
    filterset = filtersets.StaticReservationFilterSet
    filterset_form = forms.StaticReservationFilterForm


@register_model_view(models.StaticReservation, "add", detail=False)
@register_model_view(models.StaticReservation, "edit")
class StaticReservationEditView(generic.ObjectEditView):
    queryset = models.StaticReservation.objects.all()
    form = forms.StaticReservationForm


@register_model_view(models.StaticReservation, "delete")
class StaticReservationDeleteView(generic.ObjectDeleteView):
    queryset = models.StaticReservation.objects.all()


@register_model_view(models.StaticReservation, "bulk_delete", path="delete", detail=False)
class StaticReservationBulkDeleteView(generic.BulkDeleteView):
    queryset = models.StaticReservation.objects.select_related("subnet__prefix", "ip_address", "mac_address")
    filterset = filtersets.StaticReservationFilterSet
    table = tables.StaticReservationTable


@register_model_view(models.StaticReservation, "bulk_import", path="import", detail=False)
class StaticReservationImportView(generic.BulkImportView):
    queryset = models.StaticReservation.objects.all()
    model_form = forms.StaticReservationImportForm
