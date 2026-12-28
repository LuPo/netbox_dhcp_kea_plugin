"""Tests that actually submit DHCPServerForm.

The existing form tests construct the form and inspect ``fields``, which never
runs ``clean()``. A regression that crashed every save through the UI therefore
passed the whole suite — these call ``is_valid()`` so the clean path is covered.
"""

import pytest


def _form_data(server, **overrides):
    """A complete POST payload for editing an existing server."""
    data = {
        "name": server.name,
        "description": server.description,
        "ip_address": server.ip_address_id,
        "status": server.status,
        "service_template": server.service_template_id,
        "ha_port": server.ha_port or 8080,
        "ha_egress_base_port": server.ha_egress_base_port or 18080,
        "ctrl_socket_type": server.ctrl_socket_type or "",
        "pki_fqdn": server.pki_fqdn,
        # Required on the form since the global lifetimes became editable
        "valid_lifetime": server.valid_lifetime,
        "max_valid_lifetime": server.max_valid_lifetime,
        "log_to_file": server.log_to_file,
        "log_to_stdout": server.log_to_stdout,
        "log_severity": server.log_severity,
        "log_debuglevel": server.log_debuglevel,
        # As a browser sends them: a box left out would count as unticked, which is a change
        "reservations_global": server.reservations_global,
        "reservations_in_subnet": server.reservations_in_subnet,
        "reservations_out_of_pool": server.reservations_out_of_pool,
        "ddns_enable_updates": server.ddns_enable_updates,
    }
    data.update(overrides)
    return data


@pytest.mark.django_db
class TestDHCPServerFormClean:
    def test_editing_a_server_validates(self, dhcp_server_factory):
        """The regression: super().clean() returns None in this MRO.

        NetBoxModelForm.clean() ends in CheckLastUpdatedMixin.clean(), which
        returns None on every path, so treating its return value as a dict
        raised AttributeError on every save.
        """
        from netbox_dhcp_kea_plugin.forms import DHCPServerForm

        server = dhcp_server_factory(name="kea-form", ip_suffix=61)

        form = DHCPServerForm(data=_form_data(server), instance=server)

        assert form.is_valid(), form.errors
        assert form.cleaned_data["name"] == "kea-form"

    def test_a_typed_identity_is_normalised(self, dhcp_server_factory, settings, monkeypatch):
        """Only reachable without the DNS integration — the picker replaces it."""
        from netbox_dhcp_kea_plugin.forms import DHCPServerForm

        monkeypatch.setitem(settings.PLUGINS_CONFIG["netbox_dhcp_kea_plugin"], "enable_netbox_dns", False)
        server = dhcp_server_factory(name="kea-form-norm", ip_suffix=62)

        form = DHCPServerForm(data=_form_data(server, pki_fqdn="Kea-Form.PKI.Example.NET."), instance=server)

        assert form.is_valid(), form.errors
        assert form.cleaned_data["pki_fqdn"] == "kea-form.pki.example.net"
        saved = form.save()
        assert saved.pki_fqdn == "kea-form.pki.example.net"

    def test_an_ip_address_identity_is_rejected(self, dhcp_server_factory, settings, monkeypatch):
        from netbox_dhcp_kea_plugin.forms import DHCPServerForm

        monkeypatch.setitem(settings.PLUGINS_CONFIG["netbox_dhcp_kea_plugin"], "enable_netbox_dns", False)
        server = dhcp_server_factory(name="kea-form-ip", ip_suffix=63)

        form = DHCPServerForm(data=_form_data(server, pki_fqdn="10.0.0.9"), instance=server)

        assert not form.is_valid()
        assert "pki_fqdn" in form.errors

    def test_the_record_picker_is_absent_without_the_dns_integration(self, dhcp_server_factory, settings, monkeypatch):
        from netbox_dhcp_kea_plugin.forms import DHCPServerForm

        monkeypatch.setitem(settings.PLUGINS_CONFIG["netbox_dhcp_kea_plugin"], "enable_netbox_dns", False)
        server = dhcp_server_factory(name="kea-form-nodns", ip_suffix=64)

        form = DHCPServerForm(data=_form_data(server), instance=server)

        assert "pki_record" not in form.fields
        assert form.is_valid(), form.errors

    def test_a_picked_record_fills_the_identity(self, dhcp_server_factory, settings, monkeypatch):
        """The picker wins over typed text — it is the name DNS actually serves."""
        from netbox_dns.models import NameServer, Record, View, Zone

        from netbox_dhcp_kea_plugin.forms import DHCPServerForm

        monkeypatch.setitem(settings.PLUGINS_CONFIG["netbox_dhcp_kea_plugin"], "enable_netbox_dns", True)

        view, _ = View.objects.get_or_create(name="default")
        soa = NameServer.objects.get_or_create(name="ns-soa.example.net")[0]
        zone, _ = Zone.objects.get_or_create(
            name="pki.example.net",
            view=view,
            defaults={"soa_mname": soa, "soa_rname": "hostmaster.example.net"},
        )
        record = Record.objects.create(zone=zone, name="kea-picked", type="A", value="192.0.2.65")

        server = dhcp_server_factory(name="kea-form-pick", ip_suffix=65)
        form = DHCPServerForm(
            data=_form_data(server, pki_record=record.pk, pki_fqdn="typed-and-ignored.example.net"),
            instance=server,
        )

        assert "pki_record" in form.fields
        assert form.is_valid(), form.errors
        assert form.cleaned_data["pki_fqdn"] == "kea-picked.pki.example.net"


@pytest.mark.django_db
class TestPKIRecordOfAProxiedMember:
    """With the DNS integration the form has a record picker in place of the typed identity.

    The model reports a missing identity on the typed field, which this form doesn't have.
    """

    @pytest.fixture
    def proxied_pair(self, ha_pair_factory):
        from netbox_dns.models import NameServer, Record, Zone

        from netbox_dhcp_kea_plugin.models import DHCPServer

        relationship, primary, partner = ha_pair_factory(
            "pair",
            primary={"name": "kea-a", "ha_address": "10.0.0.1"},
            partner={"name": "kea-b", "ha_address": "10.0.0.2"},
        )
        soa = NameServer.objects.create(name="ns1.example.net")
        zone = Zone.objects.create(name="pki.example.net", soa_mname=soa, soa_rname="hostmaster.example.net")
        for server, value in ((primary, "10.0.0.1"), (partner, "10.0.0.2")):
            record = Record.objects.create(zone=zone, name=server.name, type="A", value=value)
            DHCPServer.objects.filter(pk=server.pk).update(
                pki_record_id=record.pk, pki_fqdn=f"{server.name}.pki.example.net"
            )
            server.refresh_from_db()
        relationship.ha_proxy_enabled = True
        relationship.full_clean()
        relationship.save()
        return relationship, primary, partner

    def _data(self, server, relationship, **overrides):
        return _form_data(
            server,
            ha_relationship=relationship.pk,
            ha_role=server.ha_role or "standby",
            ha_address=server.ha_address or "10.0.0.2",
            **overrides,
        )

    def test_a_member_keeps_its_record(self, proxied_pair):
        from netbox_dhcp_kea_plugin.forms import DHCPServerForm

        relationship, primary, _ = proxied_pair

        form = DHCPServerForm(
            data=self._data(primary, relationship, pki_record=primary.pki_record_id), instance=primary
        )

        assert form.is_valid(), form.errors

    def test_clearing_the_record_of_a_member_is_refused_on_the_picker(self, proxied_pair):
        from netbox_dhcp_kea_plugin.forms import DHCPServerForm

        relationship, primary, _ = proxied_pair

        form = DHCPServerForm(data=self._data(primary, relationship, pki_record=""), instance=primary)

        assert not form.is_valid()
        assert list(form.errors) == ["pki_record"]
        assert "A PKI identity is required" in form.errors["pki_record"][0]

    def test_a_server_without_a_record_is_told_so_when_it_joins(self, proxied_pair, admin_client):
        from django.urls import reverse

        from netbox_dhcp_kea_plugin.models import DHCPServer

        relationship, _, partner = proxied_pair
        DHCPServer.objects.filter(pk=partner.pk).update(
            ha_relationship=None, ha_role="", pki_record_id=None, pki_fqdn=""
        )
        partner.refresh_from_db()
        url = reverse("plugins:netbox_dhcp_kea_plugin:dhcpserver_edit", args=[partner.pk])

        response = admin_client.post(url, self._data(partner, relationship, pki_record=""))

        assert response.status_code == 200
        assert "A PKI identity is required" in response.text


@pytest.mark.django_db
class TestIPAddressQuickAdd:
    """The IP address selector offers NetBox's inline "+" create."""

    def _get_form_page(self, client, admin_user, url_name, **kwargs):
        from django.urls import reverse

        client.force_login(admin_user)
        return client.get(reverse(f"plugins:netbox_dhcp_kea_plugin:{url_name}", kwargs=kwargs))

    def test_the_field_declares_quick_add(self):
        from netbox_dhcp_kea_plugin.forms import DHCPServerForm

        assert DHCPServerForm().fields["ip_address"].quick_add is True

    def test_the_create_page_renders_the_quick_add_control(self, client, admin_user):
        from django.urls import reverse

        response = self._get_form_page(client, admin_user, "dhcpserver_add")

        assert response.status_code == 200
        # The affordance is an hx-get at the IPAM add form flagged _quickadd.
        assert f"{reverse('ipam:ipaddress_add')}?_quickadd=True".encode() in response.content

    def test_the_edit_page_renders_it_too(self, client, admin_user, dhcp_server_factory):
        from django.urls import reverse

        server = dhcp_server_factory(name="kea-quickadd", ip_suffix=97)

        response = self._get_form_page(client, admin_user, "dhcpserver_edit", pk=server.pk)

        assert response.status_code == 200
        assert f"{reverse('ipam:ipaddress_add')}?_quickadd=True".encode() in response.content


@pytest.mark.django_db
class TestDHCPServerFormSave:
    """The server form also sets the hook groups and client classes, which hold the relation."""

    def test_hook_groups_and_client_classes_follow_the_selection(self, dhcp_server_factory, client_class_factory):
        from netbox_dhcp_kea_plugin.forms import DHCPServerForm
        from netbox_dhcp_kea_plugin.models import HookGroup

        server = dhcp_server_factory(name="dhcp-edit")
        old_group, new_group = HookGroup.objects.create(name="old-hooks"), HookGroup.objects.create(name="new-hooks")
        old_class, new_class = client_class_factory(name="OldClass"), client_class_factory(name="NewClass")
        old_group.servers.add(server)
        old_class.servers.add(server)

        form = DHCPServerForm(
            data=_form_data(server, hook_groups=[new_group.pk], client_classes=[new_class.pk]), instance=server
        )

        assert form.is_valid(), form.errors
        form.save()
        assert list(server.hook_groups.all()) == [new_group]
        assert list(server.client_classes.all()) == [new_class]

    def test_an_edited_standby_has_no_class_or_option_fields(self, dhcp_server_factory):
        """A standby takes both from its primary, so they are edited there."""
        from netbox_dhcp_kea_plugin.forms import DHCPServerForm
        from netbox_dhcp_kea_plugin.models import DHCPHARelationship

        relationship = DHCPHARelationship.objects.create(name="pair", mode="hot-standby")
        dhcp_server_factory(name="pair-primary", ha_relationship=relationship, ha_role="primary")
        standby = dhcp_server_factory(name="pair-standby", ha_relationship=relationship, ha_role="standby")

        fields = DHCPServerForm(instance=standby).fields

        assert "client_classes" not in fields
        assert "option_data" not in fields

    @pytest.fixture
    def new_standby(self, dhcp_server_factory, client_class_factory):
        """A primary, a client class, and the submission adding the primary's standby with that class."""
        from ipam.models import IPAddress

        from netbox_dhcp_kea_plugin.models import DHCPHARelationship

        relationship = DHCPHARelationship.objects.create(name="pair", mode="hot-standby")
        primary = dhcp_server_factory(
            name="pair-primary", ha_relationship=relationship, ha_role="primary", ha_address="192.0.2.61"
        )
        phones = client_class_factory(name="Phones")
        data = _form_data(
            primary,
            name="pair-standby",
            ip_address=IPAddress.objects.create(address="192.0.2.62/24").pk,
            ha_relationship=relationship.pk,
            ha_role="standby",
            ha_address="192.0.2.62",
            client_classes=[phones.pk],
        )
        return primary, phones, data

    def test_a_new_standby_gives_its_classes_to_the_primary(self, new_standby):
        """NetBox saves the reverse relation itself, which put them on the standby."""
        from netbox_dhcp_kea_plugin.forms import DHCPServerForm

        primary, phones, data = new_standby

        form = DHCPServerForm(data=data)

        assert form.is_valid(), form.errors
        standby = form.save()
        assert list(phones.servers.all()) == [primary]
        assert not standby.client_classes.exists()
        assert form._redirected_to_primary is True
        assert form._original_server_name == "pair-standby"

    def test_the_add_page_says_the_classes_went_to_the_primary(self, client, admin_user, new_standby):
        from django.contrib.messages import get_messages
        from django.urls import reverse

        primary, phones, data = new_standby
        client.force_login(admin_user)

        response = client.post(reverse("plugins:netbox_dhcp_kea_plugin:dhcpserver_add"), data)

        assert response.status_code == 302
        assert list(phones.servers.all()) == [primary]
        notes = [str(message) for message in get_messages(response.wsgi_request)]
        assert any("Client classes have been assigned to the primary server 'pair-primary'" in n for n in notes), notes
