"""Which DNS record a DHCP server or a Stork server may be bound to, and how it is deleted.

The forms offer only active, unmanaged A, AAAA and CNAME records. The models
hold the same rule, so the REST API cannot bind another record either. That
matters because deleting the owner deletes the record it is bound to.
"""

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.urls import reverse
from rest_framework.test import APIClient

pytestmark = pytest.mark.django_db


def _grant(user, model, *actions):
    from core.models import ObjectType
    from users.models import ObjectPermission

    permission = ObjectPermission.objects.create(
        name=f"perm-{user.pk}-{model.__name__}-{'-'.join(actions)}", actions=list(actions)
    )
    permission.users.add(user)
    permission.object_types.add(ObjectType.objects.get_for_model(model))


def _zone(name="svc.example.net"):
    from netbox_dns.models import NameServer, View, Zone

    view, _ = View.objects.get_or_create(name="default")
    soa = NameServer.objects.get_or_create(name="ns-soa.example.net")[0]
    zone, _ = Zone.objects.get_or_create(
        name=name, view=view, defaults={"soa_mname": soa, "soa_rname": "hostmaster.example.net"}
    )
    return zone


@pytest.fixture
def record():
    from netbox_dns.models import Record

    return Record.objects.create(zone=_zone(), name="kea-a", type="A", value="192.0.2.10")


UNSUITABLE = ["text", "managed", "inactive", "missing"]


def _unsuitable_record_id(kind):
    from netbox_dns.models import Record

    if kind == "missing":
        return 987654321
    rows = {
        "text": {"name": "note", "type": "TXT", "value": "hello"},
        "managed": {"name": "auto", "type": "A", "value": "192.0.2.11", "managed": True},
        "inactive": {"name": "parked", "type": "A", "value": "192.0.2.12", "status": "inactive"},
    }
    return Record.objects.create(zone=_zone(), **rows[kind]).pk


@pytest.fixture
def stork_server():
    from ipam.models import IPAddress

    from netbox_dhcp_kea_plugin.models import StorkServer

    ip = IPAddress.objects.create(address="192.0.2.50/24", dns_name="stork.example.net")
    return StorkServer.objects.create(name="stork-1", ip_address=ip, rest_port=443)


# (fixture, the field holding the record's ID, the name of its API route)
OWNERS = [
    ("dhcp_server", "pki_record_id", "dhcpserver"),
    ("stork_server", "endpoint_record_id", "storkserver"),
]


@pytest.fixture(params=OWNERS, ids=[row[0] for row in OWNERS])
def owner(request):
    name, field, route = request.param
    return request.getfixturevalue(name), field, route


class TestModel:
    @pytest.mark.parametrize("kind", UNSUITABLE)
    def test_an_unsuitable_record_is_refused(self, owner, kind):
        obj, field, _route = owner
        setattr(obj, field, _unsuitable_record_id(kind))

        with pytest.raises(ValidationError) as exc:
            obj.full_clean()

        assert field in exc.value.message_dict

    def test_a_suitable_record_is_accepted(self, owner, record):
        obj, field, _route = owner
        setattr(obj, field, record.pk)

        obj.full_clean()

    def test_a_binding_made_earlier_is_not_checked_again(self, owner, record):
        """Only a new binding is checked, so a record that goes inactive later does not block every save."""
        obj, field, _route = owner
        setattr(obj, field, record.pk)
        obj.save()
        record.status = "inactive"
        record.save()

        obj.description = "an unrelated change"
        obj.full_clean()

    def test_a_bound_record_outside_the_issuable_zones_is_refused(self, dhcp_server, record, settings, monkeypatch):
        """The record's name is the identity, so it is the name the zone rule checks."""
        monkeypatch.setitem(
            settings.PLUGINS_CONFIG["netbox_dhcp_kea_plugin"], "pki_allowed_zone_suffixes", [".pki.example.net"]
        )
        dhcp_server.pki_record_id = record.pk

        with pytest.raises(ValidationError) as exc:
            dhcp_server.full_clean()

        assert "outside the zones" in str(exc.value)


class TestAPI:
    @pytest.fixture
    def editor(self):
        from netbox_dhcp_kea_plugin.models import DHCPServer, StorkServer

        user = get_user_model().objects.create_user(username="binder", password="x")
        _grant(user, DHCPServer, "view", "change")
        _grant(user, StorkServer, "view", "change")
        return user

    @pytest.fixture
    def dns_reader(self, editor):
        from netbox_dns.models import Record

        _grant(editor, Record, "view")
        return editor

    @staticmethod
    def _patch(user, obj, route, **data):
        api = APIClient()
        api.force_authenticate(user=user)
        url = reverse(f"plugins-api:netbox_dhcp_kea_plugin-api:{route}-detail", args=[obj.pk])
        return api.patch(url, data, format="json")

    @pytest.mark.parametrize("kind", UNSUITABLE)
    def test_an_unsuitable_record_is_refused(self, dns_reader, owner, kind):
        obj, field, route = owner

        resp = self._patch(dns_reader, obj, route, **{field: _unsuitable_record_id(kind)})

        assert resp.status_code == 400, resp.data
        obj.refresh_from_db()
        assert getattr(obj, field) is None

    def test_a_suitable_record_is_bound(self, dns_reader, owner, record):
        obj, field, route = owner

        resp = self._patch(dns_reader, obj, route, **{field: record.pk})

        assert resp.status_code == 200, resp.data
        obj.refresh_from_db()
        assert getattr(obj, field) == record.pk

    def test_a_record_the_user_may_not_view_is_refused(self, editor, owner, record):
        """The form's picker offers a user only the records they may view."""
        obj, field, route = owner

        resp = self._patch(editor, obj, route, **{field: record.pk})

        assert resp.status_code == 400, resp.data
        assert field in resp.data
        obj.refresh_from_db()
        assert getattr(obj, field) is None

    def test_sending_the_stored_id_back_needs_no_permission_on_records(self, editor, owner, record):
        obj, field, route = owner
        setattr(obj, field, record.pk)
        obj.save()

        resp = self._patch(editor, obj, route, **{field: record.pk, "description": "unrelated"})

        assert resp.status_code == 200, resp.data


class TestDeletingTheOwner:
    def test_the_record_goes_as_netbox_dns_deletes_one(self, owner):
        """Its PTR record goes with it, which a bare queryset delete leaves behind."""
        from netbox_dns.models import Record

        obj, field, _route = owner
        reverse_zone = _zone("2.0.192.in-addr.arpa")
        record = Record.objects.create(zone=_zone(), name="kea-ptr", type="A", value="192.0.2.20")
        assert record.ptr_record is not None
        ptr_pk = record.ptr_record.pk
        setattr(obj, field, record.pk)
        obj.save()

        obj.delete()

        assert not Record.objects.filter(pk=record.pk).exists()
        assert not Record.objects.filter(pk=ptr_pk).exists()
        assert not reverse_zone.records.filter(type="PTR").exists()
