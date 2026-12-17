"""Secrets NetBox stores are read only with their view_secret permission.

Three models hold one: a TSIG key's secret, an HA relationship's basic-auth
password and a DHCP server's control socket password. Neither the change log,
nor an event rule's payload, nor an edit page may carry it.
"""

import json
import uuid
from io import StringIO

import pytest
from core.choices import ObjectChangeActionChoices
from django.apps import apps
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.urls import reverse
from rest_framework.test import APIClient

pytestmark = pytest.mark.django_db

PASSWORD = "s3cret-stored-pass"
TSIG_SECRET = "c3RvcmVkLXRzaWctc2VjcmV0LWZvci10ZXN0cw=="
NEW_SECRET = "YW5vdGhlci1zZWNyZXQtZm9yLXRoZS10ZXN0cw=="


def _grant(user, model, *actions):
    from core.models import ObjectType
    from users.models import ObjectPermission

    permission = ObjectPermission.objects.create(
        name=f"perm-{user.pk}-{model.__name__}-{'-'.join(actions)}", actions=list(actions)
    )
    permission.users.add(user)
    permission.object_types.add(ObjectType.objects.get_for_model(model))


@pytest.fixture
def tsig_key():
    from netbox_dhcp_kea_plugin.models import TSIGKey

    return TSIGKey.objects.create(
        name="ddns-key.example.com.", secret_backend="plaintext", secret_plaintext=TSIG_SECRET
    )


@pytest.fixture
def relationship():
    from netbox_dhcp_kea_plugin.models import DHCPHARelationship

    return DHCPHARelationship.objects.create(
        name="secret-pair", mode="hot-standby", ha_basic_auth_user="kea", ha_basic_auth_password=PASSWORD
    )


@pytest.fixture
def server(dhcp_server_factory):
    server = dhcp_server_factory(name="secret-server")
    # The form shows the credentials of an HTTP control socket only.
    server.ctrl_socket_type = "http"
    server.ctrl_socket_auth_user = "stork-agent"
    server.ctrl_socket_auth_password = PASSWORD
    server.save()
    return server


# (fixture, the secret it stores, its form field)
STORED = [
    ("tsig_key", TSIG_SECRET, "secret_plaintext"),
    ("relationship", PASSWORD, "ha_basic_auth_password"),
    ("server", PASSWORD, "ctrl_socket_auth_password"),
]


@pytest.fixture(params=STORED, ids=[row[0] for row in STORED])
def stored(request):
    name, secret, field = request.param
    return request.getfixturevalue(name), secret, field


class TestChangeLog:
    def test_a_change_records_no_secret(self, stored):
        obj, secret, _field = stored
        obj.snapshot()

        change = obj.to_objectchange(ObjectChangeActionChoices.ACTION_UPDATE)

        assert secret not in json.dumps(change.prechange_data)
        assert secret not in json.dumps(change.postchange_data)
        assert change.postchange_data["name"] == obj.name

    def test_a_changed_secret_shows_as_a_changed_fingerprint(self, stored):
        obj, secret, field = stored
        obj.snapshot()
        setattr(obj, field, NEW_SECRET)

        change = obj.to_objectchange(ObjectChangeActionChoices.ACTION_UPDATE)

        before = change.prechange_data[f"{field}_fingerprint"]
        after = change.postchange_data[f"{field}_fingerprint"]
        assert before and after and before != after
        logged = json.dumps([change.prechange_data, change.postchange_data])
        assert secret not in logged
        assert NEW_SECRET not in logged

    def test_an_unchanged_secret_keeps_its_fingerprint(self, stored):
        obj, _secret, field = stored
        obj.snapshot()
        obj.description = "something else changed"

        change = obj.to_objectchange(ObjectChangeActionChoices.ACTION_UPDATE)

        assert change.prechange_data[f"{field}_fingerprint"] == change.postchange_data[f"{field}_fingerprint"]

    def test_no_secret_has_an_empty_fingerprint(self, stored):
        obj, _secret, field = stored
        setattr(obj, field, "")

        assert obj.serialize_object()[f"{field}_fingerprint"] == ""

    def test_the_same_secret_on_two_objects_differs(self, relationship, server):
        assert relationship.ha_basic_auth_password == server.ctrl_socket_auth_password

        assert (
            relationship.serialize_object()["ha_basic_auth_password_fingerprint"]
            != server.serialize_object()["ctrl_socket_auth_password_fingerprint"]
        )

    def test_an_event_carries_no_secret(self, stored):
        from extras.events import get_snapshots

        obj, secret, _field = stored
        obj.snapshot()

        snapshots = get_snapshots(obj, "object_updated")

        assert secret not in json.dumps(snapshots)

    def test_a_change_over_the_api_is_logged_without_the_secret(self, tsig_key):
        from core.models import ObjectChange, ObjectType

        user = get_user_model().objects.create_user(username="key-editor", password="x")
        _grant(user, type(tsig_key), "view", "change")
        api = APIClient()
        api.force_authenticate(user=user)
        url = reverse("plugins-api:netbox_dhcp_kea_plugin-api:tsigkey-detail", args=[tsig_key.pk])

        resp = api.patch(url, {"description": "for the lab zone"}, format="json")

        assert resp.status_code == 200, resp.data
        (change,) = ObjectChange.objects.filter(
            changed_object_type=ObjectType.objects.get_for_model(type(tsig_key)), changed_object_id=tsig_key.pk
        )
        assert change.postchange_data["description"] == "for the lab zone"
        assert "secret_plaintext" not in change.prechange_data
        assert "secret_plaintext" not in change.postchange_data

    def test_a_change_of_the_secret_alone_is_still_logged(self, tsig_key):
        from core.models import ObjectChange, ObjectType

        user = get_user_model().objects.create_user(username="key-editor", password="x")
        _grant(user, type(tsig_key), "view", "change", "view_secret")
        api = APIClient()
        api.force_authenticate(user=user)
        url = reverse("plugins-api:netbox_dhcp_kea_plugin-api:tsigkey-detail", args=[tsig_key.pk])

        resp = api.patch(url, {"secret_plaintext": NEW_SECRET}, format="json")

        assert resp.status_code == 200, resp.data
        (change,) = ObjectChange.objects.filter(
            changed_object_type=ObjectType.objects.get_for_model(type(tsig_key)), changed_object_id=tsig_key.pk
        )
        logged = json.dumps([change.prechange_data, change.postchange_data])
        assert TSIG_SECRET not in logged
        assert NEW_SECRET not in logged
        assert (
            change.prechange_data["secret_plaintext_fingerprint"]
            != change.postchange_data["secret_plaintext_fingerprint"]
        )

    def test_every_model_with_a_secret_permission_names_its_secret_fields(self):
        gated = [
            model
            for model in apps.get_app_config("netbox_dhcp_kea_plugin").get_models()
            if any(codename.startswith("view_secret_") for codename, _name in model._meta.permissions)
        ]

        assert len(gated) == 3
        for model in gated:
            assert model.secret_fields, model
            for field in model.secret_fields:
                model._meta.get_field(field)


class TestOlderEntries:
    """Entries written before the secrets were left out are cleaned by a command."""

    @staticmethod
    def _logged_as_before(obj, field, secret):
        from core.models import ObjectChange

        data = {"name": obj.name, field: secret}
        return ObjectChange.objects.create(
            changed_object=obj,
            object_repr=str(obj),
            action=ObjectChangeActionChoices.ACTION_UPDATE,
            user_name="someone",
            request_id=uuid.uuid4(),
            prechange_data=dict(data),
            postchange_data=dict(data),
        )

    def test_the_command_removes_the_secret_and_keeps_the_rest(self, stored):
        obj, secret, field = stored
        change = self._logged_as_before(obj, field, secret)

        call_command("remove_logged_secrets", stdout=StringIO())

        change.refresh_from_db()
        assert change.prechange_data == {"name": obj.name}
        assert change.postchange_data == {"name": obj.name}

    def test_a_dry_run_counts_and_changes_nothing(self, stored):
        obj, secret, field = stored
        change = self._logged_as_before(obj, field, secret)
        out = StringIO()

        call_command("remove_logged_secrets", "--dry-run", stdout=out)

        change.refresh_from_db()
        assert change.postchange_data[field] == secret
        assert "1 change log entries would be cleaned" in out.getvalue()

    def test_other_objects_entries_are_left_alone(self, client_class):
        change = self._logged_as_before(client_class, "secret_plaintext", TSIG_SECRET)

        call_command("remove_logged_secrets", stdout=StringIO())

        change.refresh_from_db()
        assert change.postchange_data["secret_plaintext"] == TSIG_SECRET


def _form_class(obj):
    from netbox_dhcp_kea_plugin import forms

    return getattr(forms, f"{type(obj).__name__}Form")


def _as_shown(form):
    """What a browser posts for an edit form left as it is shown."""
    data = {}
    for name in form.fields:
        value = form[name].value()
        if value is None or value is False or value == "":
            continue
        data[name] = value
    return data


def _submit(obj, **changes):
    """The edit form of `obj`, posted as shown but for `changes`."""
    form_class = _form_class(obj)
    shown = _as_shown(form_class(instance=obj))
    return form_class(data={**shown, **changes}, instance=type(obj).objects.get(pk=obj.pk))


class TestEditForm:
    def test_the_page_does_not_carry_the_stored_secret(self, client, stored):
        from netbox_dhcp_kea_plugin.forms.common import STORED_SECRET_MASK

        obj, secret, _field = stored
        user = get_user_model().objects.create_user(username="editor", password="x")
        _grant(user, type(obj), "view", "change")
        client.force_login(user)

        resp = client.get(reverse(f"plugins:netbox_dhcp_kea_plugin:{obj._meta.model_name}_edit", args=[obj.pk]))

        assert resp.status_code == 200
        content = resp.content.decode()
        assert secret not in content
        assert STORED_SECRET_MASK in content

    def test_the_form_shows_dots_for_a_stored_secret(self, stored):
        from netbox_dhcp_kea_plugin.forms.common import STORED_SECRET_MASK

        obj, secret, field = stored

        form = _form_class(obj)(instance=obj)

        assert form[field].value() == STORED_SECRET_MASK
        assert secret not in str(form[field])
        assert "Leave them to keep it." in form.fields[field].help_text

    def test_a_new_object_has_no_dots(self):
        from netbox_dhcp_kea_plugin.forms import DHCPHARelationshipForm, TSIGKeyForm

        assert not TSIGKeyForm()["secret_plaintext"].value()
        assert not DHCPHARelationshipForm()["ha_basic_auth_password"].value()

    def test_nothing_stored_has_no_dots(self, relationship):
        relationship.ha_basic_auth_user = ""
        relationship.ha_basic_auth_password = ""
        relationship.save()

        form = _form_class(relationship)(instance=relationship)

        assert not form["ha_basic_auth_password"].value()

    def test_the_dots_left_alone_keep_the_secret(self, stored):
        obj, secret, field = stored

        form = _submit(obj)

        assert form.is_valid(), form.errors
        form.save()
        obj.refresh_from_db()
        assert getattr(obj, field) == secret

    def test_a_typed_value_replaces_the_secret(self, stored):
        obj, _secret, field = stored

        form = _submit(obj, **{field: NEW_SECRET})

        assert form.is_valid(), form.errors
        form.save()
        obj.refresh_from_db()
        assert getattr(obj, field) == NEW_SECRET

    def test_typing_after_the_dots_is_refused(self, stored):
        from netbox_dhcp_kea_plugin.forms.common import STORED_SECRET_MASK

        obj, secret, field = stored

        form = _submit(obj, **{field: f"{STORED_SECRET_MASK}typed"})

        assert not form.is_valid()
        assert "Clear the field" in form.errors[field][0]
        obj.refresh_from_db()
        assert getattr(obj, field) == secret

    @pytest.mark.parametrize("name", ["tsig_key", "server"])
    def test_an_emptied_field_still_generates_a_new_secret(self, request, name):
        obj = request.getfixturevalue(name)
        (field,) = type(obj).secret_fields
        before = getattr(obj, field)

        form = _submit(obj, **{field: ""})

        assert form.is_valid(), form.errors
        form.save()
        obj.refresh_from_db()
        assert getattr(obj, field) not in ("", before)

    def test_an_emptied_ha_password_is_not_kept(self, relationship):
        form = _submit(relationship, ha_basic_auth_password="")

        assert not form.is_valid()
        assert "ha_basic_auth_password" in form.errors

    def test_a_redrawn_form_keeps_what_it_was_sent(self, stored):
        """A select that redraws the form sends the fields back as its initial values."""
        from netbox_dhcp_kea_plugin.forms.common import STORED_SECRET_MASK

        obj, secret, field = stored
        form_class = _form_class(obj)
        shown = _as_shown(form_class(instance=obj))

        untouched = form_class(instance=obj, initial=shown)
        typed = form_class(instance=obj, initial={**shown, field: NEW_SECRET})

        assert untouched[field].value() == STORED_SECRET_MASK
        assert typed[field].value() == NEW_SECRET
        assert secret not in str(untouched[field])
