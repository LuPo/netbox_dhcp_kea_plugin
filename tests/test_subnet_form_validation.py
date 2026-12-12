"""The subnet and pool forms show the model's client class and range rules on the field they concern, once.

The rules are in ``Subnet.clean()`` and ``SubnetPool.clean()``, which the REST API and
the CSV import reach too. The forms get them through the model, with the classes they
are about to save (NetBox leaves them on the instance as ``_m2m_values``).
"""

import pytest
from ipam.models import IPRange
from netaddr import IPNetwork

pytestmark = pytest.mark.django_db

IN_BOTH_FIELDS = "The restricting client class should not also appear in evaluate-additional-classes."
RANGE_OUTSIDE = "The selected IP range must be a child of this subnet's prefix."


@pytest.fixture
def subnet(subnet_factory):
    return subnet_factory()


@pytest.fixture
def server_class(client_class_factory, subnet):
    """A class assigned to the subnet's server."""
    cc = client_class_factory(name="server-class")
    cc.servers.add(subnet.server)
    return cc


@pytest.fixture
def delivery_class(client_class_factory, subnet):
    """A class evaluated only where a subnet or pool lists it, assigned to the subnet's server."""
    cc = client_class_factory(name="delivery-class")
    cc.only_in_additional_list = True
    cc.save()
    cc.servers.add(subnet.server)
    return cc


def ip_range_in(network, first, last):
    network = IPNetwork(str(network))
    return IPRange.objects.create(
        start_address=IPNetwork(f"{network.network + first}/{network.prefixlen}"),
        end_address=IPNetwork(f"{network.network + last}/{network.prefixlen}"),
    )


@pytest.fixture
def ip_range(subnet):
    return ip_range_in(subnet.prefix.prefix, 10, 50)


@pytest.fixture
def outside_range(db):
    return ip_range_in("192.0.2.0/24", 10, 50)


def subnet_form(subnet=None, prefix=None, **changes):
    from netbox_dhcp_kea_plugin.forms import SubnetForm

    data = {
        "prefix": prefix.pk if prefix else subnet.prefix.pk,
        "server": subnet.server.pk,
        "valid_lifetime": 3600,
        "max_lifetime": 7200,
        "routers_option_offset": 1,
    }
    data.update(changes)
    return SubnetForm(data=data, instance=None if prefix else subnet)


def pool_form(subnet, ip_range, **changes):
    from netbox_dhcp_kea_plugin.forms import SubnetPoolForm

    data = {"subnet": subnet.pk, "ip_range": ip_range.pk}
    data.update(changes)
    return SubnetPoolForm(data=data)


def only_error(form, field):
    """The form's one error, on ``field``."""
    assert not form.is_valid()
    assert set(form.errors) == {field}, form.errors
    assert len(form.errors[field]) == 1, form.errors[field]
    return form.errors[field][0]


# --- Subnet ---


def test_subnet_edit_refuses_a_class_in_both_fields(subnet, server_class):
    form = subnet_form(subnet, client_class=server_class.pk, evaluate_additional_classes=[server_class.pk])

    assert only_error(form, "client_class") == IN_BOTH_FIELDS


def test_new_subnet_refuses_a_class_in_both_fields(subnet, server_class, prefix_factory):
    form = subnet_form(
        subnet,
        prefix=prefix_factory(),
        client_class=server_class.pk,
        evaluate_additional_classes=[server_class.pk],
    )

    assert only_error(form, "client_class") == IN_BOTH_FIELDS


def test_subnet_refuses_an_only_in_additional_list_class_as_restriction(subnet, delivery_class):
    form = subnet_form(subnet, client_class=delivery_class.pk)

    message = only_error(form, "client_class")
    assert message.startswith("Client class 'delivery-class' has 'only in additional list' enabled.")
    assert "making the subnet permanently unreachable" in message


def test_subnet_takes_a_class_moved_between_the_fields(subnet, server_class):
    subnet.evaluate_additional_classes.add(server_class)

    form = subnet_form(subnet, client_class=server_class.pk, evaluate_additional_classes=[])

    assert form.is_valid(), form.errors


# --- Pool ---


def test_pool_refuses_a_range_outside_the_subnet(subnet, outside_range):
    form = pool_form(subnet, outside_range)

    assert only_error(form, "ip_range") == RANGE_OUTSIDE


def test_pool_refuses_a_class_in_both_fields(subnet, ip_range, server_class):
    form = pool_form(subnet, ip_range, client_class=server_class.pk, evaluate_additional_classes=[server_class.pk])

    assert only_error(form, "client_class") == IN_BOTH_FIELDS


def test_pool_refuses_an_only_in_additional_list_class_the_subnet_does_not_evaluate(subnet, ip_range, delivery_class):
    form = pool_form(subnet, ip_range, client_class=delivery_class.pk)

    message = only_error(form, "client_class")
    assert message.startswith("Client class 'delivery-class' has 'only in additional list' enabled.")
    assert "parent subnet must list this class" in message


def test_pool_takes_an_only_in_additional_list_class_the_subnet_evaluates(subnet, ip_range, delivery_class):
    subnet.evaluate_additional_classes.add(delivery_class)

    form = pool_form(subnet, ip_range, client_class=delivery_class.pk)

    assert form.is_valid(), form.errors
