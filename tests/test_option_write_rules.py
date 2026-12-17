"""Rules about options that every way of writing has to keep: the forms, the REST API and the CSV import."""

import pytest

from netbox_dhcp_kea_plugin.models import OptionData, OptionDefinition
from tests.test_dhcpserver_form import _form_data
from tests.test_import_export import import_csv

pytestmark = pytest.mark.django_db


@pytest.fixture
def standard_definition():
    return OptionDefinition.objects.create(
        name="shipped-option",
        code=250,
        option_type="string",
        option_space="dhcp4",
        description="As shipped",
        is_standard=True,
    )


class TestStandardDefinitions:
    """The plugin ships the standard definitions; they are not to be changed."""

    def test_an_import_cannot_change_one(self, admin_client, standard_definition):
        text = f"id,name,option_type,description\n{standard_definition.pk},renamed,uint8,Changed\n"

        errors = import_csv(admin_client, OptionDefinition, text)

        standard_definition.refresh_from_db()
        assert errors
        assert "standard" in " ".join(errors).lower()
        assert (standard_definition.name, standard_definition.option_type) == ("shipped-option", "string")

    def test_the_model_refuses_a_change(self, standard_definition):
        from django.core.exceptions import ValidationError

        standard_definition.code = 251

        with pytest.raises(ValidationError):
            standard_definition.full_clean()

    def test_an_unchanged_one_is_valid(self, standard_definition):
        standard_definition.full_clean()

    def test_a_definition_cannot_be_made_standard(self):
        from django.core.exceptions import ValidationError

        custom = OptionDefinition.objects.create(name="mine", code=251, option_type="string", option_space="dhcp4")
        custom.is_standard = True

        with pytest.raises(ValidationError):
            custom.full_clean()


class TestServerGlobalOptions:
    """Two values for one option in one place render a configuration with the option twice."""

    @pytest.fixture
    def two_values(self, option_definition_no_vendor):
        return [
            OptionData.objects.create(
                distinctive_name=name, definition=option_definition_no_vendor, delivery_type="standard", data=name
            )
            for name in ("first-value", "second-value")
        ]

    def test_the_server_form_refuses_two_values_of_one_option(self, dhcp_server_factory, two_values):
        from netbox_dhcp_kea_plugin.forms import DHCPServerForm

        server = dhcp_server_factory(name="kea-options", ip_suffix=62)

        form = DHCPServerForm(data=_form_data(server, option_data=[value.pk for value in two_values]), instance=server)

        assert not form.is_valid()
        assert "same space and code" in str(form.errors["option_data"])

    def test_one_value_is_accepted(self, dhcp_server_factory, two_values):
        from netbox_dhcp_kea_plugin.forms import DHCPServerForm

        server = dhcp_server_factory(name="kea-options", ip_suffix=62)

        form = DHCPServerForm(data=_form_data(server, option_data=[two_values[0].pk]), instance=server)

        assert form.is_valid(), form.errors
