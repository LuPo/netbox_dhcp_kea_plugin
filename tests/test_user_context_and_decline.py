"""Levers for decline-driven pool starvation.

A client stuck in a DHCPDECLINE loop walks a pool: each declined lease is put
into probation and the next DISCOVER gets a fresh address. These three fields
are what the plugin can express about that — the probation window itself, and
the two class/subnet constructs the limits hook and per-client classification
need.
"""

import re

import pytest
from django.core.exceptions import ValidationError


@pytest.mark.django_db
class TestDeclineProbationPeriod:
    """KEA's default holds an address for a full day per decline."""

    def test_it_is_omitted_when_unset(self, dhcp_server_factory):
        server = dhcp_server_factory(name="kea-decline-default", ip_suffix=181)

        dhcp4 = server.to_kea_dict()["Dhcp4"]

        # Absent rather than defaulted: the config should not assert a value
        # the operator never chose.
        assert "decline-probation-period" not in dhcp4

    def test_it_is_emitted_when_set(self, dhcp_server_factory):
        server = dhcp_server_factory(name="kea-decline-set", ip_suffix=182)
        server.decline_probation_period = 120
        server.save()

        assert server.to_kea_dict()["Dhcp4"]["decline-probation-period"] == 120

    def test_zero_is_kept_not_treated_as_unset(self, dhcp_server_factory):
        """0 means "return the address immediately" — a real choice, not a blank."""
        server = dhcp_server_factory(name="kea-decline-zero", ip_suffix=183)
        server.decline_probation_period = 0
        server.save()

        assert server.to_kea_dict()["Dhcp4"]["decline-probation-period"] == 0


@pytest.mark.django_db
class TestClientClassTemplate:
    """template-test spawns one subclass per distinct evaluated value."""

    def _cls(self, **kwargs):
        from netbox_dhcp_kea_plugin.models import ClientClass

        defaults = {"name": "declines", "test_expression": "pkt4.msgtype == 4"}
        defaults.update(kwargs)
        return ClientClass.objects.create(**defaults)

    def test_a_plain_class_still_renders_test(self):
        cls = self._cls()

        result = cls.to_kea_dict()

        assert result["test"] == "pkt4.msgtype == 4"
        assert "template-test" not in result

    def test_a_template_class_renders_template_test(self):
        cls = self._cls(
            name="per-mac",
            test_expression="ifelse(pkt4.msgtype == 4, hexstring(pkt4.mac, ':'), '')",
            template_test=True,
        )

        result = cls.to_kea_dict()

        assert result["template-test"] == "ifelse(pkt4.msgtype == 4, hexstring(pkt4.mac, ':'), '')"
        # Exactly one of the two keys, never both.
        assert "test" not in result

    def test_a_template_class_needs_an_expression(self):
        from netbox_dhcp_kea_plugin.models import ClientClass

        cls = ClientClass(name="empty-template", test_expression="", template_test=True)

        with pytest.raises(ValidationError) as exc:
            cls.clean()

        assert "test_expression" in exc.value.message_dict

    def test_an_unconditional_plain_class_is_still_allowed(self):
        from netbox_dhcp_kea_plugin.models import ClientClass

        ClientClass(name="always", test_expression="").clean()


@pytest.mark.django_db
class TestUserContext:
    """The limits hook takes its configuration from user-context."""

    LIMITS = {"limits": {"rate-limit": "10 packets per second"}}

    def test_a_class_renders_its_user_context(self):
        from netbox_dhcp_kea_plugin.models import ClientClass

        cls = ClientClass.objects.create(
            name="rate-limited", test_expression="pkt4.msgtype == 4", user_context=self.LIMITS
        )

        assert cls.to_kea_dict()["user-context"] == self.LIMITS

    def test_a_class_without_one_emits_no_key(self):
        from netbox_dhcp_kea_plugin.models import ClientClass

        cls = ClientClass.objects.create(name="plain", test_expression="pkt4.msgtype == 4")

        assert "user-context" not in cls.to_kea_dict()

    def test_a_subnet_renders_its_user_context(self, subnet_factory):
        subnet = subnet_factory()
        subnet.user_context = {"limits": {"address-limit": 50}}
        subnet.save()

        assert subnet.to_kea_dict()["user-context"] == {"limits": {"address-limit": 50}}

    def test_a_subnet_without_one_emits_no_key(self, subnet_factory):
        subnet = subnet_factory()

        assert "user-context" not in subnet.to_kea_dict()

    @pytest.mark.parametrize("bad", [["a", "list"], "a string", 42, True])
    def test_a_non_object_is_rejected(self, bad):
        """KEA reads user-context as a map and refuses to start otherwise."""
        from netbox_dhcp_kea_plugin.models import ClientClass

        cls = ClientClass(name="bad-context", test_expression="", user_context=bad)

        with pytest.raises(ValidationError) as exc:
            cls.clean()

        assert "user_context" in exc.value.message_dict

    def test_a_subnet_rejects_a_non_object_too(self, subnet_factory):
        subnet = subnet_factory()
        subnet.user_context = ["not", "a", "map"]

        with pytest.raises(ValidationError) as exc:
            subnet.clean()

        assert "user_context" in exc.value.message_dict

    def test_an_empty_object_is_allowed_and_omitted(self):
        from netbox_dhcp_kea_plugin.models import ClientClass

        cls = ClientClass(name="empty-context", test_expression="", user_context={})
        cls.clean()
        cls.save()

        assert "user-context" not in cls.to_kea_dict()


@pytest.mark.django_db
class TestNewFieldsRenderOnDetailPages:
    """The three detail templates were edited; only one was covered before.

    A malformed template fails at render time and nowhere else, so each page is
    actually fetched here rather than inspected as a file.
    """

    def _get(self, client, admin_user, url_name, pk):
        from django.urls import reverse

        client.force_login(admin_user)
        return client.get(reverse(f"plugins:netbox_dhcp_kea_plugin:{url_name}", kwargs={"pk": pk}))

    def test_the_client_class_page_shows_both_fields(self, client, admin_user):
        from netbox_dhcp_kea_plugin.models import ClientClass

        cls = ClientClass.objects.create(
            name="rendered-class",
            test_expression="pkt4.msgtype == 4",
            template_test=True,
            user_context={"limits": {"rate-limit": "3 packets per hour"}},
        )

        response = self._get(client, admin_user, "clientclass", cls.pk)

        assert response.status_code == 200
        assert b"Template Class" in response.content
        assert b"User Context" in response.content
        assert b"rate-limit" in response.content

    def test_the_subnet_page_shows_user_context(self, client, admin_user, subnet_factory):
        subnet = subnet_factory()
        subnet.user_context = {"limits": {"address-limit": 50}}
        subnet.save()

        response = self._get(client, admin_user, "subnet", subnet.pk)

        assert response.status_code == 200
        assert b"User Context" in response.content
        assert b"address-limit" in response.content

    def test_the_server_page_names_the_kea_default(self, client, admin_user, dhcp_server_factory):
        """Blank is not nothing — it means a full day per declined address."""
        server = dhcp_server_factory(name="kea-render-default", ip_suffix=191)

        response = self._get(client, admin_user, "dhcpserver", server.pk)

        assert response.status_code == 200
        assert b"Decline Probation Period" in response.content
        assert b"86400 seconds (KEA default)" in response.content
        # Right-hand column: past Reservation Mode Defaults, which is in it.
        content = response.content
        defaults = re.search(rb'card-header">\s*Reservation Mode Defaults\s*<', content)
        leases = re.search(rb'card-header">\s*Lease Handling\s*<', content)
        assert defaults.start() < leases.start()

    def test_the_server_page_shows_a_configured_value(self, client, admin_user, dhcp_server_factory):
        server = dhcp_server_factory(name="kea-render-set", ip_suffix=192)
        server.decline_probation_period = 120
        server.save()

        response = self._get(client, admin_user, "dhcpserver", server.pk)

        assert b"120 seconds" in response.content
        # Other blank fields on the page name their own KEA defaults
        assert b"86400 seconds (KEA default)" not in response.content


@pytest.mark.django_db
class TestRouterIPWithAnUnsavedPrefix:
    """get_router_ip() lacked the string guard clean() has.

    Prefix.prefix only comes back as an IPNetwork once it has round-tripped
    through the database. Before that it is whatever was passed in, and
    to_kea_dict() reaches this method — so it raised AttributeError rather than
    returning an address.
    """

    @staticmethod
    def _expected_first_address(subnet):
        import netaddr

        return str(netaddr.IPNetwork(str(subnet.prefix.prefix)).network + 1)

    def test_it_handles_a_string_prefix(self, subnet_factory):
        subnet = subnet_factory()
        subnet.routers_option_offset = 1

        # Previously raised AttributeError: 'str' object has no attribute 'network'
        assert subnet.get_router_ip() == self._expected_first_address(subnet)

    def test_to_kea_dict_emits_the_routers_option(self, subnet_factory):
        subnet = subnet_factory()
        subnet.routers_option_offset = 1
        subnet.save()

        routers = [o for o in subnet.to_kea_dict()["option-data"] if o["name"] == "routers"]

        assert routers and routers[0]["data"] == self._expected_first_address(subnet)


@pytest.mark.django_db
class TestLeaseTimers:
    """T1/T2 globally and per subnet. KEA refuses them in a client class, which takes only lifetimes."""

    def test_the_global_lifetimes_are_editable(self, dhcp_server_factory):
        """They were hardcoded at 3600/7200 before, so defaults must not move."""
        server = dhcp_server_factory(name="kea-timers-default", ip_suffix=201)

        dhcp4 = server.to_kea_dict()["Dhcp4"]

        assert dhcp4["valid-lifetime"] == 3600
        assert dhcp4["max-valid-lifetime"] == 7200
        # Optional, so absent unless chosen.
        assert "renew-timer" not in dhcp4
        assert "rebind-timer" not in dhcp4

    def test_global_timers_are_emitted_when_set(self, dhcp_server_factory):
        server = dhcp_server_factory(name="kea-timers-global", ip_suffix=202)
        server.valid_lifetime = 3600
        server.renew_timer = 900
        server.rebind_timer = 1800
        server.save()

        dhcp4 = server.to_kea_dict()["Dhcp4"]

        assert (dhcp4["renew-timer"], dhcp4["rebind-timer"]) == (900, 1800)

    def test_subnet_timers_are_emitted_when_set(self, subnet_factory):
        subnet = subnet_factory()
        subnet.renew_timer = 450
        subnet.rebind_timer = 900
        subnet.save()

        result = subnet.to_kea_dict()

        assert (result["renew-timer"], result["rebind-timer"]) == (450, 900)

    def test_a_subnet_without_timers_emits_none(self, subnet_factory):
        result = subnet_factory().to_kea_dict()

        assert "renew-timer" not in result
        assert "rebind-timer" not in result

    def test_a_client_class_takes_a_lifetime_but_no_timers(self):
        """KEA refuses renew-timer and rebind-timer in a client class."""
        from netbox_dhcp_kea_plugin.models import ClientClass

        cls = ClientClass.objects.create(name="short-lease", test_expression="pkt4.msgtype == 4", valid_lifetime=600)

        result = cls.to_kea_dict()

        assert result["valid-lifetime"] == 600
        assert not hasattr(cls, "renew_timer")
        assert not hasattr(cls, "rebind_timer")

    def test_a_client_class_renders_only_keys_kea_accepts(self, option_data):
        """Every key of a fully set class is one of client_class_param in KEA's dhcp4_parser.yy."""
        from netbox_dhcp_kea_plugin.models import ClientClass

        kea_client_class_keys = {
            "name",
            "test",
            "template-test",
            "only-in-additional-list",
            "option-def",
            "option-data",
            "next-server",
            "server-hostname",
            "boot-file-name",
            "user-context",
            "comment",
            "valid-lifetime",
            "min-valid-lifetime",
            "max-valid-lifetime",
            "offer-lifetime",
        }
        cls = ClientClass.objects.create(
            name="everything-set",
            test_expression="option[60].hex == 'x'",
            valid_lifetime=600,
            user_context={"note": "x"},
            only_in_additional_list=True,
            next_server="192.0.2.69",
            server_hostname="boot.example.com",
            boot_file_name="pxelinux.0",
        )
        cls.option_data.add(option_data)

        result = cls.to_kea_dict()

        assert "option-def" in result
        assert set(result) <= kea_client_class_keys

    def test_a_client_class_without_timers_emits_none(self):
        from netbox_dhcp_kea_plugin.models import ClientClass

        cls = ClientClass.objects.create(name="inherits", test_expression="")

        result = cls.to_kea_dict()

        for key in ("valid-lifetime", "renew-timer", "rebind-timer"):
            assert key not in result


@pytest.mark.django_db
class TestLeaseTimerOrdering:
    """KEA silently drops misordered timers rather than complaining.

    Option 58 is sent only when renew < rebind, and option 59 only when
    rebind < valid. A misordered set looks configured and does nothing, so it
    is rejected here instead.
    """

    def test_renew_must_be_below_rebind(self, dhcp_server_factory):
        server = dhcp_server_factory(name="kea-timers-bad1", ip_suffix=203)
        server.renew_timer = 1800
        server.rebind_timer = 900

        with pytest.raises(ValidationError) as exc:
            server.clean()

        assert "renew_timer" in exc.value.message_dict

    def test_rebind_must_be_below_the_valid_lifetime(self, dhcp_server_factory):
        server = dhcp_server_factory(name="kea-timers-bad2", ip_suffix=204)
        server.valid_lifetime = 3600
        server.renew_timer = 900
        server.rebind_timer = 7200

        with pytest.raises(ValidationError) as exc:
            server.clean()

        assert "rebind_timer" in exc.value.message_dict

    def test_a_correct_ordering_passes(self, dhcp_server_factory):
        server = dhcp_server_factory(name="kea-timers-ok", ip_suffix=205)
        server.valid_lifetime = 3600
        server.renew_timer = 900
        server.rebind_timer = 1800

        server.clean()

    def test_the_subnet_is_checked_too(self, subnet_factory):
        subnet = subnet_factory()
        subnet.renew_timer = 5000
        subnet.rebind_timer = 6000  # above valid_lifetime

        with pytest.raises(ValidationError) as exc:
            subnet.clean()

        assert "rebind_timer" in exc.value.message_dict


@pytest.mark.django_db
class TestLeaseDefaultsFromPluginConfig:
    """model_defaults seeds new objects, separately per scope.

    The global block and its subnets are different scopes in KEA and often want
    different starting points, so they are separate keys.
    """

    def _defaults(self, settings, monkeypatch, **models):
        current = dict(settings.PLUGINS_CONFIG["netbox_dhcp_kea_plugin"].get("model_defaults", {}))
        current.update(models)
        monkeypatch.setitem(settings.PLUGINS_CONFIG["netbox_dhcp_kea_plugin"], "model_defaults", current)

    def test_the_server_scope_seeds_new_servers(self, dhcp_server_factory, settings, monkeypatch):
        self._defaults(
            settings,
            monkeypatch,
            DHCPServer={
                "valid_lifetime": 1800,
                "max_valid_lifetime": 3600,
                "decline_probation_period": 120,
            },
        )
        server = dhcp_server_factory(name="kea-cfg-global", ip_suffix=211)

        dhcp4 = server.to_kea_dict()["Dhcp4"]

        assert dhcp4["valid-lifetime"] == 1800
        assert dhcp4["max-valid-lifetime"] == 3600
        assert dhcp4["decline-probation-period"] == 120

    def test_the_subnet_scope_is_independent_of_the_server_one(
        self, dhcp_server_factory, prefix_factory, settings, monkeypatch
    ):
        """Different scopes, different keys — one must not leak into the other.

        Built directly rather than through subnet_factory, which passes explicit
        lifetimes and so would bypass the defaults under test.
        """
        from netbox_dhcp_kea_plugin.models import Subnet

        self._defaults(
            settings,
            monkeypatch,
            DHCPServer={"valid_lifetime": 1800, "max_valid_lifetime": 3600},
            Subnet={"valid_lifetime": 600, "max_lifetime": 1200},
        )
        server = dhcp_server_factory(name="kea-cfg-subnet", ip_suffix=214)
        subnet = Subnet.objects.create(prefix=prefix_factory(), server=server)

        result = subnet.to_kea_dict()

        # The subnet takes its own scope's values, not the server's.
        assert result["valid-lifetime"] == 600
        assert result["max-valid-lifetime"] == 1200
        assert server.to_kea_dict()["Dhcp4"]["valid-lifetime"] == 1800

    def test_probation_defaults_to_absent(self, dhcp_server_factory):
        """Unset means omit the key, leaving KEA's 86400 rather than asserting one."""
        server = dhcp_server_factory(name="kea-cfg-none", ip_suffix=212)

        assert server.decline_probation_period is None
        assert "decline-probation-period" not in server.to_kea_dict()["Dhcp4"]

    def test_shipped_defaults_match_the_previously_hardcoded_values(self, dhcp_server_factory):
        """Upgrading must not move any rendered config."""
        server = dhcp_server_factory(name="kea-cfg-shipped", ip_suffix=213)

        dhcp4 = server.to_kea_dict()["Dhcp4"]

        assert (dhcp4["valid-lifetime"], dhcp4["max-valid-lifetime"]) == (3600, 7200)


class TestJSONFormFields:
    """Django's plain JSON form field showed "null" for an empty value, and an
    HTMX re-render (e.g. changing the server's control socket type) fed that
    text back and quoted it into the JSON string "null", which the user-context
    check then refused.
    """

    FIELDS = [
        ("DHCPServerForm", "ddns_user_context"),
        ("ClientClassForm", "user_context"),
        ("SubnetForm", "user_context"),
        ("HookForm", "parameters"),
        ("HookImportForm", "parameters"),
        ("DDNSDomainForm", "user_context"),
    ]

    @pytest.mark.parametrize(("form_name", "field_name"), FIELDS)
    def test_an_empty_value_renders_blank(self, form_name, field_name):
        from netbox_dhcp_kea_plugin import forms

        field = getattr(forms, form_name).base_fields[field_name]

        assert field.prepare_value(None) == ""

    @pytest.mark.parametrize(("form_name", "field_name"), FIELDS)
    def test_a_rerender_keeps_the_value_unquoted(self, form_name, field_name):
        from netbox_dhcp_kea_plugin import forms

        field = getattr(forms, form_name).base_fields[field_name]

        # What the textarea held goes back in as initial data and is rendered again.
        rerendered = field.prepare_value("null")

        assert rerendered == "null"
        assert field.clean(rerendered) is None
        assert field.clean(field.prepare_value('{"limits": {"address-limit": 50}}')) == {
            "limits": {"address-limit": 50}
        }
