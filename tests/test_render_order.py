"""A server's option-def and client-classes render in a fixed order.

Both are collected in sets, which iterate in an order that follows the objects'
primary keys. Each test creates its objects in reverse of the expected order:
iterating three consecutive primary keys gives them in creation order or a
rotation of it, never the sorted one.

Client classes come in name order, except that a class comes after the classes
its test uses with member(): Kea refuses a member() of a class listed later.
"""

from types import SimpleNamespace

from netbox_dhcp_kea_plugin.models import order_client_classes


def names(classes):
    return [cc.name for cc in classes]


def client_class(name, test=""):
    return SimpleNamespace(name=name, test_expression=test)


def test_client_classes_render_in_name_order(dhcp_server, client_class_factory):
    classes = [client_class_factory(name=name) for name in ("Zeta", "Mid", "Alpha")]
    dhcp_server.client_classes.add(*classes)

    dhcp4 = dhcp_server.to_kea_dict()["Dhcp4"]

    assert [cc["name"] for cc in dhcp4["client-classes"]] == ["Alpha", "Mid", "Zeta"]


def test_a_class_renders_after_the_class_its_test_refers_to(dhcp_server, client_class_factory):
    classes = [
        client_class_factory(name="Zeta"),
        client_class_factory(name="Mid"),
        client_class_factory(name="Alpha", test_expression="member('Zeta') and option[60].hex == 'a'"),
    ]
    dhcp_server.client_classes.add(*classes)

    dhcp4 = dhcp_server.to_kea_dict()["Dhcp4"]

    assert [cc["name"] for cc in dhcp4["client-classes"]] == ["Zeta", "Alpha", "Mid"]


def test_a_chain_of_references_renders_innermost_first():
    classes = [
        client_class("A", "member('B')"),
        client_class("B", "member( 'C' ) or member('C')"),
        client_class("C"),
    ]

    assert names(order_client_classes(classes)) == ["C", "B", "A"]


def test_references_outside_the_classes_are_left_alone():
    # KNOWN is one of Kea's built-in classes; Missing isn't on this server
    classes = [client_class("B", "member('KNOWN') and member('Missing')"), client_class("A")]

    assert names(order_client_classes(classes)) == ["A", "B"]


def test_a_reference_cycle_still_renders_every_class_once():
    # Kea refuses the cycle itself; rendering must not loop on it
    classes = [client_class("A", "member('B')"), client_class("B", "member('A')")]

    assert names(order_client_classes(classes)) == ["B", "A"]


def test_option_definitions_render_by_space_and_code(dhcp_server):
    from netbox_dhcp_kea_plugin.models import OptionData, OptionDefinition

    for code in (230, 228, 225):
        definition = OptionDefinition.objects.create(
            name=f"site-option-{code}",
            code=code,
            option_type="string",
            option_space="dhcp4",
            is_standard=False,
        )
        option = OptionData.objects.create(
            distinctive_name=f"site-option-{code}-data",
            definition=definition,
            option_space="dhcp4",
            delivery_type="standard",
            data="value",
        )
        dhcp_server.option_data.add(option)

    dhcp4 = dhcp_server.to_kea_dict()["Dhcp4"]

    assert [d["code"] for d in dhcp4["option-def"]] == [225, 228, 230]
