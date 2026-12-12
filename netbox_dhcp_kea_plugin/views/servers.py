"""DHCP server views."""

import json

from django.contrib import messages
from django.http import Http404
from django.utils.translation import gettext_lazy as _
from extras.ui.panels import CustomFieldsPanel, TagsPanel
from netbox.ui import layout
from netbox.ui.panels import PluginContentPanel, TemplatePanel
from netbox.views import generic
from utilities.views import ViewTab, register_model_view

from .. import filtersets, forms, models, tables
from ..export import ImportReadyExportMixin
from ..ui import panels as ui_panels
from .ddns import _d2_config_context


def _ddns_enabled(_instance=None):
    from netbox.plugins.utils import get_plugin_config

    return bool(get_plugin_config("netbox_dhcp_kea_plugin", "enable_ddns"))


def _is_primary(server):
    return server.is_ha_primary()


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
    queryset = models.DHCPServer.objects.all()
    # Extends generic/object.html only to add the HA standby badge.
    template_name = "netbox_dhcp_kea_plugin/dhcpserver.html"
    layout = layout.Layout(
        layout.Row(layout.Column(ui_panels.ContextAlertsPanel("pki_identity_advisories"))),
        layout.Row(
            layout.Column(
                ui_panels.DHCPServerPanel(),
                ui_panels.DHCPServerProxyPanel(),
                TagsPanel(),
                PluginContentPanel("left_page"),
            ),
            layout.Column(
                # Client-class problems and the HA standby note; each card shows only when it applies.
                TemplatePanel("netbox_dhcp_kea_plugin/panels/server_class_warnings.html"),
                TemplatePanel("netbox_dhcp_kea_plugin/panels/server_summary.html", title=_("Configuration Summary")),
                ui_panels.DHCPServerReservationDefaultsPanel(),
                # A standby takes its subnets, classes and options from the primary.
                ui_panels.ConditionalPanel(ui_panels.DHCPServerLeasePanel(), _is_primary),
                ui_panels.ConditionalPanel(
                    ui_panels.DHCPServerDDNSPanel(),
                    lambda server: ui_panels.ddns_enabled() and server.is_ha_primary(),
                ),
                CustomFieldsPanel(),
                PluginContentPanel("right_page"),
            ),
        ),
        layout.Row(layout.Column(PluginContentPanel("full_width_page"))),
    )

    def get_extra_context(self, request, instance):
        from netbox.plugins.utils import get_plugin_config

        # Get configuration summary counts
        kea_config = instance.to_kea_dict()
        dhcp4 = kea_config.get("Dhcp4", {})

        # Check for unused only_in_additional_list classes
        unused_classes = instance.get_unused_only_in_additional_list_classes()

        # Check for unconditional classes (empty test) that are globally evaluated
        unconditional_global_classes = instance.client_classes.filter(test_expression="", only_in_additional_list=False)

        # Check for unreachable subnet restrictions (only-in-additional-list class
        # used as subnet client-class — no higher scope can trigger evaluation)
        unreachable_subnets = instance.get_unreachable_subnet_restrictions()

        # Check for unreachable pool restrictions (only-in-additional-list class
        # used as pool client-class without being in the parent subnet's
        # evaluate-additional-classes)
        unreachable_pools = instance.get_unreachable_pool_restrictions()

        return {
            "subnet_count": len(dhcp4.get("subnet4", [])),
            "client_class_count": len(dhcp4.get("client-classes", [])),
            "global_option_count": len(dhcp4.get("option-data", [])),
            "option_def_count": len(dhcp4.get("option-def", [])),
            "hook_count": len(dhcp4.get("hooks-libraries", [])),
            "unused_only_in_additional_list_classes": unused_classes,
            "unconditional_global_classes": unconditional_global_classes,
            "unreachable_subnets": unreachable_subnets,
            "unreachable_pools": unreachable_pools,
            "enable_stork": get_plugin_config("netbox_dhcp_kea_plugin", "enable_stork"),
            "enable_ddns": get_plugin_config("netbox_dhcp_kea_plugin", "enable_ddns"),
            # Advisory only — a valid PKI name may be absent from NetBox's DNS
            # records, so this is shown rather than enforced at save time.
            "pki_identity_advisories": instance.pki_identity_advisories(),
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

    def get(self, request, *args, **kwargs):
        """Show info message when editing non-primary HA server."""

        response = super().get(request, *args, **kwargs)

        # If editing an existing non-primary HA server, inform the user
        if kwargs.get("pk"):
            obj = self.get_object()
            if obj.ha_relationship and not obj.is_ha_primary():
                primary_server = obj.ha_relationship.servers.filter(ha_role="primary").first()
                if primary_server:
                    messages.info(
                        request,
                        f"Note: '{obj.name}' is a {obj.get_ha_role_display()} server in HA. "
                        f"Option data and client classes are managed on the primary server '{primary_server.name}' "
                        f"and automatically shared with all HA peers.",
                    )

        return response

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
                primary_server = form.instance.ha_relationship.servers.filter(ha_role="primary").first()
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
        visible=lambda obj: obj.is_ha_primary(),
        permission="netbox_dhcp_kea_plugin.view_dhcpserver",
    )

    def get_children(self, request, parent):
        return parent.subnet_items.restrict(request.user, "view").select_related("prefix", "server")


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
        visible=_is_primary,
        permission="netbox_dhcp_kea_plugin.view_dhcpserver",
    )

    def get_children(self, request, parent):
        return parent.option_data.restrict(request.user, "view").select_related("definition", "vendor_option_space")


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
        visible=_is_primary,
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
        layout.Row(
            layout.Column(
                ui_panels.KeaJSONPanel(
                    lambda _server, ctx: ctx["kea_config"],
                    title=_("kea-dhcp4.conf"),
                    element_id="kea-config",
                    title_icons=ui_panels.dhcp4_config_title_icons,
                    # Open: the outer object and Dhcp4; its sections (subnet4, client-classes...) start folded
                    open_depth=2,
                    actions=[ui_panels.ExportAction("kea-config")],
                ),
            ),
        ),
    )

    def get_extra_context(self, request, instance):
        # Reading the config must not reveal the HA password the relationship page withholds.
        redacted = instance.contains_secrets() and not request.user.has_perm(
            "netbox_dhcp_kea_plugin.view_secret_dhcpharelationship"
        )
        return {
            "kea_config": instance.to_kea_dict(redact_secrets=redacted),
            "secrets_redacted": redacted,
            "requires_secret_substitution": instance.requires_secret_substitution(),
        }

    def get(self, request, **kwargs):
        if request.GET.get("export") == "kea-config":
            from django.core.exceptions import PermissionDenied
            from django.http import HttpResponse

            server = self.get_object(**kwargs)
            # A download is for deploying, so it is refused rather than redacted.
            if server.contains_secrets() and not request.user.has_perm(
                "netbox_dhcp_kea_plugin.view_secret_dhcpharelationship"
            ):
                raise PermissionDenied("Downloading this configuration requires view_secret_dhcpharelationship.")
            response = HttpResponse(json.dumps(server.to_kea_dict(), indent=4), content_type="application/json")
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
            context.update(
                _d2_config_context(
                    request,
                    lambda redact: instance.d2_kea_dict(redact_secrets=redact, derived=derived),
                    instance.d2_contains_secrets(derived),
                    instance.d2_requires_secret_substitution(derived),
                )
            )
        return context
