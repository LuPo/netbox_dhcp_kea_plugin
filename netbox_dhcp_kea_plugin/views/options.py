"""Vendor option space, option definition and option data views."""

from django.contrib import messages
from django.db.models import Count
from django.shortcuts import redirect
from django.utils.translation import gettext_lazy as _
from extras.ui.panels import CustomFieldsPanel, TagsPanel
from netbox.object_actions import DeleteObject, EditObject
from netbox.ui import layout
from netbox.ui.actions import AddObject
from netbox.ui.panels import ObjectsTablePanel, TemplatePanel
from netbox.views import generic
from utilities.views import ViewTab, register_model_view

from .. import filtersets, forms, models, tables
from ..ui import panels as ui_panels


# VendorOptionSpace Views
@register_model_view(models.VendorOptionSpace)
class VendorOptionSpaceView(generic.ObjectView):
    queryset = models.VendorOptionSpace.objects.annotate(definitions_count=Count("option_definitions"))
    template_name = "generic/object.html"
    layout = layout.SimpleLayout(
        left_panels=[
            ui_panels.VendorOptionSpacePanel(),
            TagsPanel(),
        ],
        right_panels=[
            TemplatePanel("netbox_dhcp_kea_plugin/panels/vendor_option43.html", title=_("KEA Option 43 Configuration")),
            ui_panels.ConditionalTemplatePanel(
                "netbox_dhcp_kea_plugin/panels/vendor_vivso.html",
                condition=lambda space: space.enterprise_id,
                title=_("KEA VIVSO (Option 125) Configuration"),
            ),
            CustomFieldsPanel(),
        ],
        bottom_panels=[
            ObjectsTablePanel(
                "netbox_dhcp_kea_plugin.OptionDefinition",
                filters={"vendor_option_space_id": lambda ctx: ctx["object"].pk},
                actions=[
                    AddObject(
                        "netbox_dhcp_kea_plugin.OptionDefinition",
                        url_params={"vendor_option_space": lambda ctx: ctx["object"].pk},
                    ),
                ],
            ),
            ObjectsTablePanel(
                "netbox_dhcp_kea_plugin.OptionData",
                filters={"vendor_option_space": lambda ctx: ctx["object"].pk},
            ),
        ],
    )


@register_model_view(models.VendorOptionSpace, "list", path="", detail=False)
class VendorOptionSpaceListView(generic.ObjectListView):
    queryset = models.VendorOptionSpace.objects.annotate(definitions_count=Count("option_definitions"))
    table = tables.VendorOptionSpaceTable
    filterset = filtersets.VendorOptionSpaceFilterSet
    filterset_form = forms.VendorOptionSpaceFilterForm


@register_model_view(models.VendorOptionSpace, "add", detail=False)
@register_model_view(models.VendorOptionSpace, "edit")
class VendorOptionSpaceEditView(generic.ObjectEditView):
    queryset = models.VendorOptionSpace.objects.all()
    form = forms.VendorOptionSpaceForm


@register_model_view(models.VendorOptionSpace, "delete")
class VendorOptionSpaceDeleteView(generic.ObjectDeleteView):
    queryset = models.VendorOptionSpace.objects.all()


@register_model_view(models.VendorOptionSpace, "bulk_delete", path="delete", detail=False)
class VendorOptionSpaceBulkDeleteView(generic.BulkDeleteView):
    queryset = models.VendorOptionSpace.objects.all()
    filterset = filtersets.VendorOptionSpaceFilterSet
    table = tables.VendorOptionSpaceTable


@register_model_view(models.VendorOptionSpace, "bulk_import", path="import", detail=False)
class VendorOptionSpaceImportView(generic.BulkImportView):
    queryset = models.VendorOptionSpace.objects.all()
    model_form = forms.VendorOptionSpaceImportForm


# OptionDefinition Views
@register_model_view(models.OptionDefinition)
class OptionDefinitionView(generic.ObjectView):
    queryset = models.OptionDefinition.objects.select_related("vendor_option_space")
    # Extends generic/object.html only for the read-only badge of standard options.
    template_name = "netbox_dhcp_kea_plugin/optiondefinition.html"
    layout = layout.SimpleLayout(
        left_panels=[
            ui_panels.OptionDefinitionPanel(),
            TagsPanel(),
        ],
        right_panels=[
            ui_panels.KeaJSONPanel(
                lambda definition, _ctx: None if definition.is_standard else definition.to_kea_dict(),
                title=_("KEA Configuration"),
                intro=lambda definition: (
                    ""
                    if definition.is_standard
                    else _("This option definition generates the following KEA option-def entry:")
                ),
                empty_message=_(
                    "Standard DHCP options are built into KEA and need no option-def entry. Use this option "
                    "directly in option-data by name or code."
                ),
                element_id="optiondefinition-kea",
            ),
            CustomFieldsPanel(),
        ],
        bottom_panels=[
            ObjectsTablePanel(
                "netbox_dhcp_kea_plugin.OptionData",
                title=_("Option Data Using This Definition"),
                filters={"definition": lambda ctx: ctx["object"].pk},
            ),
        ],
    )

    def get_permitted_actions(self, user, model=None):
        # No Edit or Delete on a standard option: its edit and delete views refuse it anyway.
        # ObjectView passes the definition being viewed as the model.
        actions = super().get_permitted_actions(user, model=model)
        if isinstance(model, models.OptionDefinition) and model.is_standard:
            actions = [action for action in actions if action not in (EditObject, DeleteObject)]
        return actions


@register_model_view(models.OptionDefinition, "list", path="", detail=False)
class OptionDefinitionListView(generic.ObjectListView):
    queryset = models.OptionDefinition.objects.select_related("vendor_option_space")
    table = tables.OptionDefinitionTable
    filterset = filtersets.OptionDefinitionFilterSet
    filterset_form = forms.OptionDefinitionFilterForm
    template_name = "netbox_dhcp_kea_plugin/optiondefinition_list.html"

    def get_table(self, data, request, bulk_actions=True):
        # Use export table (without is_standard) for exports
        if request.GET.get("export"):
            table = tables.OptionDefinitionExportTable(data, user=request.user)
            return table
        return super().get_table(data, request, bulk_actions)


@register_model_view(models.OptionDefinition, "add", detail=False)
@register_model_view(models.OptionDefinition, "edit")
class OptionDefinitionEditView(generic.ObjectEditView):
    queryset = models.OptionDefinition.objects.filter(is_standard=False)
    form = forms.OptionDefinitionForm

    def dispatch(self, request, *args, **kwargs):
        # Check if trying to edit a standard option
        if "pk" in kwargs:
            try:
                obj = models.OptionDefinition.objects.get(pk=kwargs["pk"])
                if obj.is_standard:
                    messages.error(request, "Standard DHCP options cannot be modified.")
                    return redirect(obj.get_absolute_url())
            except models.OptionDefinition.DoesNotExist:
                pass
        return super().dispatch(request, *args, **kwargs)


@register_model_view(models.OptionDefinition, "delete")
class OptionDefinitionDeleteView(generic.ObjectDeleteView):
    queryset = models.OptionDefinition.objects.filter(is_standard=False)

    def dispatch(self, request, *args, **kwargs):
        # Check if trying to delete a standard option
        if "pk" in kwargs:
            try:
                obj = models.OptionDefinition.objects.get(pk=kwargs["pk"])
                if obj.is_standard:
                    messages.error(request, "Standard DHCP options cannot be deleted.")
                    return redirect(obj.get_absolute_url())
            except models.OptionDefinition.DoesNotExist:
                pass
        return super().dispatch(request, *args, **kwargs)


@register_model_view(models.OptionDefinition, "bulk_delete", path="delete", detail=False)
class OptionDefinitionBulkDeleteView(generic.BulkDeleteView):
    queryset = models.OptionDefinition.objects.filter(is_standard=False)
    filterset = filtersets.OptionDefinitionFilterSet
    table = tables.OptionDefinitionTable


@register_model_view(models.OptionDefinition, "bulk_import", path="import", detail=False)
class OptionDefinitionImportView(generic.BulkImportView):
    queryset = models.OptionDefinition.objects.all()
    model_form = forms.OptionDefinitionImportForm


# OptionData Views
def _option_data_intro(option):
    if option.delivery_type == "option43":
        return _("Delivered via Option 43 (Vendor-Encapsulated-Options) in this KEA option-data entry:")
    if option.delivery_type == "vivso":
        return _("Delivered via Option 125 (VIVSO) in this KEA option-data entry:")
    return _("This option data generates the following KEA option-data entry:")


@register_model_view(models.OptionData)
class OptionDataView(generic.ObjectView):
    queryset = models.OptionData.objects.select_related("definition", "vendor_option_space")
    template_name = "generic/object.html"
    layout = layout.SimpleLayout(
        left_panels=[
            ui_panels.OptionDataPanel(),
            ui_panels.OptionIPSourcesPanel(),
            TagsPanel(),
        ],
        right_panels=[
            ui_panels.KeaJSONPanel(
                lambda option, _ctx: option.to_kea_dict(),
                title=_("KEA Configuration"),
                intro=_option_data_intro,
                element_id="optiondata-kea",
            ),
            CustomFieldsPanel(),
        ],
    )


@register_model_view(models.OptionData, "list", path="", detail=False)
class OptionDataListView(generic.ObjectListView):
    queryset = models.OptionData.objects.select_related("definition", "vendor_option_space")
    table = tables.OptionDataTable
    filterset = filtersets.OptionDataFilterSet
    filterset_form = forms.OptionDataFilterForm

    def get_table(self, data, request, bulk_actions=True):
        # Use export table (with consistent naming) for exports
        if request.GET.get("export"):
            table = tables.OptionDataExportTable(data, user=request.user)
            return table
        return super().get_table(data, request, bulk_actions)


@register_model_view(models.OptionData, "add", detail=False)
@register_model_view(models.OptionData, "edit")
class OptionDataEditView(generic.ObjectEditView):
    queryset = models.OptionData.objects.all()
    form = forms.OptionDataForm


@register_model_view(models.OptionData, "delete")
class OptionDataDeleteView(generic.ObjectDeleteView):
    queryset = models.OptionData.objects.all()


@register_model_view(models.OptionData, "bulk_delete", path="delete", detail=False)
class OptionDataBulkDeleteView(generic.BulkDeleteView):
    queryset = models.OptionData.objects.all()
    filterset = filtersets.OptionDataFilterSet
    table = tables.OptionDataTable


@register_model_view(models.OptionData, "bulk_import", path="import", detail=False)
class OptionDataImportView(generic.BulkImportView):
    queryset = models.OptionData.objects.all()
    model_form = forms.OptionDataImportForm


@register_model_view(models.OptionData, name="client_classes", path="client-classes")
class OptionDataClientClassesView(generic.ObjectChildrenView):
    queryset = models.OptionData.objects.all()
    child_model = models.ClientClass
    table = tables.ClientClassTable
    filterset = filtersets.ClientClassFilterSet
    filterset_form = forms.ClientClassFilterForm
    tab = ViewTab(
        label=_("Client Classes"),
        badge=lambda option: option.client_classes.count(),
        permission="netbox_dhcp_kea_plugin.view_optiondata",
    )

    def get_children(self, request, parent):
        return parent.client_classes.restrict(request.user, "view")
