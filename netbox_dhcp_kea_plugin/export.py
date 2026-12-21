"""The "All Data" export: the CSV each object type's import reads.

NetBox's own "All Data" export is the list table with every column, headed by the
columns' display names, which its import refuses. Here the columns are built from
the import form instead: ``id``, then each field the import takes, in the import's
format. Importing the file as it is updates the objects to what they already are;
without the ``id`` column it creates them.
"""

import csv
import io
import json

from django import forms
from django.core.exceptions import FieldDoesNotExist
from django.http import HttpResponse
from utilities.constants import CSV_DELIMITERS

from .permissions import secret_viewable

# Import form fields that aren't data: NetBox adds them to every model form.
# id is written first, as the column NetBox's import updates by.
NOT_DATA = {"id", "_init_time", "changelog_message"}


def _related_key(field, obj):
    return str(getattr(obj, field.to_field_name or "pk"))


def format_value(field, value):
    """`value` as the import form `field` reads it."""
    if value is None:
        return ""
    if isinstance(field, forms.ModelMultipleChoiceField):
        objects = value.all() if hasattr(value, "all") else value
        return ",".join(_related_key(field, obj) for obj in objects)
    if isinstance(field, forms.ModelChoiceField):
        return _related_key(field, value)
    if isinstance(field, forms.BooleanField):
        return "true" if value else "false"
    if isinstance(field, forms.JSONField):
        return json.dumps(value)
    if isinstance(value, (list, tuple)):
        return ",".join(str(item) for item in value)
    return str(value)


def _custom_field_value(field, raw):
    """A custom field's stored value as its import field reads it; objects are stored by ID."""
    if raw is None:
        return ""
    if isinstance(field, forms.JSONField):
        return json.dumps(raw)
    if isinstance(raw, bool):
        return "true" if raw else "false"
    if isinstance(raw, (list, tuple)):
        return ",".join(str(item) for item in raw)
    return str(raw)


class ImportExport:
    """The export columns of an import form, and each object's row.

    An import form can shape its export with:

    - ``export_exclude``: columns not to write, such as another name for a column that is written;
    - ``export_<column>(obj)``: the value of a column the model doesn't hold, before formatting;
    - ``export_secrets``: ``{column: permission}``, a column written only for a user with the permission
      for every object of `queryset`. A blank cell for the others would empty their secret when the
      file is imported again.
    """

    def __init__(self, import_form_class, user, queryset=None):
        self.form = import_form_class()
        model = import_form_class._meta.model
        exclude = set(getattr(self.form, "export_exclude", ())) | NOT_DATA
        secrets = getattr(self.form, "export_secrets", {})
        self.columns = ["id"]
        self.fields = {}
        for name, field in self.form.fields.items():
            if name in exclude:
                continue
            if name in secrets and not self._may_write_secret(user, secrets[name], model, queryset):
                continue
            if not (name.startswith("cf_") or hasattr(self.form, f"export_{name}") or self._model_has(model, name)):
                continue
            self.columns.append(name)
            self.fields[name] = field

    @staticmethod
    def _may_write_secret(user, permission, model, queryset):
        if not user.has_perm(permission):
            return False
        if queryset is None:
            return True
        return not queryset.exclude(pk__in=secret_viewable(user, model).values("pk")).exists()

    @staticmethod
    def _model_has(model, name):
        try:
            model._meta.get_field(name)
        except FieldDoesNotExist:
            return False
        return True

    def related_names(self, model):
        """Columns to select_related and to prefetch_related when reading `model`."""
        select, prefetch = [], []
        for name in self.fields:
            if name.startswith("cf_") or hasattr(self.form, f"export_{name}"):
                continue
            model_field = model._meta.get_field(name)
            if model_field.many_to_many or model_field.one_to_many:
                prefetch.append(name)
            elif model_field.is_relation:
                select.append(name)
        return select, prefetch

    def row(self, obj):
        values = [str(obj.pk)]
        for name, field in self.fields.items():
            getter = getattr(self.form, f"export_{name}", None)
            if getter is not None:
                values.append(format_value(field, getter(obj)))
            elif name.startswith("cf_"):
                values.append(_custom_field_value(field, obj.custom_field_data.get(name[3:])))
            else:
                values.append(format_value(field, getattr(obj, name)))
        return values


def import_csv_response(import_form_class, queryset, user, delimiter=None):
    """The objects in `queryset` as a CSV file their import reads."""
    export = ImportExport(import_form_class, user, queryset)
    select, prefetch = export.related_names(queryset.model)
    # Without names, select_related() would follow every foreign key
    if select:
        queryset = queryset.select_related(*select)
    queryset = queryset.prefetch_related(*prefetch)

    output = io.StringIO()
    writer = csv.writer(output, delimiter=CSV_DELIMITERS.get(delimiter or "comma", ","), lineterminator="\n")
    writer.writerow(export.columns)
    for obj in queryset:
        writer.writerow(export.row(obj))

    filename = f"netbox_{queryset.model._meta.verbose_name_plural}.csv"
    response = HttpResponse(output.getvalue(), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


class ImportReadyExportMixin:
    """A list view whose "All Data" export is the CSV its import reads.

    Set ``import_form`` to the object type's import form. "Current View" stays
    NetBox's export of the table as shown.
    """

    import_form = None

    def export_queryset(self, queryset):
        """The objects "All Data" writes; a view can leave out what its import refuses."""
        return queryset

    def get(self, request):
        # "All Data" sends ?export with no value; "Current View" sends export=table
        if request.GET.get("export", None) == "" and self.import_form is not None:
            queryset = self.queryset
            if self.filterset:
                queryset = self.filterset(request.GET, queryset, request=request).qs
            delimiter = request.user.config.get("csv_delimiter") if request.user.is_authenticated else None
            return import_csv_response(self.import_form, self.export_queryset(queryset), request.user, delimiter)
        return super().get(request)
