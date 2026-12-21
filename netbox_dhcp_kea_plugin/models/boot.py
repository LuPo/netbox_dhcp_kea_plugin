"""The boot fields of a DHCPv4 packet's header: next server (siaddr), server hostname (sname) and file."""

from django.db import models
from ipam.models import IPAddress

from .common import MaxBytesValidator

BOOT_FIELDS = ("next_server_address", "next_server", "server_hostname", "boot_file_name")


class BootFieldsModel(models.Model):
    """Next server, server hostname and boot file name, which Kea takes on a client class and on a subnet.

    The next server is an address in IPAM, which the configuration follows when it
    changes there, or it is typed: one of them, not both.
    """

    next_server_address = models.ForeignKey(
        IPAddress,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        # IPAM's pages don't list the objects that use an address, so neither model needs a way back
        related_name="+",
        verbose_name="Next server (IPAM)",
        help_text=(
            "IPv4 address of the boot server in IPAM, sent as next server (siaddr). "
            "The configuration follows the address when it changes in IPAM."
        ),
    )
    next_server = models.GenericIPAddressField(
        null=True,
        blank=True,
        protocol="IPv4",
        help_text="Next server IP for PXE boot (siaddr), typed. Leave blank when it comes from IPAM.",
    )
    # A DHCP packet's sname and file fields hold 64 and 128 bytes, with a closing zero byte
    server_hostname = models.CharField(
        max_length=255,
        blank=True,
        validators=[MaxBytesValidator(63)],
        help_text="Server hostname for PXE boot (sname), at most 63 bytes",
    )
    boot_file_name = models.CharField(
        max_length=255,
        blank=True,
        validators=[MaxBytesValidator(127)],
        help_text="Boot file name for PXE boot (file), at most 127 bytes",
    )

    class Meta:
        abstract = True

    @property
    def has_boot_fields(self):
        """Whether any boot field is set."""
        return bool(self.next_server_address_id or self.next_server or self.server_hostname or self.boot_file_name)

    def move_boot_fields_to(self, other):
        """Give ``other`` these boot fields, and clear them here. Neither object is saved."""
        other.next_server_address_id = self.next_server_address_id
        other.next_server = self.next_server
        other.server_hostname = self.server_hostname
        other.boot_file_name = self.boot_file_name
        self.next_server_address = None
        self.next_server = None
        self.server_hostname = ""
        self.boot_file_name = ""

    @property
    def next_server_ip(self):
        """The next server Kea gets: the IPAM address without its mask, else the typed one, else None."""
        if self.next_server_address_id:
            return str(self.next_server_address.address.ip)
        if self.next_server:
            return str(self.next_server)
        return None

    def boot_problems(self):
        """Field → reason the boot fields can't be saved. The model's clean() raises them."""
        if not self.next_server_address_id:
            return {}
        if self.next_server:
            return {"next_server": "Set the next server from IPAM or type it, not both."}
        address = self.next_server_address
        if address.address.version != 4:
            return {"next_server_address": f"{address} is an IPv6 address. Next server (siaddr) takes an IPv4 address."}
        return {}

    def render_boot_keys(self, result):
        """Add next-server, server-hostname and boot-file-name to a Kea entry, each when it is set."""
        next_server = self.next_server_ip
        if next_server:
            result["next-server"] = next_server
        if self.server_hostname:
            result["server-hostname"] = self.server_hostname
        if self.boot_file_name:
            result["boot-file-name"] = self.boot_file_name
