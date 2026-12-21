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
