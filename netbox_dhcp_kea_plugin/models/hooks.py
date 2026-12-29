"""Kea hook libraries and the groups that load them."""

import posixpath

from django.contrib.postgres.fields import ArrayField
from django.core.exceptions import ValidationError
from django.db import models
from django.urls import reverse
from django.utils.html import escape
from netbox.models import NetBoxModel
from utilities.exceptions import AbortRequest

from .common import validate_json_object


def join_library_path(directory, library_name):
    """The ``library`` Kea is given for a hook: the file name, or the file in ``directory``.

    Kea 3.0 and later look a bare file name up in their hooks directory, which
    ``kea-dhcp4 -W`` prints and ``KEA_HOOKS_PATH`` overrides, and refuse a library
    anywhere else. So a bare name works on every platform, while a directory has to
    be that one.
    """
    if not directory:
        return library_name
    return f"{directory.rstrip('/')}/{library_name.lstrip('/')}"


# Libraries Kea loads only with a ``parameters`` map in their entry, even an empty one, by
# the library's file name. Without it: "params must not be null", as kea-dhcp4 -T answers
# on Kea 3.0.5 and 3.2.1.
NEED_A_PARAMETERS_MAP = frozenset({"libdhcp_ddns_tuning.so", "libdhcp_ping_check.so"})


class Hook(NetBoxModel):
    """KEA Hook Library configuration.

    Represents a single hook library that can be loaded by KEA processes.
    Standard hooks are pre-populated from KEA documentation; custom hooks
    can be created by users.
    """

    # Which KEA processes can load this hook. No Control Agent: Kea 3.0
    # deprecated it and 3.2 removed it, and the plugin never rendered one.
    PROCESS_CHOICES = (
        ("kea-dhcp4", "KEA DHCPv4"),
        ("kea-dhcp6", "KEA DHCPv6"),
        ("kea-dhcp-ddns", "KEA DHCP-DDNS"),
    )

    name = models.CharField(
        max_length=100,
        unique=True,
        help_text="Human-readable name for this hook library",
    )
    library_name = models.CharField(
        max_length=255,
        help_text="Library filename (e.g., libdhcp_lease_cmds.so) or full path for custom hooks",
    )
    description = models.TextField(
        blank=True,
        help_text="Description of what this hook library does",
    )
    is_standard = models.BooleanField(
        default=False,
        help_text="Whether this is a standard KEA hook library (pre-populated, read-only)",
    )
    allowed_processes = ArrayField(
        models.CharField(max_length=20, choices=PROCESS_CHOICES),
        default=list,
        help_text="KEA processes that can load this hook library",
    )
    parameters = models.JSONField(
        blank=True,
        null=True,
        validators=[validate_json_object],
        help_text="Hook library parameters as a JSON object (will be passed to KEA configuration)",
    )

    class Meta:
        ordering = ("name",)
        verbose_name = "Hook"
        verbose_name_plural = "Hooks"

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("plugins:netbox_dhcp_kea_plugin:hook", args=[self.pk])

    # What makes a standard hook standard. Only its parameters and tags can change.
    STANDARD_FIELDS = ("name", "library_name", "description", "allowed_processes", "is_standard")

    def clean(self):
        super().clean()
        if not self.allowed_processes:
            raise ValidationError({"allowed_processes": "At least one allowed process must be specified."})
        self._validate_standard_fields()

    def _validate_standard_fields(self):
        """Hold every write path (form, API, CSV import) to the edit form's rule.

        The plugin ships the standard hooks: their library and processes are what
        KEA has, and the HA rendering finds its hook by library name.
        """
        stored = None
        if self.pk:
            stored = Hook.objects.filter(pk=self.pk).values(*self.STANDARD_FIELDS).first()
        if stored is None or not stored["is_standard"]:
            if self.is_standard:
                raise ValidationError({"is_standard": "Only the hooks the plugin ships are standard."})
            return
        changed = [field for field in self.STANDARD_FIELDS if getattr(self, field) != stored[field]]
        if changed:
            raise ValidationError(
                dict.fromkeys(changed, "A standard hook keeps this value: only its parameters and tags can change.")
            )

    def delete(self, *args, **kwargs):
        # NetBox's delete views and API answer AbortRequest with the message, in a
        # transaction, so a bulk delete that includes a standard hook deletes nothing.
        if self.is_standard:
            raise AbortRequest(f"{escape(self.name)} is a standard hook and cannot be deleted.")
        return super().delete(*args, **kwargs)

    def get_library_path(self, base_path=""):
        """Construct the full library path.

        Args:
            base_path: Optional base path to prepend (from HookGroup.library_path)

        Returns:
            The full library path/filename for KEA configuration
        """
        return join_library_path(base_path, self.library_name)

    @property
    def library_file(self):
        """The library's file name: a custom hook may give a path."""
        return posixpath.basename(self.library_name)

    def to_kea_dict(self, base_path=""):
        """Generate the KEA hooks-libraries entry for this hook.

        Args:
            base_path: Optional base path to prepend (from HookGroup.library_path)

        Returns:
            Dictionary suitable for inclusion in KEA hooks-libraries array
        """
        result = {"library": self.get_library_path(base_path)}
        if self.parameters or self.library_file in NEED_A_PARAMETERS_MAP:
            result["parameters"] = self.parameters or {}
        return result


class HookGroup(NetBoxModel):
    """Group of KEA Hook Libraries.

    Hook groups allow organizing hooks together and associating them with
    DHCP servers. An empty library_path, the default, renders bare file names,
    which Kea looks up in its own hooks directory.
    """

    name = models.CharField(
        max_length=100,
        unique=True,
        help_text="Unique name for this hook group",
    )
    description = models.TextField(
        blank=True,
        help_text="Description of this hook group",
    )
    library_path = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text="Leave empty and Kea loads the libraries from its own hooks directory. "
        "A directory set here must be that one (kea-dhcp4 -W prints it) or the one in KEA_HOOKS_PATH; "
        "Kea refuses hook libraries anywhere else.",
    )
    hooks = models.ManyToManyField(
        Hook,
        blank=True,
        related_name="hook_groups",
        help_text="Hooks included in this group",
    )
    servers = models.ManyToManyField(
        "DHCPServer",
        blank=True,
        related_name="hook_groups",
        help_text="DHCP servers that use this hook group",
    )
    d2_daemons = models.ManyToManyField(
        "D2Daemon",
        blank=True,
        related_name="hook_groups",
        help_text="D2 daemons that load this group's kea-dhcp-ddns hooks (e.g. GSS-TSIG)",
    )

    class Meta:
        ordering = ("name",)
        verbose_name = "Hook Group"
        verbose_name_plural = "Hook Groups"

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("plugins:netbox_dhcp_kea_plugin:hookgroup", args=[self.pk])

    def get_hooks_for_process(self, process):
        """Get hooks that are valid for a specific KEA process.

        Args:
            process: Process identifier (e.g., 'kea-dhcp4', 'kea-dhcp6')

        Returns:
            QuerySet of Hook objects valid for the specified process
        """
        return self.hooks.filter(allowed_processes__contains=[process])

    def to_kea_hooks_libraries(self, process):
        """Generate KEA hooks-libraries array for a specific process.

        Args:
            process: Process identifier (e.g., 'kea-dhcp4', 'kea-dhcp6')

        Returns:
            List of dictionaries suitable for KEA hooks-libraries configuration
        """
        hooks = self.get_hooks_for_process(process)
        return [hook.to_kea_dict(self.library_path) for hook in hooks]
