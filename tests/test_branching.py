"""The plugin with NetBox Branching.

In a branch, NetBox Branching's router sends every read and write of a branchable
model to the branch's own connection, and a merge replays the branch's change log in
main.
"""

import ast
from pathlib import Path

import pytest

PACKAGE = Path(__file__).parent.parent / "netbox_dhcp_kea_plugin"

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


def test_without_netbox_branching_no_branch_is_active():
    from netbox_dhcp_kea_plugin import branching

    assert branching.active_branch() is None
