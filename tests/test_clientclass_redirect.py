"""A client class assigned to an HA standby goes to the relationship's primary.

HA members take their client classes from the primary, so the form puts the class there
and tells the view which servers it moved.
"""

import pytest
from django.test import RequestFactory

from netbox_dhcp_kea_plugin.forms import ClientClassForm
from netbox_dhcp_kea_plugin.models import DHCPHARelationship

pytestmark = pytest.mark.django_db


@pytest.fixture
def ha_pair(dhcp_server_factory):
    """A function making a hot-standby pair: (primary, standby)."""

    def make(name):
        relationship = DHCPHARelationship.objects.create(name=name, mode="hot-standby")
        primary = dhcp_server_factory(name=f"{name}-primary", ha_relationship=relationship, ha_role="primary")
        standby = dhcp_server_factory(name=f"{name}-standby", ha_relationship=relationship, ha_role="standby")
        return primary, standby

    return make


def class_form(servers, request=None):
    form = ClientClassForm(data={"name": "Phones", "servers": [server.pk for server in servers]}, request=request)
    assert form.is_valid(), form.errors
    return form


def test_a_standby_goes_to_its_primary(ha_pair):
    primary, standby = ha_pair("pair")
    request = RequestFactory().post("/")

    form = class_form([standby], request=request)

    assert list(form.cleaned_data["servers"]) == [primary]
    assert form._redirected_to_primary is True
    assert form._redirected_server_names == ["pair-standby"]
    assert form._primary_server_names == ["pair-primary"]
    # The view reads the redirect from the request for its message
    assert request._clientclass_redirected_to_primary is True
    assert request._clientclass_redirected_server_names == ["pair-standby"]
    assert request._clientclass_primary_server_names == ["pair-primary"]
    assert list(form.save().servers.all()) == [primary]


def test_a_primary_stays(ha_pair):
    primary, _standby = ha_pair("pair")
    request = RequestFactory().post("/")

    form = class_form([primary], request=request)

    assert list(form.cleaned_data["servers"]) == [primary]
    assert form._redirected_to_primary is False
    assert not hasattr(request, "_clientclass_redirected_to_primary")


def test_a_server_outside_ha_stays(dhcp_server_factory):
    server = dhcp_server_factory(name="standalone")

    form = class_form([server])

    assert list(form.cleaned_data["servers"]) == [server]
    assert form._redirected_to_primary is False


def test_a_mixed_selection_moves_only_the_standbys(dhcp_server_factory, ha_pair):
    standalone = dhcp_server_factory(name="standalone")
    north_primary, north_standby = ha_pair("north")
    south_primary, _south_standby = ha_pair("south")

    form = class_form([standalone, north_standby, south_primary])

    assert set(form.cleaned_data["servers"]) == {standalone, north_primary, south_primary}
    assert form._redirected_server_names == ["north-standby"]
    assert form._primary_server_names == ["north-primary"]


def test_both_members_give_the_primary_once(ha_pair):
    primary, standby = ha_pair("pair")

    form = class_form([primary, standby])

    assert list(form.cleaned_data["servers"]) == [primary]
    assert form._redirected_server_names == ["pair-standby"]
    assert list(form.save().servers.all()) == [primary]


def test_no_servers():
    form = class_form([])

    assert list(form.cleaned_data["servers"]) == []
    assert form._redirected_to_primary is False
