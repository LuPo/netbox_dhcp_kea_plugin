"""The ``library`` a hook renders: a bare file name unless its group names a directory.

Kea 3.0 and later look a bare file name up in their own hooks directory and
refuse a library anywhere else, so a group without a directory works on every
platform.
"""

import pytest

from netbox_dhcp_kea_plugin.models import join_library_path


def test_no_directory_gives_the_bare_file_name():
    assert join_library_path("", "libdhcp_lease_cmds.so") == "libdhcp_lease_cmds.so"


def test_a_directory_is_joined_with_one_slash():
    assert join_library_path("/usr/lib64/kea/hooks/", "libdhcp_ha.so") == "/usr/lib64/kea/hooks/libdhcp_ha.so"
    assert join_library_path("/usr/lib64/kea/hooks", "libdhcp_ha.so") == "/usr/lib64/kea/hooks/libdhcp_ha.so"


@pytest.mark.django_db
def test_a_new_group_renders_bare_file_names():
    from netbox_dhcp_kea_plugin.models import Hook, HookGroup

    group = HookGroup.objects.create(name="kea-own-directory")
    hook = Hook.objects.get(library_name="libdhcp_lease_cmds.so")
    group.hooks.add(hook)

    assert group.library_path == ""
    assert hook.to_kea_dict(group.library_path) == {"library": "libdhcp_lease_cmds.so"}
