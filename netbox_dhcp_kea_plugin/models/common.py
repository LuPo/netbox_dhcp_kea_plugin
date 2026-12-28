"""Validation and helpers shared by several models."""

import re

from django.core.exceptions import ValidationError
from django.core.validators import MaxLengthValidator, RegexValidator
from django.utils.crypto import salted_hmac
from django.utils.deconstruct import deconstructible


def validate_lease_timers(renew, rebind, valid, prefix=""):
    """Check T1 < T2 < lease, which is what makes KEA emit the timer options.

    KEA sends option 59 (rebind) only when rebind-timer is below valid-lifetime,
    and option 58 (renew) only when renew-timer is below rebind-timer. It does
    not complain about values that fail those tests — it just stops sending the
    options, so a misordered set looks configured and does nothing.
    """
    errors = {}
    if renew is not None and rebind is not None and renew >= rebind:
        errors[f"{prefix}renew_timer"] = (
            f"Renew timer ({renew}) must be below the rebind timer ({rebind}); KEA only sends "
            "option 58 when it is, so otherwise the value is silently ignored."
        )
    if rebind is not None and valid is not None and rebind >= valid:
        errors[f"{prefix}rebind_timer"] = (
            f"Rebind timer ({rebind}) must be below the valid lifetime ({valid}); KEA only sends "
            "option 59 when it is, so otherwise the value is silently ignored."
        )
    if errors:
        raise ValidationError(errors)


# Kea's rule for option names and option space names: letters, digits, hyphens and
# underscores, never a hyphen or underscore first or last. Kea 3.0 and 3.2 refuse any other.
kea_name_validator = RegexValidator(
    r"\A[A-Za-z0-9](?:[A-Za-z0-9_-]*[A-Za-z0-9])?\Z",
    "Kea refuses this name: use letters, digits, hyphens and underscores, and start and end with a letter or digit.",
)

# What would end a line of a Stork env file early or change how it is read
stork_env_value_validator = RegexValidator(
    r"[\s\x00-\x1f\x7f\"'\\]",
    inverse_match=True,
    message="This goes into a Stork env file as one KEY=value line: "
    "it can't have spaces, line breaks, quotes or backslashes.",
)

# A path the reverse proxy matches a service by: segments of unreserved characters, none "." or
# "..", no slash at the end.
proxy_path_validator = RegexValidator(
    r"^(/(?!\.{1,2}(/|\Z))[A-Za-z0-9._~-]+)+\Z",
    message="Enter a path such as /control: it starts with a slash, doesn't end with one, and has only "
    "letters, digits, '-', '.', '_' and '~' in between.",
)


@deconstructible
class MaxBytesValidator(MaxLengthValidator):
    """At most so many bytes of UTF-8, which is what a DHCP packet's fixed fields count."""

    message = (
        "Kea takes at most %(limit_value)d bytes here; this has %(show_value)d. "
        "A letter outside ASCII takes two bytes or more."
    )
    code = "max_bytes"

    def clean(self, x):
        return len(x.encode())


def validate_json_object(value):
    """Kea reads a hook library's parameters as a map, and refuses the configuration otherwise."""
    if not isinstance(value, dict):
        raise ValidationError(
            f'Hook parameters must be a JSON object, such as {{"key": "value"}}, not {type(value).__name__}. '
            "Kea refuses the configuration otherwise."
        )


# Kea's own classes: a test may use member() of these, and of no class the configuration lacks
KEA_BUILTIN_CLASSES = frozenset(("ALL", "KNOWN", "UNKNOWN", "BOOTP"))
KEA_BUILTIN_CLASS_PREFIXES = ("VENDOR_CLASS_", "HA_", "AFTER_", "EXTERNAL_")

# A class a test expression refers to: member('name')
MEMBER_REFERENCE = re.compile(r"member\(\s*'([^']*)'\s*\)")


def is_kea_builtin_class(name):
    return name in KEA_BUILTIN_CLASSES or name.startswith(KEA_BUILTIN_CLASS_PREFIXES)


def validate_tsig_key_name(value):
    """What Kea's D2 refuses in a TSIG key name, which it reads as a DNS name."""
    if ":" in value:
        raise ValidationError("Kea's D2 refuses a colon in a TSIG key name.")
    labels = (value[:-1] if value.endswith(".") else value).split(".")
    if "" in labels:
        raise ValidationError(
            "A TSIG key name is a DNS name, which Kea's D2 refuses with an empty label: "
            "two dots in a row, or a dot first."
        )
    if any(len(label.encode()) > 63 for label in labels):
        raise ValidationError("A label of a DNS name has at most 63 bytes, and Kea's D2 refuses a longer one.")
    if sum(len(label.encode()) + 1 for label in labels) + 1 > 255:
        raise ValidationError("A DNS name has at most 255 bytes, and Kea's D2 refuses a longer one.")


def ddns_enabled():
    """Whether DDNS renders: with enable_ddns off a configuration carries none of it, as if nothing were set."""
    from netbox.plugins.utils import get_plugin_config

    return bool(get_plugin_config("netbox_dhcp_kea_plugin", "enable_ddns"))


def name_changed(instance, field="name"):
    """Whether a field is new or differs from what is stored, so a value saved before is not checked again."""
    if instance.pk is None:
        return True
    stored = type(instance).objects.filter(pk=instance.pk).values_list(field, flat=True).first()
    return stored != getattr(instance, field)


def secret_file_name_problem(instance, kind):
    """Why the object's name can't name its secret file, or None.

    A TSIG key, an HA relationship and a DHCP server each name a file under
    kea_secret_dir (secret_files.py). Checked only when the name is new or changes.
    """
    from netbox_dhcp_kea_plugin import secret_files

    if not instance.name or not name_changed(instance):
        return None
    try:
        own = secret_files.file_name(instance.name)
    except secret_files.SecretFileError as exc:
        return str(exc)
    for other in type(instance).objects.exclude(pk=instance.pk).values_list("name", flat=True):
        try:
            clash = secret_files.file_name(other) == own
        except secret_files.SecretFileError:
            continue
        if clash:
            return (
                f"The {kind} '{other}' has a name that gives the same secret file name, {own}, "
                "so the deployment would write both secrets to one file. Choose another name."
            )
    return None


def validate_user_context(value, field_name="user_context"):
    """KEA requires user-context to be a JSON object.

    A list or a scalar is rejected by KEA at config load, which is a bad place to
    discover it — the server refuses to start. Catch it at save time instead.
    """
    if value in (None, "", {}):
        return
    if not isinstance(value, dict):
        raise ValidationError(
            {
                field_name: (
                    f"User context must be a JSON object, not {type(value).__name__}. "
                    'KEA reads it as a map, e.g. {"limits": {"rate-limit": "3 packets per hour"}}.'
                )
            }
        )


def validate_restricting_class_not_additional(instance):
    """A subnet's or pool's restricting client class must not also be an additional class.

    NetBox's forms and serializers leave the submitted many-to-many values on the
    instance as ``_m2m_values`` before calling ``full_clean()``. Those are the classes
    the object will have once saved, so they are checked in preference to the stored
    ones; otherwise swapping a class from one field to the other in a single save
    would be refused.
    """
    if not instance.client_class_id:
        return

    submitted = getattr(instance, "_m2m_values", {}).get("evaluate_additional_classes")
    if submitted is not None:
        # Model instances from a plain field, primary keys from an add/remove field pair
        additional_ids = {getattr(value, "pk", value) for value in submitted}
    elif instance.pk:
        additional_ids = set(instance.evaluate_additional_classes.values_list("pk", flat=True))
    else:
        additional_ids = set()

    if instance.client_class_id in additional_ids:
        raise ValidationError(
            {"client_class": "The restricting client class should not also appear in evaluate-additional-classes."}
        )


def validate_classes_assigned_to_server(instance, server):
    """A subnet's or pool's client classes must be classes of its DHCP server.

    A server's client classes are the ones assigned to it (the class's Servers field); for an
    HA pair, to its primary. The subnet and pool forms offer only those, and a class used
    anywhere else would be in the generated configuration without being one of the server's.

    Checked for changes made through a form, CSV import, bulk edit or the REST API, which
    leave the submitted many-to-many values on the instance as ``_m2m_values``. Saves from
    code, such as moving subnets to a new HA primary, are not checked.
    """
    if not hasattr(instance, "_m2m_values") or server is None:
        return
    primary = server.config_source()
    hint = f"Assign it to {primary} first (the class's Servers field): a subnet or pool uses its server's classes."

    submitted = instance._m2m_values.get("evaluate_additional_classes")
    if submitted is not None:
        # Model instances from a plain field, primary keys from an add/remove field pair
        additional_ids = {getattr(value, "pk", value) for value in submitted}
    elif instance.pk:
        additional_ids = set(instance.evaluate_additional_classes.values_list("pk", flat=True))
    else:
        additional_ids = set()

    errors = {}
    if instance.client_class_id and not primary.client_classes.filter(pk=instance.client_class_id).exists():
        errors["client_class"] = (
            f"Client class '{instance.client_class}' is not assigned to DHCP server '{primary}'. {hint}"
        )
    missing = primary.client_classes.model.objects.filter(pk__in=additional_ids).exclude(servers=primary)
    names = sorted(missing.values_list("name", flat=True))
    if names:
        listed = ", ".join(f"'{name}'" for name in names)
        noun = "Client class" if len(names) == 1 else "Client classes"
        verb = "is" if len(names) == 1 else "are"
        errors["evaluate_additional_classes"] = (
            f"{noun} {listed} {verb} not assigned to DHCP server '{primary}'. {hint}"
        )
    if errors:
        raise ValidationError(errors)


def normalize_fqdn(value):
    """Normalise a DNS name into the exact string a certificate carries.

    ``Record.fqdn`` is stored absolute (``host.example.net.``) but a SAN matcher,
    a TLS SNI and a URL host must be relative and lower-case. Divergence by a
    trailing dot or by case fails verification with unhelpful errors, so every
    path that stores one of these names goes through here.
    """
    if not value:
        return ""
    return value.strip().rstrip(".").lower()


def pki_allowed_zone_suffixes():
    """Zone suffixes the internal PKI issues certificates for.

    Normalised to compare against a DNS name: no leading or trailing dot, lower-case.
    Empty (the default) means the restriction is switched off entirely.
    """
    from netbox.plugins.utils import get_plugin_config

    configured = get_plugin_config("netbox_dhcp_kea_plugin", "pki_allowed_zone_suffixes") or []
    return [normalize_fqdn(suffix).lstrip(".") for suffix in configured]


def in_zone(fqdn, zone):
    """Whether the normalised name `fqdn` is `zone` or a name under it, compared by whole labels."""
    return fqdn == zone or fqdn.endswith(f".{zone}")


# The DNS records an object may be bound to: a record made for the service,
# which resolves. Managed records are regenerated from IPAM.
BINDABLE_RECORD_TYPES = ("A", "AAAA", "CNAME")


def bindable_records():
    """The DNS records a DHCP server or a Stork server may be bound to."""
    from netbox_dns.models import Record as DNSRecord

    return DNSRecord.objects.filter(type__in=BINDABLE_RECORD_TYPES, managed=False, status="active")


def binding_problem(instance, field):
    """Why the DNS record `field` now names cannot be bound to `instance`, or None.

    Deleting the object deletes the record it is bound to, so an ID is not
    taken on trust. Only a binding being made is checked: a record that goes
    inactive later must not block every other change to the object.
    """
    record_id = getattr(instance, field)
    if not record_id:
        return None
    if instance.pk:
        stored = type(instance)._base_manager.filter(pk=instance.pk).values_list(field, flat=True).first()
        if stored == record_id:
            return None
    try:
        from netbox_dns.models import Record as DNSRecord
    except ImportError:
        return "A DNS record can be bound only with netbox-plugin-dns installed."

    record = DNSRecord.objects.filter(pk=record_id).first()
    if record is None:
        return f"There is no DNS record with ID {record_id}."
    if record.type not in BINDABLE_RECORD_TYPES:
        return f"DNS record '{record}' cannot name a host: only A, AAAA and CNAME records can be bound."
    if record.managed:
        return f"DNS record '{record}' is managed by NetBox DNS. Bind a record made for this service."
    if record.status != "active":
        return f"DNS record '{record}' is not active, so its name does not resolve."
    return None


class StoredSecretsMixin:
    """Keeps the secrets a model stores out of the change log.

    NetBox records every field of an object with each change, and event rules
    send the same data to webhooks. Neither asks for a ``view_secret``
    permission, so the fields named in ``secret_fields`` are left out of both.

    Each is replaced by ``<field>_fingerprint``. Without it a change of the
    secret alone would leave no entry at all, as NetBox skips a change whose
    before and after are equal.
    """

    secret_fields = ()

    def serialize_object(self, exclude=None):
        data = super().serialize_object(exclude=[*(exclude or ()), *self.secret_fields])
        for field in self.secret_fields:
            data[f"{field}_fingerprint"] = self._secret_fingerprint(field)
        return data

    def _secrets_follow_main_in_a_branch(self):
        """In a NetBox Branching branch, a stored secret is main's.

        A merge rebuilds each object in main from the branch's change log, which
        holds the fingerprint, not the secret. A TSIG key would reach main with
        another secret, and an HA relationship with basic auth would not merge.
        So a secret set, changed or cleared in a branch is refused.

        A sync replays main's change log in the branch, with the same gap. So an
        object main has takes main's secret: a sync no longer fails on an HA
        relationship with a password, and a secret changed in main reaches the
        branch.

        Called first in clean(), before a model generates a secret for an empty
        field: a generated secret is generated again in main at the merge.
        """
        from django.db import DEFAULT_DB_ALIAS

        from netbox_dhcp_kea_plugin import branching

        if branching.active_branch() is None:
            return
        stored = {}
        if self.pk:
            stored = type(self).objects.filter(pk=self.pk).values(*self.secret_fields).first() or {}
        changed = [name for name in self.secret_fields if (getattr(self, name) or "") != (stored.get(name) or "")]
        if changed:
            raise ValidationError(
                dict.fromkeys(
                    changed,
                    "A stored secret cannot be set, changed or cleared in a branch: merging the branch "
                    "would not carry it to main. Do it in main, or keep the secret in OpenBao.",
                )
            )
        if self.pk:
            main = type(self).objects.using(DEFAULT_DB_ALIAS).filter(pk=self.pk).values(*self.secret_fields).first()
            for name, value in (main or {}).items():
                setattr(self, name, value)

    def _secret_fingerprint(self, field):
        """A short hash of a stored secret, keyed with NetBox's SECRET_KEY; empty when nothing is stored.

        It changes when the secret does and cannot be turned back into it. The
        object is part of the key, so two objects with the same secret differ.
        """
        value = getattr(self, field)
        if not value:
            return ""
        salt = f"{self._meta.label_lower}.{self.pk}.{field}"
        return salted_hmac(salt, value, algorithm="sha256").hexdigest()[:12]


_CONTROL_CHARACTERS = re.compile(r"[\x00-\x1f\x7f]")


def credential_problems(user, password, user_field, password_field, label):
    """What HTTP basic auth forbids in a credential pair, keyed by field.

    RFC 7617 splits the decoded header on the *first* colon, so a colon in the
    user-id is invalid while one in the password is fine; neither may contain
    control characters. KEA enforces the colon rule by refusing the whole
    configuration, which stops the server from starting — so these are worth
    catching long before a restart.
    """
    problems = {}
    if user and ":" in user:
        problems[user_field] = (
            f"The {label} user must not contain ':' — HTTP basic auth uses it to separate "
            "user from password, and Kea refuses the whole configuration. If this field was "
            "filled by a browser or password manager, it is probably the password."
        )
    elif user and _CONTROL_CHARACTERS.search(user):
        problems[user_field] = f"The {label} user must not contain control characters (tabs, newlines and the like)."
    if password and _CONTROL_CHARACTERS.search(password):
        problems[password_field] = (
            f"The {label} password must not contain control characters (tabs, newlines and the like)."
        )
    return problems
