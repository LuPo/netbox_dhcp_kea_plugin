"""DHCP server views."""

import json

from django.contrib import messages
from django.db.models import Count
from django.http import Http404
from django.utils.translation import gettext_lazy as _
from extras.ui.panels import CustomFieldsPanel, TagsPanel
from netbox.ui import layout
from netbox.ui.panels import PluginContentPanel, TemplatePanel
from netbox.views import generic
from utilities.htmx import htmx_partial
from utilities.views import ViewTab, register_model_view

from .. import filtersets, forms, models, tables
from ..export import ImportReadyExportMixin
from ..ui import panels as ui_panels


def _ddns_enabled(_instance=None):
    from netbox.plugins.utils import get_plugin_config

    return bool(get_plugin_config("netbox_dhcp_kea_plugin", "enable_ddns"))


def _configures_itself(server):
    return server.configures_itself()


# DHCPServer Views
def _pki_dns_integration_active():
    """True when PKI identities are expected to be bound to netbox_dns records."""
    from netbox.plugins.utils import get_plugin_config

    if not get_plugin_config("netbox_dhcp_kea_plugin", "enable_netbox_dns"):
        return False
    try:
        import netbox_dns  # noqa: F401
    except ImportError:
        return False
    return True


@register_model_view(models.DHCPServer)
class DHCPServerView(generic.ObjectView):
    queryset = models.DHCPServer.objects.select_related("next_server_address")
    # Extends generic/object.html only to add the HA standby badge.
    template_name = "netbox_dhcp_kea_plugin/dhcpserver.html"
    layout = layout.Layout(
        layout.Row(
            layout.Column(
                # Kea refuses the HA hook's configuration, so the member's page says why
                ui_panels.ErrorListPanel("ha_errors", _("This server's HA relationship can't work as it is:")),
                ui_panels.ContextAlertsPanel("pki_identity_advisories"),
                ui_panels.ContextAlertsPanel("unused_ddns_settings"),
                # Client-class problems and the HA standby note; each card shows only when it applies.
                TemplatePanel("netbox_dhcp_kea_plugin/panels/server_class_warnings.html"),
            )
        ),
        layout.Row(
            layout.Column(
                ui_panels.DHCPServerPanel(),
                ui_panels.DHCPServerProxyPanel(),
                TagsPanel(),
                PluginContentPanel("left_page"),
            ),
            layout.Column(
                # The values in effect: in HA the primary's, and the header says so
                ui_panels.DHCPServerReservationDefaultsPanel(),
                ui_panels.DHCPServerLeasePanel(),
                # A non-primary member holds none: it renders the primary's
                ui_panels.ConditionalPanel(ui_panels.DHCPServerBootPanel(), lambda server: server.has_boot_fields),
                ui_panels.ConditionalPanel(ui_panels.DHCPServerDDNSPanel(), ui_panels.ddns_enabled),
                ui_panels.LoggingPanel(),
                CustomFieldsPanel(),
                PluginContentPanel("right_page"),
            ),
        ),
        layout.Row(layout.Column(PluginContentPanel("full_width_page"))),
    )

    def get_extra_context(self, request, instance):
        from netbox.plugins.utils import get_plugin_config

        # Check for unused only_in_additional_list classes
        unused_classes = instance.get_unused_only_in_additional_list_classes()

        # Check for unconditional classes (empty test) that are globally evaluated
        unconditional_global_classes = instance.get_unconditional_classes()

        # Check for unreachable subnet restrictions (only-in-additional-list class
        # used as subnet client-class — no higher scope can trigger evaluation)
        unreachable_subnets = instance.get_unreachable_subnet_restrictions()

        # Check for unreachable pool restrictions (only-in-additional-list class
        # used as pool client-class without being in the parent subnet's
        # evaluate-additional-classes)
        unreachable_pools = instance.get_unreachable_pool_restrictions()

        return {
            "ha_errors": instance.ha_relationship.configuration_errors() if instance.ha_relationship_id else [],
            "unused_only_in_additional_list_classes": unused_classes,
            "unconditional_global_classes": unconditional_global_classes,
            "unreachable_subnets": unreachable_subnets,
            "unreachable_pools": unreachable_pools,
            "enable_stork": get_plugin_config("netbox_dhcp_kea_plugin", "enable_stork"),
            "enable_ddns": get_plugin_config("netbox_dhcp_kea_plugin", "enable_ddns"),
            # Advisory only — a valid PKI name may be absent from NetBox's DNS
            # records, so this is shown rather than enforced at save time.
            "pki_identity_advisories": instance.pki_identity_advisories(),
            # A D2 daemon or DDNS policy of the member's own, where its relationship sets none
            "unused_ddns_settings": instance.unused_ddns_settings() if _ddns_enabled() else [],
            # Resolved once here rather than called from the template, which
            # would re-query for every reference.
            "pki_record": instance.pki_record(),
            # Whether the DNS integration is active. Only then is an unbound
            # name worth flagging — the form binds every name it sets, so an
            # unbound one arrived some other way (API, import, or before the
            # integration was switched on). Without the integration every name
            # is unbound and the marker would be noise on every server.
            "pki_dns_integration": _pki_dns_integration_active(),
        }


@register_model_view(models.DHCPServer, "list", path="", detail=False)
class DHCPServerListView(ImportReadyExportMixin, generic.ObjectListView):
    import_form = forms.DHCPServerImportForm
    queryset = models.DHCPServer.objects.all()
    table = tables.DHCPServerTable
    filterset = filtersets.DHCPServerFilterSet
    filterset_form = forms.DHCPServerFilterForm


@register_model_view(models.DHCPServer, "add", detail=False)
@register_model_view(models.DHCPServer, "edit")
class DHCPServerEditView(generic.ObjectEditView):
    queryset = models.DHCPServer.objects.all()
    form = forms.DHCPServerForm
    # Its switches draw the form again
    template_name = "netbox_dhcp_kea_plugin/object_edit_redraw.html"

    def get(self, request, *args, **kwargs):
        """Show info message when editing non-primary HA server."""
        # Said before the page is drawn, so that it is on this page and not on the next one,
        # and not again each time a switch draws the form anew
        if kwargs.get("pk") and not htmx_partial(request):
            obj = self.get_object(**kwargs)
            if not obj.configures_itself():
                messages.info(
                    request,
                    f"Note: '{obj.name}' is a {obj.get_ha_role_display()} server in HA. "
                    f"Option data, client classes, lease handling and reservation modes are managed on the "
                    f"primary server '{obj.config_source().name}' and automatically shared with all HA peers.",
                )
            if obj.ha_relationship_id and _ddns_enabled():
                messages.info(
                    request,
                    f"The D2 daemon, DDNS updates and the DDNS policy are set on HA relationship "
                    f"'{obj.ha_relationship}', for all its members.",
                )

        return super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        """Handle form submission with HA redirect notification."""

        response = super().post(request, *args, **kwargs)

        # Check if the form was valid and if client classes were redirected
        form = getattr(self, "_form", None)
        if form is None:
            # Try to get the form from the response context
            obj = self.get_object() if kwargs.get("pk") else None
            form = self.form(request.POST, instance=obj)
            if form.is_valid():
                form = form

        if hasattr(form, "_redirected_to_primary") and form._redirected_to_primary:
            original_name = getattr(form, "_original_server_name", "the selected server")
            if form.instance and form.instance.ha_relationship:
                primary_server = form.instance.ha_relationship.get_primary_server()
                if primary_server:
                    messages.info(
                        request,
                        f"Note: '{original_name}' is not the primary in its HA relationship. "
                        f"Client classes have been assigned to the primary server '{primary_server.name}' instead. "
                        f"All HA peers will automatically use these client classes.",
                    )

        return response


@register_model_view(models.DHCPServer, "delete")
class DHCPServerDeleteView(generic.ObjectDeleteView):
    queryset = models.DHCPServer.objects.all()


@register_model_view(models.DHCPServer, "bulk_edit", path="edit", detail=False)
class DHCPServerBulkEditView(generic.BulkEditView):
    queryset = models.DHCPServer.objects.all()
    filterset = filtersets.DHCPServerFilterSet
    table = tables.DHCPServerTable
    form = forms.DHCPServerBulkEditForm


@register_model_view(models.DHCPServer, "bulk_delete", path="delete", detail=False)
class DHCPServerBulkDeleteView(generic.BulkDeleteView):
    queryset = models.DHCPServer.objects.all()
    filterset = filtersets.DHCPServerFilterSet
    table = tables.DHCPServerTable


@register_model_view(models.DHCPServer, "bulk_import", path="import", detail=False)
class DHCPServerImportView(generic.BulkImportView):
    queryset = models.DHCPServer.objects.all()
    model_form = forms.DHCPServerImportForm


@register_model_view(models.DHCPServer, name="prefixes", path="prefixes")
class DHCPServerPrefixesView(generic.ObjectChildrenView):
    queryset = models.DHCPServer.objects.all()
    child_model = models.Subnet
    table = tables.SubnetTable
    filterset = filtersets.SubnetFilterSet
    filterset_form = forms.SubnetFilterForm
    # Adds an Assign Prefix button to the standard child table page.
    template_name = "netbox_dhcp_kea_plugin/dhcpserver_subnets.html"
    tab = ViewTab(
        label=_("Subnets"),
        badge=lambda obj: obj.subnet_items.count(),
        visible=lambda obj: obj.configures_itself(),
        permission="netbox_dhcp_kea_plugin.view_dhcpserver",
    )

    def get_children(self, request, parent):
        return (
            parent.subnet_items.restrict(request.user, "view")
            .select_related("prefix", "server")
            .annotate(pool_count=Count("subnet_pools", distinct=True))
        )


@register_model_view(models.DHCPServer, name="option_data", path="option-data")
class DHCPServerOptionDataView(generic.ObjectChildrenView):
    """The server's global option data. A standby takes the primary's, so it has no tab."""

    queryset = models.DHCPServer.objects.all()
    child_model = models.OptionData
    table = tables.OptionDataTable
    filterset = filtersets.OptionDataFilterSet
    filterset_form = forms.OptionDataFilterForm
    # Adds a button to the server's edit form, where option data is assigned.
    template_name = "netbox_dhcp_kea_plugin/dhcpserver_option_data.html"
    tab = ViewTab(
        label=_("Global Option Data"),
        badge=lambda obj: obj.option_data.count(),
        visible=_configures_itself,
        permission="netbox_dhcp_kea_plugin.view_dhcpserver",
    )

    def get_children(self, request, parent):
        return models.OptionData.for_lists().filter(dhcp_servers=parent).restrict(request.user, "view")


@register_model_view(models.DHCPServer, name="client_classes", path="client-classes")
class DHCPServerClientClassesView(generic.ObjectChildrenView):
    """The client classes assigned to the server. A standby takes the primary's, so it has no tab."""

    queryset = models.DHCPServer.objects.all()
    child_model = models.ClientClass
    table = tables.ClientClassTable
    filterset = filtersets.ClientClassFilterSet
    filterset_form = forms.ClientClassFilterForm
    # Adds buttons to add a class to this server and to assign existing ones.
    template_name = "netbox_dhcp_kea_plugin/dhcpserver_client_classes.html"
    tab = ViewTab(
        label=_("Global Client Classes"),
        badge=lambda obj: obj.client_classes.count(),
        visible=_configures_itself,
        permission="netbox_dhcp_kea_plugin.view_dhcpserver",
    )

    def get_children(self, request, parent):
        return parent.client_classes.restrict(request.user, "view")


@register_model_view(models.DHCPServer, name="kea_config", path="kea-config")
class DHCPServerKeaConfigView(generic.ObjectView):
    queryset = models.DHCPServer.objects.all()
    template_name = "generic/object.html"
    tab = ViewTab(
        label=_("KEA Configuration"),
        permission="netbox_dhcp_kea_plugin.view_dhcpserver",
    )
    layout = layout.Layout(
        layout.Row(layout.Column(ui_panels.ConfigProblemsPanel())),
        layout.Row(
            layout.Column(
                ui_panels.KeaJSONPanel(
                    lambda _server, ctx: ctx["kea_config"],
                    title=_("kea-dhcp4.conf"),
                    element_id="kea-config",
                    # Open: the outer object and Dhcp4; its sections (subnet4, client-classes...) start folded
                    open_depth=2,
                    actions=[ui_panels.ExportAction("kea-config")],
                    empty_message=ui_panels.CONFIG_NOT_RENDERED,
                ),
                ui_panels.secret_files_panel(),
            ),
        ),
    )

    def get_extra_context(self, request, instance):
        # The configuration names secret files and holds no secret, so it needs no permission.
        # Found while rendering, so the tab costs no second render
        problems = []
        kea_config, _error = ui_panels.rendered_or_error(lambda: instance.to_kea_dict(problems))
        return {
            "kea_config": kea_config,
            "config_problems": problems,
            **ui_panels.secret_files_context(instance.secret_files),
        }

    def get(self, request, **kwargs):
        if request.GET.get("export") == "kea-config":
            from django.http import HttpResponse

            server = self.get_object(**kwargs)
            kea_config, error = ui_panels.rendered_or_error(server.to_kea_dict)
            if error:
                return HttpResponse(error, status=409, content_type="text/plain")
            response = HttpResponse(json.dumps(kea_config, indent=4), content_type="application/json")
            response["Content-Disposition"] = f'attachment; filename="{server.name}_kea-config.json"'
            return response
        return super().get(request, **kwargs)


@register_model_view(models.DHCPServer, name="d2config", path="d2-config")
class DHCPServerD2ConfigView(generic.ObjectView):
    """This host's derived D2 domains and its kea-dhcp-ddns configuration."""

    queryset = models.DHCPServer.objects.select_related("ha_relationship", "d2_daemon")
    template_name = "generic/object.html"
    tab = ViewTab(
        label=_("D2 Configuration"),
        visible=_ddns_enabled,
        permission="netbox_dhcp_kea_plugin.view_dhcpserver",
        weight=1600,
    )
    # What the host gets on the left, the file it becomes on the right.
    layout = layout.Layout(
        layout.Row(
            layout.Column(
                TemplatePanel("netbox_dhcp_kea_plugin/panels/server_d2_daemon.html", title=_("D2 Daemon")),
                TemplatePanel("netbox_dhcp_kea_plugin/panels/derived_domains.html", title=_("DDNS Domains")),
            ),
            layout.Column(
                TemplatePanel("netbox_dhcp_kea_plugin/panels/server_d2_note.html"),
                ui_panels.kea_config_panel("d2-config", condition=lambda _server, ctx: ctx.get("runs_local_d2")),
            ),
        ),
    )

    def get(self, request, **kwargs):
        # Routed with every server view, so refuse it here when DDNS is off.
        if not _ddns_enabled():
            raise Http404
        return super().get(request, **kwargs)

    def get_extra_context(self, request, instance):
        derived = instance.derived_ddns()
        context = {
            "daemon": instance.effective_d2_daemon,
            "runs_local_d2": instance.runs_local_d2(),
            "derived": derived,
        }
        if context["runs_local_d2"]:
            context["d2_config"], _error = ui_panels.rendered_or_error(lambda: instance.d2_kea_dict(derived=derived))
        return context
