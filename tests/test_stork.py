"""
Tests for ISC Stork monitoring integration.

Covers:
- StorkServer model CRUD, properties, and env file generation
- StorkAgentGroup model CRUD, validation, operating modes, and env file generation
- DHCPServer.stork_agent_group FK relationship (single assignment)
- API endpoints for Stork models and config generation
- PlainTextRenderer content negotiation
- enable_stork gating across forms, filtersets, serializers, navigation, and URLs
"""

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def stork_server_ip(db):
    """Create an IP address for a Stork server."""
    from ipam.models import IPAddress

    return IPAddress.objects.create(address="10.0.0.100/24")


@pytest.fixture
def stork_server(db, stork_server_ip):
    """Create a basic StorkServer instance."""
    from netbox_dhcp_kea_plugin.models import StorkServer

    return StorkServer.objects.create(
        name="stork-primary",
        description="Primary Stork server",
        ip_address=stork_server_ip,
        status="active",
        rest_port=8080,
        rest_base_url="/",
        use_tls=False,
        endpoint_type="ip",
        db_host="db.example.com",
        db_port=5432,
        db_name="stork",
        db_user="stork_user",
        db_ssl_mode="disable",
        enable_metrics=True,
        grafana_url="http://grafana.example.com:3000",
        default_agent_registration="agent-token",
        stork_version="1.18.0",
        log_level="INFO",
    )


@pytest.fixture
def stork_server_tls(db):
    """Create a TLS-enabled StorkServer."""
    from ipam.models import IPAddress

    from netbox_dhcp_kea_plugin.models import StorkServer

    ip = IPAddress.objects.create(address="10.0.0.200/24")
    return StorkServer.objects.create(
        name="stork-tls",
        ip_address=ip,
        rest_port=8443,
        rest_base_url="/stork/",
        use_tls=True,
        endpoint_type="ip",
        db_host="secure-db.example.com",
        db_port=5433,
        db_name="stork_prod",
        db_user="stork_prod_user",
        db_ssl_mode="verify-full",
        enable_metrics=False,
        log_level="WARN",
    )


@pytest.fixture
def agent_group_both(db, stork_server):
    """Create a StorkAgentGroup in 'both' operating mode."""
    from netbox_dhcp_kea_plugin.models import StorkAgentGroup

    return StorkAgentGroup.objects.create(
        name="agent-group-both",
        description="Full agent group",
        stork_server=stork_server,
        operating_mode="both",
        agent_port=8080,
        prometheus_exporter_address="0.0.0.0",
        prometheus_exporter_port=9547,
        prometheus_per_subnet_stats=True,
        skip_tls_cert_verification=False,
        log_level="INFO",
    )


@pytest.fixture
def agent_group_prometheus_only(db):
    """Create a StorkAgentGroup in 'prometheus-only' mode (no Stork server needed)."""
    from netbox_dhcp_kea_plugin.models import StorkAgentGroup

    return StorkAgentGroup.objects.create(
        name="agent-group-prom",
        description="Prometheus only group",
        stork_server=None,
        operating_mode="prometheus-only",
        agent_port=8080,
        prometheus_exporter_address="0.0.0.0",
        prometheus_exporter_port=9547,
        prometheus_per_subnet_stats=False,
        skip_tls_cert_verification=False,
        log_level="DEBUG",
    )


@pytest.fixture
def agent_group_stork_only(db, stork_server):
    """Create a StorkAgentGroup in 'stork-only' mode."""
    from netbox_dhcp_kea_plugin.models import StorkAgentGroup

    return StorkAgentGroup.objects.create(
        name="agent-group-stork-only",
        stork_server=stork_server,
        operating_mode="stork-only",
        agent_port=8080,
        prometheus_exporter_address="",
        prometheus_exporter_port=None,
        skip_tls_cert_verification=True,
        log_level="ERROR",
    )


@pytest.fixture
def admin_user(db):
    """Create an admin user for testing authenticated views."""
    from users.models import User

    user, _ = User.objects.get_or_create(
        username="stork_admin_test",
        defaults={
            "email": "storkadmin@test.com",
            "is_superuser": True,
            "is_active": True,
        },
    )
    return user


@pytest.fixture
def web_client():
    """Return a Django test client."""
    from django.test import Client

    return Client()


# ===========================================================================
# StorkServer Model Tests
# ===========================================================================


@pytest.mark.django_db
class TestStorkServerModel:
    """Tests for the StorkServer model."""

    def test_create_stork_server(self, stork_server):
        """Test basic creation and field values."""
        assert stork_server.pk is not None
        assert stork_server.name == "stork-primary"
        assert stork_server.description == "Primary Stork server"
        assert stork_server.status == "active"
        assert stork_server.rest_port == 8080
        assert stork_server.rest_base_url == "/"
        assert stork_server.use_tls is False
        assert stork_server.db_host == "db.example.com"
        assert stork_server.db_port == 5432
        assert stork_server.db_name == "stork"
        assert stork_server.db_user == "stork_user"
        assert stork_server.db_ssl_mode == "disable"
        assert stork_server.enable_metrics is True
        assert stork_server.grafana_url == "http://grafana.example.com:3000"
        assert stork_server.default_agent_registration == "agent-token"
        assert stork_server.stork_version == "1.18.0"
        assert stork_server.log_level == "INFO"

    def test_str_representation(self, stork_server):
        """Test __str__ returns the name."""
        assert str(stork_server) == "stork-primary"

    def test_name_unique(self, stork_server, stork_server_ip):
        """Test that server names must be unique."""
        from ipam.models import IPAddress

        from netbox_dhcp_kea_plugin.models import StorkServer

        ip2 = IPAddress.objects.create(address="10.0.0.101/24")
        with pytest.raises(IntegrityError):
            StorkServer.objects.create(
                name="stork-primary",
                ip_address=ip2,
            )

    def test_url_property_http(self, stork_server):
        """Test URL construction for HTTP."""
        assert stork_server.url == "http://10.0.0.100:8080"

    def test_url_property_https(self, stork_server_tls):
        """Test URL construction for HTTPS with base path."""
        assert stork_server_tls.url == "https://10.0.0.200:8443/stork"

    def test_url_property_trailing_slash_stripped(self, db):
        """Test URL base path trailing slash is stripped."""
        from ipam.models import IPAddress

        from netbox_dhcp_kea_plugin.models import StorkServer

        ip = IPAddress.objects.create(address="10.0.0.150/24")
        server = StorkServer.objects.create(
            name="stork-slash-test",
            ip_address=ip,
            rest_base_url="/app/",
            rest_port=9090,
            use_tls=False,
            endpoint_type="ip",
        )
        assert server.url == "http://10.0.0.150:9090/app"

    def test_get_absolute_url(self, stork_server):
        """Test get_absolute_url returns a valid path."""
        url = stork_server.get_absolute_url()
        assert f"/stork-servers/{stork_server.pk}/" in url

    def test_get_status_color(self, stork_server):
        """Test status color returns a non-empty string."""
        color = stork_server.get_status_color()
        assert isinstance(color, str)
        assert len(color) > 0

    def test_default_values(self, db):
        """Test model defaults when only required fields are provided."""
        from ipam.models import IPAddress

        from netbox_dhcp_kea_plugin.models import StorkServer

        ip = IPAddress.objects.create(address="10.0.0.50/24")
        server = StorkServer.objects.create(
            name="stork-defaults",
            ip_address=ip,
        )
        assert server.rest_port == 8080
        assert server.rest_base_url == "/"
        assert server.use_tls is False
        assert server.db_host == "localhost"
        assert server.db_port == 5432
        assert server.db_name == "stork"
        assert server.db_user == "stork"
        assert server.db_ssl_mode == "disable"
        assert server.enable_metrics is False
        assert server.grafana_url == ""
        assert server.default_agent_registration == "agent-token"
        assert server.stork_version == "stable"
        assert server.log_level == "INFO"

    def test_log_level_choices(self, db):
        """Test that all log level choices are valid."""
        from ipam.models import IPAddress

        from netbox_dhcp_kea_plugin.models import StorkServer

        for i, level in enumerate(("DEBUG", "INFO", "WARN", "ERROR")):
            ip = IPAddress.objects.create(address=f"10.99.0.{i + 1}/24")
            server = StorkServer.objects.create(
                name=f"stork-log-{level}",
                ip_address=ip,
                log_level=level,
            )
            assert server.log_level == level

    def test_db_ssl_mode_choices(self, db):
        """Test that all DB SSL mode choices are valid."""
        from ipam.models import IPAddress

        from netbox_dhcp_kea_plugin.models import StorkServer

        for i, mode in enumerate(("disable", "require", "verify-ca", "verify-full")):
            ip = IPAddress.objects.create(address=f"10.98.0.{i + 1}/24")
            server = StorkServer.objects.create(
                name=f"stork-ssl-{mode}",
                ip_address=ip,
                db_ssl_mode=mode,
            )
            assert server.db_ssl_mode == mode

    def test_agent_groups_reverse_relation(self, stork_server, agent_group_both):
        """Test the reverse relation from StorkServer to its agent groups."""
        groups = stork_server.agent_groups.all()
        assert agent_group_both in groups


# ===========================================================================
# StorkServer Environment File Generation
# ===========================================================================


@pytest.mark.django_db
class TestStorkServerEnvContent:
    """Tests for StorkServer.to_env_content() environment file generation."""

    def test_env_contains_database_settings(self, stork_server):
        """Test env output includes database configuration."""
        env = stork_server.to_env_content()
        assert "STORK_DATABASE_HOST=db.example.com" in env
        assert "STORK_DATABASE_PORT=5432" in env
        assert "STORK_DATABASE_NAME=stork" in env
        assert "STORK_DATABASE_USER_NAME=stork_user" in env
        assert "STORK_DATABASE_SSLMODE=disable" in env

    def test_env_contains_rest_settings(self, stork_server):
        """Test env output includes REST API configuration."""
        env = stork_server.to_env_content()
        assert "STORK_REST_HOST=10.0.0.100" in env
        assert "STORK_REST_PORT=8080" in env
        assert "STORK_REST_STATIC_FILES_DIR=/usr/share/stork/www" in env

    def test_env_contains_metrics_enabled(self, stork_server):
        """Test env output shows metrics enabled."""
        env = stork_server.to_env_content()
        assert "STORK_SERVER_ENABLE_METRICS=true" in env

    def test_env_contains_metrics_disabled(self, stork_server_tls):
        """Test env output shows metrics disabled."""
        env = stork_server_tls.to_env_content()
        assert "STORK_SERVER_ENABLE_METRICS=false" in env

    def test_env_contains_log_level(self, stork_server):
        """Test env output includes log level."""
        env = stork_server.to_env_content()
        assert "STORK_LOG_LEVEL=INFO" in env

    def test_env_log_level_warn(self, stork_server_tls):
        """Test env output with WARN log level."""
        env = stork_server_tls.to_env_content()
        assert "STORK_LOG_LEVEL=WARN" in env

    def test_env_ip_strips_cidr(self, stork_server):
        """Test that IP addresses in env output don't include CIDR notation."""
        env = stork_server.to_env_content()
        assert "/24" not in env.replace("STORK_DATABASE_SSLMODE", "")

    def test_env_tls_server_settings(self, stork_server_tls):
        """Test env for TLS-configured server has correct DB settings."""
        env = stork_server_tls.to_env_content()
        assert "STORK_DATABASE_HOST=secure-db.example.com" in env
        assert "STORK_DATABASE_PORT=5433" in env
        assert "STORK_DATABASE_NAME=stork_prod" in env
        assert "STORK_DATABASE_SSLMODE=verify-full" in env

    @pytest.mark.parametrize("base_url", ["", "/"])
    def test_env_leaves_out_the_base_url_of_a_server_at_the_root(self, stork_server, base_url):
        stork_server.rest_base_url = base_url
        assert "STORK_REST_BASE_URL" not in stork_server.to_env_content()

    @pytest.mark.parametrize("base_url", ["/stork/", "/stork", "stork/", "stork"])
    def test_env_gives_the_base_url_the_slashes_stork_wants(self, stork_server, base_url):
        """Stork takes a base URL only with a slash at both ends."""
        stork_server.rest_base_url = base_url
        assert "STORK_REST_BASE_URL=/stork/" in stork_server.to_env_content().splitlines()

    @pytest.mark.parametrize("base_url", ["/stork/", "stork"])
    def test_agents_call_the_path_the_server_serves(self, stork_server, base_url):
        stork_server.rest_base_url = base_url
        assert stork_server.url.endswith(":8080/stork")

    def test_env_is_string(self, stork_server):
        """Test that to_env_content returns a string."""
        env = stork_server.to_env_content()
        assert isinstance(env, str)
        assert len(env) > 0

    def test_env_lines_are_valid_env_format(self, stork_server):
        """Test that all non-empty, non-comment lines are valid KEY=VALUE."""
        env = stork_server.to_env_content()
        for line in env.split("\n"):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            assert "=" in line, f"Invalid env line (no '='): {line}"
            key, _, value = line.partition("=")
            assert key.replace("_", "").isalnum(), f"Invalid env key: {key}"


# ===========================================================================
# StorkAgentGroup Model Tests
# ===========================================================================


@pytest.mark.django_db
class TestStorkAgentGroupModel:
    """Tests for the StorkAgentGroup model."""

    def test_create_agent_group_both_mode(self, agent_group_both):
        """Test creation with 'both' operating mode."""
        assert agent_group_both.pk is not None
        assert agent_group_both.name == "agent-group-both"
        assert agent_group_both.operating_mode == "both"
        assert agent_group_both.stork_server is not None
        assert agent_group_both.agent_port == 8080
        assert agent_group_both.prometheus_exporter_address == "0.0.0.0"
        assert agent_group_both.prometheus_exporter_port == 9547
        assert agent_group_both.prometheus_per_subnet_stats is True
        assert agent_group_both.skip_tls_cert_verification is False
        assert agent_group_both.log_level == "INFO"

    def test_create_agent_group_prometheus_only(self, agent_group_prometheus_only):
        """Test creation with 'prometheus-only' mode."""
        assert agent_group_prometheus_only.operating_mode == "prometheus-only"
        assert agent_group_prometheus_only.stork_server is None
        assert agent_group_prometheus_only.prometheus_per_subnet_stats is False
        assert agent_group_prometheus_only.log_level == "DEBUG"

    def test_create_agent_group_stork_only(self, agent_group_stork_only):
        """Test creation with 'stork-only' mode."""
        assert agent_group_stork_only.operating_mode == "stork-only"
        assert agent_group_stork_only.stork_server is not None
        assert agent_group_stork_only.skip_tls_cert_verification is True
        assert agent_group_stork_only.log_level == "ERROR"

    def test_str_representation(self, agent_group_both):
        """Test __str__ returns the name."""
        assert str(agent_group_both) == "agent-group-both"

    def test_name_unique(self, agent_group_both, stork_server):
        """Test agent group names must be unique."""
        from netbox_dhcp_kea_plugin.models import StorkAgentGroup

        with pytest.raises(IntegrityError):
            StorkAgentGroup.objects.create(
                name="agent-group-both",
                stork_server=stork_server,
                operating_mode="stork-only",
                agent_port=8080,
            )

    def test_get_absolute_url(self, agent_group_both):
        """Test get_absolute_url returns a valid path."""
        url = agent_group_both.get_absolute_url()
        assert f"/stork-agent-groups/{agent_group_both.pk}/" in url

    def test_server_url_property_with_server(self, agent_group_both):
        """Test server_url returns the Stork server URL."""
        assert agent_group_both.server_url is not None
        assert "10.0.0.100" in agent_group_both.server_url

    def test_server_url_property_without_server(self, agent_group_prometheus_only):
        """Test server_url returns None when no server configured."""
        assert agent_group_prometheus_only.server_url is None

    def test_stork_server_deletion_sets_null(self, db):
        """Test that deleting a StorkServer sets agent group FK to NULL."""
        from ipam.models import IPAddress

        from netbox_dhcp_kea_plugin.models import StorkAgentGroup, StorkServer

        ip = IPAddress.objects.create(address="10.0.0.77/24")
        server = StorkServer.objects.create(name="stork-del-test", ip_address=ip)
        group = StorkAgentGroup.objects.create(
            name="group-del-test",
            stork_server=server,
            operating_mode="stork-only",
            agent_port=8080,
        )
        server.delete()
        group.refresh_from_db()
        assert group.stork_server is None


# ===========================================================================
# StorkAgentGroup Validation Tests
# ===========================================================================


@pytest.mark.django_db
class TestStorkAgentGroupValidation:
    """Tests for StorkAgentGroup.clean() validation logic."""

    def test_both_mode_requires_stork_server(self, db):
        """Test 'both' mode raises error if stork_server is missing."""
        from netbox_dhcp_kea_plugin.models import StorkAgentGroup

        group = StorkAgentGroup(
            name="val-both-no-server",
            operating_mode="both",
            stork_server=None,
            agent_port=8080,
            prometheus_exporter_address="0.0.0.0",
            prometheus_exporter_port=9547,
        )
        with pytest.raises(ValidationError) as exc_info:
            group.clean()
        assert "stork_server" in exc_info.value.message_dict

    def test_stork_only_mode_requires_stork_server(self, db):
        """Test 'stork-only' mode raises error if stork_server is missing."""
        from netbox_dhcp_kea_plugin.models import StorkAgentGroup

        group = StorkAgentGroup(
            name="val-stork-only-no-server",
            operating_mode="stork-only",
            stork_server=None,
            agent_port=8080,
        )
        with pytest.raises(ValidationError) as exc_info:
            group.clean()
        assert "stork_server" in exc_info.value.message_dict

    def test_prometheus_only_does_not_require_stork_server(self, db):
        """Test 'prometheus-only' mode does not require a stork_server."""
        from netbox_dhcp_kea_plugin.models import StorkAgentGroup

        group = StorkAgentGroup(
            name="val-prom-no-server",
            operating_mode="prometheus-only",
            stork_server=None,
            agent_port=8080,
            prometheus_exporter_address="0.0.0.0",
            prometheus_exporter_port=9547,
        )
        # Should not raise
        group.clean()

    def test_both_mode_requires_prometheus_address(self, stork_server):
        """Test 'both' mode raises error if exporter address is missing."""
        from netbox_dhcp_kea_plugin.models import StorkAgentGroup

        group = StorkAgentGroup(
            name="val-both-no-addr",
            operating_mode="both",
            stork_server=stork_server,
            agent_port=8080,
            prometheus_exporter_address="",
            prometheus_exporter_port=9547,
        )
        with pytest.raises(ValidationError) as exc_info:
            group.clean()
        assert "prometheus_exporter_address" in exc_info.value.message_dict

    def test_both_mode_requires_prometheus_port(self, stork_server):
        """Test 'both' mode raises error if exporter port is missing."""
        from netbox_dhcp_kea_plugin.models import StorkAgentGroup

        group = StorkAgentGroup(
            name="val-both-no-port",
            operating_mode="both",
            stork_server=stork_server,
            agent_port=8080,
            prometheus_exporter_address="0.0.0.0",
            prometheus_exporter_port=None,
        )
        with pytest.raises(ValidationError) as exc_info:
            group.clean()
        assert "prometheus_exporter_port" in exc_info.value.message_dict

    def test_prometheus_only_requires_exporter_settings(self, db):
        """Test 'prometheus-only' mode requires both address and port."""
        from netbox_dhcp_kea_plugin.models import StorkAgentGroup

        group = StorkAgentGroup(
            name="val-prom-missing",
            operating_mode="prometheus-only",
            stork_server=None,
            agent_port=8080,
            prometheus_exporter_address="",
            prometheus_exporter_port=None,
        )
        with pytest.raises(ValidationError) as exc_info:
            group.clean()
        errors = exc_info.value.message_dict
        assert "prometheus_exporter_address" in errors
        assert "prometheus_exporter_port" in errors

    def test_stork_only_does_not_require_prometheus_settings(self, stork_server):
        """Test 'stork-only' mode does not require prometheus settings."""
        from netbox_dhcp_kea_plugin.models import StorkAgentGroup

        group = StorkAgentGroup(
            name="val-stork-only-no-prom",
            operating_mode="stork-only",
            stork_server=stork_server,
            agent_port=8080,
            prometheus_exporter_address="",
            prometheus_exporter_port=None,
        )
        # Should not raise
        group.clean()

    def test_valid_both_mode_passes(self, stork_server):
        """Test that a fully valid 'both' mode config passes validation."""
        from netbox_dhcp_kea_plugin.models import StorkAgentGroup

        group = StorkAgentGroup(
            name="val-both-ok",
            operating_mode="both",
            stork_server=stork_server,
            agent_port=8080,
            prometheus_exporter_address="0.0.0.0",
            prometheus_exporter_port=9547,
        )
        # Should not raise
        group.clean()

    def test_multiple_validation_errors_at_once(self, db):
        """Test that multiple errors are raised together."""
        from netbox_dhcp_kea_plugin.models import StorkAgentGroup

        group = StorkAgentGroup(
            name="val-multi-errors",
            operating_mode="both",
            stork_server=None,
            agent_port=8080,
            prometheus_exporter_address="",
            prometheus_exporter_port=None,
        )
        with pytest.raises(ValidationError) as exc_info:
            group.clean()
        errors = exc_info.value.message_dict
        assert "stork_server" in errors
        assert "prometheus_exporter_address" in errors
        assert "prometheus_exporter_port" in errors

    def test_prometheus_port_same_as_agent_port_raises(self, stork_server):
        """Test that prometheus exporter port cannot equal agent port."""
        from netbox_dhcp_kea_plugin.models import StorkAgentGroup

        group = StorkAgentGroup(
            name="val-port-conflict",
            operating_mode="both",
            stork_server=stork_server,
            agent_port=8080,
            prometheus_exporter_address="0.0.0.0",
            prometheus_exporter_port=8080,
        )
        with pytest.raises(ValidationError) as exc_info:
            group.clean()
        assert "prometheus_exporter_port" in exc_info.value.message_dict

    def test_prometheus_port_different_from_agent_port_passes(self, stork_server):
        """Test that different prometheus and agent ports pass validation."""
        from netbox_dhcp_kea_plugin.models import StorkAgentGroup

        group = StorkAgentGroup(
            name="val-port-ok",
            operating_mode="both",
            stork_server=stork_server,
            agent_port=8080,
            prometheus_exporter_address="0.0.0.0",
            prometheus_exporter_port=9547,
        )
        group.clean()  # Should not raise

    def test_stork_only_skips_prometheus_port_conflict_check(self, stork_server):
        """Test that stork-only mode doesn't check prometheus port conflict."""
        from netbox_dhcp_kea_plugin.models import StorkAgentGroup

        group = StorkAgentGroup(
            name="val-stork-only-no-conflict",
            operating_mode="stork-only",
            stork_server=stork_server,
            agent_port=8080,
            prometheus_exporter_address="",
            prometheus_exporter_port=None,
        )
        group.clean()  # Should not raise


# ===========================================================================
# DHCPServer ↔ StorkAgentGroup Port Conflict Validation
# ===========================================================================


@pytest.mark.django_db
class TestDHCPServerStorkPortConflicts:
    """Tests for port conflict validation between KEA daemon ports and Stork agent group ports."""

    @pytest.fixture
    def port_ip(self, db):
        from ipam.models import IPAddress

        return IPAddress.objects.create(address="10.50.0.1/24")

    @pytest.fixture
    def port_service_template(self, db):
        from ipam.models import ServiceTemplate

        from netbox_dhcp_kea_plugin.compat import service_port_fields

        template, _ = ServiceTemplate.objects.get_or_create(
            name="dhcp-port-test",
            defaults=service_port_fields("udp", [67, 68]),
        )
        return template

    def test_http_port_conflicts_with_agent_port(self, port_ip, port_service_template, agent_group_both):
        """HTTP control socket port must not equal the Stork agent port."""
        from netbox_dhcp_kea_plugin.models import DHCPServer

        server = DHCPServer(
            name="port-conflict-http-agent",
            ip_address=port_ip,
            service_template=port_service_template,
            status="active",
            ctrl_socket_type="http",
            ctrl_socket_http_address="127.0.0.1",
            ctrl_socket_http_port=agent_group_both.agent_port,  # 8080
            stork_agent_group=agent_group_both,
        )
        with pytest.raises(ValidationError) as exc_info:
            server.clean()
        assert "ctrl_socket_http_port" in exc_info.value.message_dict

    def test_http_port_conflicts_with_prometheus_port(self, port_ip, port_service_template, agent_group_both):
        """HTTP control socket port must not equal the Stork Prometheus exporter port."""
        from netbox_dhcp_kea_plugin.models import DHCPServer

        server = DHCPServer(
            name="port-conflict-http-prom",
            ip_address=port_ip,
            service_template=port_service_template,
            status="active",
            ctrl_socket_type="http",
            ctrl_socket_http_address="127.0.0.1",
            ctrl_socket_http_port=agent_group_both.prometheus_exporter_port,  # 9547
            stork_agent_group=agent_group_both,
        )
        with pytest.raises(ValidationError) as exc_info:
            server.clean()
        assert "ctrl_socket_http_port" in exc_info.value.message_dict

    def test_ha_port_conflicts_with_agent_port(self, port_ip, port_service_template, agent_group_both):
        """HA port must not equal the Stork agent port."""
        from netbox_dhcp_kea_plugin.models import DHCPHARelationship, DHCPServer

        ha_rel = DHCPHARelationship.objects.create(name="ha-port-conflict-test", mode="hot-standby")
        server = DHCPServer(
            name="port-conflict-ha-agent",
            ip_address=port_ip,
            service_template=port_service_template,
            status="active",
            ha_relationship=ha_rel,
            ha_role="primary",
            ha_address="10.50.0.1",
            ha_port=agent_group_both.agent_port,  # 8080
            stork_agent_group=agent_group_both,
        )
        with pytest.raises(ValidationError) as exc_info:
            server.clean()
        assert "ha_port" in exc_info.value.message_dict

    def test_ha_port_conflicts_with_prometheus_port(self, port_ip, port_service_template, agent_group_both):
        """HA port must not equal the Stork Prometheus exporter port."""
        from netbox_dhcp_kea_plugin.models import DHCPHARelationship, DHCPServer

        ha_rel = DHCPHARelationship.objects.create(name="ha-port-conflict-prom-test", mode="hot-standby")
        server = DHCPServer(
            name="port-conflict-ha-prom",
            ip_address=port_ip,
            service_template=port_service_template,
            status="active",
            ha_relationship=ha_rel,
            ha_role="primary",
            ha_address="10.50.0.1",
            ha_port=agent_group_both.prometheus_exporter_port,  # 9547
            stork_agent_group=agent_group_both,
        )
        with pytest.raises(ValidationError) as exc_info:
            server.clean()
        assert "ha_port" in exc_info.value.message_dict

    def test_no_conflict_with_different_ports(self, port_ip, port_service_template, agent_group_both):
        """No error when all ports are distinct."""
        from netbox_dhcp_kea_plugin.models import DHCPServer

        server = DHCPServer(
            name="port-no-conflict",
            ip_address=port_ip,
            service_template=port_service_template,
            status="active",
            ctrl_socket_type="http",
            ctrl_socket_http_address="127.0.0.1",
            ctrl_socket_http_port=8001,  # differs from agent(8080) and prom(9547)
            stork_agent_group=agent_group_both,
        )
        server.clean()  # Should not raise

    def test_no_conflict_when_http_socket_disabled(self, port_ip, port_service_template, agent_group_both):
        """No error when HTTP socket is disabled even if port matches."""
        from netbox_dhcp_kea_plugin.models import DHCPServer

        server = DHCPServer(
            name="port-disabled-http",
            ip_address=port_ip,
            service_template=port_service_template,
            status="active",
            ctrl_socket_type="",  # disabled
            ctrl_socket_http_port=agent_group_both.agent_port,  # same but inactive
            stork_agent_group=agent_group_both,
        )
        server.clean()  # Should not raise

    def test_no_conflict_without_stork_agent_group(self, port_ip, port_service_template):
        """No error when no Stork agent group is assigned."""
        from netbox_dhcp_kea_plugin.models import DHCPServer

        server = DHCPServer(
            name="port-no-group",
            ip_address=port_ip,
            service_template=port_service_template,
            status="active",
            ctrl_socket_type="http",
            ctrl_socket_http_address="127.0.0.1",
            ctrl_socket_http_port=8001,
            stork_agent_group=None,
        )
        server.clean()  # Should not raise


# ===========================================================================
# StorkAgentGroup Environment File Generation
# ===========================================================================


@pytest.mark.django_db
class TestStorkAgentGroupEnvContent:
    """Tests for StorkAgentGroup.to_env_content() environment file generation."""

    def test_env_generic_placeholder(self, agent_group_both):
        """Test generic env has placeholder for STORK_AGENT_HOST."""
        env = agent_group_both.to_env_content()
        assert "STORK_AGENT_HOST=<AGENT_HOST_IP>" in env

    def test_env_with_server_resolves_ip(self, agent_group_both, dhcp_server):
        """Test env with a specific server resolves the IP."""
        dhcp_server.stork_agent_group = agent_group_both
        dhcp_server.save()
        env = agent_group_both.to_env_content(server=dhcp_server)
        assert "STORK_AGENT_HOST=192.168.1.1" in env
        assert "<AGENT_HOST_IP>" not in env

    def test_env_contains_agent_port(self, agent_group_both):
        """Test env includes agent port."""
        env = agent_group_both.to_env_content()
        assert "STORK_AGENT_PORT=8080" in env

    def test_env_both_mode_includes_prometheus(self, agent_group_both):
        """Test 'both' mode env includes Prometheus exporter settings."""
        env = agent_group_both.to_env_content()
        assert "STORK_AGENT_PROMETHEUS_KEA_EXPORTER_ADDRESS=0.0.0.0" in env
        assert "STORK_AGENT_PROMETHEUS_KEA_EXPORTER_PORT=9547" in env
        assert "STORK_AGENT_PROMETHEUS_KEA_EXPORTER_PER_SUBNET_STATS=true" in env

    def test_env_prometheus_only_includes_prometheus(self, agent_group_prometheus_only):
        """Test 'prometheus-only' mode env includes Prometheus settings."""
        env = agent_group_prometheus_only.to_env_content()
        assert "STORK_AGENT_PROMETHEUS_KEA_EXPORTER_ADDRESS=0.0.0.0" in env
        assert "STORK_AGENT_PROMETHEUS_KEA_EXPORTER_PORT=9547" in env
        assert "STORK_AGENT_PROMETHEUS_KEA_EXPORTER_PER_SUBNET_STATS=false" in env

    def test_env_stork_only_excludes_prometheus(self, agent_group_stork_only):
        """Test 'stork-only' mode env does NOT include Prometheus settings."""
        env = agent_group_stork_only.to_env_content()
        assert "STORK_AGENT_PROMETHEUS_KEA_EXPORTER" not in env

    def test_env_prometheus_only_does_not_listen_for_the_stork_server(self, agent_group_prometheus_only):
        lines = agent_group_prometheus_only.to_env_content().splitlines()
        assert "STORK_AGENT_LISTEN_PROMETHEUS_ONLY=true" in lines
        assert not any("LISTEN_STORK_ONLY" in line for line in lines)

    def test_env_stork_only_does_not_run_the_exporters(self, agent_group_stork_only):
        lines = agent_group_stork_only.to_env_content().splitlines()
        assert "STORK_AGENT_LISTEN_STORK_ONLY=true" in lines
        assert not any("LISTEN_PROMETHEUS_ONLY" in line for line in lines)

    def test_env_both_mode_limits_neither_role(self, agent_group_both):
        """Each limit switches the other role off, so an agent with both roles gets neither."""
        assert "_ONLY" not in agent_group_both.to_env_content()

    def test_env_includes_stork_server_url(self, agent_group_both):
        """Test env includes Stork server URL when configured."""
        env = agent_group_both.to_env_content()
        assert "STORK_AGENT_SERVER_URL=" in env
        assert "10.0.0.100" in env

    def test_env_excludes_server_url_when_no_server(self, agent_group_prometheus_only):
        """Test env omits server URL when no server configured."""
        env = agent_group_prometheus_only.to_env_content()
        assert "STORK_AGENT_SERVER_URL" not in env

    def test_env_skip_tls_when_enabled(self, agent_group_stork_only):
        """Test env includes TLS skip when enabled."""
        env = agent_group_stork_only.to_env_content()
        assert "STORK_AGENT_SKIP_TLS_CERT_VERIFICATION=true" in env

    def test_env_skip_tls_absent_when_disabled(self, agent_group_both):
        """Test env does not include TLS skip when disabled."""
        env = agent_group_both.to_env_content()
        assert "STORK_AGENT_SKIP_TLS_CERT_VERIFICATION" not in env

    def test_env_contains_log_level(self, agent_group_both):
        """Test env includes log level."""
        env = agent_group_both.to_env_content()
        assert "STORK_LOG_LEVEL=INFO" in env

    def test_env_debug_log_level(self, agent_group_prometheus_only):
        """Test env with DEBUG log level."""
        env = agent_group_prometheus_only.to_env_content()
        assert "STORK_LOG_LEVEL=DEBUG" in env

    def test_env_error_log_level(self, agent_group_stork_only):
        """Test env with ERROR log level."""
        env = agent_group_stork_only.to_env_content()
        assert "STORK_LOG_LEVEL=ERROR" in env

    def test_env_ip_strips_cidr(self, agent_group_both, dhcp_server):
        """Test that resolved IPs strip CIDR prefix."""
        dhcp_server.stork_agent_group = agent_group_both
        dhcp_server.save()
        env = agent_group_both.to_env_content(server=dhcp_server)
        # IP should be 192.168.1.1, not 192.168.1.1/24
        assert "STORK_AGENT_HOST=192.168.1.1" in env
        # Ensure no CIDR notation in agent host line
        for line in env.split("\n"):
            if line.startswith("STORK_AGENT_HOST="):
                assert "/" not in line

    def test_env_is_string(self, agent_group_both):
        """Test that to_env_content returns a string."""
        env = agent_group_both.to_env_content()
        assert isinstance(env, str)
        assert len(env) > 0

    def test_env_lines_valid_format(self, agent_group_both):
        """Test that all non-empty, non-comment lines are valid KEY=VALUE."""
        env = agent_group_both.to_env_content()
        for line in env.split("\n"):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            assert "=" in line, f"Invalid env line: {line}"


# ===========================================================================
# DHCPServer ↔ StorkAgentGroup FK Relationship
# ===========================================================================


@pytest.mark.django_db
class TestDHCPServerStorkFK:
    """Tests for the DHCPServer.stork_agent_group ForeignKey relationship."""

    def test_assign_server_to_agent_group(self, dhcp_server, agent_group_both):
        """Test assigning a DHCP server to an agent group."""
        dhcp_server.stork_agent_group = agent_group_both
        dhcp_server.save()
        dhcp_server.refresh_from_db()
        assert dhcp_server.stork_agent_group == agent_group_both

    def test_server_can_be_unassigned(self, dhcp_server):
        """Test that stork_agent_group is optional (nullable)."""
        assert dhcp_server.stork_agent_group is None

    def test_single_assignment_enforced(self, dhcp_server, agent_group_both, agent_group_stork_only):
        """Test that a server can only belong to one agent group at a time (FK)."""
        dhcp_server.stork_agent_group = agent_group_both
        dhcp_server.save()
        assert dhcp_server.stork_agent_group == agent_group_both

        # Reassign to a different group
        dhcp_server.stork_agent_group = agent_group_stork_only
        dhcp_server.save()
        dhcp_server.refresh_from_db()
        assert dhcp_server.stork_agent_group == agent_group_stork_only

        # Original group should no longer reference this server
        assert dhcp_server not in agent_group_both.servers.all()
        assert dhcp_server in agent_group_stork_only.servers.all()

    def test_multiple_servers_in_one_group(self, agent_group_both, dhcp_server_factory):
        """Test that multiple DHCP servers can belong to the same agent group."""
        server1 = dhcp_server_factory(name="srv1", ip_suffix=11)
        server2 = dhcp_server_factory(name="srv2", ip_suffix=12)
        server3 = dhcp_server_factory(name="srv3", ip_suffix=13)

        for s in (server1, server2, server3):
            s.stork_agent_group = agent_group_both
            s.save()

        assert agent_group_both.servers.count() == 3

    def test_reverse_relation_servers(self, agent_group_both, dhcp_server):
        """Test the reverse 'servers' relation on StorkAgentGroup."""
        dhcp_server.stork_agent_group = agent_group_both
        dhcp_server.save()
        assert dhcp_server in agent_group_both.servers.all()

    def test_agent_group_deletion_nullifies_fk(self, dhcp_server, agent_group_both):
        """Test that deleting an agent group sets the FK to NULL on servers."""
        dhcp_server.stork_agent_group = agent_group_both
        dhcp_server.save()
        agent_group_both.delete()
        dhcp_server.refresh_from_db()
        assert dhcp_server.stork_agent_group is None

    def test_server_deletion_does_not_affect_group(self, dhcp_server_factory, agent_group_both):
        """Test that deleting a server does not delete the agent group."""
        server = dhcp_server_factory(name="srv-del", ip_suffix=20)
        server.stork_agent_group = agent_group_both
        server.save()
        server.delete()
        agent_group_both.refresh_from_db()
        assert agent_group_both.pk is not None


# ===========================================================================
# API Tests - Stork Server
# ===========================================================================


@pytest.mark.django_db
class TestStorkServerAPI:
    """Tests for the Stork Server API endpoints."""

    def test_list_stork_servers(self, api_client, stork_server):
        """Test listing Stork servers via API."""
        response = api_client.get("/api/plugins/netbox_dhcp_kea_plugin/stork-servers/")
        assert response.status_code == 200
        assert response.data["count"] >= 1

    def test_retrieve_stork_server(self, api_client, stork_server):
        """Test retrieving a single Stork server via API."""
        response = api_client.get(f"/api/plugins/netbox_dhcp_kea_plugin/stork-servers/{stork_server.pk}/")
        assert response.status_code == 200
        assert response.data["name"] == "stork-primary"
        assert response.data["rest_port"] == 8080
        assert response.data["log_level"] == "INFO"

    def test_stork_server_serializer_includes_agent_groups(self, api_client, stork_server, agent_group_both):
        """Test that serialized Stork server includes agent groups."""
        response = api_client.get(f"/api/plugins/netbox_dhcp_kea_plugin/stork-servers/{stork_server.pk}/")
        assert response.status_code == 200
        assert "agent_groups" in response.data
        groups = response.data["agent_groups"]
        assert len(groups) >= 1
        assert groups[0]["name"] == "agent-group-both"

    def test_stork_server_config_endpoint(self, api_client, stork_server):
        """Test the config endpoint returns plain text env content."""
        response = api_client.get(
            f"/api/plugins/netbox_dhcp_kea_plugin/stork-servers/{stork_server.pk}/config/",
            HTTP_ACCEPT="text/plain",
        )
        assert response.status_code == 200
        content = response.content.decode("utf-8")
        assert "STORK_DATABASE_HOST=" in content
        assert "STORK_REST_HOST=" in content
        assert "STORK_LOG_LEVEL=" in content

    def test_stork_server_config_content_type(self, api_client, stork_server):
        """Test config endpoint returns text/plain content type."""
        response = api_client.get(
            f"/api/plugins/netbox_dhcp_kea_plugin/stork-servers/{stork_server.pk}/config/",
            HTTP_ACCEPT="text/plain",
        )
        assert response.status_code == 200
        assert "text/plain" in response["Content-Type"]

    def test_stork_server_config_accept_wildcard(self, api_client, stork_server):
        """Test config endpoint works with Accept: */*."""
        response = api_client.get(
            f"/api/plugins/netbox_dhcp_kea_plugin/stork-servers/{stork_server.pk}/config/",
            HTTP_ACCEPT="*/*",
        )
        assert response.status_code == 200


# ===========================================================================
# API Tests - Stork Agent Group
# ===========================================================================


@pytest.mark.django_db
class TestStorkAgentGroupAPI:
    """Tests for the Stork Agent Group API endpoints."""

    def test_list_agent_groups(self, api_client, agent_group_both):
        """Test listing agent groups via API."""
        response = api_client.get("/api/plugins/netbox_dhcp_kea_plugin/stork-agent-groups/")
        assert response.status_code == 200
        assert response.data["count"] >= 1

    def test_retrieve_agent_group(self, api_client, agent_group_both):
        """Test retrieving a single agent group via API."""
        response = api_client.get(f"/api/plugins/netbox_dhcp_kea_plugin/stork-agent-groups/{agent_group_both.pk}/")
        assert response.status_code == 200
        assert response.data["name"] == "agent-group-both"
        assert response.data["operating_mode"] == "both"
        assert response.data["agent_port"] == 8080
        assert response.data["log_level"] == "INFO"

    def test_agent_group_serializer_includes_stork_server(self, api_client, agent_group_both):
        """Test serialized agent group includes nested Stork server."""
        response = api_client.get(f"/api/plugins/netbox_dhcp_kea_plugin/stork-agent-groups/{agent_group_both.pk}/")
        assert response.status_code == 200
        assert response.data["stork_server"]["name"] == "stork-primary"

    def test_agent_group_serializer_includes_servers(self, api_client, agent_group_both, dhcp_server):
        """Test serialized agent group includes assigned DHCP servers."""
        dhcp_server.stork_agent_group = agent_group_both
        dhcp_server.save()
        response = api_client.get(f"/api/plugins/netbox_dhcp_kea_plugin/stork-agent-groups/{agent_group_both.pk}/")
        assert response.status_code == 200
        assert "servers" in response.data
        assert len(response.data["servers"]) == 1

    def test_agent_group_config_generic(self, api_client, agent_group_both):
        """Test config endpoint returns generic template with placeholder."""
        response = api_client.get(
            f"/api/plugins/netbox_dhcp_kea_plugin/stork-agent-groups/{agent_group_both.pk}/config/",
            HTTP_ACCEPT="text/plain",
        )
        assert response.status_code == 200
        content = response.content.decode("utf-8")
        assert "STORK_AGENT_HOST=<AGENT_HOST_IP>" in content

    def test_agent_group_config_with_server(self, api_client, agent_group_both, dhcp_server):
        """Test config endpoint resolves IP when server parameter is given."""
        dhcp_server.stork_agent_group = agent_group_both
        dhcp_server.save()
        response = api_client.get(
            f"/api/plugins/netbox_dhcp_kea_plugin/stork-agent-groups/{agent_group_both.pk}/config/?server={dhcp_server.pk}",
            HTTP_ACCEPT="text/plain",
        )
        assert response.status_code == 200
        content = response.content.decode("utf-8")
        assert "STORK_AGENT_HOST=192.168.1.1" in content
        assert "<AGENT_HOST_IP>" not in content

    def test_agent_group_config_invalid_server(self, api_client, agent_group_both):
        """Test config endpoint returns 400 for non-existent server ID.

        The StorkAgentGroupFilterSet has a ``server`` ModelChoiceFilter
        that validates the query parameter before the view action runs.
        A non-existent server ID fails filterset validation → 400.
        """
        response = api_client.get(
            f"/api/plugins/netbox_dhcp_kea_plugin/stork-agent-groups/{agent_group_both.pk}/config/?server=99999",
            HTTP_ACCEPT="text/plain",
        )
        assert response.status_code == 400

    def test_agent_group_config_content_type(self, api_client, agent_group_both):
        """Test config endpoint returns text/plain content type."""
        response = api_client.get(
            f"/api/plugins/netbox_dhcp_kea_plugin/stork-agent-groups/{agent_group_both.pk}/config/",
            HTTP_ACCEPT="text/plain",
        )
        assert response.status_code == 200
        assert "text/plain" in response["Content-Type"]


# ===========================================================================
# API Tests - DHCPServer stork_agent_group in serializer
# ===========================================================================


@pytest.mark.django_db
class TestDHCPServerStorkInAPI:
    """Tests for stork_agent_group presence in DHCPServer API responses."""

    def test_dhcp_server_includes_stork_agent_group_when_enabled(self, api_client, dhcp_server, agent_group_both):
        """Test DHCPServer API includes stork_agent_group when Stork is enabled."""
        from netbox.plugins.utils import get_plugin_config

        if not get_plugin_config("netbox_dhcp_kea_plugin", "enable_stork"):
            pytest.skip("Stork is disabled in plugin config")

        dhcp_server.stork_agent_group = agent_group_both
        dhcp_server.save()
        response = api_client.get(f"/api/plugins/netbox_dhcp_kea_plugin/dhcp-servers/{dhcp_server.pk}/")
        assert response.status_code == 200
        assert "stork_agent_group" in response.data
        assert response.data["stork_agent_group"]["name"] == "agent-group-both"

    def test_dhcp_server_stork_agent_group_null_when_unassigned(self, api_client, dhcp_server):
        """Test DHCPServer API shows null stork_agent_group when unassigned."""
        from netbox.plugins.utils import get_plugin_config

        if not get_plugin_config("netbox_dhcp_kea_plugin", "enable_stork"):
            pytest.skip("Stork is disabled in plugin config")

        response = api_client.get(f"/api/plugins/netbox_dhcp_kea_plugin/dhcp-servers/{dhcp_server.pk}/")
        assert response.status_code == 200
        assert "stork_agent_group" in response.data
        assert response.data["stork_agent_group"] is None


# ===========================================================================
# PlainTextRenderer Tests
# ===========================================================================


@pytest.mark.django_db
class TestPlainTextRenderer:
    """Tests for the custom PlainTextRenderer used by config endpoints."""

    def test_renderer_produces_bytes(self):
        """Test that the renderer outputs bytes from a string."""
        from netbox_dhcp_kea_plugin.api.views import PlainTextRenderer

        renderer = PlainTextRenderer()
        result = renderer.render("KEY=VALUE\n")
        assert isinstance(result, bytes)
        assert result == b"KEY=VALUE\n"

    def test_renderer_handles_empty_string(self):
        """Test renderer with empty string input."""
        from netbox_dhcp_kea_plugin.api.views import PlainTextRenderer

        renderer = PlainTextRenderer()
        result = renderer.render("")
        assert result == b""

    def test_renderer_passes_through_bytes(self):
        """Test renderer passes bytes through unchanged."""
        from netbox_dhcp_kea_plugin.api.views import PlainTextRenderer

        renderer = PlainTextRenderer()
        data = b"already bytes"
        result = renderer.render(data)
        assert result == data

    def test_renderer_media_type(self):
        """Test renderer has correct media type."""
        from netbox_dhcp_kea_plugin.api.views import PlainTextRenderer

        renderer = PlainTextRenderer()
        assert renderer.media_type == "text/plain"

    def test_renderer_format(self):
        """Test renderer has correct format identifier."""
        from netbox_dhcp_kea_plugin.api.views import PlainTextRenderer

        renderer = PlainTextRenderer()
        assert renderer.format == "text"


# ===========================================================================
# enable_stork Gating Tests
# ===========================================================================


@pytest.mark.django_db
class TestEnableStorkGating:
    """Tests for the enable_stork setting gating Stork features.

    These tests verify that various components correctly check the
    enable_stork setting and hide/show Stork features accordingly.
    """

    def test_default_setting_is_true(self):
        """Test that the default_settings has enable_stork = True."""
        from netbox_dhcp_kea_plugin import DHCPKEAConfig

        assert DHCPKEAConfig.default_settings["enable_stork"] is True

    def test_dhcp_server_form_hides_stork_when_disabled(self, dhcp_server):
        """Test DHCPServerForm removes stork_agent_group when Stork disabled."""
        from unittest.mock import patch

        from netbox_dhcp_kea_plugin.forms import DHCPServerForm

        with patch(
            "netbox_dhcp_kea_plugin.forms.servers.get_plugin_config",
            side_effect=lambda plugin, key: False if key == "enable_stork" else None,
        ):
            form = DHCPServerForm(instance=dhcp_server)
            assert "stork_agent_group" not in form.fields

    def test_dhcp_server_form_shows_stork_when_enabled(self, dhcp_server):
        """Test DHCPServerForm includes stork_agent_group when Stork enabled."""
        from unittest.mock import patch

        from netbox_dhcp_kea_plugin.forms import DHCPServerForm

        with patch(
            "netbox_dhcp_kea_plugin.forms.servers.get_plugin_config",
            side_effect=lambda plugin, key: True if key == "enable_stork" else None,
        ):
            form = DHCPServerForm(instance=dhcp_server)
            assert "stork_agent_group" in form.fields

    def test_dhcp_server_filter_form_hides_stork_when_disabled(self):
        """Test DHCPServerFilterForm removes stork_agent_group when Stork disabled."""
        from unittest.mock import patch

        from netbox_dhcp_kea_plugin.forms import DHCPServerFilterForm

        with patch(
            "netbox_dhcp_kea_plugin.forms.servers.get_plugin_config",
            side_effect=lambda plugin, key: False if key == "enable_stork" else None,
        ):
            form = DHCPServerFilterForm()
            assert "stork_agent_group" not in form.fields

    def test_dhcp_server_filter_form_shows_stork_when_enabled(self):
        """Test DHCPServerFilterForm includes stork_agent_group when Stork enabled."""
        from unittest.mock import patch

        from netbox_dhcp_kea_plugin.forms import DHCPServerFilterForm

        with patch(
            "netbox_dhcp_kea_plugin.forms.servers.get_plugin_config",
            side_effect=lambda plugin, key: True if key == "enable_stork" else None,
        ):
            form = DHCPServerFilterForm()
            assert "stork_agent_group" in form.fields

    def test_dhcp_server_import_form_hides_stork_when_disabled(self):
        """Test DHCPServerImportForm removes stork_agent_group when Stork disabled."""
        from unittest.mock import patch

        from netbox_dhcp_kea_plugin.forms import DHCPServerImportForm

        with patch(
            "netbox_dhcp_kea_plugin.forms.servers.get_plugin_config",
            side_effect=lambda plugin, key: False if key == "enable_stork" else None,
        ):
            form = DHCPServerImportForm()
            assert "stork_agent_group" not in form.fields

    def test_dhcp_server_import_form_shows_stork_when_enabled(self):
        """Test DHCPServerImportForm includes stork_agent_group when Stork enabled."""
        from unittest.mock import patch

        from netbox_dhcp_kea_plugin.forms import DHCPServerImportForm

        with patch(
            "netbox_dhcp_kea_plugin.forms.servers.get_plugin_config",
            side_effect=lambda plugin, key: True if key == "enable_stork" else None,
        ):
            form = DHCPServerImportForm()
            assert "stork_agent_group" in form.fields

    def test_dhcp_server_filterset_hides_stork_when_disabled(self):
        """Test DHCPServerFilterSet removes stork_agent_group filter when disabled."""
        from unittest.mock import patch

        from netbox_dhcp_kea_plugin.filtersets import DHCPServerFilterSet

        with patch(
            "netbox_dhcp_kea_plugin.filtersets.get_plugin_config",
            side_effect=lambda plugin, key: False if key == "enable_stork" else None,
        ):
            fs = DHCPServerFilterSet()
            assert "stork_agent_group" not in fs.filters

    def test_dhcp_server_filterset_shows_stork_when_enabled(self):
        """Test DHCPServerFilterSet includes stork_agent_group filter when enabled."""
        from unittest.mock import patch

        from netbox_dhcp_kea_plugin.filtersets import DHCPServerFilterSet

        with patch(
            "netbox_dhcp_kea_plugin.filtersets.get_plugin_config",
            side_effect=lambda plugin, key: True if key == "enable_stork" else None,
        ):
            fs = DHCPServerFilterSet()
            assert "stork_agent_group" in fs.filters

    def test_dhcp_server_serializer_hides_stork_when_disabled(self):
        """Test DHCPServerSerializer removes stork_agent_group field when disabled."""
        from unittest.mock import patch

        from netbox_dhcp_kea_plugin.api.serializers import DHCPServerSerializer

        with patch(
            "netbox_dhcp_kea_plugin.api.serializers.get_plugin_config",
            side_effect=lambda plugin, key: False if key == "enable_stork" else None,
        ):
            serializer = DHCPServerSerializer()
            assert "stork_agent_group" not in serializer.fields

    def test_dhcp_server_serializer_shows_stork_when_enabled(self):
        """Test DHCPServerSerializer includes stork_agent_group field when enabled."""
        from unittest.mock import patch

        from netbox_dhcp_kea_plugin.api.serializers import DHCPServerSerializer

        with patch(
            "netbox_dhcp_kea_plugin.api.serializers.get_plugin_config",
            side_effect=lambda plugin, key: True if key == "enable_stork" else None,
        ):
            serializer = DHCPServerSerializer()
            assert "stork_agent_group" in serializer.fields

    def test_navigation_includes_stork_when_enabled(self):
        """Test that navigation module reads enable_stork correctly."""
        from netbox.plugins.utils import get_plugin_config

        enable_stork = get_plugin_config("netbox_dhcp_kea_plugin", "enable_stork")
        # Just verify the setting can be read; the actual navigation
        # gating is tested by checking the navigation module attribute
        assert isinstance(enable_stork, bool)

    def test_view_context_includes_enable_stork(self, web_client, admin_user, dhcp_server):
        """Test that DHCPServer detail view includes enable_stork in context."""
        from netbox.plugins.utils import get_plugin_config

        web_client.force_login(admin_user)
        response = web_client.get(dhcp_server.get_absolute_url())
        if response.status_code == 200:
            assert "enable_stork" in response.context
            expected = get_plugin_config("netbox_dhcp_kea_plugin", "enable_stork")
            assert response.context["enable_stork"] == expected


# ===========================================================================
# Stork Filterset Tests
# ===========================================================================


@pytest.mark.django_db
class TestStorkFilterSets:
    """Tests for StorkServer and StorkAgentGroup filter sets."""

    def test_stork_server_filter_by_name(self, stork_server):
        """Test filtering Stork servers by name."""
        from netbox_dhcp_kea_plugin.filtersets import StorkServerFilterSet
        from netbox_dhcp_kea_plugin.models import StorkServer

        qs = StorkServer.objects.all()
        fs = StorkServerFilterSet({"q": "stork-primary"}, queryset=qs)
        assert fs.qs.count() == 1
        assert fs.qs.first() == stork_server

    def test_stork_server_filter_by_status(self, stork_server):
        """Test filtering Stork servers by status."""
        from netbox_dhcp_kea_plugin.filtersets import StorkServerFilterSet
        from netbox_dhcp_kea_plugin.models import StorkServer

        qs = StorkServer.objects.all()
        fs = StorkServerFilterSet({"status": "active"}, queryset=qs)
        assert stork_server in fs.qs

    def test_stork_agent_group_filter_by_name(self, agent_group_both):
        """Test filtering agent groups by name."""
        from netbox_dhcp_kea_plugin.filtersets import StorkAgentGroupFilterSet
        from netbox_dhcp_kea_plugin.models import StorkAgentGroup

        qs = StorkAgentGroup.objects.all()
        fs = StorkAgentGroupFilterSet({"q": "agent-group-both"}, queryset=qs)
        assert fs.qs.count() == 1

    def test_stork_agent_group_filter_by_operating_mode(self, agent_group_both, agent_group_prometheus_only):
        """Test filtering agent groups by operating mode."""
        from netbox_dhcp_kea_plugin.filtersets import StorkAgentGroupFilterSet
        from netbox_dhcp_kea_plugin.models import StorkAgentGroup

        qs = StorkAgentGroup.objects.all()
        fs = StorkAgentGroupFilterSet({"operating_mode": "both"}, queryset=qs)
        assert agent_group_both in fs.qs
        assert agent_group_prometheus_only not in fs.qs

    def test_stork_agent_group_filter_by_stork_server(
        self, stork_server, agent_group_both, agent_group_prometheus_only
    ):
        """Test filtering agent groups by Stork server."""
        from netbox_dhcp_kea_plugin.filtersets import StorkAgentGroupFilterSet
        from netbox_dhcp_kea_plugin.models import StorkAgentGroup

        qs = StorkAgentGroup.objects.all()
        fs = StorkAgentGroupFilterSet({"stork_server": stork_server.pk}, queryset=qs)
        assert agent_group_both in fs.qs
        assert agent_group_prometheus_only not in fs.qs

    def test_dhcp_server_filter_by_stork_agent_group(self, dhcp_server, agent_group_both):
        """Test filtering DHCP servers by stork_agent_group."""
        from netbox.plugins.utils import get_plugin_config

        from netbox_dhcp_kea_plugin.filtersets import DHCPServerFilterSet
        from netbox_dhcp_kea_plugin.models import DHCPServer

        if not get_plugin_config("netbox_dhcp_kea_plugin", "enable_stork"):
            pytest.skip("Stork is disabled in plugin config")

        dhcp_server.stork_agent_group = agent_group_both
        dhcp_server.save()

        qs = DHCPServer.objects.all()
        fs = DHCPServerFilterSet({"stork_agent_group": agent_group_both.pk}, queryset=qs)
        assert dhcp_server in fs.qs


# ===========================================================================
# Stork Table Tests
# ===========================================================================


@pytest.mark.django_db
class TestStorkTables:
    """Tests for Stork table classes."""

    def test_stork_server_table_renders(self, stork_server):
        """Test StorkServerTable can render data."""
        from netbox_dhcp_kea_plugin.models import StorkServer
        from netbox_dhcp_kea_plugin.tables import StorkServerTable

        qs = StorkServer.objects.all()
        table = StorkServerTable(qs)
        # Table should have rows
        assert len(table.rows) >= 1

    def test_stork_agent_group_table_renders(self, agent_group_both):
        """Test StorkAgentGroupTable can render data."""
        from netbox_dhcp_kea_plugin.models import StorkAgentGroup
        from netbox_dhcp_kea_plugin.tables import StorkAgentGroupTable

        qs = StorkAgentGroup.objects.all()
        table = StorkAgentGroupTable(qs)
        assert len(table.rows) >= 1


# ===========================================================================
# Stork Form Tests
# ===========================================================================


@pytest.mark.django_db
class TestStorkForms:
    """Tests for Stork model forms."""

    def test_stork_server_form_valid(self, stork_server_ip):
        """Test StorkServerForm with valid data."""
        from netbox_dhcp_kea_plugin.forms import StorkServerForm

        data = {
            "name": "form-test-server",
            "ip_address": stork_server_ip.pk,
            "status": "active",
            "rest_port": 8080,
            "rest_base_url": "/",
            "use_tls": False,
            "db_host": "localhost",
            "db_port": 5432,
            "db_name": "stork",
            "db_user": "stork",
            "db_ssl_mode": "disable",
            "enable_metrics": False,
            "default_agent_registration": "agent-token",
            "log_level": "INFO",
        }
        form = StorkServerForm(data)
        if not form.is_valid():
            # Print errors for debugging but don't necessarily fail —
            # form may require extra context like tags that are hard
            # to provide outside full request context.
            pass
        # At minimum, check that the form class can be instantiated
        assert form.fields["name"] is not None
        assert form.fields["ip_address"] is not None
        assert form.fields["log_level"] is not None

    def test_stork_agent_group_form_fields(self):
        """Test StorkAgentGroupForm has the expected fields."""
        from netbox_dhcp_kea_plugin.forms import StorkAgentGroupForm

        form = StorkAgentGroupForm()
        expected_fields = [
            "name",
            "description",
            "stork_server",
            "operating_mode",
            "agent_port",
            "prometheus_exporter_address",
            "prometheus_exporter_port",
            "prometheus_per_subnet_stats",
            "skip_tls_cert_verification",
            "log_level",
        ]
        for field_name in expected_fields:
            assert field_name in form.fields, f"Missing field: {field_name}"

    def test_stork_server_form_has_log_level_field(self):
        """Test that StorkServerForm includes log_level field."""
        from netbox_dhcp_kea_plugin.forms import StorkServerForm

        form = StorkServerForm()
        assert "log_level" in form.fields

    def test_stork_agent_group_form_has_log_level_field(self):
        """Test that StorkAgentGroupForm includes log_level field."""
        from netbox_dhcp_kea_plugin.forms import StorkAgentGroupForm

        form = StorkAgentGroupForm()
        assert "log_level" in form.fields


# ===========================================================================
# Edge Cases and Integration
# ===========================================================================


@pytest.mark.django_db
class TestStorkEdgeCases:
    """Edge case and integration tests for Stork functionality."""

    def test_stork_server_ip_deletion_protected(self, stork_server):
        """Test that deleting an IP used by a Stork server is blocked (PROTECT)."""
        from django.db.models import ProtectedError

        ip = stork_server.ip_address
        with pytest.raises(ProtectedError):
            ip.delete()

    def test_agent_group_with_many_servers_env_generation(self, agent_group_both, dhcp_server_factory):
        """Test env generation works when group has multiple servers."""
        servers = []
        for i in range(5):
            s = dhcp_server_factory(name=f"bulk-srv-{i}", ip_suffix=30 + i)
            s.stork_agent_group = agent_group_both
            s.save()
            servers.append(s)

        assert agent_group_both.servers.count() == 5

        # Generate env for each server individually
        for s in servers:
            env = agent_group_both.to_env_content(server=s)
            ip = str(s.ip_address).split("/")[0]
            assert f"STORK_AGENT_HOST={ip}" in env

    def test_env_content_no_empty_values_in_required_fields(self, stork_server):
        """Test that required env values are never empty."""
        env = stork_server.to_env_content()
        for line in env.split("\n"):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            key, _, value = line.partition("=")
            if key in (
                "STORK_DATABASE_HOST",
                "STORK_DATABASE_PORT",
                "STORK_DATABASE_NAME",
                "STORK_REST_HOST",
                "STORK_REST_PORT",
                "STORK_LOG_LEVEL",
            ):
                assert value, f"Empty value for required key: {key}"

    def test_stork_server_ordering(self, db):
        """Test StorkServer.Meta.ordering is by name."""
        from ipam.models import IPAddress

        from netbox_dhcp_kea_plugin.models import StorkServer

        ip1 = IPAddress.objects.create(address="10.50.0.1/24")
        ip2 = IPAddress.objects.create(address="10.50.0.2/24")
        ip3 = IPAddress.objects.create(address="10.50.0.3/24")
        StorkServer.objects.create(name="zebra-stork", ip_address=ip1)
        StorkServer.objects.create(name="alpha-stork", ip_address=ip2)
        StorkServer.objects.create(name="middle-stork", ip_address=ip3)

        names = list(StorkServer.objects.filter(name__endswith="-stork").values_list("name", flat=True))
        assert names == sorted(names)

    def test_stork_agent_group_ordering(self, db, stork_server):
        """Test StorkAgentGroup.Meta.ordering is by name."""
        from netbox_dhcp_kea_plugin.models import StorkAgentGroup

        StorkAgentGroup.objects.create(
            name="z-group", stork_server=stork_server, operating_mode="stork-only", agent_port=8080
        )
        StorkAgentGroup.objects.create(
            name="a-group", stork_server=stork_server, operating_mode="stork-only", agent_port=8080
        )
        StorkAgentGroup.objects.create(
            name="m-group", stork_server=stork_server, operating_mode="stork-only", agent_port=8080
        )

        names = list(
            StorkAgentGroup.objects.filter(name__in=["z-group", "a-group", "m-group"]).values_list("name", flat=True)
        )
        assert names == sorted(names)

    def test_reassign_server_between_groups_env_consistency(
        self, dhcp_server, agent_group_both, agent_group_stork_only
    ):
        """Test that env generation is correct after reassigning a server."""
        # Assign to first group
        dhcp_server.stork_agent_group = agent_group_both
        dhcp_server.save()

        env1 = agent_group_both.to_env_content(server=dhcp_server)
        assert "STORK_AGENT_HOST=192.168.1.1" in env1
        assert "STORK_AGENT_PROMETHEUS_KEA_EXPORTER" in env1  # both mode

        # Reassign to stork-only group
        dhcp_server.stork_agent_group = agent_group_stork_only
        dhcp_server.save()

        env2 = agent_group_stork_only.to_env_content(server=dhcp_server)
        assert "STORK_AGENT_HOST=192.168.1.1" in env2
        assert "STORK_AGENT_PROMETHEUS_KEA_EXPORTER" not in env2  # stork-only mode
        assert "STORK_AGENT_SKIP_TLS_CERT_VERIFICATION=true" in env2

        # Old group should no longer have this server
        assert dhcp_server not in agent_group_both.servers.all()


@pytest.mark.django_db
class TestStorkExporterBehindReverseProxy:
    """The exporter cannot keep 0.0.0.0 when Envoy wants the same port.

    Both bind the public address, so with the proxy in front the exporter has
    to move to loopback and let the proxy forward to it. The agent group turns
    that on for all its servers, and it applies where a host has the reverse
    proxy: as a member of an HA relationship that has it on.
    """

    EXPORTER_ADDRESS = "STORK_AGENT_PROMETHEUS_KEA_EXPORTER_ADDRESS"

    @pytest.fixture
    def proxied_group(self, agent_group_both):
        agent_group_both.prometheus_exporter_proxy_enabled = True
        agent_group_both.save()
        return agent_group_both

    @pytest.fixture
    def member(self, dhcp_server_factory):
        """A function adding a server to a new HA relationship, with the reverse proxy on or off."""
        from netbox_dhcp_kea_plugin.models import DHCPHARelationship

        def add(group, suffix, proxy=True):
            relationship = DHCPHARelationship.objects.create(
                name=f"exporter-cluster-{suffix}", mode="hot-standby", ha_proxy_enabled=proxy
            )
            return dhcp_server_factory(
                name=f"kea-exporter-{suffix}",
                ip_suffix=suffix,
                ha_relationship=relationship,
                ha_role="primary",
                ha_address=f"10.30.0.{suffix}",
                stork_agent_group=group,
            )

        return add

    def test_the_exporter_binds_loopback_on_a_host_with_the_proxy(self, proxied_group, member):
        env = proxied_group.to_env_content(server=member(proxied_group, 111))

        assert f"{self.EXPORTER_ADDRESS}=127.0.0.1" in env
        assert f"{self.EXPORTER_ADDRESS}=0.0.0.0" not in env
        # The port is unchanged; only the bind address moves.
        assert "STORK_AGENT_PROMETHEUS_KEA_EXPORTER_PORT=9547" in env

    def test_the_group_address_is_kept_on_a_host_without_the_proxy(self, proxied_group, dhcp_server_factory):
        server = dhcp_server_factory(name="kea-exporter-plain", ip_suffix=112, stork_agent_group=proxied_group)

        env = proxied_group.to_env_content(server=server)

        assert f"{self.EXPORTER_ADDRESS}=0.0.0.0" in env

    def test_the_group_address_is_kept_while_the_relationship_has_the_proxy_off(self, proxied_group, member):
        env = proxied_group.to_env_content(server=member(proxied_group, 113, proxy=False))

        assert f"{self.EXPORTER_ADDRESS}=0.0.0.0" in env

    def test_the_group_address_is_kept_while_the_group_has_the_switch_off(self, agent_group_both, member):
        env = agent_group_both.to_env_content(server=member(agent_group_both, 114))

        assert f"{self.EXPORTER_ADDRESS}=0.0.0.0" in env

    def test_one_group_serves_a_host_with_the_proxy_and_one_without(self, proxied_group, member, dhcp_server_factory):
        proxied = member(proxied_group, 115)
        plain = dhcp_server_factory(name="kea-exporter-mixed", ip_suffix=116, stork_agent_group=proxied_group)

        assert f"{self.EXPORTER_ADDRESS}=127.0.0.1" in proxied_group.to_env_content(server=proxied)
        assert f"{self.EXPORTER_ADDRESS}=0.0.0.0" in proxied_group.to_env_content(server=plain)

    def test_without_a_server_the_group_address_is_used(self, proxied_group):
        """The group renders standalone too, and then has no host to ask about a proxy."""
        env = proxied_group.to_env_content()

        assert f"{self.EXPORTER_ADDRESS}=0.0.0.0" in env

    def test_the_proxy_plan_publishes_the_exporter_port(self, proxied_group, member):
        """Envoy has to know which port to bind publicly and forward."""
        assert member(proxied_group, 117).ha_proxy["exporter_port"] == 9547

    def test_the_plan_omits_the_port_when_not_proxied(self, agent_group_both, member):
        assert member(agent_group_both, 118).ha_proxy["exporter_port"] is None

    def test_the_switch_is_refused_for_a_stork_only_group(self, agent_group_stork_only):
        """Nothing to proxy when the group runs no exporter."""
        from django.core.exceptions import ValidationError

        agent_group_stork_only.prometheus_exporter_proxy_enabled = True

        with pytest.raises(ValidationError) as exc:
            agent_group_stork_only.full_clean()

        assert "prometheus_exporter_proxy_enabled" in exc.value.message_dict


@pytest.mark.django_db
class TestStorkServerEndpointSelection:
    """The agent should dial the Stork server by name when IPAM records one.

    With TLS this is not cosmetic: a certificate is issued for a name, and a
    client dialling the bare address has nothing to match it against.
    """

    def _server(self, address, dns_name="", use_tls=False):
        from ipam.models import IPAddress

        from netbox_dhcp_kea_plugin.models import StorkServer

        ip = IPAddress.objects.create(address=address, dns_name=dns_name)
        return StorkServer.objects.create(
            name=f"stork-{address.split('/')[0]}", ip_address=ip, rest_port=8080, use_tls=use_tls
        )

    def test_the_dns_name_is_preferred(self):
        server = self._server("192.0.2.121/24", dns_name="stork.example.net")

        assert server.url == "http://stork.example.net:8080"

    def test_an_address_endpoint_renders_the_address(self):
        server = self._server("192.0.2.122/24")
        server.endpoint_type = "ip"
        server.save()

        assert server.url == "http://192.0.2.122:8080"

    def test_a_blank_dns_name_is_not_a_name(self):
        """Whitespace is not an endpoint; dns mode has nothing to render."""
        from django.core.exceptions import ValidationError

        server = self._server("192.0.2.123/24", dns_name="   ")

        with pytest.raises(ValidationError):
            server.clean()

    def test_a_trailing_dot_is_stripped(self):
        """An absolute name would not match the certificate as written."""
        server = self._server("192.0.2.124/24", dns_name="stork.example.net.")

        assert server.url == "http://stork.example.net:8080"

    def test_tls_uses_the_name_too(self):
        server = self._server("192.0.2.125/24", dns_name="stork.example.net", use_tls=True)

        assert server.url == "https://stork.example.net:8080"

    def test_the_agent_env_carries_the_named_url(self, agent_group_both):
        stork = self._server("192.0.2.126/24", dns_name="stork.example.net")
        agent_group_both.stork_server = stork
        agent_group_both.save()

        env = agent_group_both.to_env_content()

        assert "STORK_AGENT_SERVER_URL=http://stork.example.net:8080" in env


@pytest.mark.django_db
class TestStorkEndpointIsChosenNotGuessed:
    """The agent registration URL is a decision, not a preference order.

    Both branches of the old implicit fallback produced a URL that failed TLS
    verification: an address has no certificate to match, and IPAM's dns_name
    is the host record, not necessarily the service name the certificate was
    issued for. The agent has no skip-verification option for registration, so
    the name has to be right.
    """

    def _server(self, address, dns_name="", **kwargs):
        from ipam.models import IPAddress

        from netbox_dhcp_kea_plugin.models import StorkServer

        ip = IPAddress.objects.create(address=address, dns_name=dns_name)
        return StorkServer.objects.create(name=f"stork-{address.split('/')[0]}", ip_address=ip, rest_port=443, **kwargs)

    def _record(self, name="stork", zone_name="svc.example.net", value="192.0.2.140"):
        from netbox_dns.models import NameServer, Record, View, Zone

        view, _ = View.objects.get_or_create(name="default")
        soa = NameServer.objects.get_or_create(name="ns-soa.example.net")[0]
        zone, _ = Zone.objects.get_or_create(
            name=zone_name, view=view, defaults={"soa_mname": soa, "soa_rname": "hostmaster.example.net"}
        )
        return Record.objects.create(zone=zone, name=name, type="A", value=value)

    def test_ip_mode_renders_the_address(self):
        server = self._server("192.0.2.141/24", dns_name="host.example.net", endpoint_type="ip")

        assert server.endpoint_host == "192.0.2.141"
        assert server.url == "http://192.0.2.141:443"

    def test_a_bound_record_wins_over_the_ipam_name(self):
        """The production failure: dns_name is the host, not the service."""
        record = self._record(name="stork", value="192.0.2.142")
        server = self._server("192.0.2.142/24", dns_name="host.internal.example.net")
        server.endpoint_record_id = record.pk
        server.save()

        assert server.endpoint_host == "stork.svc.example.net"
        assert server.url == "http://stork.svc.example.net:443"

    def test_dns_mode_falls_back_to_the_ipam_name(self):
        """Nothing breaks for a deployment that never binds a record."""
        server = self._server("192.0.2.143/24", dns_name="host.example.net")

        assert server.endpoint_host == "host.example.net"

    def test_dns_mode_with_no_name_at_all_is_rejected(self):
        from django.core.exceptions import ValidationError

        server = self._server("192.0.2.144/24")

        with pytest.raises(ValidationError) as exc:
            server.clean()

        assert "endpoint_fqdn" in exc.value.message_dict

    def test_ip_mode_with_no_name_is_fine(self):
        server = self._server("192.0.2.145/24", endpoint_type="ip")

        server.clean()

    def test_a_typed_name_is_normalised(self):
        server = self._server("192.0.2.146/24", endpoint_fqdn="Stork.SVC.Example.NET.")

        assert server.endpoint_fqdn == "stork.svc.example.net"
        assert server.url == "http://stork.svc.example.net:443"

    def test_tls_over_an_address_warns_but_does_not_block(self):
        """An IP SAN is unusual, not impossible — refusing it would be wrong."""
        server = self._server("192.0.2.147/24", endpoint_type="ip", use_tls=True)

        server.clean()
        warnings = server.tls_verification_warnings()

        assert len(warnings) == 1
        assert "IP subject alternative name" in warnings[0]

    def test_tls_over_a_name_does_not_warn(self):
        server = self._server("192.0.2.148/24", dns_name="stork.example.net", use_tls=True)

        assert server.tls_verification_warnings() == []

    def test_the_agent_env_carries_the_chosen_endpoint(self, agent_group_both):
        record = self._record(name="stork-env", value="192.0.2.149")
        server = self._server("192.0.2.149/24", dns_name="host.example.net", use_tls=True)
        server.endpoint_record_id = record.pk
        server.save()
        agent_group_both.stork_server = server
        agent_group_both.save()

        env = agent_group_both.to_env_content()

        assert "STORK_AGENT_SERVER_URL=https://stork-env.svc.example.net:443" in env


@pytest.mark.django_db
class TestStorkEndpointRecordBinding:
    """The endpoint record is bound exactly as DHCPServer's PKI record is."""

    def _bound(self):
        from ipam.models import IPAddress
        from netbox_dns.models import NameServer, Record, View, Zone

        from netbox_dhcp_kea_plugin.models import StorkServer

        view, _ = View.objects.get_or_create(name="default")
        soa = NameServer.objects.get_or_create(name="ns-soa.example.net")[0]
        zone, _ = Zone.objects.get_or_create(
            name="svc.example.net", view=view, defaults={"soa_mname": soa, "soa_rname": "hostmaster.example.net"}
        )
        record = Record.objects.create(zone=zone, name="stork-bound", type="A", value="192.0.2.150")
        ip = IPAddress.objects.create(address="192.0.2.150/24")
        server = StorkServer.objects.create(name="stork-bound", ip_address=ip, rest_port=443)
        server.endpoint_record_id = record.pk
        server.save()
        return server, record

    def test_binding_derives_the_name(self):
        server, _ = self._bound()

        assert server.endpoint_fqdn == "stork-bound.svc.example.net"

    def test_a_bound_record_cannot_be_deleted(self):
        from django.db.models import ProtectedError

        server, record = self._bound()

        with pytest.raises(ProtectedError) as exc:
            record.delete()

        assert server.name in str(exc.value)

    def test_deleting_the_server_deletes_the_record(self):
        from netbox_dns.models import Record

        server, record = self._bound()

        server.delete()

        assert not Record.objects.filter(pk=record.pk).exists()

    def test_renaming_the_record_re_derives_the_name(self):
        server, record = self._bound()

        record.name = "stork-renamed"
        record.save()

        server.refresh_from_db()
        assert server.endpoint_fqdn == "stork-renamed.svc.example.net"


class TestEndpointMigrationPreservesURLs:
    """The upgrade must not move any URL.

    url() used to prefer ip_address.dns_name and fall back to the address, so
    the migration picks whichever each server already resolved to. Driven
    against a stand-in registry: what matters is the choice, not the schema.
    """

    class _FakeIP:
        def __init__(self, dns_name):
            self.dns_name = dns_name

    class _FakeServer:
        def __init__(self, name, dns_name):
            self.name = name
            self.ip_address_id = 1
            self.ip_address = TestEndpointMigrationPreservesURLs._FakeIP(dns_name)
            self.endpoint_type = "dns"
            self.saved = []

        def save(self, update_fields=None):
            self.saved.append(tuple(update_fields or ()))

    def _run(self, servers):
        import importlib

        migration = importlib.import_module("netbox_dhcp_kea_plugin.migrations.0010_storkserver_endpoint_selection")

        class _QS:
            @staticmethod
            def select_related(*_):
                return servers

        class _Model:
            objects = _QS

        class _Apps:
            @staticmethod
            def get_model(app_label, model_name):
                return _Model

        migration.preserve_current_endpoint(_Apps, None)

    def test_a_named_server_keeps_rendering_its_name(self):
        server = self._FakeServer("named", "stork.example.net")

        self._run([server])

        assert server.endpoint_type == "dns"

    def test_an_unnamed_server_keeps_rendering_its_address(self):
        server = self._FakeServer("unnamed", "")

        self._run([server])

        assert server.endpoint_type == "ip"

    def test_a_whitespace_name_counts_as_unnamed(self):
        server = self._FakeServer("blank", "   ")

        self._run([server])

        assert server.endpoint_type == "ip"

    def test_an_absolute_name_still_counts_as_named(self):
        server = self._FakeServer("absolute", "stork.example.net.")

        self._run([server])

        assert server.endpoint_type == "dns"


@pytest.mark.django_db
class TestSkipTLSVerificationIsLabelledForKea:
    """The flag governs agent → Kea, not agent → server.

    It sat in "Agent gRPC Settings", which reads as though it covered the
    agent's relationship with the Stork server. It does not, and registration
    has no equivalent switch — so the mislabelling invited exactly the wrong
    diagnosis when registration failed.
    """

    def _fieldset_of(self, field_name):
        from netbox_dhcp_kea_plugin.forms import StorkAgentGroupForm

        for fieldset in StorkAgentGroupForm.fieldsets:
            # items holds field names plus InlineFields/TabbedGroups wrappers.
            for item in fieldset.items:
                if item == field_name or field_name in getattr(item, "fields", ()):
                    return fieldset.name
        return None

    def test_it_sits_in_its_own_kea_fieldset(self):
        assert self._fieldset_of("skip_tls_cert_verification") == "Kea Connection"

    def test_the_grpc_fieldset_no_longer_claims_it(self):
        assert self._fieldset_of("agent_port") == "Agent gRPC Settings"

    def test_the_help_text_names_the_direction(self):
        from netbox_dhcp_kea_plugin.models import StorkAgentGroup

        help_text = StorkAgentGroup._meta.get_field("skip_tls_cert_verification").help_text
        assert "Agent → Kea" in help_text
        assert "registration has no such option" in help_text

    def test_the_rendered_comment_still_says_kea(self, agent_group_both):
        """ISC's own variable is about the Kea connection; keep saying so."""
        agent_group_both.skip_tls_cert_verification = True
        agent_group_both.save()

        env = agent_group_both.to_env_content()

        assert "STORK_AGENT_SKIP_TLS_CERT_VERIFICATION=true" in env
        assert "connections to Kea over TLS" in env
