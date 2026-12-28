"""Widgets and validation shared by several forms."""

import copy

from django import forms
from django.core.exceptions import FieldDoesNotExist, ValidationError
from django.utils.safestring import mark_safe
from ipam.models import IPAddress
from utilities.forms.fields import CSVModelChoiceField, DynamicModelChoiceField
from utilities.forms.rendering import InlineFields
from utilities.forms.utils import get_field_value


class ImportModelDefaultsMixin:
    """A new object's import column with a model default may be left out or blank.

    The object then gets the model field's default:
    - A column the form would require becomes optional. List in keep_required
      the ones a row must still give.
    - A checkbox column left out reads as False in a form BooleanField, and NetBox's
      bulk import fills in only custom field defaults, so it gets the default too.

    The defaults go in before the form's clean(), which sees them like given values.
    An update keeps its stored value: NetBox drops the fields its row leaves out.
    """

    keep_required = ()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._defaulted = {}
        if self.instance.pk is not None:
            return
        for name, field in self.fields.items():
            model_field = self._model_field(name)
            if model_field is None or not model_field.has_default():
                continue
            if isinstance(field, forms.BooleanField):
                self._defaulted[name] = model_field
            elif field.required and name not in self.keep_required:
                field.required = False
                self._defaulted[name] = model_field

    def _model_field(self, name):
        try:
            return self.instance._meta.get_field(name)
        except FieldDoesNotExist:
            return None

    def _clean_fields(self):
        super()._clean_fields()
        for name, model_field in self._defaulted.items():
            if name not in self.cleaned_data:
                continue  # the field failed validation
            if isinstance(self.fields[name], forms.BooleanField):
                left_out = name not in self.data
            else:
                left_out = self.cleaned_data[name] in self.fields[name].empty_values
            if left_out:
                self.cleaned_data[name] = model_field.get_default()


def log_import_fields():
    """The severity and debug-level columns of an import, in that order, optional so a CSV can leave them out.

    A new object then gets the model's default (INFO, 0): Django skips a field
    with a default that the data doesn't mention.
    """
    from utilities.forms.fields import CSVChoiceField

    from ..models.loggers import LOG_SEVERITY_CHOICES, MAX_LOG_DEBUGLEVEL

    return (
        CSVChoiceField(
            choices=LOG_SEVERITY_CHOICES,
            required=False,
            help_text="FATAL, ERROR, WARN, INFO or DEBUG (default INFO)",
        ),
        forms.IntegerField(
            required=False,
            min_value=0,
            max_value=MAX_LOG_DEBUGLEVEL,
            help_text="0 to 99, only with DEBUG (default 0)",
        ),
    )


class NextServerFormMixin:
    """An edit form's typed next server goes once an IPAM address is chosen.

    The form is drawn again when the address changes, as NetBox's rack form is for
    its rack type. Choosing an address clears a typed next server: the two can't
    both be set, and the form no longer shows the typed one to empty.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if "next_server_address" not in self.fields:
            return
        # Mimic HTMXSelect()
        self.fields["next_server_address"].widget.attrs.update(
            {
                "hx-get": ".",
                "hx-include": "#form_fields",
                "hx-target": "#form_fields",
            }
        )
        if get_field_value(self, "next_server_address"):
            self.fields.pop("next_server", None)

    def clean(self):
        # NetBoxModelForm.clean() returns None, so read self.cleaned_data
        super().clean()
        if "next_server" not in self.fields and self.cleaned_data.get("next_server_address"):
            self.instance.next_server = None
        return self.cleaned_data


def next_server_address_field():
    """The edit form's next server from IPAM: IPv4 addresses only, as siaddr takes no other."""
    return DynamicModelChoiceField(
        queryset=IPAddress.objects.all(),
        required=False,
        query_params={"family": 4},
        label="Next server (IPAM)",
        help_text=(
            "The boot server's IPv4 address in IPAM, sent as next server (siaddr). "
            "The configuration follows the address when it changes in IPAM. Leave it empty to type an address."
        ),
    )


def next_server_address_import_field():
    """The import's next server from IPAM, by the address with its mask, as the export writes it."""
    return CSVModelChoiceField(
        queryset=IPAddress.objects.all(),
        to_field_name="address",
        required=False,
        help_text="The boot server's address in IPAM, with its mask, e.g. 192.0.2.10/24",
    )


class BootstrapCheckboxSelectMultiple(forms.CheckboxSelectMultiple):
    """
    A CheckboxSelectMultiple widget styled for Bootstrap 5.
    Renders checkboxes with proper form-check and form-check-input classes.
    """

    def __init__(self, attrs=None, disabled=False):
        super().__init__(attrs)
        self.disabled = disabled

    def render(self, name, value, attrs=None, renderer=None):
        if value is None:
            value = []
        if attrs is None:
            attrs = {}
        # Check for disabled in both widget attribute and attrs dict
        is_disabled = self.disabled or attrs.get("disabled", False)
        html = []
        for i, (option_value, option_label) in enumerate(self.choices):
            option_id = f"{attrs.get('id', name)}_{i}"
            checked = "checked" if str(option_value) in [str(v) for v in value] else ""
            disabled_attr = "disabled" if is_disabled else ""
            html.append(
                f'<div class="form-check">'
                f'<input class="form-check-input" type="checkbox" name="{name}" '
                f'value="{option_value}" id="{option_id}" {checked} {disabled_attr}>'
                f'<label class="form-check-label" for="{option_id}">{option_label}</label>'
                f"</div>"
            )
        return mark_safe("\n".join(html))


def validate_unique_option_data_space_code(option_data):
    """
    Validate that no two option data entries have the same space and code.

    Args:
        option_data: QuerySet or list of OptionData instances

    Raises:
        ValidationError: If duplicate space/code combinations are found
    """
    if not option_data:
        return

    # Track (space, code) combinations to detect duplicates
    seen = {}
    duplicates = []

    for opt in option_data:
        # Determine the effective space
        if opt.vendor_option_space:
            space = opt.vendor_option_space.name
        else:
            space = opt.option_space

        code = opt.code
        key = (space, code)

        if key in seen:
            duplicates.append(f"'{opt.distinctive_name}' and '{seen[key]}' both use space '{space}' with code {code}")
        else:
            seen[key] = opt.distinctive_name

    if duplicates:
        raise ValidationError(
            "Cannot assign multiple option data with the same space and code: " + "; ".join(duplicates)
        )


def redirect_servers_to_ha_primary(servers):
    """
    Replace non-primary HA members with their relationship's primary.

    HA members take their client classes from the primary, so that is where an assignment
    has to land. A member of a relationship with no primary is kept: with nothing to inherit
    from, the configuration generator uses the server's own classes.

    Args:
        servers: Iterable of DHCPServer instances

    Returns:
        tuple: (servers to assign, names of the servers that were replaced, names of the primaries used)
    """
    actual_servers = []
    redirected_names = []
    primary_names = []

    for server in servers:
        primary = None
        if not server.configures_itself():
            primary = server.get_ha_primary()

        target = primary or server
        if target not in actual_servers:
            actual_servers.append(target)

        if primary:
            redirected_names.append(server.name)
            if primary.name not in primary_names:
                primary_names.append(primary.name)

    return actual_servers, redirected_names, primary_names


# Credential fields that are not *this user's* login. A text field next to a
# password field reads as a login form, so browsers and password managers offer
# to fill or "suggest a strong password" for it — which is how a generated
# string once landed in the HA basic-auth *user* field and stopped a server
# from starting. autocomplete is the hint browsers honour; the data-* ones are
# for managers that apply their own heuristics on top.
_NOT_A_LOGIN = {
    "data-1p-ignore": "true",  # 1Password
    "data-lpignore": "true",  # LastPass
    "data-bwignore": "true",  # Bitwarden
    "data-form-type": "other",  # Dashlane
}


def _secret_text_input():
    return forms.TextInput(attrs={"autocomplete": "off", **_NOT_A_LOGIN})


def _secret_password_input():
    # "new-password" also stops the browser pairing a neighbouring text field
    # as the username for this one. The value is rendered so that what was
    # typed survives the form being redrawn; StoredSecretFormMixin keeps the
    # stored secret from ever being that value.
    return forms.PasswordInput(render_value=True, attrs={"autocomplete": "new-password", **_NOT_A_LOGIN})


# What an edit form shows in place of a stored secret. No secret can be typed as
# this: a TSIG secret is base64, and a value holding the character is refused.
STORED_SECRET_MASK = "\u2022" * 16


class StoredSecretFormMixin:
    """An edit form shows a mask where the object stores a secret, never the secret.

    The page source would otherwise hold the secret for any user who may change
    the object, whatever their ``view_secret`` permission. The mask left alone
    keeps the stored secret. An emptied field and a typed value do what they
    did before. The fields are the model's ``secret_fields``.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Read now: a form's clean() may empty the instance's field.
        self._stored_secrets = {}
        if self.instance.pk:
            self._stored_secrets = {name: getattr(self.instance, name) for name in self._meta.model.secret_fields}
        for name, stored in self._stored_secrets.items():
            if not stored or name not in self.fields or self.initial.get(name) != stored:
                continue
            self.initial[name] = STORED_SECRET_MASK
            field = self.fields[name]
            field.help_text = (
                f"{field.help_text} The dots stand for the stored value, which is not shown. Leave them to keep it."
            ).strip()

    def clean(self):
        super().clean()
        for name in self._meta.model.secret_fields:
            value = self.cleaned_data.get(name)
            if not value or name not in self.fields:
                continue
            if value == STORED_SECRET_MASK:
                self.cleaned_data[name] = self._stored_secrets.get(name, "")
            elif STORED_SECRET_MASK[0] in value:
                self.add_error(
                    name,
                    "Clear the field before typing a new value: this one still has dots of the stored one in it.",
                )
        return self.cleaned_data


def redraw_on_change(form, *switches, request_values):
    """Have each of `switches` draw `form` again when it changes, so that fields can come and go with it.

    `request_values` is what the view gave the form as ``initial``: on a redraw, all that is in the form.
    """
    for name in switches:
        form.fields[name].widget.attrs.update(
            {
                "hx-get": ".",
                "hx-include": "#form_fields",
                "hx-target": "#form_fields",
            }
        )
    # Drawing the form again passes every value in it, the name too. NetBox draws a hidden empty
    # field before each box, so a ticked switch arrives as ["", "on"] and an unticked one as "".
    # A request that leaves the switch out counts as unticked too, not as the stored value.
    if "name" in request_values:
        for name in switches:
            form.initial[name] = bool(request_values.get(name))


def keep_stored_when_missing(form, name):
    """Give a submitted `form` the stored value of a field its data lacks.

    A form saved right after a switch was ticked has the switch, but not the field the
    switch adds, which was not drawn yet.
    """
    if form.is_bound and form.add_prefix(name) not in form.data:
        stored = getattr(form.instance, name)
        form.data = form.data.copy()
        form.data[form.add_prefix(name)] = "" if stored is None else stored


def _shown(form, fieldsets):
    """`fieldsets` without the rows, and then the groups, that have no field in `form`."""
    shown = []
    for fieldset in fieldsets:
        rows = tuple(row for row in fieldset.items if _has_fields(form, row))
        if rows:
            fieldset = copy.copy(fieldset)
            fieldset.items = rows
            shown.append(fieldset)
    return tuple(shown)


def _has_fields(form, row):
    if isinstance(row, str):
        return row in form.fields
    if isinstance(row, InlineFields):
        return any(name in form.fields for name in row.fields)
    # NetBox's other kinds of row are not made of this form's fields alone
    return True


class ShownFieldSets:
    """A form's ``fieldsets``, without the rows and groups whose fields the form has left out.

    NetBox draws the heading of a group and the label of an inline row even when the form
    has none of their fields. Used in place of the tuple::

        fieldsets = ShownFieldSets(FieldSet(...), FieldSet(...))
    """

    def __init__(self, *fieldsets):
        self.fieldsets = fieldsets

    def __get__(self, form, form_class=None):
        # The class has them all, as it would with the tuple
        if form is None:
            return self.fieldsets
        return _shown(form, self.fieldsets)


def shown_fieldsets(build):
    """The same for fieldsets a method builds: decorate it with this instead of ``property``."""
    return property(lambda form: _shown(form, build(form)))
