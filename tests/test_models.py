"""What client classes and subnets render, and the checks and defaults of a subnet.

The rendering tests use real objects: option data with its definitions and
vendor option spaces, and devices whose addresses give a subnet its reservations.
"""

import json

import pytest

from netbox_dhcp_kea_plugin.models import ClientClass, OptionData, OptionDefinition, Subnet, VendorOptionSpace

# The enterprise number reserved for examples (RFC 5612)
ENTERPRISE_ID = 32473

OPTION_43 = {"name": "vendor-encapsulated-options", "code": 43}


def vendor_space(name="example-phones", enterprise_id=ENTERPRISE_ID):
    return VendorOptionSpace.objects.create(name=name, enterprise_id=enterprise_id)


def option(space, name, code, data, delivery_type="option43", **fields):
    """Option data for a new string option: a sub-option of the vendor space, or a dhcp4 option without one."""
    definition = OptionDefinition.objects.create(name=name, code=code, option_type="string", vendor_option_space=space)
    return OptionData.objects.create(
        distinctive_name=f"{name}-{delivery_type}",
        definition=definition,
        vendor_option_space=space,
        delivery_type=delivery_type,
        data=data,
        **fields,
    )


@pytest.fixture(params=["queried", "loaded"])
def phones(request):
    """A function giving a class with these options, as its own page renders it and as a server's render does.

    A server loads the options of all its classes at once, and the class then reads
    what was loaded. Its own page asks the database. Both must render the same.
    """

    def make(*options, **fields):
        client_class = ClientClass.objects.create(name="phones", test_expression="option[60].text == 'phone'", **fields)
        client_class.option_data.add(*options)
        if request.param == "loaded":
            client_class.load_option_data()
        return client_class

    return make


# --- A client class ---------------------------------------------------------------------------------


def test_a_class_without_options_renders_its_name_and_test(phones):
    assert phones().to_kea_dict() == {"name": "phones", "test": "option[60].text == 'phone'"}


def test_a_class_renders_its_boot_fields(phones):
    client_class = phones(next_server="192.0.2.1", server_hostname="boot.example.com", boot_file_name="pxelinux.0")

    rendered = client_class.to_kea_dict()

    assert rendered["next-server"] == "192.0.2.1"
    assert rendered["server-hostname"] == "boot.example.com"
    assert rendered["boot-file-name"] == "pxelinux.0"


def test_the_json_of_a_class_is_what_it_renders(phones):
    client_class = phones(option(vendor_space(), "profile", 1, "desk"))

    assert json.loads(client_class.to_kea_json()) == client_class.to_kea_dict()


# --- Option 43 ----------------------------------------------------------------------------------------


def test_option_43_data_gives_the_class_a_definition_for_its_vendor_space(phones):
    client_class = phones(option(vendor_space(), "profile", 1, "desk"))

    rendered = client_class.to_kea_dict()

    assert client_class.has_option43_data() is True
    assert rendered["option-def"] == [
        {"name": "vendor-encapsulated-options", "code": 43, "type": "empty", "encapsulate": "example-phones"}
    ]
    assert rendered["option-data"] == [
        OPTION_43,
        {"name": "profile", "space": "example-phones", "code": 1, "data": "desk"},
    ]


def test_keas_own_option_43_space_needs_no_definition(phones):
    space = vendor_space(name=ClientClass.BUILTIN_OPTION43_SPACE, enterprise_id=None)
    client_class = phones(option(space, "profile", 1, "desk"))

    rendered = client_class.to_kea_dict()

    assert "option-def" not in rendered
    assert rendered["option-data"][0] == OPTION_43


def test_a_class_without_option_43_data_has_no_definition(phones):
    client_class = phones(option(None, "site-option", 224, "desk", delivery_type="standard"))

    rendered = client_class.to_kea_dict()

    assert client_class.has_option43_data() is False
    assert "option-def" not in rendered
    assert rendered["option-data"] == [{"name": "site-option", "space": "dhcp4", "code": 224, "data": "desk"}]


def test_the_sub_option_definitions_are_for_the_server_to_render(phones):
    """Kea takes one definition inside a class, option 43's own. The sub-options' go in Dhcp4.option-def."""
    client_class = phones(option(vendor_space(), "profile", 1, "desk"))

    assert client_class.get_kea_option_defs() == [
        {"name": "profile", "code": 1, "type": "string", "space": "example-phones"}
    ]


def test_a_class_without_vendor_options_gives_the_server_no_definitions(phones):
    client_class = phones(option(None, "site-option", 224, "desk", delivery_type="standard"))

    assert client_class.get_kea_option_defs() == []


# --- The data of an option ----------------------------------------------------------------------------


def test_hex_data_is_rendered_as_it_is_with_csv_format_off(phones):
    client_class = phones(option(vendor_space(), "server-url", 1, "68:74:74:70:73", csv_format=False))

    assert client_class.to_kea_dict()["option-data"][1] == {
        "name": "server-url",
        "space": "example-phones",
        "code": 1,
        "data": "68:74:74:70:73",
        "csv-format": False,
    }


def test_the_preview_shows_hex_data_as_text(phones):
    client_class = phones(option(vendor_space(), "server-url", 1, "68:74:74:70:73", csv_format=False))

    assert client_class.to_kea_dict(ascii_format=True)["option-data"][1]["data"] == "https"


def test_csv_data_is_the_same_in_the_preview_and_has_no_csv_format_key(phones):
    client_class = phones(option(vendor_space(), "server-url", 1, "https"))

    for rendered in (client_class.to_kea_dict(), client_class.to_kea_dict(ascii_format=True)):
        assert rendered["option-data"][1] == {
            "name": "server-url",
            "space": "example-phones",
            "code": 1,
            "data": "https",
        }


def test_an_option_always_sent_says_so(phones):
    client_class = phones(option(vendor_space(), "profile", 1, "desk", always_send=True))

    assert client_class.to_kea_dict()["option-data"][1]["always-send"] is True


def test_options_are_rendered_in_the_order_of_their_codes(phones):
    """Not in the order of their names, which is how option data is listed."""
    space = vendor_space()
    client_class = phones(
        option(space, "alpha", 3, "c"), option(space, "bravo", 1, "a"), option(space, "charlie", 2, "b")
    )

    assert [entry["name"] for entry in client_class.to_kea_dict()["option-data"][1:]] == ["bravo", "charlie", "alpha"]


# --- Option 125 (VIVSO) -------------------------------------------------------------------------------


def test_vivso_data_names_the_enterprise_and_its_space(phones):
    client_class = phones(option(vendor_space(), "config-url", 1, "http://192.0.2.1/config", delivery_type="vivso"))

    assert client_class.has_vivso_data() is True
    assert client_class.has_option43_data() is False
    assert client_class.to_kea_dict()["option-data"] == [
        {"name": "vivso-suboptions", "data": str(ENTERPRISE_ID)},
        {"name": "config-url", "space": f"vendor-{ENTERPRISE_ID}", "code": 1, "data": "http://192.0.2.1/config"},
    ]


def test_vivso_data_of_two_enterprises_names_both(phones):
    client_class = phones(
        option(vendor_space("example-phones", 171), "config-url", 1, "a", delivery_type="vivso"),
        option(vendor_space("example-cameras", 9), "stream-url", 1, "b", delivery_type="vivso"),
    )

    enterprises = [
        entry["data"] for entry in client_class.to_kea_dict()["option-data"] if entry["name"] == "vivso-suboptions"
    ]

    assert enterprises == ["9", "171"]


def test_a_vendor_space_without_an_enterprise_id_names_none(phones):
    """The form refuses VIVSO delivery in such a space. A row saved otherwise gets no vivso-suboptions entry."""
    space = vendor_space(enterprise_id=None)
    client_class = phones(option(space, "config-url", 1, "a", delivery_type="vivso"))

    names = [entry["name"] for entry in client_class.to_kea_dict()["option-data"]]

    assert "vivso-suboptions" not in names


def test_a_class_without_vivso_data_says_so(phones):
    client_class = phones(option(vendor_space(), "profile", 1, "desk"))

    assert client_class.has_vivso_data() is False


# --- The reservations a subnet derives from devices and VMs ---------------------------------------------


@pytest.fixture
def subnet(subnet_factory, prefix_factory):
    created = subnet_factory(prefix=prefix_factory("10.20.0.0/24"))
    return Subnet.objects.get(pk=created.pk)


def test_a_subnet_without_hosts_has_no_reservations(subnet):
    assert subnet.get_reservations() == []
    assert "reservations" not in subnet.to_kea_dict()


def test_a_subnet_not_saved_yet_has_no_reservations(dhcp_server, prefix_factory):
    unsaved = Subnet(prefix=prefix_factory("10.21.0.0/24"), server=dhcp_server)

    assert unsaved.get_reservations() == []


def test_an_address_assigned_to_nothing_is_no_reservation(subnet, hosts):
    hosts.address("10.20.0.10/24")

    assert subnet.get_reservations() == []


def test_an_address_that_is_neither_primary_nor_out_of_band_is_no_reservation(subnet, hosts):
    hosts.device("switch", "10.20.0.10/24", primary=False)
    hosts.vm("vm", "10.20.0.11/24", primary=False)

    assert subnet.get_reservations() == []


def test_a_primary_address_is_reserved_for_the_interfaces_mac(subnet, hosts):
    mac = hosts.device("switch", "10.20.0.10/24")

    [(reservation, metadata)] = subnet.get_reservations()

    assert reservation == {"ip-address": "10.20.0.10", "hw-address": mac, "hostname": "switch"}
    assert metadata["is_primary"] is True
    assert metadata["is_oob"] is False
    assert metadata["has_hw_address"] is True
    assert subnet.to_kea_dict()["reservations"] == [reservation]


def test_a_vms_primary_address_is_reserved_too(subnet, hosts):
    mac = hosts.vm("vm", "10.20.0.11/24")

    assert subnet.get_kea_reservations() == [{"ip-address": "10.20.0.11", "hw-address": mac, "hostname": "vm"}]


def test_an_out_of_band_address_is_named_after_the_device_and_its_interface(subnet, hosts):
    hosts.device("router", "10.20.0.5/24", oob=True, interface="mgmt0/1.5 a")

    [(reservation, metadata)] = subnet.get_reservations()

    assert reservation["hostname"] == "router_mgmt0-1-5a"
    assert metadata["is_oob"] is True
    assert metadata["is_primary"] is False


def test_the_dns_name_of_an_address_gives_the_host_name(subnet, hosts):
    hosts.device("a-long-device-name", "10.20.0.20/24", dns_name="short.subdomain.example.com")

    assert subnet.get_kea_reservations()[0]["hostname"] == "short"


def test_a_host_without_a_mac_address_is_listed_and_not_rendered(subnet, hosts):
    """Kea needs a hardware address for a reservation. The subnet's page lists the host, marked as lacking one."""
    mac = hosts.device("with-mac", "10.20.0.30/24")
    hosts.device("without-mac", "10.20.0.31/24", mac=None)

    listed = subnet.get_reservations()

    assert [metadata["has_hw_address"] for _reservation, metadata in listed] == [True, False]
    assert listed[1][0] == {"ip-address": "10.20.0.31", "hostname": "without-mac"}
    assert subnet.get_kea_reservations() == [{"ip-address": "10.20.0.30", "hw-address": mac, "hostname": "with-mac"}]


def test_reservations_are_in_the_order_of_their_addresses(subnet, hosts):
    hosts.device("third", "10.20.0.200/24")
    hosts.device("first", "10.20.0.9/24")
    hosts.vm("second", "10.20.0.10/24")

    assert [reservation["hostname"] for reservation in subnet.get_kea_reservations()] == ["first", "second", "third"]


class TestSubnetLifetimeValidation:
    """Test that valid_lifetime cannot be greater than max_lifetime on Subnet."""

    def test_clean_rejects_valid_lifetime_greater_than_max_lifetime(self):
        """clean() must raise ValidationError when valid_lifetime > max_lifetime."""
        from django.core.exceptions import ValidationError

        from netbox_dhcp_kea_plugin.models import Subnet

        config = Subnet(valid_lifetime=9000, max_lifetime=3600)
        # Provide a prefix_id=None so routers_option_offset check is skipped,
        # and client_class_id=None so client-class check is skipped.
        config.prefix_id = None
        config.client_class_id = None

        import pytest

        with pytest.raises(ValidationError) as exc_info:
            config.clean()

        assert "valid_lifetime" in exc_info.value.message_dict

    def test_clean_allows_valid_lifetime_equal_to_max_lifetime(self):
        """clean() must accept valid_lifetime == max_lifetime."""
        from netbox_dhcp_kea_plugin.models import Subnet

        config = Subnet(valid_lifetime=3600, max_lifetime=3600)
        config.prefix_id = None
        config.client_class_id = None
        # Should not raise
        config.clean()

    def test_clean_allows_valid_lifetime_less_than_max_lifetime(self):
        """clean() must accept valid_lifetime < max_lifetime."""
        from netbox_dhcp_kea_plugin.models import Subnet

        config = Subnet(valid_lifetime=1800, max_lifetime=3600)
        config.prefix_id = None
        config.client_class_id = None
        # Should not raise
        config.clean()

    def test_save_rejects_valid_lifetime_greater_than_max_lifetime(self, subnet_factory):
        """save() must enforce that valid_lifetime <= max_lifetime."""
        import pytest
        from django.core.exceptions import ValidationError

        subnet = subnet_factory()
        subnet.valid_lifetime = 99999
        subnet.max_lifetime = 100

        with pytest.raises(ValidationError) as exc_info:
            subnet.save()

        assert "valid_lifetime" in exc_info.value.message_dict

    def test_save_accepts_valid_lifetime_equal_to_max_lifetime(self, subnet_factory):
        """save() must accept valid_lifetime == max_lifetime."""
        subnet = subnet_factory()
        subnet.valid_lifetime = 5000
        subnet.max_lifetime = 5000
        subnet.save()

        subnet.refresh_from_db()
        assert subnet.valid_lifetime == 5000
        assert subnet.max_lifetime == 5000

    def test_save_accepts_valid_lifetime_less_than_max_lifetime(self, subnet_factory):
        """save() must accept valid_lifetime < max_lifetime."""
        subnet = subnet_factory()
        subnet.valid_lifetime = 1800
        subnet.max_lifetime = 7200
        subnet.save()

        subnet.refresh_from_db()
        assert subnet.valid_lifetime == 1800
        assert subnet.max_lifetime == 7200


class TestModelDefaults:
    """Test plugin model_defaults configuration for Subnet default values."""

    def test_get_model_default_returns_configured_value(self, settings):
        """get_model_default returns the value from model_defaults config."""
        from netbox_dhcp_kea_plugin.models import get_model_default

        settings.PLUGINS_CONFIG = {
            **settings.PLUGINS_CONFIG,
            "netbox_dhcp_kea_plugin": {
                "model_defaults": {
                    "Subnet": {
                        "valid_lifetime": 900,
                        "max_lifetime": 1800,
                    },
                },
            },
        }

        assert get_model_default("Subnet", "valid_lifetime") == 900
        assert get_model_default("Subnet", "max_lifetime") == 1800

    def test_get_model_default_returns_fallback_when_missing(self, settings):
        """get_model_default returns fallback when key is absent."""
        from netbox_dhcp_kea_plugin.models import get_model_default

        settings.PLUGINS_CONFIG = {
            **settings.PLUGINS_CONFIG,
            "netbox_dhcp_kea_plugin": {
                "model_defaults": {},
            },
        }

        assert get_model_default("Subnet", "valid_lifetime", 3600) == 3600
        assert get_model_default("Subnet", "max_lifetime", 7200) == 7200

    def test_get_model_default_returns_fallback_when_no_model_defaults(self, settings):
        """get_model_default returns fallback when model_defaults is not set at all."""
        from netbox_dhcp_kea_plugin.models import get_model_default

        settings.PLUGINS_CONFIG = {**settings.PLUGINS_CONFIG, "netbox_dhcp_kea_plugin": {}}

        assert get_model_default("Subnet", "valid_lifetime", 3600) == 3600

    def test_get_model_default_returns_none_without_fallback(self, settings):
        """get_model_default returns None when key is absent and no fallback given."""
        from netbox_dhcp_kea_plugin.models import get_model_default

        settings.PLUGINS_CONFIG = {
            **settings.PLUGINS_CONFIG,
            "netbox_dhcp_kea_plugin": {
                "model_defaults": {},
            },
        }

        assert get_model_default("Subnet", "nonexistent") is None

    def test_get_model_default_unknown_model_returns_fallback(self, settings):
        """get_model_default returns fallback for an unconfigured model name."""
        from netbox_dhcp_kea_plugin.models import get_model_default

        settings.PLUGINS_CONFIG = {
            **settings.PLUGINS_CONFIG,
            "netbox_dhcp_kea_plugin": {
                "model_defaults": {
                    "Subnet": {"valid_lifetime": 900},
                },
            },
        }

        assert get_model_default("UnknownModel", "some_field", 42) == 42

    def test_subnet_model_uses_configured_defaults(self, settings, prefix_factory, dhcp_server_factory):
        """Subnet.objects.create() without explicit lifetimes uses model_defaults."""
        from netbox_dhcp_kea_plugin.models import Subnet

        settings.PLUGINS_CONFIG = {
            **settings.PLUGINS_CONFIG,
            "netbox_dhcp_kea_plugin": {
                "model_defaults": {
                    "Subnet": {
                        "valid_lifetime": 1200,
                        "max_lifetime": 2400,
                    },
                },
            },
        }

        subnet = Subnet.objects.create(
            prefix=prefix_factory(),
            server=dhcp_server_factory(),
            routers_option_offset=1,
        )

        assert subnet.valid_lifetime == 1200
        assert subnet.max_lifetime == 2400

    def test_subnet_model_explicit_values_override_defaults(self, settings, prefix_factory, dhcp_server_factory):
        """Explicit values passed to create() take precedence over model_defaults."""
        from netbox_dhcp_kea_plugin.models import Subnet

        settings.PLUGINS_CONFIG = {
            **settings.PLUGINS_CONFIG,
            "netbox_dhcp_kea_plugin": {
                "model_defaults": {
                    "Subnet": {
                        "valid_lifetime": 1200,
                        "max_lifetime": 2400,
                    },
                },
            },
        }

        subnet = Subnet.objects.create(
            prefix=prefix_factory(),
            server=dhcp_server_factory(),
            valid_lifetime=5000,
            max_lifetime=10000,
            routers_option_offset=1,
        )

        assert subnet.valid_lifetime == 5000
        assert subnet.max_lifetime == 10000

    def test_subnet_form_initial_values_from_config(self, settings):
        """SubnetForm pre-populates lifetime fields from model_defaults for new objects."""
        from netbox_dhcp_kea_plugin.forms import SubnetForm

        settings.PLUGINS_CONFIG = {
            **settings.PLUGINS_CONFIG,
            "netbox_dhcp_kea_plugin": {
                "model_defaults": {
                    "Subnet": {
                        "valid_lifetime": 600,
                        "max_lifetime": 1200,
                    },
                },
            },
        }

        form = SubnetForm()

        assert form.initial["valid_lifetime"] == 600
        assert form.initial["max_lifetime"] == 1200

    def test_subnet_form_no_override_on_existing_instance(self, settings, subnet_factory):
        """SubnetForm does not override lifetime fields for existing instances."""
        from netbox_dhcp_kea_plugin.forms import SubnetForm

        settings.PLUGINS_CONFIG = {
            **settings.PLUGINS_CONFIG,
            "netbox_dhcp_kea_plugin": {
                "model_defaults": {
                    "Subnet": {
                        "valid_lifetime": 600,
                        "max_lifetime": 1200,
                    },
                },
            },
        }

        subnet = subnet_factory()
        form = SubnetForm(instance=subnet)

        # Existing instance values should be used, not the config defaults
        assert form.initial["valid_lifetime"] == subnet.valid_lifetime
        assert form.initial["max_lifetime"] == subnet.max_lifetime

    def test_subnet_form_names_the_server_holding_the_prefix(self, subnet_factory, dhcp_server_factory):
        """A taken prefix is reported with the server that has it, not Django's generic message."""
        import pytest
        from django.core.exceptions import ValidationError

        from netbox_dhcp_kea_plugin.forms import SubnetForm

        existing = subnet_factory()
        other_server = dhcp_server_factory()
        form = SubnetForm()
        form.cleaned_data = {"prefix": existing.prefix, "server": other_server}

        with pytest.raises(ValidationError) as exc:
            form.clean_prefix()

        message = exc.value.messages[0]
        assert existing.server.name in message
        assert f'<a href="{existing.get_absolute_url()}">subnet ID {existing.pk}</a>' in message

    def test_subnet_form_accepts_its_own_prefix_on_edit(self, subnet_factory):
        from netbox_dhcp_kea_plugin.forms import SubnetForm

        subnet = subnet_factory()
        form = SubnetForm(instance=subnet)
        form.cleaned_data = {"prefix": subnet.prefix}

        assert form.clean_prefix() == subnet.prefix

    def test_subnet_model_names_the_server_holding_the_prefix(self, subnet_factory, dhcp_server_factory):
        """The REST API and CSV import get the same message through validate_unique(), without markup."""
        import pytest
        from django.core.exceptions import ValidationError

        from netbox_dhcp_kea_plugin.models import Subnet

        existing = subnet_factory()
        duplicate = Subnet(prefix=existing.prefix, server=dhcp_server_factory())

        with pytest.raises(ValidationError) as exc:
            duplicate.validate_unique()

        message = exc.value.message_dict["prefix"][0]
        assert existing.server.name in message
        assert f"subnet ID {existing.pk}" in message
        assert "<a" not in message


class TestSingleOption43SpaceValidation:
    """A client class's option 43 definition can encapsulate one vendor space only."""

    @staticmethod
    def _option(space, delivery_type="option43"):
        from types import SimpleNamespace

        vendor_space = SimpleNamespace(name=space) if space else None
        return SimpleNamespace(vendor_option_space=vendor_space, delivery_type=delivery_type)

    def test_one_space_is_accepted(self):
        from netbox_dhcp_kea_plugin.forms import validate_single_option43_space

        validate_single_option43_space([self._option("vendor-a"), self._option("vendor-a")])

    def test_two_spaces_are_refused(self):
        import pytest
        from django.core.exceptions import ValidationError

        from netbox_dhcp_kea_plugin.forms import validate_single_option43_space

        with pytest.raises(ValidationError, match="vendor-a, vendor-b"):
            validate_single_option43_space([self._option("vendor-b"), self._option("vendor-a")])

    def test_other_delivery_types_do_not_count(self):
        from netbox_dhcp_kea_plugin.forms import validate_single_option43_space

        validate_single_option43_space(
            [self._option("vendor-a"), self._option("vendor-b", delivery_type="vivso"), self._option(None, "standard")]
        )
