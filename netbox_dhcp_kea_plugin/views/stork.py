"""Stork server and agent group views."""

from django.db.models import Count
from django.utils.translation import gettext_lazy as _
from extras.ui.panels import CustomFieldsPanel, TagsPanel
from netbox.ui import layout
from netbox.ui.panels import PluginContentPanel
from netbox.views import generic
from utilities.views import ViewTab, register_model_view

from .. import filtersets, forms, models, tables
from ..export import ImportReadyExportMixin
from ..ui import panels as ui_panels
from ..ui.attrs import hinted

# --- Stork Server Views ---


@register_model_view(models.StorkServer)
class StorkServerView(generic.ObjectView):
    queryset = models.StorkServer.objects.prefetch_related("agent_groups")
    template_name = "generic/object.html"
    layout = layout.Layout(
        # Dialling an address over TLS is unusual but not impossible, so this
        # is shown rather than enforced at save time.
        layout.Row(layout.Column(ui_panels.ContextAlertsPanel("tls_verification_warnings"))),
        layout.Row(
            layout.Column(
                ui_panels.StorkServerPanel(),
                ui_panels.StorkRESTPanel(),
                TagsPanel(),
                PluginContentPanel("left_page"),
            ),
            layout.Column(
                ui_panels.StorkDatabasePanel(),
                ui_panels.StorkIntegrationPanel(),
                CustomFieldsPanel(),
                PluginContentPanel("right_page"),
            ),
        ),
        layout.Row(layout.Column(PluginContentPanel("full_width_page"))),
    )

    def get_extra_context(self, request, instance):
        return {"tls_verification_warnings": instance.tls_verification_warnings()}


@register_model_view(models.StorkServer, "list", path="", detail=False)
class StorkServerListView(ImportReadyExportMixin, generic.ObjectListView):
    import_form = forms.StorkServerImportForm
    queryset = models.StorkServer.objects.annotate(
        agent_groups_count=Count("agent_groups", distinct=True),
    )
    table = tables.StorkServerTable
    filterset = filtersets.StorkServerFilterSet
    filterset_form = forms.StorkServerFilterForm


@register_model_view(models.StorkServer, "add", detail=False)
@register_model_view(models.StorkServer, "edit")
class StorkServerEditView(generic.ObjectEditView):
    queryset = models.StorkServer.objects.all()
    form = forms.StorkServerForm


@register_model_view(models.StorkServer, "delete")
class StorkServerDeleteView(generic.ObjectDeleteView):
    queryset = models.StorkServer.objects.all()


@register_model_view(models.StorkServer, "bulk_delete", path="delete", detail=False)
class StorkServerBulkDeleteView(generic.BulkDeleteView):
    queryset = models.StorkServer.objects.all()
    filterset = filtersets.StorkServerFilterSet
    table = tables.StorkServerTable


@register_model_view(models.StorkServer, "bulk_import", path="import", detail=False)
class StorkServerImportView(generic.BulkImportView):
    queryset = models.StorkServer.objects.all()
    model_form = forms.StorkServerImportForm


def get_storkserver_agent_groups_count(obj):
    """Get the number of agent groups for a Stork server."""
    return obj.agent_groups.count()


@register_model_view(models.StorkServer, name="agent_groups", path="agent-groups")
class StorkServerAgentGroupsView(generic.ObjectChildrenView):
    queryset = models.StorkServer.objects.all()
    child_model = models.StorkAgentGroup
    table = tables.StorkAgentGroupTable
    filterset = filtersets.StorkAgentGroupFilterSet
    filterset_form = forms.StorkAgentGroupFilterForm
    tab = ViewTab(
        label=_("Agent Groups"),
        badge=get_storkserver_agent_groups_count,
        permission="netbox_dhcp_kea_plugin.view_storkserver",
    )

    def get_children(self, request, parent):
        return parent.agent_groups.restrict(request.user, "view")


@register_model_view(models.StorkServer, name="config", path="config")
class StorkServerConfigView(generic.ObjectView):
    queryset = models.StorkServer.objects.all()
    template_name = "generic/object.html"
    tab = ViewTab(
        label=_("Configuration"),
        permission="netbox_dhcp_kea_plugin.view_storkserver",
    )
    layout = layout.Layout(
        layout.Row(
            layout.Column(
                ui_panels.KeaJSONPanel(
                    lambda server, _ctx: server.to_env_content(),
                    as_text=True,
                    title=_("stork-server.env"),
                    element_id="stork-server-env",
                    actions=[ui_panels.ExportAction("stork-server-config")],
                ),
            ),
        ),
    )

    def get(self, request, **kwargs):
        if request.GET.get("export") == "stork-server-config":
            from django.http import HttpResponse

            server = self.get_object(**kwargs)
            response = HttpResponse(server.to_env_content(), content_type="text/plain")
            response["Content-Disposition"] = f'attachment; filename="{server.name}_stork-server.env"'
            return response
        return super().get(request, **kwargs)


# --- Stork Agent Group Views ---


@register_model_view(models.StorkAgentGroup)
class StorkAgentGroupView(generic.ObjectView):
    queryset = models.StorkAgentGroup.objects.select_related("stork_server").prefetch_related("servers")
    template_name = "generic/object.html"
    layout = layout.SimpleLayout(
        left_panels=[
            ui_panels.StorkAgentGroupPanel(),
            ui_panels.StorkAgentGRPCPanel(),
            TagsPanel(),
        ],
        right_panels=[
            ui_panels.ConditionalPanel(
                ui_panels.StorkPrometheusPanel(), lambda group: group.operating_mode != "stork-only"
            ),
            CustomFieldsPanel(),
        ],
    )


@register_model_view(models.StorkAgentGroup, "list", path="", detail=False)
class StorkAgentGroupListView(ImportReadyExportMixin, generic.ObjectListView):
    import_form = forms.StorkAgentGroupImportForm
    queryset = models.StorkAgentGroup.objects.annotate(
        servers_count=Count("servers", distinct=True),
    )
    table = tables.StorkAgentGroupTable
    filterset = filtersets.StorkAgentGroupFilterSet
    filterset_form = forms.StorkAgentGroupFilterForm


@register_model_view(models.StorkAgentGroup, "add", detail=False)
@register_model_view(models.StorkAgentGroup, "edit")
class StorkAgentGroupEditView(generic.ObjectEditView):
    queryset = models.StorkAgentGroup.objects.all()
    form = forms.StorkAgentGroupForm
    # Its switches draw the form again
    template_name = "netbox_dhcp_kea_plugin/object_edit_redraw.html"


@register_model_view(models.StorkAgentGroup, "delete")
class StorkAgentGroupDeleteView(generic.ObjectDeleteView):
    queryset = models.StorkAgentGroup.objects.all()


@register_model_view(models.StorkAgentGroup, "bulk_delete", path="delete", detail=False)
class StorkAgentGroupBulkDeleteView(generic.BulkDeleteView):
    queryset = models.StorkAgentGroup.objects.all()
    filterset = filtersets.StorkAgentGroupFilterSet
    table = tables.StorkAgentGroupTable


@register_model_view(models.StorkAgentGroup, "bulk_import", path="import", detail=False)
class StorkAgentGroupImportView(generic.BulkImportView):
    queryset = models.StorkAgentGroup.objects.all()
    model_form = forms.StorkAgentGroupImportForm


def get_storkagentgroup_servers_count(obj):
    """Get the number of servers in a Stork agent group."""
    return obj.servers.count()


@register_model_view(models.StorkAgentGroup, name="servers", path="servers")
class StorkAgentGroupServersView(generic.ObjectChildrenView):
    queryset = models.StorkAgentGroup.objects.all()
    child_model = models.DHCPServer
    table = tables.DHCPServerTable
    filterset = filtersets.DHCPServerFilterSet
    filterset_form = forms.DHCPServerFilterForm
    tab = ViewTab(
        label=_("Servers"),
        badge=get_storkagentgroup_servers_count,
        permission="netbox_dhcp_kea_plugin.view_storkagentgroup",
    )

    def get_children(self, request, parent):
        return parent.servers.restrict(request.user, "view")


@register_model_view(models.StorkAgentGroup, name="config", path="config")
class StorkAgentGroupConfigView(generic.ObjectView):
    queryset = models.StorkAgentGroup.objects.all()
    template_name = "generic/object.html"
    tab = ViewTab(
        label=_("Configuration"),
        permission="netbox_dhcp_kea_plugin.view_storkagentgroup",
    )
    layout = layout.Layout(
        layout.Row(
            layout.Column(
                ui_panels.KeaJSONPanel(
                    lambda group, _ctx: group.to_env_content(),
                    as_text=True,
                    # The per-server variant is an API option, so it is a hint rather than body text.
                    title=hinted(
                        _("stork-agent.env"),
                        _("Add ?server=<id> to the config URL to replace <AGENT_HOST_IP> with that server's address."),
                    ),
                    element_id="stork-agent-env",
                ),
            ),
        ),
    )

    def get(self, request, **kwargs):
        # Download the env file for one server: ?server=<id>
        server_id = request.GET.get("server")
        if server_id:
            from django.http import HttpResponse

            agent_group = self.get_object(**kwargs)
            try:
                server = agent_group.servers.select_related("ip_address").get(pk=int(server_id))
            except (ValueError, models.DHCPServer.DoesNotExist):
                pass
            else:
                response = HttpResponse(agent_group.to_env_content(server=server), content_type="text/plain")
                response["Content-Disposition"] = f'attachment; filename="{server.name}_stork-agent.env"'
                return response
        return super().get(request, **kwargs)
