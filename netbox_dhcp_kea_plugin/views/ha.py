"""High availability relationship views."""

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext_lazy as _
from extras.ui.panels import CustomFieldsPanel, TagsPanel
from netbox.ui import layout
from netbox.ui.actions import AddObject
from netbox.ui.panels import ContextTablePanel, PluginContentPanel
from netbox.views import generic
from utilities.views import register_model_view

from .. import filtersets, forms, models, tables
from ..export import ImportReadyExportMixin
from ..permissions import outside_permission
from ..ui import panels as ui_panels
from ..ui.attrs import hinted


# DHCPHARelationship Views
@register_model_view(models.DHCPHARelationship)
class DHCPHARelationshipView(generic.ObjectView):
    queryset = models.DHCPHARelationship.objects.prefetch_related("servers")
    template_name = "generic/object.html"
    layout = layout.Layout(
        # Notes span both columns, as on a server's page
        layout.Row(layout.Column(ui_panels.ContextAlertsPanel("kea_version_notes", level="info"))),
        layout.Row(
            layout.Column(
                ui_panels.HARelationshipPanel(),
                ui_panels.HATimingPanel(),
                ui_panels.HAProxyPanel(),
                ui_panels.HAAuthenticationPanel(),
                PluginContentPanel("left_page"),
            ),
            layout.Column(
                ui_panels.HAMultiThreadingPanel(),
                ui_panels.ConditionalPanel(ui_panels.HADDNSPanel(), ui_panels.ddns_enabled),
                ContextTablePanel(
                    "servers_table",
                    title=hinted(
                        _("HA Servers"),
                        _("To add an existing server, edit the server and set its HA Relationship field."),
                    ),
                    actions=[
                        ui_panels.ChangePrimaryAction(),
                        AddObject(
                            "netbox_dhcp_kea_plugin.DHCPServer",
                            url_params={"ha_relationship": lambda ctx: ctx["object"].pk},
                        ),
                    ],
                ),
                CustomFieldsPanel(),
                TagsPanel(),
                PluginContentPanel("right_page"),
            ),
        ),
        layout.Row(layout.Column(PluginContentPanel("full_width_page"))),
    )

    def get_extra_context(self, request, instance):
        servers_table = tables.HAMemberTable(instance.servers.restrict(request.user, "view"), orderable=False)
        servers_table.configure(request)
        return {
            "servers_table": servers_table,
            # Why the badge says Invalid; empty when the configuration is fine.
            "configuration_errors": instance.configuration_errors(),
            # During an upgrade the members run different Kea versions for a while
            "kea_version_notes": [note] if (note := instance.kea_version_note()) else [],
        }


@register_model_view(models.DHCPHARelationship, "list", path="", detail=False)
class DHCPHARelationshipListView(ImportReadyExportMixin, generic.ObjectListView):
    import_form = forms.DHCPHARelationshipImportForm
    queryset = models.DHCPHARelationship.objects.annotate(servers_count=Count("servers"))
    table = tables.DHCPHARelationshipTable
    filterset = filtersets.DHCPHARelationshipFilterSet
    filterset_form = forms.DHCPHARelationshipFilterForm


@register_model_view(models.DHCPHARelationship, "add", detail=False)
@register_model_view(models.DHCPHARelationship, "edit")
class DHCPHARelationshipEditView(generic.ObjectEditView):
    queryset = models.DHCPHARelationship.objects.all()
    form = forms.DHCPHARelationshipForm
    # Its switches draw the form again
    template_name = "netbox_dhcp_kea_plugin/object_edit_redraw.html"


@register_model_view(models.DHCPHARelationship, "change_primary", path="change-primary")
class DHCPHARelationshipChangePrimaryView(generic.ObjectEditView):
    """Hand the primary role to another member, along with everything the primary holds.

    The only way to change the primary once it holds subnets, client classes or
    global options: it cannot give up its role while it has any, and nothing can be
    assigned to a non-primary member.
    """

    queryset = models.DHCPHARelationship.objects.all()
    additional_permissions = ["netbox_dhcp_kea_plugin.change_dhcpserver"]
    template_name = "netbox_dhcp_kea_plugin/dhcpharelationship_change_primary.html"

    def _render(self, request, relationship, form):
        primary = relationship.get_primary_server()
        return render(
            request,
            self.template_name,
            {
                "object": relationship,
                "primary": primary,
                "form": form,
                "subnet_count": relationship.get_synced_subnet_count(),
                "client_class_count": relationship.get_synced_client_class_count(),
                "option_data_count": relationship.get_synced_option_data_count(),
                "button_class": "primary",
                "return_url": self.get_return_url(request, relationship),
            },
        )

    def get(self, request, pk):
        relationship = get_object_or_404(self.queryset, pk=pk)
        return self._render(request, relationship, forms.HAChangePrimaryForm(relationship=relationship))

    def post(self, request, pk):
        relationship = get_object_or_404(self.queryset, pk=pk)
        form = forms.HAChangePrimaryForm(request.POST, relationship=relationship)

        if form.is_valid():
            former_primary = relationship.get_primary_server()
            new_primary = form.cleaned_data["new_primary"]
            swapped = [server for server in (former_primary, new_primary) if server is not None]
            try:
                # additional_permissions asks for the permission, not for these two servers
                if outside_permission(request.user, "change", swapped):
                    raise ValidationError(
                        _(
                            "Changing the primary changes both servers: "
                            "your change_dhcpserver permission has to cover each."
                        )
                    )
                moved = relationship.change_primary(new_primary)
            except ValidationError as error:
                form.add_error(None, error.messages)
            else:
                if moved["boot_fields"]:
                    text = _(
                        "{new_primary} is now the primary of {relationship}. Moved from {former_primary}: "
                        "{subnets} subnet(s), {classes} client class(es), {options} option data, the boot fields, "
                        "and its lease handling and reservation modes."
                    )
                else:
                    text = _(
                        "{new_primary} is now the primary of {relationship}. Moved from {former_primary}: "
                        "{subnets} subnet(s), {classes} client class(es), {options} option data, "
                        "and its lease handling and reservation modes."
                    )
                messages.success(
                    request,
                    text.format(
                        new_primary=new_primary.name,
                        relationship=relationship.name,
                        former_primary=former_primary.name,
                        subnets=moved["prefixes"],
                        classes=moved["client_classes"],
                        options=moved["options"],
                    ),
                )
                return redirect(self.get_return_url(request, relationship))

        return self._render(request, relationship, form)


@register_model_view(models.DHCPHARelationship, "delete")
class DHCPHARelationshipDeleteView(generic.ObjectDeleteView):
    queryset = models.DHCPHARelationship.objects.all()


@register_model_view(models.DHCPHARelationship, "bulk_delete", path="delete", detail=False)
class DHCPHARelationshipBulkDeleteView(generic.BulkDeleteView):
    queryset = models.DHCPHARelationship.objects.all()
    filterset = filtersets.DHCPHARelationshipFilterSet
    table = tables.DHCPHARelationshipTable


@register_model_view(models.DHCPHARelationship, "bulk_import", path="import", detail=False)
class DHCPHARelationshipImportView(generic.BulkImportView):
    queryset = models.DHCPHARelationship.objects.all()
    model_form = forms.DHCPHARelationshipImportForm
