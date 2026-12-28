"""Secrets are files Kea reads: their paths, the control socket's credentials, and secret-files."""

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.urls import reverse
from rest_framework.test import APIClient

pytestmark = pytest.mark.django_db

APP = "netbox_dhcp_kea_plugin"
CONTROL_PASSWORD = "control-pass-1"


def _grant(user, model, *actions):
    from core.models import ObjectType
    from users.models import ObjectPermission

    permission = ObjectPermission.objects.create(
        name=f"perm-{user.pk}-{model.__name__}-{'-'.join(actions)}", actions=list(actions)
    )
    permission.users.add(user)
    permission.object_types.add(ObjectType.objects.get_for_model(model))


@pytest.fixture
def secret_dir(monkeypatch):
    def set_dir(value):
        monkeypatch.setitem(settings.PLUGINS_CONFIG[APP], "kea_secret_dir", value)

    return set_dir


@pytest.fixture
def http_server(dhcp_server):
    """A server with an authenticated HTTP control socket."""
    dhcp_server.ctrl_socket_type = "http"
    dhcp_server.ctrl_socket_auth_user = "stork-api"
    dhcp_server.ctrl_socket_auth_password = CONTROL_PASSWORD
    dhcp_server.full_clean()
    dhcp_server.save()
    return dhcp_server


class TestPaths:
    @pytest.mark.parametrize(
        ("name", "expected"),
        [
            ("key.example.com.", "key.example.com"),
            ("Primary DC HA", "Primary-DC-HA"),
            ("a/../b", "a-..-b"),
            ("..hidden", "hidden"),
            ("kea_a-1", "kea_a-1"),
        ],
    )
    def test_a_name_becomes_a_safe_file_name(self, name, expected):
        from netbox_dhcp_kea_plugin.secret_files import file_name

        assert file_name(name) == expected

    @pytest.mark.parametrize("name", ["", ".", "..", "/", "///"])
    def test_a_name_with_nothing_left_is_refused(self, name):
        from netbox_dhcp_kea_plugin.secret_files import SecretFileError, file_name

        with pytest.raises(SecretFileError):
            file_name(name)

    def test_every_path_is_under_the_directory(self, secret_dir, http_server):
        from netbox_dhcp_kea_plugin import secret_files

        secret_dir("/srv/kea/secrets")

        for entry in secret_files.control_socket_files(http_server):
            assert entry.path.startswith("/srv/kea/secrets/control/")
            assert ".." not in entry.path.split("/")

    @pytest.mark.parametrize("value", ["/etc/kea/secrets", "/srv/kea-secrets"])
    def test_a_clean_directory_is_accepted(self, secret_dir, value):
        from netbox_dhcp_kea_plugin import DHCPKEAConfig

        secret_dir(value)

        DHCPKEAConfig._validate_kea_secret_dir()

    @pytest.mark.parametrize(
        "value", ["", "/", "etc/kea", "/etc/kea/", "/etc/../kea", "/etc/./kea", "//etc/kea", "/etc//kea", None]
    )
    def test_anything_else_stops_netbox(self, secret_dir, value):
        from netbox_dhcp_kea_plugin import DHCPKEAConfig

        secret_dir(value)

        with pytest.raises(ImproperlyConfigured, match="kea_secret_dir"):
            DHCPKEAConfig._validate_kea_secret_dir()


class TestControlSocket:
    def test_the_socket_reads_its_credentials_from_files(self, http_server):
        (socket,) = http_server.to_kea_dict()["Dhcp4"]["control-sockets"]

        assert socket["authentication"] == {
            "type": "basic",
            "realm": "kea-control",
            "directory": f"/etc/kea/secrets/control/{http_server.name}",
            "clients": [{"user-file": "user", "password-file": "password"}],
        }
        assert CONTROL_PASSWORD not in str(socket)

    def test_no_user_means_no_authentication(self, dhcp_server):
        dhcp_server.ctrl_socket_type = "http"
        dhcp_server.save()

        (socket,) = dhcp_server.to_kea_dict()["Dhcp4"]["control-sockets"]

        assert "authentication" not in socket
        assert dhcp_server.secret_files() == []

    def test_a_unix_socket_has_no_files(self, dhcp_server):
        dhcp_server.ctrl_socket_type = "unix"
        dhcp_server.ctrl_socket_auth_user = "stork-api"
        dhcp_server.save()

        assert dhcp_server.secret_files() == []

    def test_a_blank_stored_password_is_generated(self, dhcp_server):
        dhcp_server.ctrl_socket_type = "http"
        dhcp_server.ctrl_socket_auth_user = "stork-api"
        dhcp_server.save()

        assert len(dhcp_server.ctrl_socket_auth_password) >= 32

    def test_the_files_hold_the_user_and_the_gated_password(self, http_server):
        user, password = http_server.secret_files()

        assert (user.kind, user.value, user.permission) == ("control-user", "stork-api", None)
        assert user.path == f"/etc/kea/secrets/control/{http_server.name}/user"
        assert (password.kind, password.value) == ("control-password", CONTROL_PASSWORD)
        assert password.permission == "netbox_dhcp_kea_plugin.view_secret_dhcpserver"

    def test_an_openbao_password_is_a_reference(self, http_server):
        http_server.ctrl_socket_auth_password = ""
        http_server.ctrl_socket_auth_password_backend = "vault"
        http_server.ctrl_socket_auth_password_ref = "dhcp/site-a/kea-control#password"
        http_server.full_clean()
        http_server.save()

        _user, password = http_server.secret_files()

        assert password.reference == "${BAO:dhcp/site-a/kea-control#password}"
        assert password.permission is None


class TestControlSocketValidation:
    def test_kea_3_0_accepts_an_unauthenticated_http_socket(self, dhcp_server):
        dhcp_server.ctrl_socket_type = "http"

        dhcp_server.full_clean()

    def test_kea_3_2_refuses_it(self, dhcp_server):
        dhcp_server.ctrl_socket_type = "http"
        dhcp_server.kea_version = "3.2"

        with pytest.raises(ValidationError) as exc:
            dhcp_server.full_clean()

        assert "refuses an HTTP control socket" in exc.value.message_dict["ctrl_socket_auth_user"][0]

    def test_kea_3_2_accepts_it_with_a_user(self, dhcp_server):
        dhcp_server.ctrl_socket_type = "http"
        dhcp_server.kea_version = "3.2.1"
        dhcp_server.ctrl_socket_auth_user = "stork-api"

        dhcp_server.full_clean()

    def test_a_colon_in_the_user_is_refused(self, dhcp_server):
        dhcp_server.ctrl_socket_type = "http"
        dhcp_server.ctrl_socket_auth_user = "stork:api"

        with pytest.raises(ValidationError) as exc:
            dhcp_server.full_clean()

        assert "ctrl_socket_auth_user" in exc.value.message_dict

    def test_a_password_without_a_user_is_refused(self, dhcp_server):
        dhcp_server.ctrl_socket_auth_password = "orphan"

        with pytest.raises(ValidationError) as exc:
            dhcp_server.full_clean()

        assert "ctrl_socket_auth_user" in exc.value.message_dict

    def test_openbao_needs_a_reference(self, dhcp_server):
        dhcp_server.ctrl_socket_type = "http"
        dhcp_server.ctrl_socket_auth_user = "stork-api"
        dhcp_server.ctrl_socket_auth_password_backend = "vault"

        with pytest.raises(ValidationError) as exc:
            dhcp_server.full_clean()

        assert "ctrl_socket_auth_password_ref" in exc.value.message_dict

    def test_a_malformed_reference_is_refused(self, dhcp_server):
        dhcp_server.ctrl_socket_type = "http"
        dhcp_server.ctrl_socket_auth_user = "stork-api"
        dhcp_server.ctrl_socket_auth_password_backend = "vault"
        dhcp_server.ctrl_socket_auth_password_ref = "kv/dhcp/a#b"

        with pytest.raises(ValidationError) as exc:
            dhcp_server.full_clean()

        assert "ctrl_socket_auth_password_ref" in exc.value.message_dict

    def test_raising_a_pair_to_3_2_checks_its_members(self, dhcp_server_factory):
        from netbox_dhcp_kea_plugin.models import DHCPHARelationship

        ha = DHCPHARelationship.objects.create(name="sock-pair", mode="hot-standby")
        member = dhcp_server_factory(
            name="sock-1", ip_suffix=130, ha_relationship=ha, ha_role="primary", ha_address="10.80.0.1"
        )
        member.ctrl_socket_type = "http"
        member.save()
        ha.kea_version = "3.2"

        with pytest.raises(ValidationError) as exc:
            ha.full_clean()

        assert "sock-1" in exc.value.message_dict["kea_version"][0]

    def test_raising_a_pair_to_3_2_leaves_a_member_with_its_own_version_alone(self, dhcp_server_factory):
        from netbox_dhcp_kea_plugin.models import DHCPHARelationship

        ha = DHCPHARelationship.objects.create(name="sock-mixed", mode="hot-standby")
        member = dhcp_server_factory(
            name="sock-2", ip_suffix=131, ha_relationship=ha, ha_role="primary", ha_address="10.80.0.2"
        )
        member.ctrl_socket_type = "http"
        member.kea_version = "3.0"
        member.save()
        ha.kea_version = "3.2"

        ha.full_clean()

    def test_only_the_member_on_3_2_needs_a_user(self, dhcp_server_factory):
        """During an upgrade one member runs 3.2 and its peer still 3.0."""
        from netbox_dhcp_kea_plugin.models import DHCPHARelationship

        ha = DHCPHARelationship.objects.create(name="sock-upgrade", mode="hot-standby", kea_version="3.0")
        upgraded = dhcp_server_factory(
            name="sock-3", ip_suffix=132, ha_relationship=ha, ha_role="primary", ha_address="10.80.0.3"
        )
        waiting = dhcp_server_factory(
            name="sock-4", ip_suffix=133, ha_relationship=ha, ha_role="standby", ha_address="10.80.0.4"
        )
        for member in (upgraded, waiting):
            member.ctrl_socket_type = "http"
            member.save()
        upgraded.kea_version = "3.2"

        waiting.full_clean()
        with pytest.raises(ValidationError) as exc:
            upgraded.full_clean()

        assert "refuses an HTTP control socket" in exc.value.message_dict["ctrl_socket_auth_user"][0]


class TestServerList:
    def test_it_names_what_the_config_names(self, http_server, dhcp_server_factory):
        from netbox_dhcp_kea_plugin.models import DHCPHARelationship

        ha = DHCPHARelationship.objects.create(
            name="files-pair", mode="hot-standby", ha_basic_auth_user="kea", ha_basic_auth_password="ha-pass"
        )
        http_server.ha_relationship = ha
        http_server.ha_role = "primary"
        http_server.ha_address = "10.90.0.1"
        http_server.save()

        config = http_server.to_kea_dict()["Dhcp4"]
        (socket,) = config["control-sockets"]
        auth = socket["authentication"]
        (ha_hook,) = [hook for hook in config["hooks-libraries"] if "parameters" in hook]
        named = {f"{auth['directory']}/{auth['clients'][0]['user-file']}"}
        named.add(f"{auth['directory']}/{auth['clients'][0]['password-file']}")
        named |= {peer["basic-auth-password-file"] for peer in ha_hook["parameters"]["high-availability"][0]["peers"]}

        assert {entry.path for entry in http_server.secret_files()} == named

    def test_two_secrets_on_one_path_are_refused(self, http_server):
        from netbox_dhcp_kea_plugin import secret_files

        path = "/etc/kea/secrets/tsig/same"
        first = secret_files.SecretFile(path, "tsig", "key-a", value="x")
        second = secret_files.SecretFile(path, "tsig", "key-b", value="y")

        with pytest.raises(secret_files.SecretFileError, match="would both be written"):
            secret_files._checked([first, second])

    def test_the_same_secret_twice_is_listed_once(self):
        from netbox_dhcp_kea_plugin import secret_files

        entry = secret_files.SecretFile("/etc/kea/secrets/tsig/k", "tsig", "key-a", value="x")

        assert secret_files._checked([entry, entry]) == [entry]


class TestAPI:
    @pytest.fixture
    def viewer(self, db):
        from netbox_dhcp_kea_plugin.models import DHCPServer

        user = get_user_model().objects.create_user(username="files-viewer", password="x")
        _grant(user, DHCPServer, "view")
        return user

    @staticmethod
    def _api(user):
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    @staticmethod
    def _url(name, server):
        return reverse(f"plugins-api:netbox_dhcp_kea_plugin-api:dhcpserver-{name}", args=[server.pk])

    def test_a_server_without_secrets_lists_nothing(self, viewer, dhcp_server):
        resp = self._api(viewer).get(self._url("secret-files", dhcp_server))

        assert resp.status_code == 200
        assert resp.data == {"directory": "/etc/kea/secrets", "files": []}

    def test_a_stored_password_needs_the_permission(self, viewer, http_server):
        resp = self._api(viewer).get(self._url("secret-files", http_server))

        assert resp.status_code == 403
        assert "view_secret_dhcpserver" in str(resp.data)

    def test_with_the_permission_it_lists_both_files(self, viewer, http_server):
        from netbox_dhcp_kea_plugin.models import DHCPServer

        _grant(viewer, DHCPServer, "view", "view_secret")

        resp = self._api(viewer).get(self._url("secret-files", http_server))

        assert resp.status_code == 200
        directory = f"/etc/kea/secrets/control/{http_server.name}"
        assert resp.data["files"] == [
            {"path": f"{directory}/user", "kind": "control-user", "value": "stork-api"},
            {"path": f"{directory}/password", "kind": "control-password", "value": CONTROL_PASSWORD},
        ]

    def test_the_serializer_hides_the_password_without_the_permission(self, viewer, http_server):
        resp = self._api(viewer).get(
            reverse("plugins-api:netbox_dhcp_kea_plugin-api:dhcpserver-detail", args=[http_server.pk])
        )

        assert resp.data["ctrl_socket_auth_user"] == "stork-api"
        assert "ctrl_socket_auth_password" not in resp.data


class TestForm:
    @staticmethod
    def _form(**data):
        from netbox_dhcp_kea_plugin.forms import DHCPServerForm

        return DHCPServerForm(data=data or None)

    def test_a_new_http_server_suggests_a_stork_user(self):
        form = self._form(ctrl_socket_type="http")

        assert form.fields["ctrl_socket_auth_user"].initial == "stork-api"

    def test_plaintext_shows_only_the_password(self):
        form = self._form(ctrl_socket_type="http", ctrl_socket_auth_password_backend="plaintext")

        assert "ctrl_socket_auth_password" in form.fields
        assert "ctrl_socket_auth_password_ref" not in form.fields

    def test_openbao_shows_only_the_reference(self):
        form = self._form(ctrl_socket_type="http", ctrl_socket_auth_password_backend="vault")

        assert "ctrl_socket_auth_password_ref" in form.fields
        assert "ctrl_socket_auth_password" not in form.fields

    def test_no_http_socket_shows_no_credentials(self):
        form = self._form(ctrl_socket_type="unix")

        assert "ctrl_socket_auth_user" not in form.fields
