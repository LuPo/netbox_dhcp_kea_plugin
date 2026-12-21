"""The plugin with NetBox Branching.

In a branch, NetBox Branching's router sends every read and write of a branchable
model to the branch's own connection, and a merge replays the branch's change log in
main.
"""

import ast
from pathlib import Path

import pytest
from django.apps import apps

PACKAGE = Path(__file__).parent.parent / "netbox_dhcp_kea_plugin"

# tests/netbox_configuration.py enables it unless NETBOX_BRANCHING=off
BRANCHING_ON = apps.is_installed("netbox_branching")
BRANCHING_OFF = "NetBox Branching is off (NETBOX_BRANCHING=off)"

# Run from the command line, on main: never in a branch
NEVER_IN_A_BRANCH = ("management", "demo_data", "migrations")


def _is_named(node, name):
    return (isinstance(node, ast.Attribute) and node.attr == name) or (isinstance(node, ast.Name) and node.id == name)


def _atomic_on_main(source):
    """The lines of ``source`` that open a transaction on main, whatever the branch.

    A transaction follows the branch only when it names the database the router
    gives, as in ``transaction.atomic(using=router.db_for_write(Model))``.
    """
    lines = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            # A bare @transaction.atomic decorator
            lines += [d.lineno for d in node.decorator_list if _is_named(d, "atomic")]
        if not (isinstance(node, ast.Call) and _is_named(node.func, "atomic")):
            continue
        using = [kw.value for kw in node.keywords if kw.arg == "using"] or node.args[:1]
        if not (using and isinstance(using[0], ast.Call) and _is_named(using[0].func, "db_for_write")):
            lines.append(node.lineno)
    return sorted(lines)


@pytest.mark.parametrize(
    "source, on_main",
    [
        ("with transaction.atomic():\n    pass\n", [1]),
        ("with atomic():\n    pass\n", [1]),
        ("@transaction.atomic\ndef f():\n    pass\n", [1]),
        ('with transaction.atomic(using="default"):\n    pass\n', [1]),
        ("with transaction.atomic(using=router.db_for_write(Prefix)):\n    pass\n", []),
        ("with transaction.atomic(router.db_for_write(Prefix)):\n    pass\n", []),
        ("@transaction.atomic(using=router.db_for_write(Prefix))\ndef f():\n    pass\n", []),
    ],
)
def test_the_source_check_finds_a_transaction_on_main(source, on_main):
    assert _atomic_on_main(source) == on_main


def test_every_transaction_follows_the_active_branch():
    """A bare transaction.atomic() opens main's connection. In a branch the writes
    go through the branch's connection, outside any transaction: select_for_update()
    fails, and a rollback undoes nothing.
    """
    found = []
    for path in sorted(PACKAGE.rglob("*.py")):
        relative = path.relative_to(PACKAGE)
        if relative.parts[0] in NEVER_IN_A_BRANCH:
            continue
        found += [f"{relative}:{line}" for line in _atomic_on_main(path.read_text())]
    assert found == []


# --- Stored secrets ---------------------------------------------------------------
#
# A merge rebuilds each object in main from the branch's change log, which holds a
# fingerprint in place of a stored secret. So a secret cannot be set, changed or
# cleared in a branch. A secret generated for a new object is generated again in main.

TSIG_SECRET = "c3RvcmVkLXRzaWctc2VjcmV0LWZvci10ZXN0cw=="
NEW_SECRET = "YW5vdGhlci1zZWNyZXQtZm9yLXRoZS10ZXN0cw=="
PASSWORD = "s3cret-stored-pass"
REFUSED = "cannot be set, changed or cleared in a branch"


@pytest.fixture
def in_a_branch(monkeypatch):
    """What NetBox Branching's active branch gives in a request made in a branch."""
    from netbox_dhcp_kea_plugin import branching

    monkeypatch.setattr(branching, "active_branch", lambda: "lab-changes")


@pytest.fixture
def tsig_key(db):
    from netbox_dhcp_kea_plugin.models import TSIGKey

    return TSIGKey.objects.create(
        name="ddns-key.example.com.", secret_backend="plaintext", secret_plaintext=TSIG_SECRET
    )


@pytest.fixture
def relationship(db):
    from netbox_dhcp_kea_plugin.models import DHCPHARelationship

    return DHCPHARelationship.objects.create(
        name="branch-pair", mode="hot-standby", ha_basic_auth_user="kea", ha_basic_auth_password=PASSWORD
    )


@pytest.fixture
def server(dhcp_server_factory):
    server = dhcp_server_factory(name="branch-server")
    server.ctrl_socket_type = "http"
    server.ctrl_socket_auth_user = "stork-agent"
    server.ctrl_socket_auth_password = PASSWORD
    server.save()
    return server


# (fixture, its secret field)
STORED = [
    ("tsig_key", "secret_plaintext"),
    ("relationship", "ha_basic_auth_password"),
    ("server", "ctrl_socket_auth_password"),
]


@pytest.fixture(params=STORED, ids=[row[0] for row in STORED])
def stored(request):
    name, field = request.param
    return request.getfixturevalue(name), field


def _refused_on(obj):
    from django.core.exceptions import ValidationError

    with pytest.raises(ValidationError) as caught:
        obj.full_clean()
    return {field for field, messages in caught.value.message_dict.items() if any(REFUSED in m for m in messages)}


class TestSecretsInABranch:
    @pytest.mark.parametrize("new_value", [NEW_SECRET, ""], ids=["changed", "cleared"])
    def test_changing_a_stored_secret_is_refused(self, stored, in_a_branch, new_value):
        obj, field = stored
        setattr(obj, field, new_value)

        assert _refused_on(obj) == {field}

    def test_another_change_keeps_the_secret(self, stored, in_a_branch):
        obj, field = stored
        secret = getattr(obj, field)
        obj.description = "changed in a branch"

        obj.full_clean()

        assert getattr(obj, field) == secret

    def test_outside_a_branch_the_secret_can_change(self, stored):
        obj, field = stored
        setattr(obj, field, NEW_SECRET)

        obj.full_clean()

    def test_a_new_key_with_a_pasted_secret_is_refused(self, in_a_branch):
        from netbox_dhcp_kea_plugin.models import TSIGKey

        key = TSIGKey(name="new-key.example.com.", secret_backend="plaintext", secret_plaintext=TSIG_SECRET)

        assert _refused_on(key) == {"secret_plaintext"}

    def test_a_new_key_left_empty_gets_a_generated_secret(self, in_a_branch):
        from netbox_dhcp_kea_plugin.models import TSIGKey

        key = TSIGKey(name="new-key.example.com.", secret_backend="plaintext")
        key.full_clean()

        assert key.secret_plaintext

    def test_a_new_key_in_openbao_is_fine(self, in_a_branch):
        from netbox_dhcp_kea_plugin.models import TSIGKey

        TSIGKey(name="new-key.example.com.", secret_backend="vault", secret_ref="dhcp/lab/tsig#key").full_clean()

    def test_a_new_relationship_with_a_stored_password_is_refused(self, in_a_branch):
        from netbox_dhcp_kea_plugin.models import DHCPHARelationship

        new = DHCPHARelationship(
            name="new-pair", mode="hot-standby", ha_basic_auth_user="kea", ha_basic_auth_password=PASSWORD
        )

        assert _refused_on(new) == {"ha_basic_auth_password"}

    def test_a_new_server_gets_a_generated_password(self, dhcp_server_factory, in_a_branch):
        server = dhcp_server_factory(name="new-in-branch")
        server.ctrl_socket_type = "http"
        server.ctrl_socket_auth_user = "stork-agent"
        server.ctrl_socket_auth_password = ""

        server.full_clean()

        assert server.ctrl_socket_auth_password

    def test_the_api_answers_400(self, tsig_key, in_a_branch):
        from django.contrib.auth import get_user_model
        from django.urls import reverse
        from rest_framework.test import APIClient

        user = get_user_model().objects.create_user(username="branch-editor", is_superuser=True)
        api = APIClient()
        api.force_authenticate(user=user)
        url = reverse("plugins-api:netbox_dhcp_kea_plugin-api:tsigkey-detail", args=[tsig_key.pk])

        resp = api.patch(url, {"secret_plaintext": NEW_SECRET}, format="json")

        assert resp.status_code == 400
        assert REFUSED in str(resp.data["secret_plaintext"])
        tsig_key.refresh_from_db()
        assert tsig_key.secret_plaintext == TSIG_SECRET

    def test_the_edit_form_with_the_dots_left_is_valid(self, tsig_key, in_a_branch):
        from netbox_dhcp_kea_plugin.forms import TSIGKeyForm
        from netbox_dhcp_kea_plugin.forms.common import STORED_SECRET_MASK

        form = TSIGKeyForm(
            instance=tsig_key,
            data={
                "name": tsig_key.name,
                "algorithm": tsig_key.algorithm,
                "secret_backend": "plaintext",
                "secret_plaintext": STORED_SECRET_MASK,
                "description": "changed in a branch",
            },
        )

        assert form.is_valid(), form.errors


def test_without_netbox_branching_it_is_never_imported(monkeypatch):
    """Most installations have no NetBox Branching: active_branch() must not need it."""
    import sys

    from netbox_dhcp_kea_plugin import branching

    installed = apps.is_installed
    monkeypatch.setattr(apps, "is_installed", lambda name: name != "netbox_branching" and installed(name))
    # Importing it now raises ImportError
    monkeypatch.setitem(sys.modules, "netbox_branching.contextvars", None)

    assert branching.active_branch() is None


@pytest.mark.skipif(not BRANCHING_ON, reason=BRANCHING_OFF)
def test_with_netbox_branching_the_active_branch_is_found():
    from netbox_branching.models import Branch
    from netbox_branching.utilities import activate_branch

    from netbox_dhcp_kea_plugin import branching

    branch = Branch(name="lab-changes")

    assert branching.active_branch() is None
    with activate_branch(branch):
        assert branching.active_branch() is branch


def test_only_one_module_imports_netbox_branching():
    """The plugin runs without NetBox Branching. Only branching.py imports it,
    inside a function, once it has checked that it is installed.
    """
    found = []
    for path in sorted(PACKAGE.rglob("*.py")):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            else:
                continue
            if any(name.split(".")[0] == "netbox_branching" for name in names):
                where = "module level" if node in tree.body else "in a function"
                found.append(f"{path.relative_to(PACKAGE)}: {where}")

    assert found == ["branching.py: in a function"]


# --- A real branch ---------------------------------------------------------------
#
# Provisioning copies main's tables into the branch's schema over other
# connections, so these tests commit their data: transaction=True. Each one ends
# by emptying the database, and serialized_rollback brings back what the
# migrations made, such as the standard option definitions.

if BRANCHING_ON:
    REAL_BRANCH = pytest.mark.django_db(transaction=True, serialized_rollback=True)
else:
    # Not transactional either, so nothing is serialized or emptied for them
    REAL_BRANCH = pytest.mark.skip(reason=BRANCHING_OFF)


@pytest.fixture
def make_branch(admin_user):
    """A function that makes a branch of main as it is now, ready for use."""
    from netbox_branching.models import Branch

    made = []

    def make(name="lab-changes"):
        branch = Branch(name=name)
        branch.save(provision=False)
        branch.provision(admin_user)
        branch.refresh_from_db()
        made.append(branch)
        return branch

    yield make
    for branch in made:
        branch.deprovision()


def _in_a_request(user, branch=None):
    """NetBox logs a change only while it handles a request; in ``branch`` if given."""
    import uuid
    from contextlib import ExitStack

    from django.test import RequestFactory
    from netbox.context_managers import event_tracking
    from netbox_branching.utilities import activate_branch

    request = RequestFactory().post("/")
    request.id = uuid.uuid4()
    request.user = user
    stack = ExitStack()
    stack.enter_context(activate_branch(branch))
    stack.enter_context(event_tracking(request))
    return stack


def _provision_subnet(dhcp_server_factory, prefix):
    """A subnet in which every free address can be reserved; .1 is the gateway."""
    from ipam.models import Prefix

    from netbox_dhcp_kea_plugin.models import Subnet

    return Subnet.objects.create(
        prefix=Prefix.objects.create(prefix=prefix),
        server=dhcp_server_factory(),
        routers_option_offset=1,
        reservations_out_of_pool=False,
    )


def _grant(user, model, *actions, constraints=None):
    from core.models import ObjectType
    from users.models import ObjectPermission

    permission = ObjectPermission.objects.create(
        name=f"{user.username}-{model.__name__}-{'-'.join(actions)}", actions=list(actions), constraints=constraints
    )
    permission.users.add(user)
    permission.object_types.add(ObjectType.objects.get_for_model(model))


def _in_branch(branch, model, pk):
    from netbox_branching.utilities import activate_branch

    with activate_branch(branch):
        return model.objects.get(pk=pk)


@REAL_BRANCH
class TestARealBranch:
    def test_a_key_made_in_a_branch_gets_a_secret_in_main(self, make_branch, admin_user):
        from netbox_dhcp_kea_plugin.models import TSIGKey

        branch = make_branch()
        with _in_a_request(admin_user, branch):
            key = TSIGKey(name="lab-key.example.com.", secret_backend="plaintext")
            key.full_clean()
            key.save()

        branch.merge(admin_user)

        assert TSIGKey.objects.get(pk=key.pk).secret_plaintext

    def test_a_pasted_secret_is_refused_over_the_api(self, make_branch, api_client):
        from django.urls import reverse

        branch = make_branch()

        resp = api_client.post(
            reverse("plugins-api:netbox_dhcp_kea_plugin-api:tsigkey-list"),
            {"name": "lab-key.example.com.", "secret_backend": "plaintext", "secret_plaintext": TSIG_SECRET},
            format="json",
            HTTP_X_NETBOX_BRANCH=branch.schema_id,
        )

        assert resp.status_code == 400, resp.data
        assert REFUSED in str(resp.data["secret_plaintext"])

    def test_a_relationship_with_a_password_made_in_main_syncs(self, make_branch, admin_user):
        """A sync replays main's change log, which holds no secret either."""
        from netbox_dhcp_kea_plugin.models import DHCPHARelationship

        branch = make_branch()
        with _in_a_request(admin_user):
            pair = DHCPHARelationship.objects.create(
                name="new-pair", mode="hot-standby", ha_basic_auth_user="kea", ha_basic_auth_password=PASSWORD
            )

        branch.sync(admin_user)

        assert _in_branch(branch, DHCPHARelationship, pair.pk).ha_basic_auth_password == PASSWORD

    def test_a_password_moved_to_openbao_in_main_syncs(self, make_branch, admin_user, relationship):
        from netbox_dhcp_kea_plugin.models import DHCPHARelationship

        branch = make_branch()
        with _in_a_request(admin_user):
            relationship.snapshot()
            relationship.ha_basic_auth_password_backend = "vault"
            relationship.ha_basic_auth_password_ref = "dhcp/lab/ha#password"
            relationship.ha_basic_auth_password = ""
            relationship.full_clean()
            relationship.save()

        branch.sync(admin_user)

        synced = _in_branch(branch, DHCPHARelationship, relationship.pk)
        assert synced.ha_basic_auth_password_ref == "dhcp/lab/ha#password"
        assert synced.ha_basic_auth_password == ""

    def test_a_secret_changed_in_main_reaches_the_branch(self, make_branch, admin_user):
        from netbox_dhcp_kea_plugin.models import TSIGKey

        key = TSIGKey.objects.create(
            name="lab-key.example.com.", secret_backend="plaintext", secret_plaintext=TSIG_SECRET
        )
        branch = make_branch()
        with _in_a_request(admin_user):
            key.snapshot()
            key.secret_plaintext = NEW_SECRET
            key.save()

        branch.sync(admin_user)

        assert _in_branch(branch, TSIGKey, key.pk).secret_plaintext == NEW_SECRET

    def test_provisioning_a_reservation_works_in_a_branch(self, make_branch, api_client, dhcp_server_factory):
        from django.urls import reverse

        from netbox_dhcp_kea_plugin.models import StaticReservation

        subnet = _provision_subnet(dhcp_server_factory, "10.30.0.0/24")
        branch = make_branch()

        resp = api_client.post(
            reverse("plugins-api:netbox_dhcp_kea_plugin-api:staticreservation-provision"),
            {"subnet": subnet.pk, "mac_address": "AA:BB:CC:00:00:01"},
            format="json",
            HTTP_X_NETBOX_BRANCH=branch.schema_id,
        )

        assert resp.status_code == 201, resp.data
        assert not StaticReservation.objects.filter(pk=resp.data["id"]).exists()
        assert _in_branch(branch, StaticReservation, resp.data["id"]).ip_address.address.ip.format() == "10.30.0.2"

    def test_a_reservation_is_allocated_in_a_branch(self, make_branch, admin_user, dhcp_server_factory):
        """Called on its own, outside the endpoint's transaction: the prefix lock needs one."""
        from netbox_dhcp_kea_plugin.models import StaticReservation

        subnet = _provision_subnet(dhcp_server_factory, "10.30.0.0/24")
        branch = make_branch()
        with _in_a_request(admin_user, branch):
            reservation, created = subnet.allocate_reservation("AA:BB:CC:00:00:01")

        assert created
        assert not StaticReservation.objects.filter(pk=reservation.pk).exists()
        assert _in_branch(branch, StaticReservation, reservation.pk).subnet_id == subnet.pk

    def test_a_refused_provisioning_leaves_nothing_in_the_branch(self, make_branch, dhcp_server_factory):
        """The add permission covers another subnet only: what was created is rolled back."""
        from dcim.models import MACAddress
        from django.contrib.auth import get_user_model
        from django.urls import reverse
        from ipam.models import IPAddress
        from netbox_branching.utilities import activate_branch
        from rest_framework.test import APIClient

        from netbox_dhcp_kea_plugin.models import StaticReservation, Subnet

        subnet = _provision_subnet(dhcp_server_factory, "10.30.0.0/24")
        other = _provision_subnet(dhcp_server_factory, "10.31.0.0/24")
        user = get_user_model().objects.create_user(username="provisioner")
        _grant(user, StaticReservation, "view")
        _grant(user, StaticReservation, "add", constraints={"subnet_id": other.pk})
        _grant(user, IPAddress, "add")
        _grant(user, MACAddress, "add")
        _grant(user, Subnet, "view")
        branch = make_branch()
        api = APIClient()
        api.force_authenticate(user=user)

        def created():
            with activate_branch(branch):
                return StaticReservation.objects.count(), IPAddress.objects.count(), MACAddress.objects.count()

        before = created()

        resp = api.post(
            reverse("plugins-api:netbox_dhcp_kea_plugin-api:staticreservation-provision"),
            {"subnet": subnet.pk, "mac_address": "AA:BB:CC:00:00:01"},
            format="json",
            HTTP_X_NETBOX_BRANCH=branch.schema_id,
        )

        assert resp.status_code == 403, resp.data
        assert created() == before

    def test_a_server_made_in_a_branch_keeps_its_service(self, make_branch, admin_user, service_template):
        from ipam.models import IPAddress
        from virtualization.models import Cluster, ClusterType, VirtualMachine, VMInterface

        from netbox_dhcp_kea_plugin.models import DHCPServer

        cluster = Cluster.objects.create(name="lab", type=ClusterType.objects.create(name="lab", slug="lab"))
        vm = VirtualMachine.objects.create(name="dhcp-lab", cluster=cluster)
        ip = IPAddress.objects.create(
            address="10.50.0.10/24", assigned_object=VMInterface.objects.create(virtual_machine=vm, name="eth0")
        )
        branch = make_branch()
        with _in_a_request(admin_user, branch):
            server = DHCPServer.objects.create(name="dhcp-lab", ip_address=ip, service_template=service_template)

        branch.merge(admin_user)

        merged = DHCPServer.objects.get(pk=server.pk)
        assert merged.service_id == server.service_id
        assert merged.service.name == service_template.name
