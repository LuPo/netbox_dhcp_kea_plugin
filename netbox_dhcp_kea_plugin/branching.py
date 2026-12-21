"""NetBox Branching, which the plugin works with but does not need."""


def active_branch():
    """The NetBox Branching branch the current request or job works in, or None.

    None as well when NetBox Branching is not installed. A merge runs on main,
    with no branch active; a sync runs in the branch it brings up to date.
    """
    from django.apps import apps

    if not apps.is_installed("netbox_branching"):
        return None
    from netbox_branching.contextvars import active_branch as branch

    return branch.get()
