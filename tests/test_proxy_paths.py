"""The control socket and the Stork exporter under paths on one shared proxy port.

Each setting has one owner. The HA relationship turns the reverse proxy on and holds
the shared port. The Stork agent group holds the exporter's proxy switch and path, for
all its servers. The DHCP server holds the proxy switch and path of its control socket.

Without a shared port each service is published on its own port. With one, the proxy
plan lists a route per service instead, and the two port keys are empty so that a
deployment never binds both.
"""

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse

from netbox_dhcp_kea_plugin.models import DHCPHARelationship, DHCPServer, StorkAgentGroup, StorkServer
from tests.test_dhcpserver_form import _form_data

pytestmark = pytest.mark.django_db

CONTROL = {"name": "control", "path": "/control", "upstream_port": 8000, "upstream_path": "/"}
EXPORTER = {"name": "exporter", "path": "/metrics", "upstream_port": 9547, "upstream_path": "/metrics"}


@pytest.fixture
def agent_group(db):
    """A group whose exporter goes behind the proxy where a host has one."""
    from ipam.models import IPAddress

    stork = StorkServer.objects.create(name="stork-a", ip_address=IPAddress.objects.create(address="10.0.9.1/24"))
    return StorkAgentGroup.objects.create(
        name="agents",
        stork_server=stork,
        operating_mode="both",
        agent_port=8081,
        prometheus_exporter_address="0.0.0.0",
        prometheus_exporter_port=9547,
        prometheus_exporter_proxy_enabled=True,
    )


@pytest.fixture
def server(ha_pair_factory, agent_group):
    """A member of a proxied cluster with both services behind the proxy, and no shared port.

    ``server.ha_relationship`` and ``server.stork_agent_group`` are the objects the
    tests change, so a change there is what the server sees.
    """
    relationship, primary, _ = ha_pair_factory(
        "paths-cluster",
        primary={"name": "kea-a", "ha_address": "10.0.0.1", "pki_fqdn": "kea-a.pki.example.net"},
        partner={"name": "kea-b", "ha_address": "10.0.0.2", "pki_fqdn": "kea-b.pki.example.net"},
    )
    relationship.ha_proxy_enabled = True
    relationship.save()
    assert primary.ha_relationship is relationship
    primary.stork_agent_group = agent_group
    primary.ctrl_socket_type = "http"
    primary.ctrl_socket_http_address = "127.0.0.1"
    primary.ctrl_socket_http_port = 8000
    primary.ctrl_socket_proxy_enabled = True
    primary.save()
    return primary


def problems(instance):
    with pytest.raises(ValidationError) as exc:
        instance.full_clean()
    return exc.value.message_dict


class TestPlan:
    def test_without_a_shared_port_each_service_keeps_its_own(self, server):
        plan = server.ha_proxy

        assert (plan["ctrl_port"], plan["exporter_port"], plan["paths"]) == (8000, 9547, None)

    def test_with_a_shared_port_both_are_routes_and_neither_has_a_port(self, server):
        server.ha_relationship.proxy_path_port = 443

        plan = server.ha_proxy

        assert plan["paths"] == {"port": 443, "routes": [CONTROL, EXPORTER]}
        assert (plan["ctrl_port"], plan["exporter_port"]) == (None, None)

    def test_a_control_socket_that_is_not_proxied_has_no_route(self, server):
        server.ha_relationship.proxy_path_port = 443
        server.ctrl_socket_proxy_enabled = False

        assert server.ha_proxy["paths"] == {"port": 443, "routes": [EXPORTER]}

    def test_an_exporter_that_is_not_proxied_has_no_route(self, server):
        server.ha_relationship.proxy_path_port = 443
        server.stork_agent_group.prometheus_exporter_proxy_enabled = False

        plan = server.ha_proxy

        assert plan["paths"] == {"port": 443, "routes": [CONTROL]}
        assert plan["exporter_port"] is None

    def test_a_shared_port_with_nothing_to_route_is_not_published(self, server):
        server.ha_relationship.proxy_path_port = 443
        server.ctrl_socket_proxy_enabled = False
        server.stork_agent_group.prometheus_exporter_proxy_enabled = False

        assert server.ha_proxy["paths"] is None

    def test_a_path_moves_only_the_public_side(self, server):
        """Kea answers on any path and the exporter on /metrics alone, whatever they are published as."""
        server.ha_relationship.proxy_path_port = 443
        server.ctrl_socket_proxy_path = "/kea/api"
        server.stork_agent_group.prometheus_exporter_proxy_path = "/kea/stats"

        routes = server.ha_proxy["paths"]["routes"]

        assert [(route["path"], route["upstream_path"]) for route in routes] == [
            ("/kea/api", "/"),
            ("/kea/stats", "/metrics"),
        ]

    def test_a_stored_port_does_nothing_while_the_proxy_is_off(self, server):
        server.ha_relationship.proxy_path_port = 443
        server.ha_relationship.ha_proxy_enabled = False

        assert server.shared_proxy_port is None
        assert server.proxy_routes == []
        assert server.ha_proxy == {"enabled": False}

    def test_a_server_outside_a_proxied_relationship_has_no_exporter_behind_a_proxy(
        self, agent_group, dhcp_server_factory
    ):
        """One group serves hosts with a proxy and hosts without one."""
        plain = dhcp_server_factory(name="kea-plain", ip_suffix=50, stork_agent_group=agent_group)

        assert plain.exporter_proxied is False
        assert plain.ha_proxy == {"enabled": False}

    def test_the_api_sets_each_field_on_its_owner(self, server, api_client):
        relationship_url = reverse(
            "plugins-api:netbox_dhcp_kea_plugin-api:dhcpharelationship-detail", args=[server.ha_relationship_id]
        )
        group_url = reverse(
            "plugins-api:netbox_dhcp_kea_plugin-api:storkagentgroup-detail", args=[server.stork_agent_group_id]
        )
        server_url = reverse("plugins-api:netbox_dhcp_kea_plugin-api:dhcpserver-detail", args=[server.pk])

        on_relationship = api_client.patch(relationship_url, {"proxy_path_port": 443}, format="json")
        on_group = api_client.patch(group_url, {"prometheus_exporter_proxy_path": "/stats"}, format="json")
        on_server = api_client.patch(server_url, {"ctrl_socket_proxy_path": "/kea"}, format="json")

        assert on_relationship.status_code == 200, on_relationship.data
        assert on_relationship.data["proxy_path_port"] == 443
        assert on_group.status_code == 200, on_group.data
        assert on_group.data["prometheus_exporter_proxy_enabled"] is True
        assert on_server.status_code == 200, on_server.data
        assert on_server.data["ha_proxy"]["paths"] == {
            "port": 443,
            "routes": [{**CONTROL, "path": "/kea"}, {**EXPORTER, "path": "/stats"}],
        }

    def test_the_server_no_longer_has_the_fields_that_moved(self, server, api_client):
        url = reverse("plugins-api:netbox_dhcp_kea_plugin-api:dhcpserver-detail", args=[server.pk])

        data = api_client.get(url).data

        assert not {"stork_proxy_enabled", "stork_proxy_path", "proxy_path_port"} & set(data)


class TestValidation:
    def test_a_shared_port_for_both_is_accepted(self, server):
        server.ha_relationship.proxy_path_port = 443

        server.ha_relationship.full_clean()
        server.stork_agent_group.full_clean()
        server.full_clean()

    @pytest.mark.parametrize("path", ["", "/", "control", "/control/", "/a b", "/a/../b", "/.", "/a?b", "/a#b", "/a\n"])
    def test_a_path_the_proxy_could_not_match_is_refused(self, server, path):
        server.ctrl_socket_proxy_path = path
        server.stork_agent_group.prometheus_exporter_proxy_path = path

        assert list(problems(server)) == ["ctrl_socket_proxy_path"]
        assert list(problems(server.stork_agent_group)) == ["prometheus_exporter_proxy_path"]

    @pytest.mark.parametrize("port", [0, 65536])
    def test_a_port_outside_the_range_is_refused(self, server, port):
        server.ha_relationship.proxy_path_port = port

        assert list(problems(server.ha_relationship)) == ["proxy_path_port"]

    @pytest.mark.parametrize(("control", "exporter"), [("/kea", "/kea"), ("/kea", "/kea/stats"), ("/kea/api", "/kea")])
    def test_paths_that_overlap_are_refused_wherever_they_are_saved(self, server, control, exporter):
        DHCPHARelationship.objects.filter(pk=server.ha_relationship_id).update(proxy_path_port=443)
        server.ha_relationship.proxy_path_port = 443
        server.ctrl_socket_proxy_path = control
        server.stork_agent_group.prometheus_exporter_proxy_path = exporter

        # On the server, whose control socket path it is
        assert list(problems(server)) == ["ctrl_socket_proxy_path"]

        # On the group, which names the server its path clashes with
        DHCPServer.objects.filter(pk=server.pk).update(ctrl_socket_proxy_path=control)
        on_group = problems(server.stork_agent_group)
        assert list(on_group) == ["prometheus_exporter_proxy_path"]
        assert "kea-a" in on_group["prometheus_exporter_proxy_path"][0]

    def test_a_shared_port_is_refused_while_a_member_has_paths_that_overlap(self, server):
        """The paths only meet on a shared port, so setting one is what brings them together."""
        DHCPServer.objects.filter(pk=server.pk).update(ctrl_socket_proxy_path="/metrics")
        server.ha_relationship.proxy_path_port = 443

        on_relationship = problems(server.ha_relationship)

        assert list(on_relationship) == ["proxy_path_port"]
        assert "kea-a" in on_relationship["proxy_path_port"][0]

    def test_paths_that_only_start_alike_are_accepted(self, server):
        server.ha_relationship.proxy_path_port = 443
        server.ctrl_socket_proxy_path = "/kea"
        server.stork_agent_group.prometheus_exporter_proxy_path = "/kea-stats"

        server.full_clean()

    def test_paths_that_overlap_without_a_shared_port_do_not_matter(self, server):
        server.ctrl_socket_proxy_path = "/kea"
        server.stork_agent_group.prometheus_exporter_proxy_path = "/kea"
        DHCPServer.objects.filter(pk=server.pk).update(ctrl_socket_proxy_path="/kea")

        server.full_clean()
        server.stork_agent_group.full_clean()

    @pytest.mark.parametrize(("port", "holder"), [(8080, "HA port"), (8081, "Stork agent port")])
    def test_a_port_a_member_listens_on_is_refused(self, server, port, holder):
        server.ha_relationship.proxy_path_port = port

        reasons = problems(server.ha_relationship)["proxy_path_port"]

        assert any("kea-a" in reason and holder in reason for reason in reasons)

    def test_a_member_cannot_take_the_shared_port_for_its_ha_port(self, server):
        server.ha_relationship.proxy_path_port = 443
        server.ha_port = 443

        assert "443" in problems(server)["ha_port"][0]

    def test_a_group_cannot_take_the_shared_port_for_its_agent(self, server):
        DHCPHARelationship.objects.filter(pk=server.ha_relationship_id).update(proxy_path_port=443)
        server.stork_agent_group.agent_port = 443

        on_group = problems(server.stork_agent_group)

        assert list(on_group) == ["agent_port"]
        assert "kea-a" in on_group["agent_port"][0]

    def test_the_port_of_an_exporter_that_is_not_proxied_is_refused(self, server):
        """Turned off on the group, the exporter is back on the public address."""
        DHCPHARelationship.objects.filter(pk=server.ha_relationship_id).update(proxy_path_port=9547)
        server.stork_agent_group.prometheus_exporter_proxy_enabled = False

        on_group = problems(server.stork_agent_group)

        assert list(on_group) == ["prometheus_exporter_port"]
        assert "kea-a" in on_group["prometheus_exporter_port"][0]

    def test_the_port_of_a_control_socket_that_is_not_proxied_is_refused(self, server):
        server.ha_relationship.proxy_path_port = 8000
        server.ctrl_socket_proxy_enabled = False
        server.ctrl_socket_http_address = "10.0.0.1"

        assert "8000" in problems(server)["ctrl_socket_http_port"][0]

    def test_the_loopback_port_of_a_proxied_service_is_free_on_the_public_address(self, server):
        server.ha_relationship.proxy_path_port = 9547

        server.ha_relationship.full_clean()
        server.full_clean()

    def test_the_agent_port_is_free_when_the_agent_only_exports(self, server, agent_group):
        agent_group.operating_mode = "prometheus-only"
        agent_group.save()
        server.stork_agent_group.operating_mode = "prometheus-only"
        server.ha_relationship.proxy_path_port = 8081

        server.ha_relationship.full_clean()
        server.full_clean()

    def test_a_clash_does_not_matter_while_nothing_is_proxied(self, server):
        DHCPServer.objects.filter(pk=server.pk).update(ctrl_socket_proxy_enabled=False)
        StorkAgentGroup.objects.filter(pk=server.stork_agent_group_id).update(prometheus_exporter_proxy_enabled=False)
        server.ctrl_socket_proxy_enabled = False
        server.stork_agent_group.prometheus_exporter_proxy_enabled = False
        server.ha_relationship.proxy_path_port = 8080

        server.ha_relationship.full_clean()
        server.full_clean()

    def test_a_group_cannot_publish_on_a_shared_port_a_member_has_its_ha_port_on(self, server):
        """The port was free to share while nothing was published on it: the group's switch is what runs into it."""
        DHCPServer.objects.filter(pk=server.pk).update(ctrl_socket_proxy_enabled=False)
        StorkAgentGroup.objects.filter(pk=server.stork_agent_group_id).update(prometheus_exporter_proxy_enabled=False)
        DHCPHARelationship.objects.filter(pk=server.ha_relationship_id).update(proxy_path_port=8080)
        group = StorkAgentGroup.objects.get(pk=server.stork_agent_group_id)
        group.prometheus_exporter_proxy_enabled = True

        on_group = problems(group)

        assert list(on_group) == ["prometheus_exporter_proxy_enabled"]
        assert "kea-a" in on_group["prometheus_exporter_proxy_enabled"][0]
        assert "HA port" in on_group["prometheus_exporter_proxy_enabled"][0]

    def test_a_group_cannot_publish_on_a_shared_port_a_members_control_socket_has(self, server):
        DHCPServer.objects.filter(pk=server.pk).update(
            ctrl_socket_proxy_enabled=False, ctrl_socket_http_address="10.0.0.1"
        )
        StorkAgentGroup.objects.filter(pk=server.stork_agent_group_id).update(prometheus_exporter_proxy_enabled=False)
        DHCPHARelationship.objects.filter(pk=server.ha_relationship_id).update(proxy_path_port=8000)
        group = StorkAgentGroup.objects.get(pk=server.stork_agent_group_id)
        group.prometheus_exporter_proxy_enabled = True

        on_group = problems(group)

        assert list(on_group) == ["prometheus_exporter_proxy_enabled"]
        assert "HTTP control socket" in on_group["prometheus_exporter_proxy_enabled"][0]

    def test_a_group_that_publishes_nothing_is_not_held_to_a_members_clash(self, server):
        """A row saved before the check: the member's control socket is on the shared port, which is its HA port."""
        StorkAgentGroup.objects.filter(pk=server.stork_agent_group_id).update(prometheus_exporter_proxy_enabled=False)
        DHCPHARelationship.objects.filter(pk=server.ha_relationship_id).update(proxy_path_port=8080)
        group = StorkAgentGroup.objects.get(pk=server.stork_agent_group_id)
        group.description = "changed"

        group.full_clean()

    def test_a_stored_port_raises_nothing_while_the_proxy_is_off(self, server):
        server.ha_relationship.ha_proxy_enabled = False
        server.ha_relationship.proxy_path_port = 8080

        server.ha_relationship.full_clean()
        server.full_clean()

    def test_the_exporter_proxy_needs_a_group_that_runs_the_exporter(self, server):
        group = server.stork_agent_group
        group.operating_mode = "stork-only"

        assert list(problems(group)) == ["prometheus_exporter_proxy_enabled"]


def edit_page(client, view, instance, redraw=None):
    """The edit page of `instance`, or its form drawn again with the values `redraw`, as a switch would."""
    url = reverse(f"plugins:netbox_dhcp_kea_plugin:{view}_edit", args=[instance.pk])
    if redraw is not None:
        return client.get(url, redraw, HTTP_HX_REQUEST="true").text
    return client.get(url).text


def ticked(page, name):
    """Whether the box `name` of the form on `page` is ticked.

    NetBox draws a hidden field of the same name before each box, with an empty value,
    so that a form also sends the boxes that are not ticked.
    """
    return "checked" in page.split(f'type="checkbox" name="{name}"')[1].split(">")[0]


# What a form sends for a box, with NetBox's hidden field
TICKED = ["", "on"]
UNTICKED = ""


class TestRelationshipForm:
    """The shared port is offered while the reverse proxy is on."""

    def test_the_port_is_in_the_form_while_the_proxy_is_on(self, server, admin_client):
        assert 'name="proxy_path_port"' in edit_page(admin_client, "dhcpharelationship", server.ha_relationship)

    def test_the_port_is_not_in_the_form_while_the_proxy_is_off(self, server, admin_client):
        DHCPHARelationship.objects.filter(pk=server.ha_relationship_id).update(ha_proxy_enabled=False)

        assert 'name="proxy_path_port"' not in edit_page(admin_client, "dhcpharelationship", server.ha_relationship)

    def test_ticking_the_switch_shows_the_port(self, server, admin_client):
        DHCPHARelationship.objects.filter(pk=server.ha_relationship_id).update(ha_proxy_enabled=False)

        page = edit_page(
            admin_client,
            "dhcpharelationship",
            server.ha_relationship,
            redraw={"name": "paths-cluster", "ha_proxy_enabled": "on"},
        )

        assert 'name="proxy_path_port"' in page

    def test_unticking_the_switch_hides_the_port(self, server, admin_client):
        """A browser leaves an unticked box out of the request, so the stored value must not come back."""
        page = edit_page(admin_client, "dhcpharelationship", server.ha_relationship, redraw={"name": "paths-cluster"})

        assert 'name="proxy_path_port"' not in page
        assert not ticked(page, "ha_proxy_enabled")

    def test_the_page_shows_the_port_while_the_proxy_is_on(self, server, admin_client):
        DHCPHARelationship.objects.filter(pk=server.ha_relationship_id).update(proxy_path_port=443)

        assert "Shared Proxy Port" in admin_client.get(server.ha_relationship.get_absolute_url()).text

    def test_the_page_leaves_the_port_out_while_the_proxy_is_off(self, server, admin_client):
        DHCPHARelationship.objects.filter(pk=server.ha_relationship_id).update(
            proxy_path_port=443, ha_proxy_enabled=False
        )

        assert "Shared Proxy Port" not in admin_client.get(server.ha_relationship.get_absolute_url()).text

    def _form(self, relationship, **changes):
        from netbox_dhcp_kea_plugin.forms import DHCPHARelationshipForm

        data = {
            "name": relationship.name,
            "mode": relationship.mode,
            "heartbeat_delay": relationship.heartbeat_delay,
            "max_response_delay": relationship.max_response_delay,
            "max_ack_delay": relationship.max_ack_delay,
            "max_unacked_clients": relationship.max_unacked_clients,
            "max_rejected_lease_updates": relationship.max_rejected_lease_updates,
            "http_listener_threads": relationship.http_listener_threads,
            "http_client_threads": relationship.http_client_threads,
            "ha_basic_auth_password_backend": "plaintext",
            **changes,
        }
        return DHCPHARelationshipForm(data=data, instance=relationship)

    def _saved(self, form):
        assert form.is_valid(), form.errors
        return DHCPHARelationship.objects.get(pk=form.save().pk)

    def test_the_port_is_saved(self, server):
        form = self._form(server.ha_relationship, ha_proxy_enabled="on", proxy_path_port=443)

        assert self._saved(form).proxy_path_port == 443

    def test_a_port_a_member_listens_on_is_reported_on_the_port(self, server):
        form = self._form(server.ha_relationship, ha_proxy_enabled="on", proxy_path_port=8080)

        assert not form.is_valid()
        assert list(form.errors) == ["proxy_path_port"]

    def test_a_hidden_port_keeps_its_value_and_raises_nothing(self, server):
        """The stored port would clash with the HA port, which matters only while the proxy is on."""
        DHCPHARelationship.objects.filter(pk=server.ha_relationship_id).update(
            proxy_path_port=8080, ha_proxy_enabled=False
        )
        relationship = DHCPHARelationship.objects.get(pk=server.ha_relationship_id)

        assert self._saved(self._form(relationship)).proxy_path_port == 8080

    def test_a_form_sent_before_its_port_is_drawn_keeps_the_stored_one(self, server):
        """Saving right after ticking the switch sends the switch, but not the field it adds."""
        DHCPHARelationship.objects.filter(pk=server.ha_relationship_id).update(proxy_path_port=443)
        relationship = DHCPHARelationship.objects.get(pk=server.ha_relationship_id)

        assert self._saved(self._form(relationship, ha_proxy_enabled="on")).proxy_path_port == 443

    def test_an_emptied_port_is_cleared(self, server):
        DHCPHARelationship.objects.filter(pk=server.ha_relationship_id).update(proxy_path_port=443)
        relationship = DHCPHARelationship.objects.get(pk=server.ha_relationship_id)

        assert self._saved(self._form(relationship, ha_proxy_enabled="on", proxy_path_port="")).proxy_path_port is None


class TestAgentGroupForm:
    """The exporter's path is offered while its proxy switch is on."""

    def test_the_path_is_in_the_form_while_the_switch_is_on(self, agent_group, admin_client):
        page = edit_page(admin_client, "storkagentgroup", agent_group)

        assert 'name="prometheus_exporter_proxy_enabled"' in page
        assert 'name="prometheus_exporter_proxy_path"' in page

    def test_the_path_is_not_in_the_form_while_the_switch_is_off(self, agent_group, admin_client):
        StorkAgentGroup.objects.filter(pk=agent_group.pk).update(prometheus_exporter_proxy_enabled=False)

        page = edit_page(admin_client, "storkagentgroup", agent_group)

        assert 'name="prometheus_exporter_proxy_enabled"' in page
        assert 'name="prometheus_exporter_proxy_path"' not in page

    def test_ticking_the_switch_shows_the_path(self, agent_group, admin_client):
        StorkAgentGroup.objects.filter(pk=agent_group.pk).update(prometheus_exporter_proxy_enabled=False)

        page = edit_page(
            admin_client,
            "storkagentgroup",
            agent_group,
            redraw={"name": "agents", "prometheus_exporter_proxy_enabled": "on"},
        )

        assert 'name="prometheus_exporter_proxy_path"' in page
        assert 'value="/metrics"' in page

    def test_unticking_the_switch_hides_the_path(self, agent_group, admin_client):
        page = edit_page(admin_client, "storkagentgroup", agent_group, redraw={"name": "agents"})

        assert 'name="prometheus_exporter_proxy_path"' not in page
        assert not ticked(page, "prometheus_exporter_proxy_enabled")

    def test_a_redraw_keeps_the_other_boxes_as_they_are_in_the_form(self, agent_group, admin_client):
        """Both are stored ticked. The form sends each box, so the one unticked in it stays so."""
        StorkAgentGroup.objects.filter(pk=agent_group.pk).update(
            prometheus_per_subnet_stats=True, skip_tls_cert_verification=True
        )

        page = edit_page(
            admin_client,
            "storkagentgroup",
            agent_group,
            redraw={
                "name": "agents",
                "prometheus_exporter_proxy_enabled": TICKED,
                "prometheus_per_subnet_stats": UNTICKED,
                "skip_tls_cert_verification": TICKED,
            },
        )

        assert ticked(page, "prometheus_exporter_proxy_enabled")
        assert not ticked(page, "prometheus_per_subnet_stats")
        assert ticked(page, "skip_tls_cert_verification")

    def test_the_page_itself_ticks_what_is_stored(self, agent_group, admin_client):
        StorkAgentGroup.objects.filter(pk=agent_group.pk).update(prometheus_per_subnet_stats=True)

        assert ticked(edit_page(admin_client, "storkagentgroup", agent_group), "prometheus_per_subnet_stats")

    def test_the_page_shows_the_path_while_the_switch_is_on(self, agent_group, admin_client):
        page = admin_client.get(agent_group.get_absolute_url()).text

        assert "Exporter Reverse Proxy" in page
        assert "Exporter Path" in page

    def test_the_page_leaves_the_path_out_while_the_switch_is_off(self, agent_group, admin_client):
        StorkAgentGroup.objects.filter(pk=agent_group.pk).update(prometheus_exporter_proxy_enabled=False)

        page = admin_client.get(agent_group.get_absolute_url()).text

        assert "Exporter Reverse Proxy" in page
        assert "Exporter Path" not in page

    def _form(self, group, **changes):
        from netbox_dhcp_kea_plugin.forms import StorkAgentGroupForm

        data = {
            "name": group.name,
            "stork_server": group.stork_server_id,
            "operating_mode": group.operating_mode,
            "agent_port": group.agent_port,
            "prometheus_exporter_address": group.prometheus_exporter_address,
            "prometheus_exporter_port": group.prometheus_exporter_port,
            "log_level": group.log_level,
            **changes,
        }
        return StorkAgentGroupForm(data=data, instance=group)

    def _saved(self, form):
        assert form.is_valid(), form.errors
        return StorkAgentGroup.objects.get(pk=form.save().pk)

    def test_the_switch_and_the_path_are_saved(self, agent_group):
        form = self._form(agent_group, prometheus_exporter_proxy_enabled="on", prometheus_exporter_proxy_path="/stats")

        saved = self._saved(form)

        assert (saved.prometheus_exporter_proxy_enabled, saved.prometheus_exporter_proxy_path) == (True, "/stats")

    def test_a_form_sent_before_its_path_is_drawn_keeps_the_stored_one(self, agent_group):
        StorkAgentGroup.objects.filter(pk=agent_group.pk).update(prometheus_exporter_proxy_path="/stats")
        group = StorkAgentGroup.objects.get(pk=agent_group.pk)

        saved = self._saved(self._form(group, prometheus_exporter_proxy_enabled="on"))

        assert saved.prometheus_exporter_proxy_path == "/stats"

    def test_a_hidden_path_keeps_its_value(self, agent_group):
        StorkAgentGroup.objects.filter(pk=agent_group.pk).update(prometheus_exporter_proxy_path="/stats")
        group = StorkAgentGroup.objects.get(pk=agent_group.pk)

        saved = self._saved(self._form(group))

        assert (saved.prometheus_exporter_proxy_enabled, saved.prometheus_exporter_proxy_path) == (False, "/stats")


MOVED = ("stork_proxy_enabled", "stork_proxy_path", "proxy_path_port")


class TestServerForm:
    """The server keeps the proxy switch and the path of its control socket."""

    @pytest.fixture(autouse=True)
    def typed_identity(self, monkeypatch, settings):
        """The record picker would ask for a DNS record, which these tests are not about."""
        monkeypatch.setitem(settings.PLUGINS_CONFIG["netbox_dhcp_kea_plugin"], "enable_netbox_dns", False)

    def _redraw(self, client, server, **data):
        values = {**_form_data(server), "ctrl_socket_http_address": "127.0.0.1", "ctrl_socket_http_port": 8000, **data}
        return edit_page(client, "dhcpserver", server, redraw=values)

    def test_the_form_has_none_of_the_fields_that_moved(self, server, admin_client):
        page = edit_page(admin_client, "dhcpserver", server)

        assert not [name for name in MOVED if f'name="{name}"' in page]
        assert 'name="ctrl_socket_proxy_path"' in page

    def test_the_bulk_edit_has_none_of_the_fields_that_moved(self):
        from netbox_dhcp_kea_plugin.forms import DHCPServerBulkEditForm

        assert not set(MOVED) & set(DHCPServerBulkEditForm().fields)
        assert not set(MOVED) & set(DHCPServerBulkEditForm.nullable_fields)

    def test_the_path_is_not_in_the_form_while_its_switch_is_off(self, server, admin_client):
        DHCPServer.objects.filter(pk=server.pk).update(ctrl_socket_proxy_enabled=False)

        assert 'name="ctrl_socket_proxy_path"' not in edit_page(admin_client, "dhcpserver", server)

    def test_a_unix_socket_has_no_proxy_fields(self, server, admin_client):
        DHCPServer.objects.filter(pk=server.pk).update(ctrl_socket_type="unix", ctrl_socket_unix_path="/run/kea4.sock")

        assert 'name="ctrl_socket_proxy_path"' not in edit_page(admin_client, "dhcpserver", server)

    def test_ticking_the_switch_shows_the_path(self, server, admin_client):
        DHCPServer.objects.filter(pk=server.pk).update(ctrl_socket_proxy_enabled=False)

        page = self._redraw(admin_client, server, ctrl_socket_proxy_enabled="on")

        assert 'name="ctrl_socket_proxy_path"' in page
        assert 'value="/control"' in page

    def test_unticking_the_switch_hides_the_path(self, server, admin_client):
        page = self._redraw(admin_client, server)

        assert 'name="ctrl_socket_proxy_path"' not in page
        assert not ticked(page, "ctrl_socket_proxy_enabled")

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
            "pki_fqdn": server.pki_fqdn,
            **data,
        }
        return DHCPServerForm(data=values, instance=server)

    def test_the_path_is_saved(self, server):
        form = self._form(server, ctrl_socket_proxy_enabled="on", ctrl_socket_proxy_path="/kea")

        assert form.is_valid(), form.errors
        form.save()
        server.refresh_from_db()
        assert server.ctrl_socket_proxy_path == "/kea"

    def test_a_form_sent_before_its_path_is_drawn_keeps_the_stored_one(self, server):
        DHCPServer.objects.filter(pk=server.pk).update(ctrl_socket_proxy_path="/kea")
        server.refresh_from_db()

        form = self._form(server, ctrl_socket_proxy_enabled="on")

        assert form.is_valid(), form.errors
        form.save()
        server.refresh_from_db()
        assert server.ctrl_socket_proxy_path == "/kea"

    def test_a_path_under_the_exporters_is_reported_on_the_path(self, server):
        DHCPHARelationship.objects.filter(pk=server.ha_relationship_id).update(proxy_path_port=443)
        server.refresh_from_db()

        form = self._form(server, ctrl_socket_proxy_enabled="on", ctrl_socket_proxy_path="/metrics/kea")

        assert not form.is_valid()
        assert list(form.errors) == ["ctrl_socket_proxy_path"]


# what is on -> the rows of the server page's Reverse Proxy panel
ROWS = {
    "Shared Proxy Port": "shared",
    "Control Socket Path": "control",
    "Stork Exporter Path": "exporter",
}
PAGE = [
    # shared port, control socket proxy, exporter proxy
    (None, True, True, set()),
    (443, True, True, {"shared", "control", "exporter"}),
    (443, True, False, {"shared", "control"}),
    (443, False, True, {"shared", "exporter"}),
    (443, False, False, set()),
]


@pytest.mark.parametrize(("port", "control", "exporter", "shown"), PAGE)
def test_the_server_page_shows_what_is_in_effect(server, admin_client, port, control, exporter, shown):
    DHCPHARelationship.objects.filter(pk=server.ha_relationship_id).update(proxy_path_port=port)
    StorkAgentGroup.objects.filter(pk=server.stork_agent_group_id).update(prometheus_exporter_proxy_enabled=exporter)
    DHCPServer.objects.filter(pk=server.pk).update(ctrl_socket_proxy_enabled=control)

    page = admin_client.get(server.get_absolute_url()).text

    assert {row for label, row in ROWS.items() if label in page} == shown
    assert "Stork Exporter Proxy" in page


def test_the_server_page_says_nothing_of_a_shared_port_while_the_proxy_is_off(server, admin_client):
    DHCPHARelationship.objects.filter(pk=server.ha_relationship_id).update(proxy_path_port=443, ha_proxy_enabled=False)

    page = admin_client.get(server.get_absolute_url()).text

    assert not [label for label in ROWS if label in page]


@pytest.mark.parametrize("name", ["dhcpserver", "dhcpharelationship", "storkagentgroup"])
def test_an_edit_page_that_draws_its_form_again_keeps_its_scroll_position(server, admin_client, name):
    """Without this rule the browser follows the replaced form to the bottom of the page."""
    instance = {
        "dhcpserver": server,
        "dhcpharelationship": server.ha_relationship,
        "storkagentgroup": server.stork_agent_group,
    }[name]

    head = edit_page(admin_client, name, instance).split("</head>")[0]

    assert "#form_fields { overflow-anchor: none; }" in head
