"""Attribute types the plugin's panels need beyond NetBox's own."""

from django.utils.html import format_html
from django.utils.safestring import mark_safe
from netbox.ui import attrs

from netbox_dhcp_kea_plugin.permissions import secret_permission


def hinted(label, hint):
    """A label followed by an info icon whose tooltip explains it."""
    return format_html(
        '{}&nbsp;<i class="mdi mdi-information-outline text-primary" data-bs-toggle="tooltip" '
        'data-bs-placement="top" title="{}"></i>',
        label,
        hint,
    )


class SecondsAttr(attrs.TextAttr):
    """A duration in seconds; blank means the value is inherited from an outer scope."""

    placeholder = mark_safe('<span class="text-muted">Inherited</span>')

    def __init__(self, *args, inherited_label=None, **kwargs):
        kwargs.setdefault("format_string", "{} seconds")
        super().__init__(*args, **kwargs)
        if inherited_label is not None:
            self.placeholder = format_html('<span class="text-muted">{}</span>', inherited_label)


class JSONAttr(attrs.ObjectAttribute):
    """A JSON value shown pretty-printed, e.g. user-context."""

    template_name = "netbox_dhcp_kea_plugin/attrs/json.html"

    def render(self, obj, context):
        value = self.get_value(obj)
        if value in (None, "", {}, []):
            return self.placeholder
        return super().render(obj, context)


class InheritedBooleanAttr(attrs.ObjectAttribute):
    """A nullable boolean; None inherits, so the effective value is shown beside it."""

    template_name = "netbox_dhcp_kea_plugin/attrs/inherited_boolean.html"

    def __init__(self, accessor, effective_accessor, **kwargs):
        super().__init__(accessor, **kwargs)
        self.effective_accessor = effective_accessor

    def render(self, obj, context):
        from django.template.loader import render_to_string
        from utilities.data import resolve_attr_path

        return render_to_string(
            self.template_name,
            {"value": self.get_value(obj), "effective": resolve_attr_path(obj, self.effective_accessor)},
        )


class ValidityAttr(attrs.ObjectAttribute):
    """Valid/Invalid from the object's ``configuration_errors()``, with the reasons as a tooltip."""

    template_name = "netbox_dhcp_kea_plugin/attrs/validity.html"

    def __init__(self, label=None):
        super().__init__("configuration_errors", label=label)

    def render(self, obj, context):
        from django.template.loader import render_to_string

        return render_to_string(self.template_name, {"errors": obj.configuration_errors()})


class SecretSetAttr(attrs.ObjectAttribute):
    """Whether a secret is set, never the secret itself."""

    template_name = "netbox_dhcp_kea_plugin/attrs/secret_set.html"


class ViewableSecretAttr(attrs.TemplatedAttr):
    """A stored secret, shown to a user whose ``view_secret`` permission covers this object.

    The template gets ``can_view_secret``. ``perms`` alone cannot tell: it knows
    the permission, not whether its constraints match the object on the page.
    """

    def get_context(self, obj, attr, value, context):
        perms = context.get("perms")
        user = getattr(perms, "user", None)
        return {
            **super().get_context(obj, attr, value, context),
            "can_view_secret": bool(user and user.has_perm(secret_permission(type(obj)), obj)),
        }


class FromPrimaryAttr(attrs.ObjectAttribute):
    """Another attribute, read from the server that sets it for the members of an HA relationship.

    Marked on the page of a member that takes it from its primary (see DHCPServer.settings_source).
    """

    def __init__(self, attr, **kwargs):
        super().__init__(attr.accessor, **kwargs)
        self.attr = attr

    def render(self, obj, context):
        source = obj.settings_source
        value = self.attr.render(source, context)
        if source.pk == obj.pk:
            return value
        return format_html('{} <span class="badge text-bg-info float-end">from primary</span>', value)


class InheritedFromHAAttr(attrs.ObjectAttribute):
    """A value that an HA relationship may override, flagged when it does.

    Parameters:
        inherited (callable): ``inherited(obj)`` is true when the value comes from the relationship
        is_boolean (bool): render a check mark instead of a link
    """

    template_name = "netbox_dhcp_kea_plugin/attrs/inherited_from_ha.html"

    def __init__(self, accessor, inherited, is_boolean=False, **kwargs):
        super().__init__(accessor, **kwargs)
        self.inherited = inherited
        self.is_boolean = is_boolean

    def render(self, obj, context):
        from django.template.loader import render_to_string

        return render_to_string(
            self.template_name,
            {"value": self.get_value(obj), "inherited": self.inherited(obj), "is_boolean": self.is_boolean},
        )


class PKIFQDNAttr(attrs.ObjectAttribute):
    """The PKI name, linked to its DNS record; flagged when it should be bound and is not."""

    template_name = "netbox_dhcp_kea_plugin/attrs/pki_fqdn.html"

    def __init__(self, accessor, dns_integration, **kwargs):
        super().__init__(accessor, **kwargs)
        self.dns_integration = dns_integration

    def get_context(self, obj, attr, value, context):
        return {"record": obj.pki_record(), "dns_integration": self.dns_integration()}


class MethodListAttr(attrs.RelatedObjectListAttr):
    """Related objects returned by calling a method of the object, e.g. ``servers_using()``."""

    def get_value(self, obj):
        method = getattr(obj, self.accessor, None)
        return method() if callable(method) else None


class MatchingHostsAttr(attrs.ObjectAttribute):
    """How many devices or virtual machines a reservation profile matches, linked to NetBox's list of them.

    Parameters:
        model_label (str): "dcim.device" or "virtualization.virtualmachine"
        none_label: what to show for a profile that can match no host of the model
    """

    def __init__(self, model_label, none_label, **kwargs):
        super().__init__("pk", **kwargs)
        self.model_label = model_label
        self.none_label = none_label

    def render(self, obj, context):
        from django.apps import apps
        from django.urls import reverse
        from utilities.views import get_viewname

        model = apps.get_model(self.model_label)
        query = obj.host_list_query(model)
        if query is None:
            return format_html('<span class="text-muted">{}</span>', self.none_label)
        hosts = obj.matching(model)
        # An attribute gets the page's permissions, not its request
        user = getattr(context.get("perms"), "user", None)
        if user is not None:
            hosts = hosts.restrict(user, "view")
        return format_html('<a href="{}?{}">{}</a>', reverse(get_viewname(model, "list")), query, hosts.count())


class DefaultedAttr(attrs.TextAttr):
    """A value with a stated default shown when it is blank, e.g. "500 ms (KEA default)"."""

    def __init__(self, *args, default_label, **kwargs):
        super().__init__(*args, **kwargs)
        self.placeholder = format_html('<span class="text-muted">{}</span>', default_label)


class DefaultedChoiceAttr(attrs.ChoiceAttr):
    """A choice with a stated default shown when it is blank, e.g. "Iterative (KEA default)"."""

    def __init__(self, *args, default_label, **kwargs):
        super().__init__(*args, **kwargs)
        self.placeholder = format_html('<span class="text-muted">{}</span>', default_label)
