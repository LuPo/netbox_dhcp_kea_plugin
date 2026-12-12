"""DDNS views: TSIG keys, D2 daemons, DDNS domains, server overrides and policies."""

from django.db.models import Count
from django.utils.translation import gettext_lazy as _
from extras.ui.panels import CustomFieldsPanel, TagsPanel
from netbox.ui import layout
from netbox.ui.panels import ObjectsTablePanel, PluginContentPanel, TemplatePanel
from netbox.views import generic
from utilities.views import ViewTab, register_model_view

from .. import filtersets, forms, models, tables
from ..export import ImportReadyExportMixin
from ..ui import panels as ui_panels

# --- TSIGKey Views ---


@register_model_view(models.TSIGKey)
class TSIGKeyView(generic.ObjectView):
    queryset = models.TSIGKey.objects.all()
    template_name = "generic/object.html"
    layout = layout.SimpleLayout(
        left_panels=[
            ui_panels.TSIGKeyPanel(),
            TagsPanel(),
        ],
        right_panels=[
            ui_panels.TSIGSecretPanel(),
            CustomFieldsPanel(),
        ],
        bottom_panels=[
            ObjectsTablePanel(
                "netbox_dhcp_kea_plugin.DDNSDomain",
                filters={"tsig_key": lambda ctx: ctx["object"].pk},
            ),
        ],
    )


@register_model_view(models.TSIGKey, "list", path="", detail=False)
class TSIGKeyListView(ImportReadyExportMixin, generic.ObjectListView):
    import_form = forms.TSIGKeyImportForm
    queryset = models.TSIGKey.objects.all()
    table = tables.TSIGKeyTable
    filterset = filtersets.TSIGKeyFilterSet
    filterset_form = forms.TSIGKeyFilterForm


@register_model_view(models.TSIGKey, "add", detail=False)
@register_model_view(models.TSIGKey, "edit")
class TSIGKeyEditView(generic.ObjectEditView):
    queryset = models.TSIGKey.objects.all()
    form = forms.TSIGKeyForm


@register_model_view(models.TSIGKey, "delete")
class TSIGKeyDeleteView(generic.ObjectDeleteView):
    queryset = models.TSIGKey.objects.all()


@register_model_view(models.TSIGKey, "bulk_delete", path="delete", detail=False)
class TSIGKeyBulkDeleteView(generic.BulkDeleteView):
    queryset = models.TSIGKey.objects.all()
    filterset = filtersets.TSIGKeyFilterSet
    table = tables.TSIGKeyTable


@register_model_view(models.TSIGKey, "bulk_import", path="import", detail=False)
class TSIGKeyImportView(generic.BulkImportView):
    queryset = models.TSIGKey.objects.all()
    model_form = forms.TSIGKeyImportForm


# --- D2Daemon Views ---


@register_model_view(models.D2Daemon)
class D2DaemonView(generic.ObjectView):
    queryset = models.D2Daemon.objects.select_related("ip_address").prefetch_related("hook_groups")
    template_name = "generic/object.html"
    layout = layout.Layout(
        layout.Row(
            layout.Column(
                ui_panels.ErrorListPanel(
                    "configuration_errors", _("KEA would refuse to load this daemon's configuration:")
                )
            )
        ),
        layout.Row(
            layout.Column(ui_panels.D2DaemonPanel(), TagsPanel(), PluginContentPanel("left_page")),
            layout.Column(ui_panels.D2NCRPanel(), CustomFieldsPanel(), PluginContentPanel("right_page")),
        ),
        layout.Row(layout.Column(PluginContentPanel("full_width_page"))),
    )

    def get_extra_context(self, request, instance):
        # Rows saved before a check existed are never re-validated.
        return {"configuration_errors": instance.configuration_errors()}


@register_model_view(models.D2Daemon, "list", path="", detail=False)
class D2DaemonListView(ImportReadyExportMixin, generic.ObjectListView):
    import_form = forms.D2DaemonImportForm
    queryset = models.D2Daemon.objects.all()
    table = tables.D2DaemonTable
    filterset = filtersets.D2DaemonFilterSet
    filterset_form = forms.D2DaemonFilterForm


@register_model_view(models.D2Daemon, "add", detail=False)
@register_model_view(models.D2Daemon, "edit")
class D2DaemonEditView(generic.ObjectEditView):
    queryset = models.D2Daemon.objects.all()
    form = forms.D2DaemonForm


@register_model_view(models.D2Daemon, "delete")
class D2DaemonDeleteView(generic.ObjectDeleteView):
    queryset = models.D2Daemon.objects.all()


@register_model_view(models.D2Daemon, "bulk_delete", path="delete", detail=False)
class D2DaemonBulkDeleteView(generic.BulkDeleteView):
    queryset = models.D2Daemon.objects.all()
    filterset = filtersets.D2DaemonFilterSet
    table = tables.D2DaemonTable


@register_model_view(models.D2Daemon, "bulk_import", path="import", detail=False)
class D2DaemonImportView(generic.BulkImportView):
    queryset = models.D2Daemon.objects.all()
    model_form = forms.D2DaemonImportForm


def get_d2daemon_servers_count(obj):
    return obj.servers_using().count()


@register_model_view(models.D2Daemon, name="domains", path="domains")
class D2DaemonDomainsView(generic.ObjectView):
    """The domains each server using the daemon derives, and why."""

    queryset = models.D2Daemon.objects.all()
    template_name = "generic/object.html"
    tab = ViewTab(
        label=_("Servers & Domains"),
        badge=get_d2daemon_servers_count,
        permission="netbox_dhcp_kea_plugin.view_d2daemon",
    )
    layout = layout.Layout(
        layout.Row(layout.Column(TemplatePanel("netbox_dhcp_kea_plugin/panels/d2_groups.html"))),
    )

    def get_extra_context(self, request, instance):
        from ..ddns import group_by_relationship

        derived_by_server = [(server, server.derived_ddns()) for server in instance.servers_using()]
        return {"groups": group_by_relationship(derived_by_server)}


def _d2_config_context(request, render_config, contains_secrets, requires_substitution):
    """Render a D2 configuration for display, hiding secrets the user may not see.

    Viewing a configuration must not reveal what the TSIG key page itself
    withholds, so secrets NetBox holds are redacted without view_secret_tsigkey.
    """
    secrets_redacted = contains_secrets and not request.user.has_perm("netbox_dhcp_kea_plugin.view_secret_tsigkey")
    config = render_config(secrets_redacted)
    return {
        "requires_secret_substitution": requires_substitution,
        "secrets_redacted": secrets_redacted,
        "d2_config": config,
    }


@register_model_view(models.D2Daemon, name="config", path="config")
class D2DaemonConfigView(generic.ObjectView):
    queryset = models.D2Daemon.objects.all()
    template_name = "generic/object.html"
    tab = ViewTab(
        label=_("Configuration"),
        permission="netbox_dhcp_kea_plugin.view_d2daemon",
    )
    layout = layout.Layout(
        layout.Row(
            layout.Column(
                TemplatePanel("netbox_dhcp_kea_plugin/panels/d2_local_note.html"),
                ui_panels.kea_config_panel("d2-config", condition=lambda daemon, _ctx: not daemon.is_local),
            ),
        ),
    )

    def get_extra_context(self, request, instance):
        context = {"servers": instance.servers_using()}
        if not instance.is_local:
            domains, _errors = instance.derived_domains()
            context.update(
                _d2_config_context(
                    request,
                    lambda redact: instance.render(domains, redact_secrets=redact),
                    instance.contains_secrets(domains),
                    instance.requires_secret_substitution(domains),
                )
            )
        return context


# --- DDNSDomain Views ---


@register_model_view(models.DDNSDomain)
class DDNSDomainView(generic.ObjectView):
    queryset = models.DDNSDomain.objects.select_related(
        "dhcp_server", "ha_relationship", "zone", "tsig_key"
    ).prefetch_related("zone__nameservers")
    template_name = "generic/object.html"
    layout = layout.SimpleLayout(
        left_panels=[
            ui_panels.DDNSDomainPanel(),
            TagsPanel(),
        ],
        right_panels=[
            TemplatePanel("netbox_dhcp_kea_plugin/panels/ddns_dns_servers.html", title=_("DNS Servers")),
            CustomFieldsPanel(),
        ],
    )

    def get_extra_context(self, request, instance):
        # What each nameserver renders as, with the override (if any) that shapes it.
        return {"nameserver_entries": instance.nameserver_entries()}


@register_model_view(models.DDNSDomain, "list", path="", detail=False)
class DDNSDomainListView(ImportReadyExportMixin, generic.ObjectListView):
    import_form = forms.DDNSDomainImportForm
    queryset = models.DDNSDomain.objects.all()
    table = tables.DDNSDomainTable
    filterset = filtersets.DDNSDomainFilterSet
    filterset_form = forms.DDNSDomainFilterForm


@register_model_view(models.DDNSDomain, "add", detail=False)
@register_model_view(models.DDNSDomain, "edit")
class DDNSDomainEditView(generic.ObjectEditView):
    queryset = models.DDNSDomain.objects.all()
    form = forms.DDNSDomainForm


@register_model_view(models.DDNSDomain, "delete")
class DDNSDomainDeleteView(generic.ObjectDeleteView):
    queryset = models.DDNSDomain.objects.all()


@register_model_view(models.DDNSDomain, "bulk_edit", path="edit", detail=False)
class DDNSDomainBulkEditView(generic.BulkEditView):
    queryset = models.DDNSDomain.objects.all()
    filterset = filtersets.DDNSDomainFilterSet
    table = tables.DDNSDomainTable
    form = forms.DDNSDomainBulkEditForm


@register_model_view(models.DDNSDomain, "bulk_delete", path="delete", detail=False)
class DDNSDomainBulkDeleteView(generic.BulkDeleteView):
    queryset = models.DDNSDomain.objects.all()
    filterset = filtersets.DDNSDomainFilterSet
    table = tables.DDNSDomainTable


@register_model_view(models.DDNSDomain, "bulk_import", path="import", detail=False)
class DDNSDomainImportView(generic.BulkImportView):
    queryset = models.DDNSDomain.objects.all()
    model_form = forms.DDNSDomainImportForm


# --- DDNSServerOverride Views ---


@register_model_view(models.DDNSServerOverride)
class DDNSServerOverrideView(generic.ObjectView):
    queryset = models.DDNSServerOverride.objects.select_related("ddns_domain", "ddns_domain__zone", "tsig_key")
    template_name = "generic/object.html"
    layout = layout.SimpleLayout(
        left_panels=[
            ui_panels.DDNSServerOverridePanel(),
            TagsPanel(),
        ],
        right_panels=[
            CustomFieldsPanel(),
        ],
    )


@register_model_view(models.DDNSServerOverride, "list", path="", detail=False)
class DDNSServerOverrideListView(generic.ObjectListView):
    queryset = models.DDNSServerOverride.objects.select_related("ddns_domain", "tsig_key")
    table = tables.DDNSServerOverrideTable
    filterset = filtersets.DDNSServerOverrideFilterSet
    filterset_form = forms.DDNSServerOverrideFilterForm


@register_model_view(models.DDNSServerOverride, "add", detail=False)
@register_model_view(models.DDNSServerOverride, "edit")
class DDNSServerOverrideEditView(generic.ObjectEditView):
    queryset = models.DDNSServerOverride.objects.all()
    form = forms.DDNSServerOverrideForm


@register_model_view(models.DDNSServerOverride, "delete")
class DDNSServerOverrideDeleteView(generic.ObjectDeleteView):
    queryset = models.DDNSServerOverride.objects.all()


@register_model_view(models.DDNSServerOverride, "bulk_delete", path="delete", detail=False)
class DDNSServerOverrideBulkDeleteView(generic.BulkDeleteView):
    queryset = models.DDNSServerOverride.objects.all()
    filterset = filtersets.DDNSServerOverrideFilterSet
    table = tables.DDNSServerOverrideTable


# --- DDNSPolicy Views ---


@register_model_view(models.DDNSPolicy)
class DDNSPolicyView(generic.ObjectView):
    queryset = models.DDNSPolicy.objects.prefetch_related("servers", "subnets", "pools")
    template_name = "generic/object.html"
    layout = layout.SimpleLayout(
        left_panels=[
            ui_panels.DDNSPolicyPanel(),
            ui_panels.DDNSPolicyFlagsPanel(),
            TagsPanel(),
        ],
        right_panels=[
            ui_panels.DDNSPolicyHostnamePanel(),
            ui_panels.DDNSPolicyConflictPanel(),
            ui_panels.DDNSPolicyTTLPanel(),
            CustomFieldsPanel(),
        ],
    )


@register_model_view(models.DDNSPolicy, "list", path="", detail=False)
class DDNSPolicyListView(ImportReadyExportMixin, generic.ObjectListView):
    import_form = forms.DDNSPolicyImportForm
    queryset = models.DDNSPolicy.objects.annotate(
        servers_count=Count("servers", distinct=True),
        subnets_count=Count("subnets", distinct=True),
        pools_count=Count("pools", distinct=True),
    )
    table = tables.DDNSPolicyTable
    filterset = filtersets.DDNSPolicyFilterSet
    filterset_form = forms.DDNSPolicyFilterForm


@register_model_view(models.DDNSPolicy, "add", detail=False)
@register_model_view(models.DDNSPolicy, "edit")
class DDNSPolicyEditView(generic.ObjectEditView):
    queryset = models.DDNSPolicy.objects.all()
    form = forms.DDNSPolicyForm


@register_model_view(models.DDNSPolicy, "delete")
class DDNSPolicyDeleteView(generic.ObjectDeleteView):
    queryset = models.DDNSPolicy.objects.all()


@register_model_view(models.DDNSPolicy, "bulk_delete", path="delete", detail=False)
class DDNSPolicyBulkDeleteView(generic.BulkDeleteView):
    queryset = models.DDNSPolicy.objects.all()
    filterset = filtersets.DDNSPolicyFilterSet
    table = tables.DDNSPolicyTable


@register_model_view(models.DDNSPolicy, "bulk_import", path="import", detail=False)
class DDNSPolicyImportView(generic.BulkImportView):
    queryset = models.DDNSPolicy.objects.all()
    model_form = forms.DDNSPolicyImportForm


def get_ddnspolicy_servers_count(obj):
    return obj.servers.count()


def get_ddnspolicy_subnets_count(obj):
    return obj.subnets.count()


def get_ddnspolicy_pools_count(obj):
    return obj.pools.count()


@register_model_view(models.DDNSPolicy, name="servers", path="servers")
class DDNSPolicyServersView(generic.ObjectChildrenView):
    queryset = models.DDNSPolicy.objects.all()
    child_model = models.DHCPServer
    table = tables.DHCPServerTable
    filterset = filtersets.DHCPServerFilterSet
    filterset_form = forms.DHCPServerFilterForm
    tab = ViewTab(
        label=_("Servers"),
        badge=get_ddnspolicy_servers_count,
        permission="netbox_dhcp_kea_plugin.view_ddnspolicy",
    )

    def get_children(self, request, parent):
        return parent.servers.restrict(request.user, "view")


@register_model_view(models.DDNSPolicy, name="subnets", path="subnets")
class DDNSPolicySubnetsView(generic.ObjectChildrenView):
    queryset = models.DDNSPolicy.objects.all()
    child_model = models.Subnet
    table = tables.SubnetTable
    filterset = filtersets.SubnetFilterSet
    filterset_form = forms.SubnetFilterForm
    tab = ViewTab(
        label=_("Subnets"),
        badge=get_ddnspolicy_subnets_count,
        permission="netbox_dhcp_kea_plugin.view_ddnspolicy",
    )

    def get_children(self, request, parent):
        return parent.subnets.restrict(request.user, "view").select_related("prefix", "server")


@register_model_view(models.DDNSPolicy, name="pools", path="pools")
class DDNSPolicyPoolsView(generic.ObjectChildrenView):
    queryset = models.DDNSPolicy.objects.all()
    child_model = models.SubnetPool
    table = tables.SubnetPoolTable
    filterset = filtersets.SubnetPoolFilterSet
    filterset_form = forms.SubnetPoolFilterForm
    tab = ViewTab(
        label=_("Pools"),
        badge=get_ddnspolicy_pools_count,
        permission="netbox_dhcp_kea_plugin.view_ddnspolicy",
    )

    def get_children(self, request, parent):
        return parent.pools.restrict(request.user, "view").select_related("subnet", "subnet__prefix", "ip_range")
