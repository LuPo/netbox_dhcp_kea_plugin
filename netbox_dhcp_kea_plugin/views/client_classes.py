"""Client class views."""

from django.contrib import messages
from django.db.models import Count, Q
from django.utils.translation import gettext_lazy as _
from extras.ui.panels import CustomFieldsPanel, TagsPanel
from netbox.ui import layout
from netbox.ui.panels import ObjectsTablePanel
from netbox.views import generic
from utilities.views import ViewTab, register_model_view

from .. import filtersets, forms, models, tables
from ..export import ImportReadyExportMixin
from ..ui import panels as ui_panels


# ClientClass Views
@register_model_view(models.ClientClass)
class ClientClassView(generic.ObjectView):
    queryset = models.ClientClass.objects.select_related("next_server_address")
    template_name = "generic/object.html"
    layout = layout.SimpleLayout(
        left_panels=[
            ui_panels.ClientClassPanel(),
            TagsPanel(),
        ],
        right_panels=[
            ui_panels.ClientClassKeaPanel(),
            CustomFieldsPanel(),
        ],
        bottom_panels=[
            ObjectsTablePanel(
                "netbox_dhcp_kea_plugin.OptionData",
                filters={"client_class_id": lambda ctx: ctx["object"].pk},
            ),
            # The reservations of these profiles' hosts name the class
            ObjectsTablePanel(
                "netbox_dhcp_kea_plugin.ReservationProfile",
                filters={"client_class_id": lambda ctx: ctx["object"].pk},
            ),
        ],
    )


@register_model_view(models.ClientClass, "list", path="", detail=False)
class ClientClassListView(ImportReadyExportMixin, generic.ObjectListView):
    import_form = forms.ClientClassImportForm
    queryset = models.ClientClass.objects.select_related("next_server_address").annotate(
        option_data_count=Count("option_data")
    )
    table = tables.ClientClassTable
    filterset = filtersets.ClientClassFilterSet
    filterset_form = forms.ClientClassFilterForm


@register_model_view(models.ClientClass, "add", detail=False)
@register_model_view(models.ClientClass, "edit")
class ClientClassEditView(generic.ObjectEditView):
    queryset = models.ClientClass.objects.all()
    form = forms.ClientClassForm

    def post(self, request, *args, **kwargs):
        """Handle form submission with HA redirect notification."""

        # Store original state before save (if editing existing)
        was_enabled = False
        if kwargs.get("pk"):
            try:
                original = models.ClientClass.objects.get(pk=kwargs["pk"])
                was_enabled = original.only_in_additional_list
            except models.ClientClass.DoesNotExist:
                pass

        # Call parent to handle the form submission
        response = super().post(request, *args, **kwargs)

        # Try to get the form that was just processed
        form = getattr(self, "_form", None)

        if form is None:
            # Try to reconstruct the form to check flags
            obj = self.get_object() if kwargs.get("pk") else None
            form = self.form(request.POST, instance=obj)
            if form.is_valid():
                # Form was valid, check for redirect flags
                pass

        # Check if servers were redirected to primary - check both form AND request object
        redirected_to_primary = False
        redirected_names = []
        primary_names = []

        # Try to get flags from form first
        if form and hasattr(form, "_redirected_to_primary") and form._redirected_to_primary:
            redirected_to_primary = True
            redirected_names = getattr(form, "_redirected_server_names", [])
            primary_names = getattr(form, "_primary_server_names", [])

        # If not on form, try request object (more reliable)
        if not redirected_to_primary and hasattr(request, "_clientclass_redirected_to_primary"):
            redirected_to_primary = request._clientclass_redirected_to_primary
            redirected_names = getattr(request, "_clientclass_redirected_server_names", [])
            primary_names = getattr(request, "_clientclass_primary_server_names", [])

        if redirected_to_primary and redirected_names and primary_names:
            redirected_list = ", ".join([f"'{name}'" for name in redirected_names])
            primary_list = ", ".join([f"'{name}'" for name in primary_names])
            messages.info(
                request,
                f"Note: {redirected_list} {'is' if len(redirected_names) == 1 else 'are'} not primary in HA. "
                f"This client class has been assigned to the primary server(s) {primary_list} instead. "
                f"All HA peers will automatically use this client class.",
            )

        # The flag switched on in a saved edit, on a class nothing lists. The form
        # above is rebuilt on a new instance, so the saved class is read again.
        if kwargs.get("pk") and not was_enabled and response.status_code == 302:
            saved = models.ClientClass.objects.filter(pk=kwargs["pk"]).first()
            listed = saved and (saved.subnet_evaluations.exists() or saved.pool_evaluations.exists())
            if saved and saved.only_in_additional_list and not listed:
                messages.warning(
                    request,
                    f"'{saved.name}' now has 'Only in additional list', and no subnet or pool lists it in "
                    "Evaluate additional classes: Kea never evaluates it, so no client matches it. "
                    "List it on the subnets or pools it is for.",
                )

        return response


@register_model_view(models.ClientClass, "delete")
class ClientClassDeleteView(generic.ObjectDeleteView):
    queryset = models.ClientClass.objects.all()


@register_model_view(models.ClientClass, "bulk_delete", path="delete", detail=False)
class ClientClassBulkDeleteView(generic.BulkDeleteView):
    queryset = models.ClientClass.objects.all()
    filterset = filtersets.ClientClassFilterSet
    table = tables.ClientClassTable


@register_model_view(models.ClientClass, "bulk_import", path="import", detail=False)
class ClientClassImportView(generic.BulkImportView):
    queryset = models.ClientClass.objects.all()
    model_form = forms.ClientClassImportForm


@register_model_view(models.ClientClass, name="servers", path="servers")
class ClientClassServersView(generic.ObjectChildrenView):
    queryset = models.ClientClass.objects.all()
    child_model = models.DHCPServer
    table = tables.DHCPServerTable
    filterset = filtersets.DHCPServerFilterSet
    filterset_form = forms.DHCPServerFilterForm
    tab = ViewTab(
        label=_("DHCP Servers"),
        badge=lambda obj: obj.servers.count(),
        permission="netbox_dhcp_kea_plugin.view_clientclass",
    )

    def get_children(self, request, parent):
        return parent.servers.restrict(request.user, "view")


def _get_subnet_count_for_class(obj):
    """Count subnets where the client class is used as restricting or evaluate-additional."""
    from ..models import Subnet

    return Subnet.objects.filter(Q(client_class=obj) | Q(evaluate_additional_classes=obj)).distinct().count()


@register_model_view(models.ClientClass, name="prefixes", path="prefixes")
class ClientClassPrefixesView(generic.ObjectChildrenView):
    """Subnets that restrict to this class or evaluate it as an additional class."""

    queryset = models.ClientClass.objects.all()
    child_model = models.Subnet
    table = tables.SubnetTable
    filterset = filtersets.SubnetFilterSet
    filterset_form = forms.SubnetFilterForm
    tab = ViewTab(
        label=_("Subnets"),
        badge=lambda obj: _get_subnet_count_for_class(obj),
        visible=lambda obj: obj.only_in_additional_list,
        permission="netbox_dhcp_kea_plugin.view_clientclass",
    )

    def get_children(self, request, parent):
        return (
            models.Subnet.objects.restrict(request.user, "view")
            .filter(Q(client_class=parent) | Q(evaluate_additional_classes=parent))
            .distinct()
            .select_related("prefix", "server")
            .annotate(pool_count=Count("subnet_pools", distinct=True))
        )
