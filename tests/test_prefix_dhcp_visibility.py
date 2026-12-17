"""A prefix's DHCP setup is shown only to users who may view its subnet.

Three places show it from the prefix's side: the panel on the Prefix page, the
dhcp_config field the plugin adds to NetBox's prefix API, and the relay-config
lookup. Viewing the prefix is not enough for any of them.
"""

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework.test import APIClient

pytestmark = pytest.mark.django_db

PANEL_TITLE = '<h5 class="card-header">DHCP Configuration</h5>'


def _grant(user, model, *actions, constraints=None):
    from core.models import ObjectType
    from users.models import ObjectPermission

    permission = ObjectPermission.objects.create(
        name=f"perm-{user.pk}-{model.__name__}-{'-'.join(actions)}", actions=list(actions), constraints=constraints
    )
    permission.users.add(user)
    permission.object_types.add(ObjectType.objects.get_for_model(model))


@pytest.fixture
def subnet(subnet_factory, dhcp_server_factory, prefix_factory):
    server = dhcp_server_factory(name="relay-target", ip_suffix=40)
    return subnet_factory(server=server, prefix=prefix_factory(network="10.55.0.0/24"))


@pytest.fixture
def prefix_viewer():
    """May view prefixes, and nothing of the plugin."""
    from ipam.models import Prefix

    user = get_user_model().objects.create_user(username="prefix-viewer", password="x")
    _grant(user, Prefix, "view")
    return user


@pytest.fixture
def subnet_viewer(prefix_viewer):
    from netbox_dhcp_kea_plugin.models import Subnet

    _grant(prefix_viewer, Subnet, "view")
    return prefix_viewer


@pytest.fixture
def other_subnet_viewer(prefix_viewer, subnet, subnet_factory, prefix_factory):
    """May view subnets, but not the one of the test: the permission is limited to another."""
    from netbox_dhcp_kea_plugin.models import Subnet

    other = subnet_factory(server=subnet.server, prefix=prefix_factory(network="10.56.0.0/24"))
    _grant(prefix_viewer, Subnet, "view", constraints={"pk": other.pk})
    return prefix_viewer


def _api(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


class TestPrefixPage:
    @staticmethod
    def _page(client, user, subnet):
        client.force_login(user)
        resp = client.get(reverse("ipam:prefix", args=[subnet.prefix.pk]))
        assert resp.status_code == 200
        return resp.content.decode()

    def test_viewing_the_prefix_alone_shows_no_panel(self, client, prefix_viewer, subnet):
        assert PANEL_TITLE not in self._page(client, prefix_viewer, subnet)

    def test_viewing_the_subnet_shows_the_panel(self, client, subnet_viewer, subnet):
        content = self._page(client, subnet_viewer, subnet)

        assert PANEL_TITLE in content
        assert "relay-target" in content

    def test_a_subnet_outside_the_permission_shows_no_panel(self, client, other_subnet_viewer, subnet):
        assert PANEL_TITLE not in self._page(client, other_subnet_viewer, subnet)


class TestPrefixAPI:
    @staticmethod
    def _dhcp_config(user, subnet):
        resp = _api(user).get(reverse("ipam-api:prefix-detail", args=[subnet.prefix.pk]))
        assert resp.status_code == 200, resp.data
        return resp.data["dhcp_config"]

    def test_viewing_the_prefix_alone_gives_no_dhcp_config(self, prefix_viewer, subnet):
        assert self._dhcp_config(prefix_viewer, subnet) is None

    def test_viewing_the_subnet_gives_the_dhcp_config(self, subnet_viewer, subnet):
        assert self._dhcp_config(subnet_viewer, subnet)["relay_targets"] == ["192.168.1.40"]

    def test_a_subnet_outside_the_permission_gives_none(self, other_subnet_viewer, subnet):
        assert self._dhcp_config(other_subnet_viewer, subnet) is None


class TestRelayConfigLookup:
    URL = "plugins-api:netbox_dhcp_kea_plugin-api:relay-config"

    def _get(self, user, prefix="10.55.0.0/24"):
        return _api(user).get(reverse(self.URL), {"prefix": prefix})

    def test_without_any_subnet_permission_it_is_refused(self, prefix_viewer, subnet):
        """Refused, not empty: a client reading an empty answer would take the relay off its routers."""
        resp = self._get(prefix_viewer)

        assert resp.status_code == 403, resp.data

    def test_viewing_the_subnet_gives_the_relay_targets(self, subnet_viewer, subnet):
        resp = self._get(subnet_viewer)

        assert resp.status_code == 200, resp.data
        assert resp.data["dhcp_config"]["relay_targets"] == ["192.168.1.40"]

    def test_a_subnet_outside_the_permission_reads_as_no_dhcp(self, other_subnet_viewer, subnet):
        resp = self._get(other_subnet_viewer)

        assert resp.status_code == 200, resp.data
        assert resp.data["dhcp_config"] is None

    def test_a_prefix_outside_the_permission_is_not_found(self, subnet):
        from ipam.models import Prefix

        from netbox_dhcp_kea_plugin.models import Subnet

        user = get_user_model().objects.create_user(username="other-prefix-viewer", password="x")
        _grant(user, Prefix, "view", constraints={"prefix": "10.99.0.0/24"})
        _grant(user, Subnet, "view")

        resp = self._get(user)

        assert resp.status_code == 404, resp.data
