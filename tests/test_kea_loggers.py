"""Kea's loggers section on a DHCP server and a D2 daemon.

Kea 3.0 and later write log files only in their own log directory and refuse
to start otherwise, which ``kea-dhcp4 -t`` doesn't catch. So the path is never
a field: it is the kea_log_dir setting and the daemon's name.
"""

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.urls import reverse
from rest_framework.test import APIClient

pytestmark = pytest.mark.django_db

PLUGIN = "netbox_dhcp_kea_plugin"


@pytest.fixture
def server(dhcp_server_factory):
    return dhcp_server_factory(name="log-1", ip_suffix=150)


@pytest.fixture
def d2_daemon():
    from netbox_dhcp_kea_plugin.models import D2Daemon

    return D2Daemon.objects.create(name="log-d2", listener_mode=D2Daemon.LISTENER_MODE_LOCAL)


def loggers(server):
    return server.to_kea_dict()["Dhcp4"].get("loggers")


def test_a_server_logs_to_its_file_and_stdout_by_default(server):
    assert loggers(server) == [
        {
            "name": "kea-dhcp4",
            "severity": "INFO",
            "output-options": [
                {"output": "/var/log/kea/kea-dhcp4.log", "maxsize": 20971520, "maxver": 5, "flush": True},
                {"output": "stdout"},
            ],
        }
    ]


def test_a_d2_daemon_logs_to_its_own_file(d2_daemon):
    (logger,) = d2_daemon.render([])["DhcpDdns"]["loggers"]

    assert logger["name"] == "kea-dhcp-ddns"
    assert logger["output-options"][0]["output"] == "/var/log/kea/kea-dhcp-ddns.log"


def test_the_settings_decide_the_directory_and_rotation(server, monkeypatch):
    config = settings.PLUGINS_CONFIG[PLUGIN]
    monkeypatch.setitem(config, "kea_log_dir", "/srv/kea-logs")
    monkeypatch.setitem(config, "kea_log_maxsize", 1048576)
    monkeypatch.setitem(config, "kea_log_maxver", 2)

    file_output = loggers(server)[0]["output-options"][0]

    assert file_output == {"output": "/srv/kea-logs/kea-dhcp4.log", "maxsize": 1048576, "maxver": 2, "flush": True}


@pytest.mark.parametrize(
    ("to_file", "to_stdout", "outputs"),
    [
        (True, False, ["/var/log/kea/kea-dhcp4.log"]),
        (False, True, ["stdout"]),
    ],
)
def test_either_output_alone(server, to_file, to_stdout, outputs):
    server.log_to_file = to_file
    server.log_to_stdout = to_stdout

    assert [output["output"] for output in loggers(server)[0]["output-options"]] == outputs


def test_with_both_outputs_off_no_loggers_are_rendered(server, d2_daemon):
    for obj in (server, d2_daemon):
        obj.log_to_file = False
        obj.log_to_stdout = False

    assert "loggers" not in server.to_kea_dict()["Dhcp4"]
    assert "loggers" not in d2_daemon.render([])["DhcpDdns"]
    assert server.log_file is None


def test_the_debug_level_is_rendered_only_with_debug(server):
    assert "debuglevel" not in loggers(server)[0]

    server.log_severity = "DEBUG"
    server.log_debuglevel = 40

    assert loggers(server)[0]["severity"] == "DEBUG"
    assert loggers(server)[0]["debuglevel"] == 40


def test_a_debug_level_without_debug_is_refused(server, d2_daemon):
    for obj in (server, d2_daemon):
        obj.log_severity = "INFO"
        obj.log_debuglevel = 10
        with pytest.raises(ValidationError) as excinfo:
            obj.full_clean()
        assert "log_debuglevel" in excinfo.value.message_dict


def test_a_debug_level_above_99_is_refused(server):
    server.log_severity = "DEBUG"
    server.log_debuglevel = 100

    with pytest.raises(ValidationError) as excinfo:
        server.full_clean()
    assert "log_debuglevel" in excinfo.value.message_dict


def test_an_import_without_the_columns_gets_the_defaults():
    from netbox_dhcp_kea_plugin.forms import D2DaemonImportForm

    form = D2DaemonImportForm(
        data={
            "name": "imported-d2",
            "listener_mode": "local",
            "port": "53001",
            "ncr_protocol": "UDP",
            "ncr_format": "JSON",
        }
    )

    assert form.is_valid(), form.errors
    daemon = form.save()
    assert (daemon.log_to_file, daemon.log_to_stdout, daemon.log_severity, daemon.log_debuglevel) == (
        True,
        True,
        "INFO",
        0,
    )


def test_the_api_reads_and_writes_the_fields(server):
    client = APIClient()
    client.force_authenticate(user=get_user_model().objects.create_superuser(username="logs", password="x"))
    url = reverse("plugins-api:netbox_dhcp_kea_plugin-api:dhcpserver-detail", args=[server.pk])

    data = client.get(url).data
    assert (data["log_to_file"], data["log_to_stdout"], data["log_severity"], data["log_debuglevel"]) == (
        True,
        True,
        "INFO",
        0,
    )

    resp = client.patch(url, {"log_to_stdout": False, "log_severity": "WARN"}, format="json")

    assert resp.status_code == 200, resp.data
    server.refresh_from_db()
    assert (server.log_to_stdout, server.log_severity) == (False, "WARN")


@pytest.mark.parametrize(
    ("setting", "value"),
    [
        ("kea_log_dir", "var/log/kea"),
        ("kea_log_dir", "/var/log/kea/"),
        ("kea_log_maxsize", 0),
        ("kea_log_maxver", "5"),
    ],
)
def test_netbox_refuses_to_start_with_an_unusable_setting(monkeypatch, setting, value):
    from netbox_dhcp_kea_plugin import DHCPKEAConfig

    monkeypatch.setitem(settings.PLUGINS_CONFIG[PLUGIN], setting, value)

    with pytest.raises(ImproperlyConfigured, match=setting):
        DHCPKEAConfig._validate_kea_logging()
