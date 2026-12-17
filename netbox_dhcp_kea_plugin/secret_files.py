"""The files Kea reads its secrets from, and what goes in each.

The rendered configuration never carries a secret: a TSIG key names a
``secret-file``, an HA peer a ``basic-auth-password-file``, and an HTTP
control socket's ``authentication`` reads its user and password from files.
The deployment writes those files before it installs the configuration, from
the list the ``secret-files`` endpoints return.

Every file lives under the ``kea_secret_dir`` setting:

- ``tsig/<key name>``, the base64 TSIG secret;
- ``ha/<relationship>``, the HA basic-auth password, the same on every peer;
- ``control/<server>/user`` and ``control/<server>/password``, the HTTP
  control socket's credentials.

A file holds either a value NetBox stores, which only a user with the
matching ``view_secret_*`` permission may read, or a reference to OpenBao
for the deployment to resolve. The user name of a control socket is not a
secret: Kea 3.2 only refuses it written into the configuration.
"""

import posixpath
import re
from dataclasses import dataclass, field

from netbox.plugins.utils import get_plugin_config

KIND_TSIG = "tsig"
KIND_HA_PASSWORD = "ha-password"
KIND_CONTROL_USER = "control-user"
KIND_CONTROL_PASSWORD = "control-password"

# Names of the two files in a control socket's directory, as its clients name them
CONTROL_USER_FILE = "user"
CONTROL_PASSWORD_FILE = "password"

# What a file name keeps of an object's name; anything else becomes "-"
_UNSAFE_CHARACTERS = re.compile(r"[^A-Za-z0-9._-]+")


class SecretFileError(Exception):
    """The secret files of a configuration cannot be listed as they must be."""


def secret_dir_problem(value):
    """Why ``value`` can't be the kea_secret_dir setting, or None.

    The deployment removes every file under it that a list doesn't name, so it
    has to be exactly the directory every path starts with.
    """
    if not isinstance(value, str) or not value:
        return "it must be a non-empty string"
    if not value.startswith("/"):
        return "it must be an absolute path"
    if value == "/":
        return "it must not be the root directory"
    if posixpath.normpath(value) != value or value.startswith("//"):
        return f"it must be a normalised path, without '..', '.', '//' or a trailing '/' (e.g. {posixpath.normpath(value)})"
    return None


def secret_dir():
    """The directory every secret file lives under."""
    return get_plugin_config("netbox_dhcp_kea_plugin", "kea_secret_dir")


def file_name(name):
    """A file name for an object's name: safe characters only, never hidden or empty.

    A TSIG key's trailing dot goes, so ``key.example.com.`` gives
    ``key.example.com``. Anything outside letters, digits, ``.``, ``_`` and
    ``-`` becomes ``-``, and leading dots are dropped.
    """
    safe = _UNSAFE_CHARACTERS.sub("-", name.rstrip(".")).lstrip(".")
    if safe in ("", "-"):
        raise SecretFileError(f"'{name}' has no letters or digits, so it can't name a secret file.")
    return safe


def _path(*parts):
    """A path under the secret directory, refused unless it is strictly inside it."""
    base = secret_dir()
    path = posixpath.normpath(posixpath.join(base, *parts))
    if not path.startswith(base + "/") or ".." in path.split("/"):
        raise SecretFileError(f"Secret file path {path!r} is not inside {base!r}.")
    return path


def tsig_key_path(key):
    return _path("tsig", file_name(key.name))


def ha_password_path(relationship):
    return _path("ha", file_name(relationship.name))


def control_dir(server):
    """The ``directory`` of a server's HTTP control socket authentication."""
    return _path("control", file_name(server.name))


def control_user_path(server):
    return _path("control", file_name(server.name), CONTROL_USER_FILE)


def control_password_path(server):
    return _path("control", file_name(server.name), CONTROL_PASSWORD_FILE)


@dataclass(frozen=True)
class SecretFile:
    """One file the deployment writes.

    Exactly one of ``reference`` (OpenBao, for the deployment to resolve) and
    ``value`` (stored in NetBox) is set. ``permission`` is what reading the
    value takes; None when the content is not a secret.
    """

    path: str
    kind: str
    source: object = field(compare=False)
    reference: str | None = None
    value: str | None = field(default=None, repr=False)
    permission: str | None = None

    @property
    def by_reference(self):
        return self.reference is not None

    def as_dict(self):
        entry = {"path": self.path, "kind": self.kind}
        if self.by_reference:
            entry["reference"] = self.reference
        else:
            entry["value"] = self.value
        return entry


def tsig_key_file(key):
    from netbox_dhcp_kea_plugin.secret_backends import resolve_secret

    content = resolve_secret(key)
    if key.holds_secret:
        return SecretFile(
            tsig_key_path(key),
            KIND_TSIG,
            key,
            value=content,
            permission="netbox_dhcp_kea_plugin.view_secret_tsigkey",
        )
    return SecretFile(tsig_key_path(key), KIND_TSIG, key, reference=content)


def ha_password_file(relationship):
    from netbox_dhcp_kea_plugin.secret_backends import render_reference

    path = ha_password_path(relationship)
    if relationship.password_by_reference:
        return SecretFile(
            path, KIND_HA_PASSWORD, relationship, reference=render_reference(relationship.ha_basic_auth_password_ref)
        )
    return SecretFile(
        path,
        KIND_HA_PASSWORD,
        relationship,
        value=relationship.ha_basic_auth_password,
        permission="netbox_dhcp_kea_plugin.view_secret_dhcpharelationship",
    )


def control_socket_files(server):
    from netbox_dhcp_kea_plugin.secret_backends import render_reference

    user = SecretFile(control_user_path(server), KIND_CONTROL_USER, server, value=server.ctrl_socket_auth_user)
    path = control_password_path(server)
    if server.ctrl_socket_auth_password_by_reference:
        password = SecretFile(
            path, KIND_CONTROL_PASSWORD, server, reference=render_reference(server.ctrl_socket_auth_password_ref)
        )
    else:
        password = SecretFile(
            path,
            KIND_CONTROL_PASSWORD,
            server,
            value=server.ctrl_socket_auth_password,
            permission="netbox_dhcp_kea_plugin.view_secret_dhcpserver",
        )
    return [user, password]


def _checked(files):
    """The files, refused if two different secrets would share a path."""
    seen = {}
    unique = []
    for entry in files:
        other = seen.get(entry.path)
        if other is None:
            seen[entry.path] = entry
            unique.append(entry)
        elif (other.kind, other.source) != (entry.kind, entry.source):
            raise SecretFileError(
                f"'{other.source}' and '{entry.source}' would both be written to {entry.path}: rename one."
            )
    return unique


def files_for_d2(daemon, domains):
    """The TSIG key files a D2 configuration serving ``domains`` names."""
    return _checked([tsig_key_file(key) for key in daemon.tsig_keys(domains)])


def files_for_server(server, derived=None):
    """Every file this host's configurations name: Dhcp4's, and its local D2's.

    The same list the rendered configurations name, in the order they name
    them, no more and no fewer.
    """
    files = []
    if server.ctrl_socket_auth_rendered:
        files += control_socket_files(server)
    relationship = server.ha_relationship if server.ha_relationship_id else None
    if relationship is not None and relationship.has_password:
        files.append(ha_password_file(relationship))
    if get_plugin_config("netbox_dhcp_kea_plugin", "enable_ddns") and server.runs_local_d2():
        if derived is None:
            derived = server.derived_ddns()
        files += [tsig_key_file(key) for key in server.effective_d2_daemon.tsig_keys(derived.domain_list)]
    return _checked(files)


def missing_permissions(user, files):
    """The permissions ``user`` lacks to read the values among ``files``, sorted.

    Each is asked for the object the file comes from, so a permission limited
    to some objects does not open the secrets of the others.
    """
    return sorted(
        {entry.permission for entry in files if entry.permission and not user.has_perm(entry.permission, entry.source)}
    )


def response(files):
    """The body of a secret-files endpoint."""
    return {"directory": secret_dir(), "files": [entry.as_dict() for entry in files]}
