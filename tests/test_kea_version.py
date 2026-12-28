"""The Kea version a server runs: its own, its HA relationship's, or the default."""

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.urls import reverse
from rest_framework.test import APIClient

pytestmark = pytest.mark.django_db

APP = "netbox_dhcp_kea_plugin"


@pytest.fixture
def default_version(monkeypatch):
    """Set default_kea_version for one test."""

    def set_default(value):
        monkeypatch.setitem(settings.PLUGINS_CONFIG[APP], "default_kea_version", value)

    return set_default


@pytest.fixture
def pair(dhcp_server_factory):
    from netbox_dhcp_kea_plugin.models import DHCPHARelationship

    ha = DHCPHARelationship.objects.create(name="version-pair", mode="hot-standby")
    primary = dhcp_server_factory(
        name="ver-1", ip_suffix=120, ha_relationship=ha, ha_role="primary", ha_address="10.70.0.1"
    )
    standby = dhcp_server_factory(
        name="ver-2", ip_suffix=121, ha_relationship=ha, ha_role="standby", ha_address="10.70.0.2"
    )
    return ha, primary, standby


class TestEffectiveVersion:
    def test_a_blank_server_follows_the_default(self, dhcp_server):
        assert dhcp_server.kea_version == ""
        assert dhcp_server.effective_kea_version == "3.0"

    def test_the_default_comes_from_the_setting(self, dhcp_server, default_version):
        default_version("3.2")

        assert dhcp_server.effective_kea_version == "3.2"

    def test_a_server_of_its_own_keeps_its_version(self, dhcp_server, default_version):
        default_version("3.2")
        dhcp_server.kea_version = "3.0.5"

        assert dhcp_server.effective_kea_version == "3.0.5"

    def test_a_blank_member_follows_its_relationship(self, pair):
        ha, primary, standby = pair
        ha.kea_version = "3.2"
        ha.save()

        primary.refresh_from_db()
        standby.refresh_from_db()
        assert primary.effective_kea_version == "3.2"
        assert standby.effective_kea_version == "3.2"

    def test_a_members_own_version_wins(self, pair):
        """During an upgrade the members run different versions for a while."""
        ha, primary, standby = pair
        ha.kea_version = "3.0"
        ha.save()
        standby.refresh_from_db()
        standby.kea_version = "3.2"
        standby.save()

        primary.refresh_from_db()
        standby.refresh_from_db()
        assert primary.effective_kea_version == "3.0"
        assert standby.effective_kea_version == "3.2"

    def test_a_member_with_its_own_version_keeps_it_when_the_default_changes(self, pair, default_version):
        _ha, _primary, standby = pair
        standby.kea_version = "3.0.5"
        default_version("3.2")

        assert standby.effective_kea_version == "3.0.5"

    def test_a_blank_relationship_follows_the_default(self, pair, default_version):
        _ha, primary, _standby = pair
        default_version("3.2.1")

        assert primary.effective_kea_version == "3.2.1"


class TestValidation:
    @pytest.mark.parametrize("value", ["3.0", "3.2", "3.2.1", "10.12.3"])
    def test_a_train_or_full_version_is_accepted(self, dhcp_server, value):
        dhcp_server.kea_version = value

        dhcp_server.full_clean()

    @pytest.mark.parametrize("value", ["3", "v3.2", "3.2.x", "3.2.1.4", "stable", " 3.2"])
    def test_anything_else_is_refused(self, dhcp_server, value):
        dhcp_server.kea_version = value

        with pytest.raises(ValidationError) as exc:
            dhcp_server.full_clean()

        assert "kea_version" in exc.value.message_dict

    def test_the_relationship_checks_the_format_too(self, pair):
        ha, _primary, _standby = pair
        ha.kea_version = "latest"

        with pytest.raises(ValidationError) as exc:
            ha.full_clean()

        assert "kea_version" in exc.value.message_dict

    def test_an_ha_member_may_set_its_own(self, pair):
        _ha, primary, standby = pair
        primary.kea_version = "3.2"
        standby.kea_version = "3.0"

        primary.full_clean()
        standby.full_clean()

    def test_the_member_form_has_the_version(self, pair):
        from netbox_dhcp_kea_plugin.forms import DHCPServerForm

        _ha, _primary, standby = pair

        assert "kea_version" in DHCPServerForm(instance=standby).fields

    def test_a_server_leaving_ha_may_set_its_own(self, pair):
        _ha, primary, _standby = pair
        primary.ha_relationship = None
        primary.ha_role = ""
        primary.kea_version = "3.2"

        primary.full_clean()


class TestDefaultSetting:
    @pytest.mark.parametrize("value", ["3.2", "3.2.1"])
    def test_a_version_is_accepted(self, default_version, value):
        from netbox_dhcp_kea_plugin import DHCPKEAConfig

        default_version(value)

        DHCPKEAConfig._validate_default_kea_version()

    @pytest.mark.parametrize("value", ["", "3", "stable", "3.2\n", None, 3.2])
    def test_anything_else_stops_netbox(self, default_version, value):
        from netbox_dhcp_kea_plugin import DHCPKEAConfig

        default_version(value)

        with pytest.raises(ImproperlyConfigured, match="default_kea_version"):
            DHCPKEAConfig._validate_default_kea_version()


class TestAPI:
    @pytest.fixture
    def api(self):
        client = APIClient()
        client.force_authenticate(user=get_user_model().objects.create_superuser(username="kea-version", password="x"))
        return client

    @staticmethod
    def _url(server):
        return reverse("plugins-api:netbox_dhcp_kea_plugin-api:dhcpserver-detail", args=[server.pk])

    def test_a_server_shows_stored_and_effective(self, api, dhcp_server):
        data = api.get(self._url(dhcp_server)).data

        assert data["kea_version"] == ""
        assert data["effective_kea_version"] == "3.0"

    def test_writing_back_what_was_read_keeps_it_blank(self, api, dhcp_server, default_version):
        data = api.get(self._url(dhcp_server)).data

        resp = api.patch(
            self._url(dhcp_server),
            {"kea_version": data["kea_version"], "effective_kea_version": "9.9"},
            format="json",
        )

        assert resp.status_code == 200, resp.data
        dhcp_server.refresh_from_db()
        assert dhcp_server.kea_version == ""
        # A later change of the default still reaches the server
        default_version("3.2")
        assert api.get(self._url(dhcp_server)).data["effective_kea_version"] == "3.2"

    def test_a_member_shows_the_relationship_version(self, api, pair):
        ha, primary, _standby = pair
        ha.kea_version = "3.2"
        ha.save()

        data = api.get(self._url(primary)).data

        assert data["kea_version"] == ""
        assert data["effective_kea_version"] == "3.2"

    def test_a_member_sets_its_own(self, api, pair):
        ha, primary, standby = pair

        resp = api.patch(self._url(standby), {"kea_version": "3.2"}, format="json")

        assert resp.status_code == 200, resp.data
        assert resp.data["kea_version"] == "3.2"
        assert resp.data["effective_kea_version"] == "3.2"
        # Its peer and the relationship are as they were
        assert api.get(self._url(primary)).data["effective_kea_version"] == "3.0"
        ha.refresh_from_db()
        assert ha.kea_version == ""

    def test_the_relationship_shows_stored_and_effective(self, api, pair):
        ha, _primary, _standby = pair
        url = reverse("plugins-api:netbox_dhcp_kea_plugin-api:dhcpharelationship-detail", args=[ha.pk])

        resp = api.patch(url, {"kea_version": "3.2.1"}, format="json")

        assert resp.status_code == 200, resp.data
        assert resp.data["kea_version"] == "3.2.1"
        assert resp.data["effective_kea_version"] == "3.2.1"


def version_row(page):
    """The Kea Version row of a server's page. Other rows have badges of their own."""
    start = page.index("Kea Version")
    return page[start : page.index("</tr>", start)]


class TestPages:
    def test_the_server_page_shows_the_version_and_where_it_comes_from(self, client, pair, dhcp_server):
        ha, primary, _standby = pair
        ha.kea_version = "3.2"
        ha.save()
        client.force_login(get_user_model().objects.create_superuser(username="kea-version-ui", password="x"))

        member = client.get(primary.get_absolute_url()).content.decode()
        alone = client.get(dhcp_server.get_absolute_url()).content.decode()

        assert "3.2" in member
        assert "from HA relationship" in member
        assert "plugin default" in alone

    def test_the_server_page_marks_a_members_own_version_as_nobody_elses(self, client, pair):
        ha, _primary, standby = pair
        ha.kea_version = "3.0"
        ha.save()
        standby.refresh_from_db()
        standby.kea_version = "3.2"
        standby.save()
        client.force_login(get_user_model().objects.create_superuser(username="kea-version-ui", password="x"))

        row = version_row(client.get(standby.get_absolute_url()).content.decode())

        assert "3.2" in row
        assert "from HA relationship" not in row
        assert "plugin default" not in row

    def test_a_blank_member_of_a_blank_relationship_runs_the_plugin_default(self, client, pair):
        _ha, primary, _standby = pair
        client.force_login(get_user_model().objects.create_superuser(username="kea-version-ui", password="x"))

        row = version_row(client.get(primary.get_absolute_url()).content.decode())

        assert "plugin default" in row
        assert "from HA relationship" not in row

    def test_the_relationship_page_says_when_its_members_differ(self, client, pair):
        ha, _primary, standby = pair
        standby.kea_version = "3.2"
        standby.save()
        client.force_login(get_user_model().objects.create_superuser(username="kea-version-ui", password="x"))

        page = client.get(ha.get_absolute_url()).content.decode()

        assert "Members run different Kea versions: ver-1 3.0, ver-2 3.2." in page

    def test_the_note_has_a_row_of_its_own_across_both_columns(self, client, pair):
        """As the notes on a server's page: above the panels, not in the left column."""
        ha, _primary, standby = pair
        standby.kea_version = "3.2"
        standby.save()
        client.force_login(get_user_model().objects.create_superuser(username="kea-version-ui", password="x"))

        page = client.get(ha.get_absolute_url()).content.decode()

        rows = page.split('<div class="row">')
        row = next(row for row in rows if "Members run different Kea versions" in row)
        assert "HA Relationship" not in row
        assert "Multi-Threading Settings" not in row
        assert "Multi-Threading Settings" in page

    def test_the_relationship_page_says_nothing_while_they_agree(self, client, pair):
        ha, primary, standby = pair
        # The same version, one from the relationship and one of its own
        ha.kea_version = "3.2"
        ha.save()
        standby.refresh_from_db()
        standby.kea_version = "3.2"
        standby.save()
        client.force_login(get_user_model().objects.create_superuser(username="kea-version-ui", password="x"))

        page = client.get(ha.get_absolute_url()).content.decode()

        assert "Members run different Kea versions" not in page
