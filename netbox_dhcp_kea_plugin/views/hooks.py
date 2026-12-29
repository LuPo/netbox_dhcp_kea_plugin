"""Hook and hook group views."""

from django.db.models import Count
from django.utils.translation import gettext_lazy as _
from extras.ui.panels import CustomFieldsPanel, TagsPanel
from netbox.object_actions import DeleteObject
from netbox.ui import layout
from netbox.ui.panels import JSONPanel, ObjectsTablePanel, PluginContentPanel
from netbox.views import generic
from utilities.views import ViewTab, register_model_view

from .. import filtersets, forms, models, tables
from ..export import ImportReadyExportMixin
from ..ui import panels as ui_panels


class StandardHookActionsMixin:
    """No Delete button on a standard hook's pages: ``Hook.delete`` refuses it anyway.

    The buttons come from ``get_permitted_actions``, which a tab of child objects
    calls with the child model, so the hook is kept from ``get_object``.
    """

    def get_object(self, **kwargs):
        self.hook = super().get_object(**kwargs)
        return self.hook

    def get_permitted_actions(self, user, model=None):
        actions = super().get_permitted_actions(user, model=model)
        hook = getattr(self, "hook", None)
        if hook is not None and hook.is_standard:
            actions = [action for action in actions if action is not DeleteObject]
        return actions


# Hook Views
@register_model_view(models.Hook)
class HookView(StandardHookActionsMixin, generic.ObjectView):
    queryset = models.Hook.objects.prefetch_related("hook_groups")
    template_name = "generic/object.html"
    layout = layout.Layout(
        # Notes span both columns, as on a server's page
        layout.Row(layout.Column(ui_panels.ContextAlertsPanel("load_problems"))),
        layout.Row(
            layout.Column(ui_panels.HookPanel(), TagsPanel(), PluginContentPanel("left_page")),
            layout.Column(
                JSONPanel("parameters", title=_("Parameters")),
                CustomFieldsPanel(),
                PluginContentPanel("right_page"),
            ),
        ),
        layout.Row(
            layout.Column(
                ObjectsTablePanel(
                    "netbox_dhcp_kea_plugin.HookGroup",
                    title=_("Hook Groups"),
                    filters={"hooks": lambda ctx: ctx["object"].pk},
                ),
                PluginContentPanel("full_width_page"),
            )
        ),
    )

    def get_extra_context(self, request, instance):
        # Said here, where the parameters are set, whether or not a server loads the hook
        return {"load_problems": [problem] if (problem := instance.load_problem()) else []}


@register_model_view(models.Hook, "list", path="", detail=False)
class HookListView(ImportReadyExportMixin, generic.ObjectListView):
    import_form = forms.HookImportForm
    queryset = models.Hook.objects.annotate(hook_groups_count=Count("hook_groups"))
    table = tables.HookTable
    filterset = filtersets.HookFilterSet
    filterset_form = forms.HookFilterForm

    def export_queryset(self, queryset):
        # The standard hooks ship with the plugin; the import can't create or change them
        return queryset.filter(is_standard=False)


@register_model_view(models.Hook, "add", detail=False)
@register_model_view(models.Hook, "edit")
class HookEditView(generic.ObjectEditView):
    queryset = models.Hook.objects.all()
    form = forms.HookForm


@register_model_view(models.Hook, "delete")
class HookDeleteView(generic.ObjectDeleteView):
    queryset = models.Hook.objects.all()


@register_model_view(models.Hook, "bulk_delete", path="delete", detail=False)
class HookBulkDeleteView(generic.BulkDeleteView):
    queryset = models.Hook.objects.all()
    filterset = filtersets.HookFilterSet
    table = tables.HookTable


@register_model_view(models.Hook, "bulk_import", path="import", detail=False)
class HookImportView(generic.BulkImportView):
    queryset = models.Hook.objects.all()
    model_form = forms.HookImportForm


def get_hook_group_count(obj):
    """Get the number of hook groups for a hook."""
    return obj.hook_groups.count()


@register_model_view(models.Hook, name="hook_groups", path="hook-groups")
class HookHookGroupsView(StandardHookActionsMixin, generic.ObjectChildrenView):
    queryset = models.Hook.objects.all()
    child_model = models.HookGroup
    table = tables.HookGroupTable
    filterset = filtersets.HookGroupFilterSet
    filterset_form = forms.HookGroupFilterForm
    tab = ViewTab(
        label=_("Hook Groups"),
        badge=get_hook_group_count,
        permission="netbox_dhcp_kea_plugin.view_hook",
    )

    def get_children(self, request, parent):
        return parent.hook_groups.restrict(request.user, "view")


# HookGroup Views
@register_model_view(models.HookGroup)
class HookGroupView(generic.ObjectView):
    queryset = models.HookGroup.objects.prefetch_related("hooks", "servers", "d2_daemons")
    template_name = "generic/object.html"
    layout = layout.SimpleLayout(
        left_panels=[
            ui_panels.HookGroupPanel(),
            TagsPanel(),
        ],
        right_panels=[
            CustomFieldsPanel(),
        ],
    )


@register_model_view(models.HookGroup, "list", path="", detail=False)
class HookGroupListView(ImportReadyExportMixin, generic.ObjectListView):
    import_form = forms.HookGroupImportForm
    queryset = models.HookGroup.objects.annotate(
        hooks_count=Count("hooks", distinct=True),
        servers_count=Count("servers", distinct=True),
    )
    table = tables.HookGroupTable
    filterset = filtersets.HookGroupFilterSet
    filterset_form = forms.HookGroupFilterForm


@register_model_view(models.HookGroup, "add", detail=False)
@register_model_view(models.HookGroup, "edit")
class HookGroupEditView(generic.ObjectEditView):
    queryset = models.HookGroup.objects.all()
    form = forms.HookGroupForm


@register_model_view(models.HookGroup, "delete")
class HookGroupDeleteView(generic.ObjectDeleteView):
    queryset = models.HookGroup.objects.all()


@register_model_view(models.HookGroup, "bulk_delete", path="delete", detail=False)
class HookGroupBulkDeleteView(generic.BulkDeleteView):
    queryset = models.HookGroup.objects.all()
    filterset = filtersets.HookGroupFilterSet
    table = tables.HookGroupTable


@register_model_view(models.HookGroup, "bulk_import", path="import", detail=False)
class HookGroupImportView(generic.BulkImportView):
    queryset = models.HookGroup.objects.all()
    model_form = forms.HookGroupImportForm


def get_hookgroup_hooks_count(obj):
    """Get the number of hooks in a hook group."""
    return obj.hooks.count()


@register_model_view(models.HookGroup, name="hooks", path="hooks")
class HookGroupHooksView(generic.ObjectChildrenView):
    queryset = models.HookGroup.objects.all()
    child_model = models.Hook
    table = tables.HookTable
    filterset = filtersets.HookFilterSet
    filterset_form = forms.HookFilterForm
    tab = ViewTab(
        label=_("Hooks"),
        badge=get_hookgroup_hooks_count,
        permission="netbox_dhcp_kea_plugin.view_hookgroup",
    )

    def get_children(self, request, parent):
        return parent.hooks.restrict(request.user, "view")


def get_hookgroup_servers_count(obj):
    """Get the number of servers in a hook group."""
    return obj.servers.count()


@register_model_view(models.HookGroup, name="servers", path="servers")
class HookGroupServersView(generic.ObjectChildrenView):
    queryset = models.HookGroup.objects.all()
    child_model = models.DHCPServer
    table = tables.DHCPServerTable
    filterset = filtersets.DHCPServerFilterSet
    filterset_form = forms.DHCPServerFilterForm
    tab = ViewTab(
        label=_("Servers"),
        badge=get_hookgroup_servers_count,
        permission="netbox_dhcp_kea_plugin.view_hookgroup",
    )

    def get_children(self, request, parent):
        return parent.servers.restrict(request.user, "view")
