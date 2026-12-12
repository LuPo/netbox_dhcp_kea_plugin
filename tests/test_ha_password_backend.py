"""The HA basic-auth password: stored in NetBox and gated, or an OpenBao reference.

Every peer entry of the HA hook names the relationship's password file. The
configuration holds no secret; the server's secret-files list carries the
password, behind view_secret_dhcpharelationship, or the reference.
"""

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.urls import reverse
from rest_framework.test import APIClient

pytestmark = pytest.mark.django_db

PASSWORD = "s3cret-ha-pass"


def _grant(user, model, *actions):
    from core.models import ObjectType
    from users.models import ObjectPermission

    permission = ObjectPermission.objects.create(
        name=f"perm-{user.pk}-{model.__name__}-{'-'.join(actions)}", actions=list(actions)
    )
    permission.users.add(user)
    permission.object_types.add(ObjectType.objects.get_for_model(model))


@pytest.fixture
def pair(dhcp_server_factory):
    """A hot-standby pair whose relationship holds a plaintext password."""
    from netbox_dhcp_kea_plugin.models import DHCPHARelationship

    ha = DHCPHARelationship.objects.create(
        name="auth-pair", mode="hot-standby", ha_basic_auth_user="kea", ha_basic_auth_password=PASSWORD
    )
    primary = dhcp_server_factory(
        name="auth-1", ip_suffix=110, ha_relationship=ha, ha_role="primary", ha_address="10.60.0.1"
    )
    dhcp_server_factory(name="auth-2", ip_suffix=111, ha_relationship=ha, ha_role="standby", ha_address="10.60.0.2")
    return ha, primary


def _use_openbao(ha, ref="dhcp/site-a/ha-auth#password"):
    ha.ha_basic_auth_password = ""
    ha.ha_basic_auth_password_backend = "vault"
    ha.ha_basic_auth_password_ref = ref
    ha.save()


PASSWORD_FILE = "/etc/kea/secrets/ha/auth-pair"


def _peer_password_files(server):
    hooks = server.to_kea_dict()["Dhcp4"]["hooks-libraries"]
    (ha_hook,) = [hook for hook in hooks if "high-availability" in hook.get("parameters", {})]
    peers = ha_hook["parameters"]["high-availability"][0]["peers"]
    assert all("basic-auth-password" not in peer for peer in peers)
    return {peer.get("basic-auth-password-file") for peer in peers}


def _ha_file(server):
    (entry,) = [entry for entry in server.secret_files() if entry.kind == "ha-password"]
    return entry


class TestRendering:
    def test_every_peer_names_the_password_file(self, pair):
        _ha, primary = pair

        assert _peer_password_files(primary) == {PASSWORD_FILE}

    def test_a_stored_password_is_a_gated_value(self, pair):
        _ha, primary = pair

        entry = _ha_file(primary)

        assert entry.path == PASSWORD_FILE
        assert entry.value == PASSWORD
        assert entry.permission == "netbox_dhcp_kea_plugin.view_secret_dhcpharelationship"

    def test_an_openbao_password_is_a_reference(self, pair):
        ha, primary = pair
        _use_openbao(ha)

        entry = _ha_file(primary)

        assert _peer_password_files(primary) == {PASSWORD_FILE}
        assert entry.reference == "${BAO:dhcp/site-a/ha-auth#password}"
        assert entry.value is None
        assert entry.permission is None

    def test_both_peers_get_the_same_file(self, pair):
        ha, primary = pair
        standby = ha.servers.exclude(pk=primary.pk).get()

        assert _ha_file(primary) == _ha_file(standby)

    def test_no_password_means_no_file(self, pair):
        ha, primary = pair
        ha.ha_basic_auth_user = ""
        ha.ha_basic_auth_password = ""
        ha.save()

        assert [entry.kind for entry in primary.secret_files()] == []


class TestValidation:
    def test_openbao_needs_a_reference_when_a_user_is_set(self, pair):
        ha, _primary = pair
        ha.ha_basic_auth_password = ""
        ha.ha_basic_auth_password_backend = "vault"

        with pytest.raises(ValidationError) as exc:
            ha.full_clean()

        assert "ha_basic_auth_password_ref" in exc.value.message_dict

    def test_a_malformed_reference_is_refused(self, pair):
        ha, _primary = pair
        ha.ha_basic_auth_password = ""
        ha.ha_basic_auth_password_backend = "vault"
        ha.ha_basic_auth_password_ref = "kv/dhcp/site-a/ha-auth#password"

        with pytest.raises(ValidationError) as exc:
            ha.full_clean()

        assert "ha_basic_auth_password_ref" in exc.value.message_dict

    def test_a_stored_password_left_behind_is_refused(self, pair):
        ha, _primary = pair
        ha.ha_basic_auth_password_backend = "vault"
        ha.ha_basic_auth_password_ref = "dhcp/site-a/ha-auth#password"

        with pytest.raises(ValidationError) as exc:
            ha.full_clean()

        assert "ha_basic_auth_password" in exc.value.message_dict

    def test_a_reference_without_a_user_is_refused(self, pair):
        ha, _primary = pair
        _use_openbao(ha)
        ha.ha_basic_auth_user = ""

        with pytest.raises(ValidationError) as exc:
            ha.full_clean()

        assert "ha_basic_auth_user" in exc.value.message_dict

    def test_a_valid_openbao_pair_passes(self, pair):
        ha, _primary = pair
        _use_openbao(ha)

        ha.full_clean()


class TestPermission:
    @pytest.fixture
    def viewer(self, db):
        from netbox_dhcp_kea_plugin.models import DHCPHARelationship, DHCPServer

        user = get_user_model().objects.create_user(username="ha-viewer", password="x")
        _grant(user, DHCPServer, "view")
        _grant(user, DHCPHARelationship, "view")
        return user

    @pytest.fixture
    def secret_viewer(self, viewer):
        from netbox_dhcp_kea_plugin.models import DHCPHARelationship

        _grant(viewer, DHCPHARelationship, "view", "view_secret")
        return viewer

    @staticmethod
    def _api(user):
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    @staticmethod
    def _url(name, server):
        return reverse(f"plugins-api:netbox_dhcp_kea_plugin-api:dhcpserver-{name}", args=[server.pk])

    def test_the_config_needs_no_permission(self, viewer, pair):
        _ha, primary = pair

        resp = self._api(viewer).get(self._url("kea-config", primary))

        assert resp.status_code == 200
        assert PASSWORD not in str(resp.data)

    def test_the_secret_files_refuse_without_the_permission(self, viewer, pair):
        _ha, primary = pair

        resp = self._api(viewer).get(self._url("secret-files", primary))

        assert resp.status_code == 403
        assert "view_secret_dhcpharelationship" in str(resp.data)

    def test_the_secret_files_carry_it_with_the_permission(self, secret_viewer, pair):
        _ha, primary = pair

        resp = self._api(secret_viewer).get(self._url("secret-files", primary))

        assert resp.status_code == 200
        assert resp.data["files"] == [{"path": PASSWORD_FILE, "kind": "ha-password", "value": PASSWORD}]

    def test_an_openbao_password_needs_no_permission(self, viewer, pair):
        ha, primary = pair
        _use_openbao(ha)

        resp = self._api(viewer).get(self._url("secret-files", primary))

        assert resp.status_code == 200
        assert resp.data["files"] == [
            {"path": PASSWORD_FILE, "kind": "ha-password", "reference": "${BAO:dhcp/site-a/ha-auth#password}"}
        ]

    def test_the_relationship_hides_the_password_without_the_permission(self, viewer, pair):
        ha, _primary = pair
        url = reverse("plugins-api:netbox_dhcp_kea_plugin-api:dhcpharelationship-detail", args=[ha.pk])

        assert "ha_basic_auth_password" not in self._api(viewer).get(url).data

    def test_the_relationship_shows_it_with_the_permission(self, secret_viewer, pair):
        ha, _primary = pair
        url = reverse("plugins-api:netbox_dhcp_kea_plugin-api:dhcpharelationship-detail", args=[ha.pk])

        assert self._api(secret_viewer).get(url).data["ha_basic_auth_password"] == PASSWORD

    def test_the_config_tab_shows_no_password_and_lists_the_file(self, client, viewer, pair):
        _ha, primary = pair
        client.force_login(viewer)

        resp = client.get(reverse("plugins:netbox_dhcp_kea_plugin:dhcpserver_kea_config", args=[primary.pk]))

        assert resp.status_code == 200
        content = resp.content.decode()
        assert PASSWORD not in content
        assert PASSWORD_FILE in content

    def test_the_download_needs_no_permission(self, client, viewer, pair):
        _ha, primary = pair
        client.force_login(viewer)
        url = reverse("plugins:netbox_dhcp_kea_plugin:dhcpserver_kea_config", args=[primary.pk])

        resp = client.get(url, {"export": "kea-config"})

        assert resp.status_code == 200
        assert PASSWORD not in resp.content.decode()


class TestForm:
    """The form shows the password or the reference, whichever the backend uses."""

    @staticmethod
    def _form(**data):
        from netbox_dhcp_kea_plugin.forms import DHCPHARelationshipForm

        base = {
            "name": "form-pair",
            "mode": "hot-standby",
            "heartbeat_delay": 10000,
            "max_response_delay": 60000,
            "max_ack_delay": 10000,
            "max_unacked_clients": 10,
            "max_rejected_lease_updates": 10,
            "http_listener_threads": 0,
            "http_client_threads": 0,
            "ha_basic_auth_user": "kea",
        }
        return DHCPHARelationshipForm(data={**base, **data})

    def test_plaintext_shows_only_the_password(self):
        form = self._form(ha_basic_auth_password_backend="plaintext")

        assert "ha_basic_auth_password" in form.fields
        assert "ha_basic_auth_password_ref" not in form.fields

    def test_openbao_shows_only_the_reference(self):
        form = self._form(ha_basic_auth_password_backend="vault")

        assert "ha_basic_auth_password_ref" in form.fields
        assert "ha_basic_auth_password" not in form.fields

    @staticmethod
    def _edit(ha, **changes):
        """The edit form for `ha`, submitted with its own values and `changes`."""
        from netbox_dhcp_kea_plugin.forms import DHCPHARelationshipForm

        data = {
            "name": ha.name,
            "mode": ha.mode,
            "heartbeat_delay": ha.heartbeat_delay,
            "max_response_delay": ha.max_response_delay,
            "max_ack_delay": ha.max_ack_delay,
            "max_unacked_clients": ha.max_unacked_clients,
            "max_rejected_lease_updates": ha.max_rejected_lease_updates,
            "http_listener_threads": ha.http_listener_threads,
            "http_client_threads": ha.http_client_threads,
            "ha_basic_auth_user": ha.ha_basic_auth_user,
            **changes,
        }
        return DHCPHARelationshipForm(data=data, instance=ha)

    def test_switching_to_openbao_drops_the_stored_password(self, pair):
        ha, _primary = pair
        form = self._edit(
            ha, ha_basic_auth_password_backend="vault", ha_basic_auth_password_ref="dhcp/site-a/ha-auth#password"
        )

        assert form.is_valid(), form.errors
        form.save()
        ha.refresh_from_db()
        assert ha.ha_basic_auth_password == ""
        assert ha.ha_basic_auth_password_ref == "dhcp/site-a/ha-auth#password"

    def test_switching_back_to_plaintext_drops_the_reference(self, pair):
        ha, _primary = pair
        _use_openbao(ha)
        form = self._edit(ha, ha_basic_auth_password_backend="plaintext", ha_basic_auth_password="new-secret")

        assert form.is_valid(), form.errors
        form.save()
        ha.refresh_from_db()
        assert ha.ha_basic_auth_password == "new-secret"
        assert ha.ha_basic_auth_password_ref == ""
