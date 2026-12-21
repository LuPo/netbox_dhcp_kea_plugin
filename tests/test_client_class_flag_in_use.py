"""'Only in additional list' on a class that subnets or pools list.

A subnet or pool lists a class in Evaluate additional classes so that Kea
evaluates it there only. Without the flag Kea evaluates the class for every
client on every subnet, and its option data goes to every client it matches:
one subnet's WLAN controller would go to the access points of all of them.
Switching the flag off is refused while anything lists the class.
"""

import pytest
from django.contrib.messages import get_messages
from django.core.exceptions import ValidationError
from django.urls import reverse

pytestmark = pytest.mark.django_db

DETAIL_URL = "plugins-api:netbox_dhcp_kea_plugin-api:clientclass-detail"
TEST = "substring(option[60].hex,0,13) == 'Access Point '"


@pytest.fixture
def controller_class(db):
    """A class for one controller's subnets, evaluated only where listed."""
    from netbox_dhcp_kea_plugin.models import ClientClass

    return ClientClass.objects.create(name="wlc-a", test_expression=TEST, only_in_additional_list=True)


@pytest.fixture
def listing_subnets(subnet_factory, prefix_factory):
    """Make ``count`` subnets that list ``cc``, 10.60.1.0/24 onwards."""

    def make(cc, count):
        subnets = [subnet_factory(prefix=prefix_factory(f"10.60.{n}.0/24")) for n in range(1, count + 1)]
        for subnet in subnets:
            subnet.evaluate_additional_classes.add(cc)
        return subnets

    return make


@pytest.fixture
def listing_pool(subnet_factory, prefix_factory):
    """Make a pool that lists ``cc``, on a subnet that does not."""
    from ipam.models import IPRange
    from netaddr import IPNetwork

    from netbox_dhcp_kea_plugin.models import SubnetPool

    def make(cc):
        subnet = subnet_factory(prefix=prefix_factory("10.61.0.0/24"))
        ip_range = IPRange.objects.create(
            start_address=IPNetwork("10.61.0.10/24"), end_address=IPNetwork("10.61.0.50/24")
        )
        pool = SubnetPool.objects.create(subnet=subnet, ip_range=ip_range)
        pool.evaluate_additional_classes.add(cc)
        return pool

    return make


def _refusal(cc):
    with pytest.raises(ValidationError) as caught:
        cc.full_clean()
    return " ".join(caught.value.message_dict["only_in_additional_list"])


class TestModel:
    def test_switching_off_is_refused_while_subnets_list_the_class(self, controller_class, listing_subnets):
        listing_subnets(controller_class, 2)
        controller_class.only_in_additional_list = False

        message = _refusal(controller_class)

        assert "10.60.1.0/24" in message
        assert "10.60.2.0/24" in message
        assert "every client on every subnet" in message

    def test_switching_off_is_refused_while_a_pool_lists_the_class(self, controller_class, listing_pool):
        pool = listing_pool(controller_class)
        controller_class.only_in_additional_list = False

        assert str(pool) in _refusal(controller_class)

    def test_a_long_list_is_cut_short(self, controller_class, listing_subnets):
        listing_subnets(controller_class, 7)
        controller_class.only_in_additional_list = False

        message = _refusal(controller_class)

        assert "10.60.5.0/24" in message
        assert "10.60.6.0/24" not in message
        assert "and 2 more" in message

    def test_switching_off_a_class_nothing_lists_is_allowed(self, controller_class):
        controller_class.only_in_additional_list = False

        controller_class.full_clean()

    def test_a_listed_class_can_change_otherwise(self, controller_class, listing_subnets):
        listing_subnets(controller_class, 1)
        controller_class.description = "Controller A"

        controller_class.full_clean()

    def test_a_class_listed_before_without_the_flag_can_still_be_edited(self, listing_subnets):
        """Checked only when the flag is switched off, as the member() check is
        only when the test changes: an object saved before stays editable."""
        from netbox_dhcp_kea_plugin.models import ClientClass

        everywhere = ClientClass.objects.create(name="wlc-b", test_expression=TEST)
        listing_subnets(everywhere, 1)
        everywhere.description = "Controller B"

        everywhere.full_clean()


class TestWritePaths:
    def test_the_api_refuses_it(self, api_client, controller_class, listing_subnets):
        listing_subnets(controller_class, 1)

        resp = api_client.patch(
            reverse(DETAIL_URL, args=[controller_class.pk]), {"only_in_additional_list": False}, format="json"
        )

        assert resp.status_code == 400
        assert "10.60.1.0/24" in str(resp.json()["only_in_additional_list"])
        controller_class.refresh_from_db()
        assert controller_class.only_in_additional_list is True

    def test_an_import_refuses_it(self, admin_client, controller_class, listing_subnets):
        from netbox_dhcp_kea_plugin.models import ClientClass
        from tests.test_import_export import import_csv

        listing_subnets(controller_class, 1)

        errors = import_csv(admin_client, ClientClass, f"id,only_in_additional_list\n{controller_class.pk},false\n")

        assert errors
        controller_class.refresh_from_db()
        assert controller_class.only_in_additional_list is True

    def test_the_edit_form_refuses_it(self, client, admin_user, controller_class, listing_subnets):
        listing_subnets(controller_class, 1)
        client.force_login(admin_user)

        # An unticked checkbox is left out of the form data
        resp = client.post(
            reverse("plugins:netbox_dhcp_kea_plugin:clientclass_edit", args=[controller_class.pk]),
            {"name": "wlc-a", "test_expression": TEST},
        )

        assert resp.status_code == 200
        assert "10.60.1.0/24" in resp.content.decode()
        controller_class.refresh_from_db()
        assert controller_class.only_in_additional_list is True


class TestSwitchingOnWarns:
    """The edit view warns when the flag is switched on and nothing lists the
    class: Kea would never evaluate it."""

    def _tick(self, client, admin_user, cc):
        client.force_login(admin_user)
        resp = client.post(
            reverse("plugins:netbox_dhcp_kea_plugin:clientclass_edit", args=[cc.pk]),
            {"name": cc.name, "test_expression": TEST, "only_in_additional_list": "on"},
        )
        assert resp.status_code == 302
        cc.refresh_from_db()
        assert cc.only_in_additional_list is True
        return [str(m) for m in get_messages(resp.wsgi_request)]

    def test_when_nothing_lists_the_class(self, client, admin_user, client_class):
        messages = self._tick(client, admin_user, client_class)

        assert any("never evaluates" in m for m in messages)

    def test_not_when_a_subnet_lists_it(self, client, admin_user, client_class, listing_subnets):
        listing_subnets(client_class, 1)

        messages = self._tick(client, admin_user, client_class)

        assert not any("never evaluates" in m for m in messages)


class TestRedundantPanel:
    def test_says_where_the_option_data_goes(self, admin_client, listing_subnets, option_data):
        """Listing a class without the flag changes nothing in Kea, but its option
        data goes to every client it matches on every subnet."""
        from netbox_dhcp_kea_plugin.models import ClientClass

        everywhere = ClientClass.objects.create(name="wlc-b", test_expression=TEST)
        everywhere.option_data.add(option_data)
        [subnet] = listing_subnets(everywhere, 1)

        page = admin_client.get(subnet.get_absolute_url()).content.decode()

        assert "Redundant Evaluate-Additional-Classes" in page
        assert "not only here" in page
        assert option_data.distinctive_name in page
