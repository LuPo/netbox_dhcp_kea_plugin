"""GraphQL types of HA relationships, hooks, options and Stork, and the rules every type follows.

The rules: every model has a type with both query roots, no type has a secret
field, and the DDNS and Stork types are reached only from their own roots.
"""

import re
from pathlib import Path

import pytest
from dcim.models import Manufacturer
from django.apps import apps
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from ipam.models import IPAddress

from netbox_dhcp_kea_plugin.graphql import types as plugin_types
from netbox_dhcp_kea_plugin.models import (
    ClientClass,
    D2Daemon,
    DDNSDomain,
    DHCPServer,
    Hook,
    HookGroup,
    OptionData,
    OptionDefinition,
    StorkAgentGroup,
    StorkServer,
    VendorOptionSpace,
)
from tests.test_ddns_models import _make_zone
from tests.test_graphql import _gql

pytestmark = pytest.mark.django_db

APP = "netbox_dhcp_kea_plugin"

# Model: why it has no GraphQL type
NO_TYPE = {
    "OptionDataIPSource": "one row of an option's data, which the option's own data field gives",
}

# The types whose query roots need enable_ddns or enable_stork
OPTIONAL_TYPES = {
    "TSIGKeyType",
    "D2DaemonType",
    "DDNSDomainType",
    "DDNSServerOverrideType",
    "DDNSPolicyType",
    "StorkServerType",
    "StorkAgentGroupType",
}

TYPE_REF = "kind name ofType { kind name ofType { kind name ofType { kind name } } }"


def model_types():
    """The plugin's GraphQL types by the model each is for."""
    found = {}
    for name in plugin_types.__all__:
        definition = getattr(getattr(plugin_types, name), "__strawberry_django_definition__", None)
        if definition is not None:
            found[definition.model] = name
    return found


def named(type_ref):
    """The type a field gives, and whether it gives a list of it."""
    is_list = False
    while type_ref["name"] is None:
        is_list = is_list or type_ref["kind"] == "LIST"
        type_ref = type_ref["ofType"]
    return type_ref["name"], is_list


def fields_of(client, type_name):
    """A type's fields: {field name: (type name, is a list)}."""
    data = _gql(client, f'{{ __type(name: "{type_name}") {{ fields {{ name type {{ {TYPE_REF} }} }} }} }}')
    return {field["name"]: named(field["type"]) for field in data["__type"]["fields"]}


# --- Rules for every type -----------------------------------------------------------------------


def test_every_model_has_a_type_with_both_query_roots(gql_client):
    roots = fields_of(gql_client, "Query")
    types = model_types()
    plugin_models = list(apps.get_app_config(APP).get_models())

    missing = []
    for model in plugin_models:
        if model.__name__ in NO_TYPE:
            continue
        type_name = types.get(model)
        if type_name is None:
            missing.append(f"{model.__name__} has no type")
            continue
        for is_list in (False, True):
            if (type_name, is_list) not in roots.values():
                missing.append(f"{type_name} has no {'list' if is_list else 'single object'} root")

    assert not missing, f"{'; '.join(missing)}. Add them in graphql/, or the model to NO_TYPE."
    assert set(NO_TYPE) <= {model.__name__ for model in plugin_models}


def test_no_type_has_a_secret_field(gql_client):
    secrets = {model: model.secret_fields for model in model_types() if getattr(model, "secret_fields", ())}
    assert {model.__name__ for model in secrets} == {"DHCPServer", "DHCPHARelationship", "TSIGKey"}

    for model, type_name in model_types().items():
        exposed = set(fields_of(gql_client, type_name)) & set(secrets.get(model, ()))
        assert not exposed, f"{type_name} gives {exposed}"


def test_asking_for_the_ha_password_is_an_error(gql_client, ha_pair):
    response = gql_client.post(
        "/graphql/",
        data='{"query": "{ netbox_dhcp_kea_ha_relationship_list { name ha_basic_auth_password } }"}',
        content_type="application/json",
    )

    assert "ha_basic_auth_password" in str(response.json()["errors"])


def test_only_ddns_and_stork_types_lead_to_ddns_and_stork_types(gql_client):
    """Their roots are left out with the feature off, so no other type may give a way in."""
    for type_name in set(model_types().values()) - OPTIONAL_TYPES:
        for field, (target, _is_list) in fields_of(gql_client, type_name).items():
            assert target not in OPTIONAL_TYPES, f"{type_name}.{field} gives {target}"


def test_the_stork_roots_follow_enable_stork(monkeypatch):
    import importlib

    from django.conf import settings

    import netbox_dhcp_kea_plugin.graphql as plugin_graphql

    def root_names():
        return {name for query in plugin_graphql.schema for name in query.__annotations__}

    assert "netbox_dhcp_kea_stork_server_list" in root_names()
    try:
        monkeypatch.setitem(settings.PLUGINS_CONFIG[APP], "enable_stork", False)
        importlib.reload(plugin_graphql)
        without = root_names()
    finally:
        monkeypatch.undo()
        importlib.reload(plugin_graphql)

    assert not [name for name in without if "stork" in name]
    assert "netbox_dhcp_kea_option_data_list" in without
    assert "netbox_dhcp_kea_stork_server_list" in root_names()


def test_every_named_object_is_filtered_by_its_name(gql_client):
    unnamed = {"SubnetType", "SubnetPoolType", "StaticReservationType", "DDNSDomainType", "DDNSServerOverrideType"}
    for type_name in sorted(set(model_types().values()) - unnamed):
        filter_name = type_name.removesuffix("Type") + "Filter"
        data = _gql(gql_client, f'{{ __type(name: "{filter_name}") {{ inputFields {{ name }} }} }}')
        accepted = {field["name"] for field in data["__type"]["inputFields"]}

        assert accepted & {"name", "distinctive_name"}, filter_name


def test_the_examples_of_the_graphql_page_are_valid_queries(gql_client):
    page = Path(__file__).parent.parent / "docs" / "graphql.md"
    if not page.exists():
        pytest.skip("the docs are not installed with the tests")
    examples = re.findall(r"```graphql\n(.*?)```", page.read_text(), flags=re.DOTALL)

    assert len(examples) >= 6
    for example in examples:
        _gql(gql_client, example)


# --- The objects ----------------------------------------------------------------------------------


@pytest.fixture
def estate(ha_pair, subnet_factory):
    """An HA pair whose primary has an option, a hook group, a class and a subnet, all using one vendor option."""
    relationship, primary, _standby = ha_pair
    relationship.ha_basic_auth_user = "kea-ha"
    relationship.ha_basic_auth_password_backend = "vault"
    relationship.ha_basic_auth_password_ref = "kea/ha/example#password"
    relationship.save()

    maker = Manufacturer.objects.create(name="Example Phones", slug="example-phones")
    space = VendorOptionSpace.objects.create(name="example-phones", enterprise_id=32473, manufacturer=maker)
    definition = OptionDefinition.objects.create(
        name="profile", code=1, option_type="string", vendor_option_space=space
    )
    option = OptionData.objects.create(
        distinctive_name="profile-desk",
        definition=definition,
        vendor_option_space=space,
        delivery_type="vivso",
        data="desk",
    )
    primary.option_data.add(option)

    hook = Hook.objects.create(
        name="Example hook",
        library_name="libexample.so",
        allowed_processes=["kea-dhcp4"],
        parameters={"level": 3},
    )
    group = HookGroup.objects.create(name="example-hooks")
    group.hooks.add(hook)
    group.servers.add(primary)

    client_class = ClientClass.objects.create(name="phones", test_expression="option[60].text == 'phone'")
    client_class.servers.add(primary)
    client_class.option_data.add(option)

    subnet = subnet_factory(server=primary)
    subnet.option_data.add(option)
    return primary


def one(rows, **having):
    """The one row with these values."""
    (row,) = [row for row in rows if all(row[key] == value for key, value in having.items())]
    return row


def test_a_server_reaches_its_ha_relationship_options_hooks_and_classes(gql_client, estate):
    data = _gql(
        gql_client,
        """
        {
          netbox_dhcp_kea_dhcp_server_list {
            name
            ha_relationship { name mode effective_kea_version servers { name } }
            option_data {
              distinctive_name name code kea_space data
              definition { name code option_type }
              vendor_option_space { name enterprise_id manufacturer { name } }
            }
            hook_groups { name hooks { name library_name allowed_processes parameters is_standard } }
            client_classes { name option_data { distinctive_name } }
            subnet_items { option_data { distinctive_name } }
          }
        }
        """,
    )

    server = one(data["netbox_dhcp_kea_dhcp_server_list"], name="ha-pair-primary")
    assert server["ha_relationship"]["name"] == "ha-pair"
    assert server["ha_relationship"]["mode"] == "hot-standby"
    assert server["ha_relationship"]["effective_kea_version"] == estate.effective_kea_version
    assert sorted(member["name"] for member in server["ha_relationship"]["servers"]) == [
        "ha-pair-primary",
        "ha-pair-standby",
    ]
    assert server["option_data"] == [
        {
            "distinctive_name": "profile-desk",
            "name": "profile",
            "code": 1,
            "kea_space": "vendor-32473",
            "data": "desk",
            "definition": {"name": "profile", "code": 1, "option_type": "string"},
            "vendor_option_space": {
                "name": "example-phones",
                "enterprise_id": 32473,
                "manufacturer": {"name": "Example Phones"},
            },
        }
    ]
    assert server["hook_groups"] == [
        {
            "name": "example-hooks",
            "hooks": [
                {
                    "name": "Example hook",
                    "library_name": "libexample.so",
                    "allowed_processes": ["kea-dhcp4"],
                    "parameters": {"level": 3},
                    "is_standard": False,
                }
            ],
        }
    ]
    assert server["client_classes"] == [{"name": "phones", "option_data": [{"distinctive_name": "profile-desk"}]}]
    assert server["subnet_items"] == [{"option_data": [{"distinctive_name": "profile-desk"}]}]


def test_an_ha_relationship_gives_its_settings_and_where_its_password_is_kept(gql_client, estate):
    data = _gql(
        gql_client,
        """
        {
          netbox_dhcp_kea_ha_relationship_list(filters: {name: {exact: "ha-pair"}}) {
            id name heartbeat_delay ha_proxy_enabled
            ha_basic_auth_user ha_basic_auth_password_backend ha_basic_auth_password_ref
          }
        }
        """,
    )

    (relationship,) = data["netbox_dhcp_kea_ha_relationship_list"]
    assert relationship["ha_basic_auth_user"] == "kea-ha"
    assert relationship["ha_basic_auth_password_backend"] == "vault"
    assert relationship["ha_basic_auth_password_ref"] == "kea/ha/example#password"

    single = _gql(gql_client, f"{{ netbox_dhcp_kea_ha_relationship(id: {relationship['id']}) {{ name }} }}")
    assert single["netbox_dhcp_kea_ha_relationship"] == {"name": "ha-pair"}


def test_servers_are_found_by_their_ha_relationship(gql_client, estate, dhcp_server_factory):
    dhcp_server_factory(name="standalone")

    data = _gql(
        gql_client,
        """
        {
          netbox_dhcp_kea_dhcp_server_list(filters: {ha_relationship: {name: {exact: "ha-pair"}}}) { name }
        }
        """,
    )

    assert sorted(row["name"] for row in data["netbox_dhcp_kea_dhcp_server_list"]) == [
        "ha-pair-primary",
        "ha-pair-standby",
    ]


def test_option_data_says_where_it_is_used(gql_client, estate):
    data = _gql(
        gql_client,
        """
        {
          netbox_dhcp_kea_option_data_list(filters: {distinctive_name: {exact: "profile-desk"}}) {
            id delivery_type always_send csv_format
            dhcp_servers { name }
            client_classes { name }
            subnet_items { server { name } }
            pool_configs { id }
          }
        }
        """,
    )

    (option,) = data["netbox_dhcp_kea_option_data_list"]
    assert option["delivery_type"] == "vivso"
    assert option["dhcp_servers"] == [{"name": "ha-pair-primary"}]
    assert option["client_classes"] == [{"name": "phones"}]
    assert option["subnet_items"] == [{"server": {"name": "ha-pair-primary"}}]
    assert option["pool_configs"] == []

    single = _gql(gql_client, f"{{ netbox_dhcp_kea_option_data(id: {option['id']}) {{ distinctive_name }} }}")
    assert single["netbox_dhcp_kea_option_data"] == {"distinctive_name": "profile-desk"}


def test_option_data_is_found_by_its_server_definition_and_space(gql_client, estate):
    for filters in (
        '{dhcp_servers: {ha_relationship: {name: {exact: "ha-pair"}}}}',
        '{definition: {code: {exact: 1}, vendor_option_space: {name: {exact: "example-phones"}}}}',
        "{vendor_option_space: {enterprise_id: {exact: 32473}}}",
        '{delivery_type: {exact: "vivso"}}',
    ):
        data = _gql(gql_client, f"{{ netbox_dhcp_kea_option_data_list(filters: {filters}) {{ distinctive_name }} }}")

        assert data["netbox_dhcp_kea_option_data_list"] == [{"distinctive_name": "profile-desk"}], filters


def test_an_option_definition_and_its_vendor_space_give_each_other(gql_client, estate):
    data = _gql(
        gql_client,
        """
        {
          netbox_dhcp_kea_option_definition_list(
            filters: {name: {exact: "profile"}, is_standard: {exact: false}}
          ) {
            id name code option_type option_space is_array encapsulate record_types is_standard
            vendor_option_space { name }
            option_data_instances { distinctive_name }
          }
          netbox_dhcp_kea_vendor_option_space_list(filters: {name: {exact: "example-phones"}}) {
            id name enterprise_id
            manufacturer { name }
            option_definitions { name code }
            option_data_instances { distinctive_name }
          }
        }
        """,
    )

    (definition,) = data["netbox_dhcp_kea_option_definition_list"]
    assert definition["code"] == 1
    assert definition["option_type"] == "string"
    assert definition["is_array"] is False
    assert definition["vendor_option_space"] == {"name": "example-phones"}
    assert definition["option_data_instances"] == [{"distinctive_name": "profile-desk"}]

    (space,) = data["netbox_dhcp_kea_vendor_option_space_list"]
    assert space["enterprise_id"] == 32473
    assert space["manufacturer"] == {"name": "Example Phones"}
    assert space["option_definitions"] == [{"name": "profile", "code": 1}]
    assert space["option_data_instances"] == [{"distinctive_name": "profile-desk"}]

    singles = _gql(
        gql_client,
        f"""
        {{
          netbox_dhcp_kea_option_definition(id: {definition["id"]}) {{ name }}
          netbox_dhcp_kea_vendor_option_space(id: {space["id"]}) {{ name }}
        }}
        """,
    )
    assert singles["netbox_dhcp_kea_option_definition"] == {"name": "profile"}
    assert singles["netbox_dhcp_kea_vendor_option_space"] == {"name": "example-phones"}


def test_hooks_and_hook_groups_give_each_other(gql_client, estate):
    data = _gql(
        gql_client,
        """
        {
          netbox_dhcp_kea_hook_list(filters: {library_name: {exact: "libexample.so"}, is_standard: {exact: false}}) {
            id name description hook_groups { name }
          }
          netbox_dhcp_kea_hook_group_list(filters: {hooks: {name: {exact: "Example hook"}}}) {
            id name library_path servers { name } hooks { name }
          }
        }
        """,
    )

    (hook,) = data["netbox_dhcp_kea_hook_list"]
    assert hook["hook_groups"] == [{"name": "example-hooks"}]
    (group,) = data["netbox_dhcp_kea_hook_group_list"]
    assert group["servers"] == [{"name": "ha-pair-primary"}]
    assert group["hooks"] == [{"name": "Example hook"}]

    singles = _gql(
        gql_client,
        f"""
        {{
          netbox_dhcp_kea_hook(id: {hook["id"]}) {{ name }}
          netbox_dhcp_kea_hook_group(id: {group["id"]}) {{ name }}
        }}
        """,
    )
    assert singles["netbox_dhcp_kea_hook"] == {"name": "Example hook"}
    assert singles["netbox_dhcp_kea_hook_group"] == {"name": "example-hooks"}


def test_hook_groups_are_found_by_their_server(gql_client, estate):
    HookGroup.objects.create(name="unused-hooks")

    data = _gql(
        gql_client,
        """
        {
          netbox_dhcp_kea_hook_group_list(filters: {servers: {name: {exact: "ha-pair-primary"}}}) { name }
        }
        """,
    )

    assert data["netbox_dhcp_kea_hook_group_list"] == [{"name": "example-hooks"}]


def test_servers_and_classes_are_found_by_name(gql_client, estate):
    data = _gql(
        gql_client,
        """
        {
          netbox_dhcp_kea_dhcp_server_list(filters: {name: {i_ends_with: "-STANDBY"}}) { name }
          netbox_dhcp_kea_client_class_list(filters: {name: {exact: "phones"}}) { name }
        }
        """,
    )

    assert data["netbox_dhcp_kea_dhcp_server_list"] == [{"name": "ha-pair-standby"}]
    assert data["netbox_dhcp_kea_client_class_list"] == [{"name": "phones"}]


@pytest.fixture
def stork(dhcp_server_factory):
    """A Stork server with an agent group of one DHCP server."""
    address = IPAddress.objects.create(address="192.0.2.80/24", dns_name="stork.example.com")
    server = StorkServer.objects.create(
        name="stork-example",
        ip_address=address,
        rest_port=8443,
        rest_base_url="/",
        use_tls=True,
        endpoint_type="ip",
    )
    group = StorkAgentGroup.objects.create(name="agents-example", stork_server=server, operating_mode="both")
    dhcp_server_factory(name="monitored", stork_agent_group=group)
    return server


def test_a_stork_server_gives_its_agent_groups_and_their_dhcp_servers(gql_client, stork):
    data = _gql(
        gql_client,
        """
        {
          netbox_dhcp_kea_stork_server_list(filters: {name: {exact: "stork-example"}}) {
            id name status rest_port use_tls endpoint_type endpoint_url db_host log_level
            ip_address { address }
            agent_groups { name operating_mode servers { name } }
          }
          netbox_dhcp_kea_stork_agent_group_list(
            filters: {stork_server: {name: {exact: "stork-example"}}}
          ) {
            id name agent_port prometheus_per_subnet_stats skip_tls_cert_verification
            stork_server { name }
            servers { name }
          }
        }
        """,
    )

    (server,) = data["netbox_dhcp_kea_stork_server_list"]
    assert server["endpoint_url"] == "https://192.0.2.80:8443"
    assert server["ip_address"] == {"address": "192.0.2.80/24"}
    assert server["agent_groups"] == [
        {"name": "agents-example", "operating_mode": "both", "servers": [{"name": "monitored"}]}
    ]
    (group,) = data["netbox_dhcp_kea_stork_agent_group_list"]
    assert group["stork_server"] == {"name": "stork-example"}
    assert group["servers"] == [{"name": "monitored"}]

    singles = _gql(
        gql_client,
        f"""
        {{
          netbox_dhcp_kea_stork_server(id: {server["id"]}) {{ name }}
          netbox_dhcp_kea_stork_agent_group(id: {group["id"]}) {{ name }}
        }}
        """,
    )
    assert singles["netbox_dhcp_kea_stork_server"] == {"name": "stork-example"}
    assert singles["netbox_dhcp_kea_stork_agent_group"] == {"name": "agents-example"}


def test_a_pool_gives_its_option_data(gql_client, estate, subnet_factory, prefix_factory):
    from ipam.models import IPRange
    from netaddr import IPNetwork

    from netbox_dhcp_kea_plugin.models import SubnetPool

    subnet = subnet_factory(server=estate, prefix=prefix_factory("10.98.0.0/24"))
    ip_range = IPRange.objects.create(start_address=IPNetwork("10.98.0.10/24"), end_address=IPNetwork("10.98.0.50/24"))
    pool = SubnetPool.objects.create(subnet=subnet, ip_range=ip_range)
    pool.option_data.add(OptionData.objects.get(distinctive_name="profile-desk"))

    data = _gql(gql_client, "{ netbox_dhcp_kea_subnet_pool_list { option_data { distinctive_name kea_space } } }")

    assert data["netbox_dhcp_kea_subnet_pool_list"] == [
        {"option_data": [{"distinctive_name": "profile-desk", "kea_space": "vendor-32473"}]}
    ]


def test_a_d2_daemon_gives_its_hook_groups_and_a_ddns_domain_its_ha_relationship(gql_client, ha_pair):
    relationship, _primary, _standby = ha_pair
    daemon = D2Daemon.objects.create(
        name="d2-example", ip_address=IPAddress.objects.create(address="192.0.2.53/24"), port=53001
    )
    group = HookGroup.objects.create(name="d2-hooks")
    group.d2_daemons.add(daemon)
    DDNSDomain.objects.create(zone=_make_zone("example.com"), ha_relationship=relationship)

    data = _gql(
        gql_client,
        """
        {
          netbox_dhcp_kea_d2_daemon_list { name hook_groups { name } }
          netbox_dhcp_kea_ddns_domain_list { scope ha_relationship_id ha_relationship { name mode } }
        }
        """,
    )

    assert data["netbox_dhcp_kea_d2_daemon_list"] == [{"name": "d2-example", "hook_groups": [{"name": "d2-hooks"}]}]
    assert data["netbox_dhcp_kea_ddns_domain_list"] == [
        {
            "scope": "ha_relationship",
            "ha_relationship_id": relationship.pk,
            "ha_relationship": {"name": "ha-pair", "mode": "hot-standby"},
        }
    ]


# --- Permissions and queries --------------------------------------------------------------------


def test_a_user_sees_only_the_types_they_may_view(estate):
    from core.models import ObjectType
    from users.models import ObjectPermission

    user = get_user_model().objects.create_user(username="servers-only", password="x")
    permission = ObjectPermission.objects.create(name="view servers", actions=["view"])
    permission.users.add(user)
    permission.object_types.add(ObjectType.objects.get_for_model(DHCPServer))
    client = Client()
    client.force_login(user)

    data = _gql(
        client,
        """
        {
          netbox_dhcp_kea_dhcp_server_list { name option_data { distinctive_name } hook_groups { name } }
          netbox_dhcp_kea_option_data_list { distinctive_name }
          netbox_dhcp_kea_hook_list { name }
          netbox_dhcp_kea_ha_relationship_list { name }
        }
        """,
    )

    assert one(data["netbox_dhcp_kea_dhcp_server_list"], name="ha-pair-primary") == {
        "name": "ha-pair-primary",
        "option_data": [],
        "hook_groups": [],
    }
    assert data["netbox_dhcp_kea_option_data_list"] == []
    assert data["netbox_dhcp_kea_hook_list"] == []
    assert data["netbox_dhcp_kea_ha_relationship_list"] == []


def queries_for(client, query):
    with CaptureQueriesContext(connection) as queries:
        _gql(client, query)
    return len(queries)


@pytest.mark.parametrize(
    ("root", "stored", "computed"),
    [
        ("netbox_dhcp_kea_option_data_list", "distinctive_name", "name code kea_space"),
        ("netbox_dhcp_kea_ha_relationship_list", "name", "effective_kea_version"),
        ("netbox_dhcp_kea_stork_server_list", "name", "endpoint_url"),
    ],
)
def test_a_computed_field_takes_no_query_of_its_own(gql_client, estate, stork, root, stored, computed):
    """Each says which columns and relations it reads, so they come with the rows."""
    assert queries_for(gql_client, f"{{ {root} {{ {computed} }} }}") == queries_for(
        gql_client, f"{{ {root} {{ {stored} }} }}"
    )


def test_more_options_take_no_more_queries(gql_client, estate):
    query = "{ netbox_dhcp_kea_option_data_list { name code kea_space } }"

    def count():
        with CaptureQueriesContext(connection) as queries:
            rows = _gql(gql_client, query)["netbox_dhcp_kea_option_data_list"]
        return len(rows), len(queries)

    rows_before, queries_before = count()
    space = VendorOptionSpace.objects.get(name="example-phones")
    for code in range(2, 8):
        definition = OptionDefinition.objects.create(
            name=f"extra-{code}", code=code, option_type="string", vendor_option_space=space
        )
        OptionData.objects.create(
            distinctive_name=f"extra-{code}",
            definition=definition,
            vendor_option_space=space,
            delivery_type="option43",
            data="x",
        )
    rows_after, queries_after = count()

    assert rows_after == rows_before + 6
    assert queries_after == queries_before
