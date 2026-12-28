"""The control socket and the Stork exporter under paths on one shared proxy port.

Without a shared port each is published on its own port, as before. With one, the
proxy plan lists a route per service instead, and the two port keys are empty so
that a deployment never binds both.
"""

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from netbox_dhcp_kea_plugin.models import DHCPServer, StorkAgentGroup, StorkServer
from tests.test_dhcpserver_form import _form_data

pytestmark = pytest.mark.django_db

CONTROL = {"name": "control", "path": "/control", "upstream_port": 8000, "upstream_path": "/"}
EXPORTER = {"name": "exporter", "path": "/metrics", "upstream_port": 9547, "upstream_path": "/metrics"}


@pytest.fixture
def agent_group(db):
    from ipam.models import IPAddress

    stork = StorkServer.objects.create(name="stork-a", ip_address=IPAddress.objects.create(address="10.0.9.1/24"))
    return StorkAgentGroup.objects.create(
        name="agents",
        stork_server=stork,
        operating_mode="both",
        agent_port=8081,
        prometheus_exporter_address="0.0.0.0",
        prometheus_exporter_port=9547,
    )


@pytest.fixture
def server(ha_pair_factory, agent_group):
    """A member of a proxied cluster with both services behind the proxy, and no shared port."""
    relationship, primary, _ = ha_pair_factory(
        "paths-cluster",
        primary={"name": "kea-a", "ha_address": "10.0.0.1", "pki_fqdn": "kea-a.pki.example.net"},
        partner={"name": "kea-b", "ha_address": "10.0.0.2", "pki_fqdn": "kea-b.pki.example.net"},
    )
    relationship.ha_proxy_enabled = True
    relationship.save()
    primary.stork_agent_group = agent_group
    primary.stork_proxy_enabled = True
    primary.ctrl_socket_type = "http"
    primary.ctrl_socket_http_address = "127.0.0.1"
    primary.ctrl_socket_http_port = 8000
    primary.ctrl_socket_proxy_enabled = True
    primary.save()
    return primary


def problems(server):
    with pytest.raises(ValidationError) as exc:
        server.full_clean()
    return exc.value.message_dict


class TestPlan:
    def test_without_a_shared_port_each_service_keeps_its_own(self, server):
        plan = server.ha_proxy

        assert (plan["ctrl_port"], plan["exporter_port"], plan["paths"]) == (8000, 9547, None)

    def test_with_a_shared_port_both_are_routes_and_neither_has_a_port(self, server):
        server.proxy_path_port = 443

        plan = server.ha_proxy

        assert plan["paths"] == {"port": 443, "routes": [CONTROL, EXPORTER]}
        assert (plan["ctrl_port"], plan["exporter_port"]) == (None, None)

    def test_a_service_that_is_not_proxied_has_no_route(self, server):
        server.proxy_path_port = 443
        server.ctrl_socket_proxy_enabled = False

        assert server.ha_proxy["paths"] == {"port": 443, "routes": [EXPORTER]}

    def test_a_shared_port_with_nothing_to_route_is_not_published(self, server):
        server.proxy_path_port = 443
        server.ctrl_socket_proxy_enabled = False
        server.stork_proxy_enabled = False

        assert server.ha_proxy["paths"] is None

    def test_a_path_moves_only_the_public_side(self, server):
        """Kea answers on any path and the exporter on /metrics alone, whatever they are published as."""
        server.proxy_path_port = 443
        server.ctrl_socket_proxy_path = "/kea/api"
        server.stork_proxy_path = "/kea/stats"

        routes = server.ha_proxy["paths"]["routes"]

        assert [(route["path"], route["upstream_path"]) for route in routes] == [
            ("/kea/api", "/"),
            ("/kea/stats", "/metrics"),
        ]

    def test_the_api_sets_the_fields_and_publishes_the_routes(self, server, api_client):
        url = reverse("plugins-api:netbox_dhcp_kea_plugin-api:dhcpserver-detail", args=[server.pk])

        resp = api_client.patch(url, {"proxy_path_port": 443, "ctrl_socket_proxy_path": "/kea"}, format="json")

        assert resp.status_code == 200, resp.data
        assert resp.data["stork_proxy_path"] == "/metrics"
        assert resp.data["ha_proxy"]["paths"]["routes"] == [{**CONTROL, "path": "/kea"}, EXPORTER]


class TestValidation:
    def test_a_shared_port_for_both_is_accepted(self, server):
        server.proxy_path_port = 443

        server.full_clean()

    @pytest.mark.parametrize("path", ["", "/", "control", "/control/", "/a b", "/a/../b", "/.", "/a?b", "/a#b", "/a\n"])
    def test_a_path_the_proxy_could_not_match_is_refused(self, server, path):
        server.ctrl_socket_proxy_path = path

        assert list(problems(server)) == ["ctrl_socket_proxy_path"]

    @pytest.mark.parametrize("port", [0, 65536])
    def test_a_port_outside_the_range_is_refused(self, server, port):
        server.proxy_path_port = port

        assert list(problems(server)) == ["proxy_path_port"]

    @pytest.mark.parametrize(("control", "exporter"), [("/kea", "/kea"), ("/kea", "/kea/stats"), ("/kea/api", "/kea")])
    def test_paths_that_overlap_are_refused(self, server, control, exporter):
        server.proxy_path_port = 443
        server.ctrl_socket_proxy_path = control
        server.stork_proxy_path = exporter

        assert list(problems(server)) == ["stork_proxy_path"]

    def test_paths_that_only_start_alike_are_accepted(self, server):
        server.proxy_path_port = 443
        server.ctrl_socket_proxy_path = "/kea"
        server.stork_proxy_path = "/kea-stats"

        server.full_clean()

    def test_paths_that_overlap_without_a_shared_port_do_not_matter(self, server):
        server.ctrl_socket_proxy_path = server.stork_proxy_path = "/kea"

        server.full_clean()

    @pytest.mark.parametrize(("port", "holder"), [(8080, "HA port"), (8081, "Stork agent port")])
    def test_a_port_another_listener_has_is_refused(self, server, port, holder):
        server.proxy_path_port = port

        assert holder in problems(server)["proxy_path_port"][0]

    def test_the_port_of_an_exporter_that_is_not_proxied_is_refused(self, server):
        server.stork_proxy_enabled = False
        server.proxy_path_port = 9547

        assert "Prometheus exporter" in problems(server)["proxy_path_port"][0]

    def test_the_port_of_a_control_socket_that_is_not_proxied_is_refused(self, server):
        server.ctrl_socket_proxy_enabled = False
        server.ctrl_socket_http_address = "10.0.0.1"
        server.proxy_path_port = 8000

        assert "control socket" in problems(server)["proxy_path_port"][0]

    def test_the_loopback_port_of_a_proxied_service_is_free_on_the_public_address(self, server):
        server.proxy_path_port = 9547

        server.full_clean()

    def test_the_agent_port_is_free_when_the_agent_only_exports(self, server, agent_group):
        agent_group.operating_mode = "prometheus-only"
        agent_group.save()
        server.proxy_path_port = 8081

        server.full_clean()

    def test_a_clash_does_not_matter_while_nothing_is_proxied(self, server):
        server.ctrl_socket_proxy_enabled = False
        server.stork_proxy_enabled = False
        server.proxy_path_port = 8080

        server.full_clean()


FIELDS = ("proxy_path_port", "ctrl_socket_proxy_path", "stork_proxy_path")

# control socket type, its proxy on, exporter proxy on, shared port -> the fields in the form
VISIBILITY = [
    ("http", False, False, 443, set()),
    ("http", True, False, None, {"proxy_path_port", "ctrl_socket_proxy_path"}),
    ("http", False, True, None, {"proxy_path_port", "stork_proxy_path"}),
    ("http", True, False, 443, {"proxy_path_port", "ctrl_socket_proxy_path"}),
    ("http", False, True, 443, {"proxy_path_port", "stork_proxy_path"}),
    ("http", True, True, 443, set(FIELDS)),
    ("unix", True, False, 443, set()),
    ("unix", True, True, 443, {"proxy_path_port", "stork_proxy_path"}),
]


def configure(server, socket, control, exporter, port):
    server.ctrl_socket_type = socket
    server.ctrl_socket_unix_path = "/run/kea/kea4.sock"
    server.ctrl_socket_proxy_enabled = control
    server.stork_proxy_enabled = exporter
    server.proxy_path_port = port
    server.save()


@pytest.mark.parametrize(("socket", "control", "exporter", "port", "shown"), VISIBILITY)
class TestVisibility:
    def test_the_form_shows_the_port_and_the_path_of_each_proxy(
        self, server, admin_client, socket, control, exporter, port, shown
    ):
        configure(server, socket, control, exporter, port)

        page = admin_client.get(reverse("plugins:netbox_dhcp_kea_plugin:dhcpserver_edit", args=[server.pk]))

        assert {name for name in FIELDS if f'name="{name}"' in page.text} == shown

    def test_the_server_page_leaves_out_a_path_without_a_port(
        self, server, admin_client, socket, control, exporter, port, shown
    ):
        configure(server, socket, control, exporter, port)
        labels = {
            "proxy_path_port": "Shared Proxy Port",
            "ctrl_socket_proxy_path": "Control Socket Path",
            "stork_proxy_path": "Stork Exporter Path",
        }

        page = admin_client.get(server.get_absolute_url())

        in_use = shown if port else shown & {"proxy_path_port"}
        assert {name for name, label in labels.items() if label in page.text} == in_use


class TestRedraw:
    """Ticking a switch draws the form again with what is typed in it, as a GET request."""

    def _redraw(self, client, server, **data):
        url = reverse("plugins:netbox_dhcp_kea_plugin:dhcpserver_edit", args=[server.pk])
        values = {**_form_data(server), "ctrl_socket_http_address": "127.0.0.1", "ctrl_socket_http_port": 8000, **data}
        page = client.get(url, values, HTTP_HX_REQUEST="true").text
        return {name for name in FIELDS if f'name="{name}"' in page}, page

    def test_ticking_a_switch_shows_the_port_and_its_path(self, server, admin_client):
        configure(server, "http", False, False, None)

        shown, page = self._redraw(admin_client, server, ctrl_socket_proxy_enabled="on")

        assert shown == {"proxy_path_port", "ctrl_socket_proxy_path"}
        assert 'value="/control"' in page

    def test_ticking_the_other_switch_keeps_what_is_typed(self, server, admin_client):
        configure(server, "http", True, False, None)

        shown, page = self._redraw(
            admin_client,
            server,
            ctrl_socket_proxy_enabled="on",
            stork_proxy_enabled="on",
            proxy_path_port="8443",
            ctrl_socket_proxy_path="/kea",
        )

        assert shown == set(FIELDS)
        assert 'value="/kea"' in page
        assert 'value="8443"' in page

    def test_unticking_the_switches_hides_everything(self, server, admin_client):
        """A browser leaves an unticked box out of the request, so the stored value must not come back."""
        configure(server, "http", True, True, 443)

        shown, page = self._redraw(admin_client, server, proxy_path_port="443")

        assert shown == set()
        for switch in ("ctrl_socket_proxy_enabled", "stork_proxy_enabled"):
            box = page.split(f'name="{switch}"')[1].split(">")[0]
            assert "checked" not in box

    def test_the_edit_page_keeps_its_scroll_position(self, server, admin_client):
        """Without this rule the browser follows the replaced form to the bottom of the page."""
        page = admin_client.get(reverse("plugins:netbox_dhcp_kea_plugin:dhcpserver_edit", args=[server.pk])).text

        head = page.split("</head>")[0]
        assert "#form_fields { overflow-anchor: none; }" in head


class TestSaving:
    @pytest.fixture(autouse=True)
    def without_ha_proxy(self, server):
        """The HA proxy asks for a PKI record, which these tests are not about."""
        server.ha_relationship.ha_proxy_enabled = False
        server.ha_relationship.save()

    def _form(self, server, **data):
        from netbox_dhcp_kea_plugin.forms import DHCPServerForm

        values = {
            **_form_data(server),
            "ctrl_socket_http_address": "127.0.0.1",
            "ctrl_socket_http_port": 8000,
            "ctrl_socket_auth_password_backend": "plaintext",
            "ha_relationship": server.ha_relationship_id,
            "ha_role": server.ha_role,
            "ha_address": server.ha_address,
            "stork_agent_group": server.stork_agent_group_id,
            "pki_record": server.pki_record_id or "",
            **data,
        }
        return DHCPServerForm(data=values, instance=server)

    def test_what_is_hidden_keeps_its_value_and_raises_nothing(self, server):
        """The stored port would clash with the HA port, which the form no longer shows."""
        DHCPServer.objects.filter(pk=server.pk).update(proxy_path_port=8080, stork_proxy_path="/stats")
        server.refresh_from_db()
        form = self._form(server)

        assert form.is_valid(), form.errors
        form.save()
        server.refresh_from_db()
        assert (server.proxy_path_port, server.stork_proxy_path) == (8080, "/stats")
        assert server.ctrl_socket_proxy_enabled is False

    def test_a_clash_is_reported_on_the_field_that_shows(self, server):
        form = self._form(server, stork_proxy_enabled="on", proxy_path_port=8080, stork_proxy_path="/metrics")

        assert not form.is_valid()
        assert list(form.errors) == ["proxy_path_port"]

    def test_the_port_and_the_paths_are_saved(self, server):
        form = self._form(
            server,
            ctrl_socket_proxy_enabled="on",
            stork_proxy_enabled="on",
            proxy_path_port=443,
            ctrl_socket_proxy_path="/kea",
            stork_proxy_path="/stats",
        )

        assert form.is_valid(), form.errors
        form.save()
        server.refresh_from_db()
        assert (server.proxy_path_port, server.ctrl_socket_proxy_path, server.stork_proxy_path) == (
            443,
            "/kea",
            "/stats",
        )

    def test_a_form_sent_before_its_paths_are_drawn_keeps_the_stored_ones(self, server):
        """Saving right after ticking a switch sends the switch, but not the fields it adds."""
        DHCPServer.objects.filter(pk=server.pk).update(stork_proxy_path="/stats")
        server.refresh_from_db()

        form = self._form(server, ctrl_socket_proxy_enabled="on", stork_proxy_enabled="on", proxy_path_port=443)

        assert form.is_valid(), form.errors
        form.save()
        server.refresh_from_db()
        assert (server.proxy_path_port, server.ctrl_socket_proxy_path, server.stork_proxy_path) == (
            443,
            "/control",
            "/stats",
        )

    def test_a_form_sent_before_its_port_is_drawn_keeps_the_stored_one(self, server):
        DHCPServer.objects.filter(pk=server.pk).update(proxy_path_port=443)
        server.refresh_from_db()

        form = self._form(server, stork_proxy_enabled="on")

        assert form.is_valid(), form.errors
        form.save()
        server.refresh_from_db()
        assert server.proxy_path_port == 443

    def test_an_emptied_port_is_cleared(self, server):
        DHCPServer.objects.filter(pk=server.pk).update(proxy_path_port=443)
        server.refresh_from_db()

        form = self._form(server, stork_proxy_enabled="on", proxy_path_port="", stork_proxy_path="/metrics")

        assert form.is_valid(), form.errors
        form.save()
        server.refresh_from_db()
        assert server.proxy_path_port is None

    def test_the_bulk_edit_sets_and_clears_the_shared_port(self):
        from netbox_dhcp_kea_plugin.forms import DHCPServerBulkEditForm

        assert "proxy_path_port" in DHCPServerBulkEditForm().fields
        assert "proxy_path_port" in DHCPServerBulkEditForm.nullable_fields
