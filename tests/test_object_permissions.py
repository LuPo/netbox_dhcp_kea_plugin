"""The plugin's own endpoints honour a permission limited to some objects.

NetBox's generic views and viewsets do. These are the places where the plugin
checks a permission itself: the view_secret permissions, the provisioning
endpoint, a subnet's pools, the IP picker and change-primary.
"""

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework.test import APIClient

pytestmark = pytest.mark.django_db

SECRET_A = "c2VjcmV0LW9mLW9iamVjdC1hLWZvci10ZXN0cw=="
SECRET_B = "c2VjcmV0LW9mLW9iamVjdC1iLWZvci10ZXN0cw=="
API = "plugins-api:netbox_dhcp_kea_plugin-api"


def _grant(user, model, *actions, constraints=None):
    from core.models import ObjectType
    from users.models import ObjectPermission

    permission = ObjectPermission.objects.create(
        name=f"perm-{user.pk}-{model.__name__}-{'-'.join(actions)}-{ObjectPermission.objects.count()}",
        actions=list(actions),
        constraints=constraints,
    )
    permission.users.add(user)
    permission.object_types.add(ObjectType.objects.get_for_model(model))


def _api(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


@pytest.fixture
def user():
    return get_user_model().objects.create_user(username="limited", password="x")


def _tsig_keys():
    from netbox_dhcp_kea_plugin.models import TSIGKey

    return [
        TSIGKey.objects.create(name=f"key-{letter}.example.com.", secret_backend="plaintext", secret_plaintext=secret)
        for letter, secret in (("a", SECRET_A), ("b", SECRET_B))
    ]


def _relationships():
    from netbox_dhcp_kea_plugin.models import DHCPHARelationship

    return [
        DHCPHARelationship.objects.create(
            name=f"pair-{letter}", mode="hot-standby", ha_basic_auth_user="kea", ha_basic_auth_password=secret
        )
        for letter, secret in (("a", SECRET_A), ("b", SECRET_B))
    ]


def _servers(dhcp_server_factory):
    servers = []
    for letter, secret in (("a", SECRET_A), ("b", SECRET_B)):
        server = dhcp_server_factory(name=f"kea-{letter}")
        server.ctrl_socket_type = "http"
        server.ctrl_socket_auth_user = "stork-api"
        server.ctrl_socket_auth_password = secret
        server.save()
        servers.append(server)
    return servers


# (what holds the secret, its field, the name of its API route)
GATED = ["tsig_key", "relationship", "server"]


@pytest.fixture(params=GATED)
def gated(request, dhcp_server_factory):
    if request.param == "tsig_key":
        return (*_tsig_keys(), "secret_plaintext", "tsigkey")
    if request.param == "relationship":
        return (*_relationships(), "ha_basic_auth_password", "dhcpharelationship")
    return (*_servers(dhcp_server_factory), "ctrl_socket_auth_password", "dhcpserver")


class TestSecretOfOneObject:
    """A view_secret permission limited to object A does not show the secret of object B."""

    @staticmethod
    def _limit_to(user, obj):
        _grant(user, type(obj), "view")
        _grant(user, type(obj), "view_secret", constraints={"pk": obj.pk})

    def test_the_api_shows_the_secret_of_the_permitted_object_only(self, user, gated):
        permitted, other, field, route = gated
        self._limit_to(user, permitted)
        api = _api(user)

        shown = api.get(reverse(f"{API}:{route}-detail", args=[permitted.pk]))
        hidden = api.get(reverse(f"{API}:{route}-detail", args=[other.pk]))

        assert shown.data[field] == SECRET_A
        assert hidden.status_code == 200
        assert field not in hidden.data

    def test_a_list_hides_it_object_by_object(self, user, gated):
        permitted, other, field, route = gated
        self._limit_to(user, permitted)

        resp = _api(user).get(reverse(f"{API}:{route}-list"))

        rows = {row["id"]: row for row in resp.data["results"]}
        assert rows[permitted.pk][field] == SECRET_A
        assert field not in rows[other.pk]

    def test_a_list_asks_once_for_all_its_objects(self, user, gated, monkeypatch):
        """The permitted objects are looked up once, not once per row."""
        from netbox_dhcp_kea_plugin import permissions

        permitted, _other, field, route = gated
        self._limit_to(user, permitted)
        lookups = []
        looked_up = permissions.secret_viewable

        def counted(*args):
            lookups.append(args)
            return looked_up(*args)

        monkeypatch.setattr(permissions, "secret_viewable", counted)

        resp = _api(user).get(reverse(f"{API}:{route}-list"))

        assert len(resp.data["results"]) == 2
        assert len(lookups) == 1

    def test_the_secret_files_of_another_server_are_refused(self, user, dhcp_server_factory):
        permitted, other = _servers(dhcp_server_factory)
        self._limit_to(user, permitted)
        api = _api(user)

        allowed = api.get(reverse(f"{API}:dhcpserver-secret-files", args=[permitted.pk]))
        refused = api.get(reverse(f"{API}:dhcpserver-secret-files", args=[other.pk]))

        assert allowed.status_code == 200, allowed.data
        assert SECRET_A in str(allowed.data)
        assert refused.status_code == 403
        assert "view_secret_dhcpserver" in str(refused.data)

    def test_the_export_writes_secrets_only_if_it_may_write_every_one(self, user):
        """A blank cell for the other key would empty its secret on the next import."""
        from netbox_dhcp_kea_plugin.export import import_csv_response
        from netbox_dhcp_kea_plugin.forms import TSIGKeyImportForm
        from netbox_dhcp_kea_plugin.models import TSIGKey

        permitted, _other = _tsig_keys()
        self._limit_to(user, permitted)

        both = import_csv_response(TSIGKeyImportForm, TSIGKey.objects.all(), user).content.decode()
        own = import_csv_response(TSIGKeyImportForm, TSIGKey.objects.filter(pk=permitted.pk), user).content.decode()

        assert "secret_plaintext" not in both.splitlines()[0]
        assert SECRET_A not in both
        assert SECRET_B not in both
        assert "secret_plaintext" in own.splitlines()[0]
        assert SECRET_A in own

    def test_the_key_page_shows_the_permitted_secret_only(self, client, user):
        permitted, other = _tsig_keys()
        self._limit_to(user, permitted)
        client.force_login(user)

        shown = client.get(reverse("plugins:netbox_dhcp_kea_plugin:tsigkey", args=[permitted.pk])).content.decode()
        hidden = client.get(reverse("plugins:netbox_dhcp_kea_plugin:tsigkey", args=[other.pk])).content.decode()

        assert SECRET_A in shown
        assert SECRET_B not in hidden
        assert "Hidden" in hidden


@pytest.fixture
def provision_subnet(dhcp_server_factory):
    """A subnet in which every free address can be reserved."""
    from ipam.models import Prefix

    from netbox_dhcp_kea_plugin.models import Subnet

    return Subnet.objects.create(
        prefix=Prefix.objects.create(prefix="10.30.0.0/24"),
        server=dhcp_server_factory(),
        valid_lifetime=3600,
        max_lifetime=7200,
        routers_option_offset=1,
        reservations_out_of_pool=False,
    )


class TestProvision:
    URL = f"{API}:staticreservation-provision"

    @pytest.fixture
    def provisioner(self, user):
        """Everything provisioning takes: the three objects it creates, and viewing subnets."""
        from dcim.models import MACAddress
        from ipam.models import IPAddress

        from netbox_dhcp_kea_plugin.models import StaticReservation, Subnet

        _grant(user, StaticReservation, "view", "add")
        _grant(user, IPAddress, "add")
        _grant(user, MACAddress, "add")
        _grant(user, Subnet, "view")
        return user

    def _post(self, user, subnet, mac="AA:BB:CC:00:00:01", **extra):
        body = {"subnet": subnet.pk, "mac_address": mac, **extra}
        return _api(user).post(reverse(self.URL), body, format="json")

    @staticmethod
    def _created():
        from dcim.models import MACAddress
        from ipam.models import IPAddress

        from netbox_dhcp_kea_plugin.models import StaticReservation

        return StaticReservation.objects.count(), IPAddress.objects.count(), MACAddress.objects.count()

    def test_with_every_permission_it_provisions(self, provisioner, provision_subnet):
        resp = self._post(provisioner, provision_subnet)

        assert resp.status_code == 201, resp.data

    @pytest.mark.parametrize("missing", ["ipam.ipaddress", "dcim.macaddress"])
    def test_it_needs_add_on_what_it_creates(self, user, provision_subnet, missing):
        from django.apps import apps

        from netbox_dhcp_kea_plugin.models import StaticReservation, Subnet

        _grant(user, StaticReservation, "view", "add")
        _grant(user, Subnet, "view")
        for label in {"ipam.ipaddress", "dcim.macaddress"} - {missing}:
            _grant(user, apps.get_model(label), "add")
        before = self._created()

        resp = self._post(user, provision_subnet)

        assert resp.status_code == 403, resp.data
        assert self._created() == before

    def test_a_subnet_the_user_may_not_view_is_refused(self, provisioner, provision_subnet, subnet_factory):
        from users.models import ObjectPermission

        from netbox_dhcp_kea_plugin.models import Subnet

        other = subnet_factory()
        ObjectPermission.objects.filter(users=provisioner, object_types__model="subnet").delete()
        _grant(provisioner, Subnet, "view", constraints={"pk": other.pk})
        before = self._created()

        resp = self._post(provisioner, provision_subnet)

        assert resp.status_code == 400, resp.data
        assert "subnet" in resp.data
        assert self._created() == before

    def test_an_add_permission_limited_to_another_subnet_is_honoured(
        self, provisioner, provision_subnet, subnet_factory
    ):
        from users.models import ObjectPermission

        from netbox_dhcp_kea_plugin.models import StaticReservation

        other = subnet_factory()
        ObjectPermission.objects.filter(users=provisioner, object_types__model="staticreservation").delete()
        _grant(provisioner, StaticReservation, "view")
        _grant(provisioner, StaticReservation, "add", constraints={"subnet_id": other.pk})
        before = self._created()

        resp = self._post(provisioner, provision_subnet)

        assert resp.status_code == 403, resp.data
        assert self._created() == before

    def test_creating_takes_no_view_permission_on_reservations(self, user, provision_subnet):
        from dcim.models import MACAddress
        from ipam.models import IPAddress

        from netbox_dhcp_kea_plugin.models import StaticReservation, Subnet

        _grant(user, StaticReservation, "add")
        _grant(user, IPAddress, "add")
        _grant(user, MACAddress, "add")
        _grant(user, Subnet, "view")

        resp = self._post(user, provision_subnet, external_id="nac-0")

        assert resp.status_code == 201, resp.data
        assert resp.data["external_id"] == "nac-0"

    def test_an_existing_reservation_comes_back_if_the_user_may_view_it(self, provisioner, provision_subnet):
        first = self._post(provisioner, provision_subnet, external_id="nac-1")

        again = self._post(provisioner, provision_subnet, external_id="nac-1")

        assert again.status_code == 200, again.data
        assert again.data["id"] == first.data["id"]

    def test_an_existing_reservation_the_user_may_not_view_is_refused(self, provisioner, provision_subnet):
        from users.models import ObjectPermission

        from netbox_dhcp_kea_plugin.models import StaticReservation

        first = self._post(provisioner, provision_subnet, external_id="nac-2")
        assert first.status_code == 201, first.data
        ObjectPermission.objects.filter(users=provisioner, object_types__model="staticreservation").delete()
        _grant(provisioner, StaticReservation, "add")
        _grant(provisioner, StaticReservation, "view", constraints={"pk": 0})
        # NetBox keeps a user's permissions on the user object once they were asked for
        provisioner = get_user_model().objects.get(pk=provisioner.pk)

        again = self._post(provisioner, provision_subnet, external_id="nac-2", mac="AA:BB:CC:00:00:02")

        assert again.status_code == 403, again.data
        assert "id" not in again.data


class TestSubnetPools:
    @pytest.fixture
    def pool(self, provision_subnet):
        from ipam.models import IPRange
        from netaddr import IPNetwork

        from netbox_dhcp_kea_plugin.models import SubnetPool

        ip_range = IPRange.objects.create(
            start_address=IPNetwork("10.30.0.100/24"), end_address=IPNetwork("10.30.0.150/24")
        )
        return SubnetPool.objects.create(subnet=provision_subnet, ip_range=ip_range)

    def _pools(self, user, subnet):
        resp = _api(user).get(reverse(f"{API}:subnet-pools", args=[subnet.pk]))
        assert resp.status_code == 200, resp.data
        return resp.data

    def test_pools_need_their_own_view_permission(self, user, pool):
        from netbox_dhcp_kea_plugin.models import Subnet

        _grant(user, Subnet, "view")

        assert self._pools(user, pool.subnet) == []

    def test_pools_the_user_may_view_are_listed(self, user, pool):
        from netbox_dhcp_kea_plugin.models import Subnet, SubnetPool

        _grant(user, Subnet, "view")
        _grant(user, SubnetPool, "view")

        assert [row["id"] for row in self._pools(user, pool.subnet)] == [pool.pk]


class TestSubnetIPChoices:
    URL = f"{API}:subnet-ip-choices"

    @pytest.fixture
    def addresses(self, provision_subnet):
        from ipam.models import IPAddress

        return [IPAddress.objects.create(address=f"10.30.0.{host}/24") for host in (5, 6)]

    def _choices(self, user, subnet):
        resp = _api(user).get(reverse(self.URL), {"subnet_id": subnet.pk})
        assert resp.status_code == 200, resp.data
        return {row["address"] for row in resp.data["results"]}

    def test_a_subnet_the_user_may_not_view_offers_nothing(self, user, provision_subnet, addresses):
        from ipam.models import IPAddress

        _grant(user, IPAddress, "view")

        assert self._choices(user, provision_subnet) == set()

    def test_only_addresses_the_user_may_view_are_offered(self, user, provision_subnet, addresses):
        from ipam.models import IPAddress

        from netbox_dhcp_kea_plugin.models import Subnet

        _grant(user, Subnet, "view")
        _grant(user, IPAddress, "view", constraints={"pk": addresses[0].pk})

        assert self._choices(user, provision_subnet) == {"10.30.0.5/24"}


class TestChangePrimary:
    @pytest.fixture
    def pair(self, dhcp_server_factory):
        from netbox_dhcp_kea_plugin.models import DHCPHARelationship

        ha = DHCPHARelationship.objects.create(name="swap-pair", mode="hot-standby")
        primary = dhcp_server_factory(
            name="swap-1", ip_suffix=110, ha_relationship=ha, ha_role="primary", ha_address="10.60.0.1"
        )
        standby = dhcp_server_factory(
            name="swap-2", ip_suffix=111, ha_relationship=ha, ha_role="standby", ha_address="10.60.0.2"
        )
        return ha, primary, standby

    def _change(self, user, ha, new_primary):
        url = reverse(f"{API}:dhcpharelationship-change-primary", args=[ha.pk])
        return _api(user).patch(url, {"new_primary": new_primary.pk}, format="json")

    def test_both_servers_have_to_be_the_users_to_change(self, user, pair):
        from netbox_dhcp_kea_plugin.models import DHCPHARelationship, DHCPServer

        ha, primary, standby = pair
        _grant(user, DHCPHARelationship, "view", "change")
        _grant(user, DHCPServer, "view")
        _grant(user, DHCPServer, "change", constraints={"pk": standby.pk})

        resp = self._change(user, ha, standby)

        assert resp.status_code == 403, resp.data
        primary.refresh_from_db()
        assert primary.ha_role == "primary"

    def test_with_both_it_changes_the_primary(self, user, pair):
        from netbox_dhcp_kea_plugin.models import DHCPHARelationship, DHCPServer

        ha, primary, standby = pair
        _grant(user, DHCPHARelationship, "view", "change")
        _grant(user, DHCPServer, "view", "change")

        resp = self._change(user, ha, standby)

        assert resp.status_code == 200, resp.data
        standby.refresh_from_db()
        assert standby.ha_role == "primary"

    def test_the_page_asks_the_same(self, client, user, pair):
        from netbox_dhcp_kea_plugin.models import DHCPHARelationship, DHCPServer

        ha, primary, standby = pair
        _grant(user, DHCPHARelationship, "view", "change")
        _grant(user, DHCPServer, "view")
        _grant(user, DHCPServer, "change", constraints={"pk": standby.pk})
        client.force_login(user)
        url = reverse("plugins:netbox_dhcp_kea_plugin:dhcpharelationship_change_primary", args=[ha.pk])

        resp = client.post(url, {"new_primary": standby.pk, "confirm": "true"})

        assert resp.status_code == 200
        assert "has to cover" in resp.content.decode()
        primary.refresh_from_db()
        assert primary.ha_role == "primary"
