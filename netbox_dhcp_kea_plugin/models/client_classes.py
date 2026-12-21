"""Client classes."""

from django.core.exceptions import ValidationError
from django.db import models
from django.urls import reverse
from netbox.models import NetBoxModel

from .common import MEMBER_REFERENCE, MaxBytesValidator, is_kea_builtin_class, name_changed, validate_user_context
from .options import OptionData, OptionDefinition, VendorOptionSpace


class ClientClass(NetBoxModel):
    """DHCP Client Classification (KEA client-classes)

    Client classes allow conditional assignment of options based on
    client characteristics using KEA's flexible test expressions.
    """

    name = models.CharField(max_length=100, unique=True)
    test_expression = models.TextField(
        blank=True,
        help_text="KEA test expression for client classification (e.g., \"option[60].text == 'MS-UC-Client'\"). Leave empty for unconditional classes that always match when evaluated.",
    )
    description = models.CharField(max_length=200, blank=True)
    servers = models.ManyToManyField(
        "DHCPServer",
        blank=True,
        related_name="client_classes",
        help_text="DHCP servers this client class applies to",
    )
    option_data = models.ManyToManyField(
        OptionData,
        blank=True,
        related_name="client_classes",
        help_text="Option data to send to clients matching this class",
    )

    valid_lifetime = models.PositiveIntegerField(
        null=True,
        blank=True,
        verbose_name="Valid lifetime",
        help_text=(
            "Lease lifetime for clients matching this class, overriding the subnet and global "
            "values. Requires KEA 1.9.5 or later. Leave blank to inherit."
        ),
    )
    # No renew or rebind timer: KEA refuses renew-timer and rebind-timer in a client class.
    template_test = models.BooleanField(
        default=False,
        verbose_name="Template class",
        help_text=(
            "Render the test expression as 'template-test' instead of 'test'. KEA evaluates "
            "the expression per packet and spawns a subclass named SPAWN_<class>_<value> for "
            "each distinct result — the way to get one class per client. Both names are "
            "associated with the packet, so a pool or subnet can restrict on this class "
            "(any client the expression yields a value for) or on a spawned name (one "
            "specific value)."
        ),
    )
    user_context = models.JSONField(
        null=True,
        blank=True,
        help_text=(
            'Arbitrary JSON object attached to the class as "user-context". Some hook '
            "libraries read it for configuration — libdhcp_limits.so takes its limits "
            'from here, e.g. {"limits": {"rate-limit": "10 packets per second"}}.'
        ),
    )
    only_in_additional_list = models.BooleanField(
        default=False,
        help_text="When enabled, this class is only evaluated when explicitly listed in a subnet's evaluate-additional-classes, not for every packet. The class is still defined in the server's global client-classes, but KEA won't auto-evaluate it.",
    )
    # Additional KEA client-class fields
    next_server = models.GenericIPAddressField(
        null=True,
        blank=True,
        protocol="IPv4",
        help_text="Next server IP for PXE boot (siaddr)",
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
    # No ddns_policy here: KEA's client-class grammar has no ddns-* keys and
    # refuses the whole configuration on one. Scope DDNS to a pool instead.

    class Meta:
        ordering = ("name",)
        verbose_name = "Client Class"
        verbose_name_plural = "Client Classes"

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("plugins:netbox_dhcp_kea_plugin:clientclass", args=[self.pk])

    def clean(self):
        super().clean()
        validate_user_context(self.user_context)

        problem = self._member_problem()
        if problem:
            raise ValidationError({"test_expression": problem})

        problem = self._flag_problem()
        if problem:
            raise ValidationError({"only_in_additional_list": problem})

        if self.template_test and not self.test_expression:
            raise ValidationError(
                {
                    "test_expression": (
                        "A template class needs a test expression: the expression is what "
                        "KEA evaluates to decide which subclass to spawn. An empty one would "
                        "match nothing."
                    )
                }
            )

    def _member_problem(self):
        """Why Kea would refuse the test's member() references, or None.

        Kea refuses a member() of a class it does not know: one of its own, or one
        the configuration defines before this one. Whether the class is on the same
        server is for the server to say. Checked only when the test is new or changes.
        """
        if not self.test_expression or not name_changed(self, "test_expression"):
            return None
        names = set(MEMBER_REFERENCE.findall(self.test_expression))
        if self.name in names:
            return f"The test uses member('{self.name}'), the class itself, which Kea refuses."
        wanted = sorted(name for name in names if not is_kea_builtin_class(name))
        existing = set(ClientClass.objects.filter(name__in=wanted).values_list("name", flat=True))
        missing = [name for name in wanted if name not in existing]
        if not missing:
            return None
        listed = ", ".join(f"member('{name}')" for name in missing)
        return (
            f"The test uses {listed}, but no client class has that name, nor does any of Kea's own classes. "
            "Kea refuses a test that uses a class it does not know."
        )

    # How many of the subnets and pools that list a class _flag_problem() names
    LISTED_IN_MESSAGE = 5

    def _flag_problem(self):
        """Why 'Only in additional list' can't be switched off, or None.

        Subnets and pools list a class in evaluate-additional-classes so that Kea
        evaluates it there only. Without the flag Kea evaluates it for every client
        on every subnet, and its option data goes to every client it matches: one
        subnet's value would reach all of them. Checked only when the flag is
        switched off, so a class saved without it before stays editable.
        """
        if self.only_in_additional_list or self.pk is None:
            return None
        if not name_changed(self, "only_in_additional_list"):
            return None

        subnets = self.subnet_evaluations.select_related("prefix").order_by("prefix__prefix")
        pools = self.pool_evaluations.select_related("subnet__prefix", "ip_range").order_by(
            "subnet__prefix__prefix", "ip_range__start_address"
        )
        total = subnets.count() + pools.count()
        if not total:
            return None

        shown = [str(subnet) for subnet in subnets[: self.LISTED_IN_MESSAGE]]
        shown += [str(pool) for pool in pools[: self.LISTED_IN_MESSAGE - len(shown)]]
        listed = ", ".join(shown)
        if total > len(shown):
            listed += f" and {total - len(shown)} more"
        return (
            f"This class is in Evaluate additional classes of {listed}. Without 'Only in additional list', "
            "Kea would evaluate it for every client on every subnet, and its option data would go to every "
            "client it matches. Remove it from there first."
        )

    # KEA's own option 43 definition encapsulates this space, so a class using it needs none.
    BUILTIN_OPTION43_SPACE = "vendor-encapsulated-options-space"

    def load_option_data(self):
        """Load the class's option data with what rendering reads from each, for the renders that follow.

        A server's render does the same for all its classes: see DHCPServer._config_sources().
        Options loaded another way are loaded again: without their definitions and IP
        sources, rendering would look each one up.
        """
        getattr(self, "_prefetched_objects_cache", {}).pop("option_data", None)
        models.prefetch_related_objects([self], models.Prefetch("option_data", queryset=OptionData.for_config()))

    def _loaded_option_data(self):
        """The class's option data when a render loaded it, else None.

        The methods below read it where they can: filtering or ordering through
        the manager asks the database again, for every class of a server.
        """
        return getattr(self, "_prefetched_objects_cache", {}).get("option_data")

    def _loaded_vendor_spaces(self, loaded, delivery_type):
        """The vendor option spaces of the loaded options of one delivery type, in the model's order."""
        spaces = {
            opt.vendor_option_space
            for opt in loaded
            if opt.delivery_type == delivery_type and opt.vendor_option_space_id is not None
        }
        return sorted(spaces, key=lambda space: (space.enterprise_id is None, space.enterprise_id or 0, space.name))

    def has_option43_data(self):
        """Check if this class has any option data with option43 delivery type"""
        loaded = self._loaded_option_data()
        if loaded is not None:
            return any(opt.delivery_type == "option43" for opt in loaded)
        return self.option_data.filter(delivery_type="option43").exists()

    def has_vivso_data(self):
        """Check if this class has any option data with vivso delivery type"""
        loaded = self._loaded_option_data()
        if loaded is not None:
            return any(opt.delivery_type == "vivso" for opt in loaded)
        return self.option_data.filter(delivery_type="vivso").exists()

    def get_option43_vendor_spaces(self):
        """Get unique vendor option spaces used by option43 delivery type options"""
        loaded = self._loaded_option_data()
        if loaded is not None:
            return self._loaded_vendor_spaces(loaded, "option43")
        return VendorOptionSpace.objects.filter(
            option_data_instances__client_classes=self,
            option_data_instances__delivery_type="option43",
        ).distinct()

    def get_vivso_vendor_spaces(self):
        """Get unique vendor option spaces used by vivso delivery type options"""
        loaded = self._loaded_option_data()
        if loaded is not None:
            return self._loaded_vendor_spaces(loaded, "vivso")
        return VendorOptionSpace.objects.filter(
            option_data_instances__client_classes=self,
            option_data_instances__delivery_type="vivso",
        ).distinct()

    def _sub_option_definitions(self, vendor_space, delivery_type):
        """The definitions in a vendor space that the class's options of one delivery type use."""
        loaded = self._loaded_option_data()
        if loaded is not None:
            definitions = {
                opt.definition
                for opt in loaded
                if opt.delivery_type == delivery_type
                and opt.definition_id is not None
                and opt.definition.vendor_option_space_id == vendor_space.pk
            }
            return sorted(definitions, key=lambda definition: (definition.code, definition.name))
        return OptionDefinition.objects.filter(
            option_data_instances__client_classes=self,
            option_data_instances__delivery_type=delivery_type,
            vendor_option_space=vendor_space,
        ).distinct()

    def get_option_definitions(self):
        """Get unique option definitions from this class's option data, sorted by code"""
        return OptionDefinition.objects.filter(option_data_instances__client_classes=self).distinct().order_by("code")

    def get_option_data_sorted(self):
        """Get option data sorted by code, and by ID where two have the same"""
        loaded = self._loaded_option_data()
        if loaded is not None:
            return sorted(loaded, key=lambda opt: (opt.code is None, opt.code or 0, opt.pk))
        return self.option_data.select_related("definition", "vendor_option_space").order_by("definition__code", "pk")

    def get_kea_option_defs(self, ascii_format=False):
        """
        Get the suboption definitions this class needs in the global Dhcp4.option-def.

        Returns list of option definition dicts when:
        - has_option43_data(): includes custom option definitions in the vendor space
        - has_vivso_data(): includes custom option definitions in vendor-{enterprise_id} space

        The option 43 definition itself is not here: it goes in the class, see
        get_kea_option43_def().

        Args:
            ascii_format: Not used here, but kept for consistency with get_kea_option_data

        Returns:
            List of option-def dictionaries, or empty list if none
        """
        option_defs = []

        # Add custom definitions when we have option43 data
        if self.has_option43_data():
            for vendor_space in self.get_option43_vendor_spaces():
                # Add custom option definitions in vendor space
                for opt_def in self._sub_option_definitions(vendor_space, "option43"):
                    option_defs.append({**opt_def.to_kea_dict(), "space": vendor_space.name})

        # Add custom option definitions for VIVSO delivery type in vendor-{enterprise_id} space
        if self.has_vivso_data():
            for vendor_space in self.get_vivso_vendor_spaces():
                if vendor_space.enterprise_id:
                    # Nothing else defines the sub-options in this space, so the whole
                    # definition goes: Kea needs array, record-types and encapsulate here too.
                    for opt_def in self._sub_option_definitions(vendor_space, "vivso"):
                        option_defs.append({**opt_def.to_kea_dict(), "space": vendor_space.vivso_space})

        return option_defs

    def get_kea_option43_def(self):
        """
        Get this class's own option 43 definition, or None when it needs none.

        KEA accepts an option-def inside a client class for option 43 only. Putting the
        definition there lets each class encapsulate its own vendor space; a global one
        could name a single space for the whole server.

        Returns:
            The option-def dictionary, or None when the class has no option 43 data or
            uses KEA's built-in space, which KEA's own definition already encapsulates.
        """
        if not self.has_option43_data():
            return None

        # One definition encapsulates one space; the form refuses a class with two.
        vendor_spaces = sorted(self.get_option43_vendor_spaces(), key=lambda space: space.name)
        if not vendor_spaces or vendor_spaces[0].name == self.BUILTIN_OPTION43_SPACE:
            return None

        return {
            "name": "vendor-encapsulated-options",
            "code": 43,
            "type": "empty",
            "encapsulate": vendor_spaces[0].name,
        }

    def get_kea_option_data(self, ascii_format=False):
        """
        Get option-data list for KEA configuration.

        Args:
            ascii_format: If True, show hex data decoded to ASCII, for the preview;
                         If False, the data Kea gets

        Returns:
            List of option-data dictionaries
        """
        option_data_list = []

        # Add vendor-encapsulated-options entry if we have option43 data
        if self.has_option43_data():
            option_data_list.append({"name": "vendor-encapsulated-options", "code": 43})

        # Add vivso-suboptions entry for each unique enterprise ID if we have vivso data
        if self.has_vivso_data():
            for vendor_space in self.get_vivso_vendor_spaces():
                if vendor_space.enterprise_id:
                    option_data_list.append(
                        {
                            "name": "vivso-suboptions",
                            "data": str(vendor_space.enterprise_id),
                        }
                    )

        # Add the rest of the option data
        for opt in self.get_option_data_sorted():
            opt_dict = {"name": opt.name, "space": opt.kea_space}

            if opt.code:
                opt_dict["code"] = opt.code

            # What Kea gets, as the server and subnets render it; the ASCII preview decodes hex data
            if ascii_format and not opt.csv_format:
                opt_dict["data"] = opt.ascii_data
            else:
                opt_dict["data"] = opt.kea_data()

            # Use the actual csv_format value from the database
            # Only include csv-format in output if it's False (KEA default is True)
            if not opt.csv_format:
                opt_dict["csv-format"] = False

            if opt.always_send:
                opt_dict["always-send"] = True

            option_data_list.append(opt_dict)

        return option_data_list

    def to_kea_dict(self, ascii_format=False):
        """
        Return a dictionary representation for KEA client-class configuration.

        Args:
            ascii_format: If True, show hex data decoded to ASCII, for the preview;
                         If False, the data Kea gets

        Returns:
            Dictionary suitable for KEA client-class configuration
        """
        result = {
            "name": self.name,
        }

        # Only include test if there's an expression (empty = unconditional class)
        if self.test_expression:
            result["template-test" if self.template_test else "test"] = self.test_expression

        if self.user_context:
            result["user-context"] = self.user_context

        if self.valid_lifetime is not None:
            result["valid-lifetime"] = self.valid_lifetime

        # Add only-in-additional-list flag if set
        if self.only_in_additional_list:
            result["only-in-additional-list"] = True

        # Only the option 43 definition goes here; KEA refuses any other option-def in a class.
        # Suboption definitions are added to the global Dhcp4.option-def by DHCPServer.to_kea_dict().
        option43_def = self.get_kea_option43_def()
        if option43_def:
            result["option-def"] = [option43_def]

        # Add option-data if any
        option_data = self.get_kea_option_data(ascii_format=ascii_format)
        if option_data:
            result["option-data"] = option_data

        # Add PXE boot fields if set
        if self.next_server:
            result["next-server"] = str(self.next_server)
        if self.server_hostname:
            result["server-hostname"] = self.server_hostname
        if self.boot_file_name:
            result["boot-file-name"] = self.boot_file_name

        return result

    def to_kea_json(self, ascii_format=False, indent=4):
        """
        Return a JSON string representation for KEA client-class configuration.

        Args:
            ascii_format: If True, use ascii_data and csv-format=true
            indent: JSON indentation level

        Returns:
            JSON string
        """
        import json

        return json.dumps(self.to_kea_dict(ascii_format=ascii_format), indent=indent)
