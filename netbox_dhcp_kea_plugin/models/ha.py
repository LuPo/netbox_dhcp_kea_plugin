"""High availability relationships between DHCP servers."""

from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models, router, transaction
from django.urls import reverse
from netbox.models import NetBoxModel

from .common import StoredSecretsMixin, credential_problems, secret_file_name_problem
from .ddns import TSIGKey
from .leases import adaptive_lease_supported
from .servers import (
    HA_TLS_UNSUPPORTED,
    PRIMARY_SETTINGS,
    DHCPServer,
    default_kea_version,
    kea_version_tuple,
    kea_version_validator,
)


def basic_auth_problems(user, password):
    """What HTTP basic auth forbids in the HA credential pair, keyed by field."""
    return credential_problems(user, password, "ha_basic_auth_user", "ha_basic_auth_password", "HA basic-auth")


class DHCPHARelationship(StoredSecretsMixin, NetBoxModel):
    """High Availability relationship between KEA DHCP servers.

    Defines the HA configuration including mode (hot-standby, load-balancing, passive-backup),
    timing parameters, and multi-threading settings.
    """

    secret_fields = ("ha_basic_auth_password",)

    HA_MODE_CHOICES = (
        ("hot-standby", "Hot Standby"),
        ("load-balancing", "Load Balancing"),
        ("passive-backup", "Passive Backup"),
    )

    name = models.CharField(
        max_length=100,
        unique=True,
        help_text="Name of the HA relationship (e.g., 'Primary DC HA')",
    )
    mode = models.CharField(
        max_length=20,
        choices=HA_MODE_CHOICES,
        default="hot-standby",
        help_text="HA mode: hot-standby (active/passive), load-balancing (active/active), or passive-backup",
    )
    kea_version = models.CharField(
        max_length=20,
        blank=True,
        default="",
        validators=[kea_version_validator],
        verbose_name="Kea version",
        help_text=(
            "Release train (3.0) or full version (3.2.1) the members run. Blank uses the plugin's default. "
            "A member with a version of its own runs that one, as it may during an upgrade."
        ),
    )

    # Timing parameters (in milliseconds)
    heartbeat_delay = models.PositiveIntegerField(
        default=10000, help_text="Heartbeat interval in milliseconds (default: 10000)"
    )
    max_response_delay = models.PositiveIntegerField(
        default=60000,
        help_text="Maximum time to wait for response in milliseconds (default: 60000)",
    )
    max_ack_delay = models.PositiveIntegerField(
        default=5000,
        help_text="Maximum acknowledgment delay in milliseconds (default: 5000)",
    )
    max_unacked_clients = models.PositiveIntegerField(
        default=5,
        help_text="Maximum number of unacknowledged clients before failover (default: 5)",
    )
    max_rejected_lease_updates = models.PositiveIntegerField(
        default=10,
        help_text="Maximum rejected lease updates before partner is considered unavailable (default: 10)",
    )

    # Multi-threading settings (HA+MT)
    enable_multi_threading = models.BooleanField(
        default=True,
        help_text="Enable multi-threading support for HA (requires KEA 2.3.2+)",
    )
    http_dedicated_listener = models.BooleanField(
        default=True, help_text="Use dedicated HTTP listener for HA communication"
    )
    # Kea 3.2 changed Kea's own default to true; rendered always, so a 3.0
    # server behaves the same before and after an upgrade.
    restrict_commands = models.BooleanField(
        default=True,
        verbose_name="Restrict commands",
        help_text=(
            "The HA listener accepts only the commands HA peers send each other (Kea 3.2's default). "
            "Send every other command to the control socket."
        ),
    )
    http_listener_threads = models.PositiveIntegerField(
        default=4, help_text="Number of HTTP listener threads (0 = auto)"
    )
    http_client_threads = models.PositiveIntegerField(default=4, help_text="Number of HTTP client threads (0 = auto)")

    # HTTP basic authentication on the HA channel. One shared secret for the whole
    # relationship: it is written onto every peer entry, including each member's own,
    # so every member requires it on its listener and presents it when dialing peers.
    ha_proxy_enabled = models.BooleanField(
        default=False,
        verbose_name="HA reverse proxy",
        help_text=(
            "Route HA traffic through a local reverse proxy (Envoy) on every member. KEA binds "
            "the loopback address and dials local egress ports; the proxy terminates inbound TLS "
            "and originates outbound TLS, so KEA itself never holds a certificate. This is all or "
            "nothing for the relationship — a cluster with it on some members and off others "
            "fails in both directions."
        ),
    )

    proxy_path_port = models.PositiveIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(1), MaxValueValidator(65535)],
        verbose_name="Shared proxy port",
        help_text=(
            "Public port on which each member's reverse proxy serves the control socket and the Stork "
            "exporter, each under a path (e.g. 443). Leave blank to publish each on its own port."
        ),
    )

    ha_basic_auth_user = models.CharField(
        max_length=100,
        blank=True,
        verbose_name="HA basic-auth user",
        help_text=(
            "Username shared by every member of this relationship: what each member's HA "
            "listener requires from incoming connections, and what it sends to its peers. "
            "Leave blank for an unauthenticated HA channel."
        ),
    )
    ha_basic_auth_password = models.CharField(
        max_length=100,
        blank=True,
        verbose_name="HA basic-auth password",
        help_text=(
            "Password shared by every member of this relationship, paired with the "
            "basic-auth user. Leave blank for an unauthenticated HA channel."
        ),
    )
    ha_basic_auth_password_backend = models.CharField(
        max_length=20,
        choices=(
            ("plaintext", "Plaintext (stored in NetBox DB)"),
            ("vault", "OpenBao / Vault (by reference)"),
        ),
        default="plaintext",
        verbose_name="HA basic-auth password backend",
        help_text=(
            "Where the password comes from. 'Vault' renders a reference the deployment substitutes, "
            "so the password never enters NetBox."
        ),
    )
    ha_basic_auth_password_ref = models.CharField(
        max_length=512,
        blank=True,
        verbose_name="HA basic-auth password reference",
        help_text="OpenBao reference, <path>#<field>, e.g. dhcp/site-a/ha-auth#password. Used with the vault backend.",
    )

    description = models.CharField(max_length=200, blank=True)
    d2_daemon = models.ForeignKey(
        "D2Daemon",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ha_relationships",
        help_text=(
            "D2 daemon of every member of this HA relationship. A server's own is not used while it is a member."
        ),
    )
    ddns_enable_updates = models.BooleanField(
        default=True,
        help_text="DDNS enable-updates value used by all peers in this HA relationship",
    )
    ddns_policy = models.ForeignKey(
        "DDNSPolicy",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ha_relationships",
        help_text=(
            "DDNS policy of every member of this HA relationship. A server's own is not used while it is a member."
        ),
    )

    class Meta:
        ordering = ("name",)
        verbose_name = "DHCP HA Relationship"
        verbose_name_plural = "DHCP HA Relationships"
        permissions = [
            ("view_secret_dhcpharelationship", "Can view the HA basic-auth password"),
        ]

    @property
    def password_by_reference(self):
        return self.ha_basic_auth_password_backend == "vault"

    @property
    def has_password(self):
        return bool(self.ha_basic_auth_password_ref if self.password_by_reference else self.ha_basic_auth_password)

    def _credential_problems(self):
        """Field → reason for the credential pair, whichever backend holds the password."""
        # Only a password NetBox holds can be checked for characters.
        password = "" if self.password_by_reference else self.ha_basic_auth_password
        errors = basic_auth_problems(self.ha_basic_auth_user, password)
        if self.password_by_reference and self.ha_basic_auth_password_ref:
            problem = TSIGKey.secret_ref_problem(self.ha_basic_auth_password_ref)
            if problem:
                errors["ha_basic_auth_password_ref"] = problem
        return errors

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("plugins:netbox_dhcp_kea_plugin:dhcpharelationship", args=[self.pk])

    @property
    def effective_kea_version(self):
        """The Kea version of the members that set none: this relationship's, or the plugin's default when blank."""
        return self.kea_version or default_kea_version()

    def _version_followers(self):
        """The members that run this relationship's Kea version, having none of their own."""
        return [server for server in self.servers.order_by("name") if not server.kea_version]

    def kea_version_note(self):
        """Which Kea version each member runs, while they differ as during an upgrade; empty otherwise."""
        versions = []
        for server in self.servers.order_by("name"):
            server.ha_relationship = self
            versions.append((server.name, server.effective_kea_version))
        if len({version for _name, version in versions}) < 2:
            return ""
        listed = ", ".join(f"{name} {version}" for name, version in versions)
        return f"Members run different Kea versions: {listed}. Each gets a configuration for the version it runs."

    def clean(self):
        """Validate the HA basic-auth pair.

        Both blank is valid — an unauthenticated HA channel is a legitimate
        configuration — but half a credential pair never is, and neither is a
        value HTTP basic auth forbids. Every problem is reported at once: a
        password pasted into the user field usually leaves the password field
        empty too, and "password required" alone would point the wrong way.
        """
        super().clean()
        self._secrets_follow_main_in_a_branch()

        errors = self._credential_problems()
        # The basic-auth password goes into a file named after the relationship
        problem = secret_file_name_problem(self, "HA relationship")
        if problem:
            errors["name"] = problem
        password_field = "ha_basic_auth_password_ref" if self.password_by_reference else "ha_basic_auth_password"

        # The two cases below cannot collide with the character checks: those
        # need the field set, these need it blank.
        if self.ha_basic_auth_user and not self.has_password:
            errors[password_field] = (
                "A password reference is required when an HA basic-auth user is set."
                if self.password_by_reference
                else "A password is required when an HA basic-auth user is set."
            )
        if self.has_password and not self.ha_basic_auth_user:
            errors["ha_basic_auth_user"] = "A user is required when an HA basic-auth password is set."
        # A plaintext password left behind by a switch to the vault backend would stay in the database.
        if self.password_by_reference and self.ha_basic_auth_password:
            errors["ha_basic_auth_password"] = (
                "Clear the stored password when the password comes from OpenBao, so NetBox no longer holds it."
            )

        # A member checks this when it is saved; a version raised here checks the members that follow it.
        if self.pk and not errors.get("kea_version") and kea_version_tuple(self.effective_kea_version) >= (3, 2):
            unauthenticated = sorted(
                server.name
                for server in self._version_followers()
                if server.ctrl_socket_http_enabled and not server.ctrl_socket_auth_user
            )
            if unauthenticated:
                errors["kea_version"] = (
                    f"Kea {self.effective_kea_version} refuses an HTTP control socket without authentication, "
                    f"which {', '.join(unauthenticated)} would have. Set a control socket user on each first."
                )

        if self.pk and not errors.get("kea_version"):
            problem = self._adaptive_lease_version_problem()
            if problem:
                errors["kea_version"] = problem

        # A member checks the proxy's needs only when it is saved, so turning the proxy on checks them all.
        # Once it is on, the detail page lists what a member lacks (configuration_errors), and the
        # relationship's other fields stay editable.
        if self.ha_proxy_enabled and self.pk and not self._proxy_was_enabled():
            problems = self._proxy_member_problems()
            if problems:
                errors["ha_proxy_enabled"] = problems

        # The members check the shared port when they are saved; set or changed here, it checks them all.
        if self.pk and self.ha_proxy_enabled and self.proxy_path_port:
            problems = self._shared_port_problems()
            if problems:
                errors["proxy_path_port"] = problems

        if errors:
            raise ValidationError(errors)

    def _adaptive_lease_version_problem(self):
        """A member checks its thresholds against its version when it is saved; a version changed here
        checks the members that follow it."""
        if adaptive_lease_supported(self.effective_kea_version):
            return None
        followers = self._version_followers()
        users = set()
        for server in followers:
            # The threshold in effect, which is the primary's
            source = server.settings_source
            if source.adaptive_lease_time_threshold is not None:
                users.add(f"server {source.name}")
            for subnet in server.get_effective_subnet_items():
                if subnet.adaptive_lease_time_threshold is not None:
                    users.add(f"subnet {subnet}")
        if not users:
            return None
        return (
            f"Kea {self.effective_kea_version} refuses adaptive lease times, which {', '.join(sorted(users))} "
            f"set, and {', '.join(server.name for server in followers)} would run it. Adaptive lease times "
            "need Kea 3.1.1 or later; clear the threshold first."
        )

    def _proxy_was_enabled(self):
        return type(self).objects.filter(pk=self.pk, ha_proxy_enabled=True).exists()

    def _proxy_member_problems(self):
        """What each member lacks to sit behind the HA reverse proxy, as '<server>: <reason>'."""
        return [
            f"{server.name}: {reason}"
            for server in self.servers.order_by("name")
            for reason in server.proxy_problems().values()
        ]

    def _shared_port_problems(self):
        """What stands in the way of the shared proxy port on each member, as '<server>: <reason>'."""
        problems = []
        for server in self.servers.select_related("stork_agent_group").order_by("name"):
            # With the relationship as it is being saved, not as it is stored
            server.ha_relationship = self
            problems.extend(f"{server.name}: {reason}" for reason in server.proxy_route_problems().values())
        return problems

    def configuration_errors(self):
        """Why this relationship cannot produce a working HA configuration.

        Returns a list of human-readable reasons, empty when the configuration
        is valid. The roles are mode-specific in KEA itself — a hot-standby pair
        is primary/standby, while secondary belongs to load-balancing — so the
        messages name the count found and, where the mistake is a role from the
        other mode, say so.

        The credential checks repeat what clean() enforces, because rows saved
        before clean() checked them are never re-validated. The detail page is
        where an operator would notice one. With the reverse proxy on, so does
        what each member lacks for it.
        """
        errors = list(self._credential_problems().values())

        roles = [server.ha_role for server in self.servers.all()]
        primary = roles.count("primary")
        secondary = roles.count("secondary")
        standby = roles.count("standby")

        if self.mode == "hot-standby":
            if primary != 1:
                errors.append(f"Hot standby needs exactly one primary server; found {primary}.")
            if standby != 1:
                reason = f"Hot standby needs exactly one standby server; found {standby}."
                if secondary:
                    reason += (
                        f" {secondary} member(s) are set to secondary, which is the load-balancing "
                        "role — use standby here, or switch the mode to load-balancing."
                    )
                errors.append(reason)

        elif self.mode == "load-balancing":
            if primary != 1:
                errors.append(f"Load balancing needs exactly one primary server; found {primary}.")
            if secondary != 1:
                reason = f"Load balancing needs exactly one secondary server; found {secondary}."
                if standby:
                    reason += (
                        f" {standby} member(s) are set to standby, which is the hot-standby role — "
                        "use secondary here, or switch the mode to hot standby."
                    )
                errors.append(reason)

        elif self.mode == "passive-backup" and primary < 1:
            errors.append("Passive backup needs at least one primary server; found none.")

        if self.ha_proxy_enabled:
            errors.extend(self._proxy_member_problems())
        else:
            # A member saved with HA TLS before it was refused
            errors.extend(
                f"{server.name}: {HA_TLS_UNSUPPORTED}" for server in self.servers.order_by("name") if server.ha_tls
            )

        return errors

    def is_valid_configuration(self):
        """Validate the HA relationship configuration.

        Validates:
        - hot-standby: requires one primary and one standby server
        - load-balancing: requires one primary and one secondary server
        - passive-backup: requires at least one primary

        Returns:
            bool: True if configuration is valid, False otherwise
        """
        return not self.configuration_errors()

    def to_kea_dict(self, this_server=None):
        """Generate KEA high-availability configuration.

        Args:
            this_server: The DHCPServer instance for which this config is being generated.
                        Used to set "this-server-name" in the configuration.

        Returns:
            dict: KEA high-availability hook library configuration
        """
        # Find this server's name
        this_server_name = None
        if this_server:
            this_server_name = this_server.name

        ha_config = {
            "this-server-name": this_server_name,
            "mode": self.mode,
            "heartbeat-delay": self.heartbeat_delay,
            "max-response-delay": self.max_response_delay,
            "max-ack-delay": self.max_ack_delay,
            "max-unacked-clients": self.max_unacked_clients,
            "max-rejected-lease-updates": self.max_rejected_lease_updates,
            "restrict-commands": self.restrict_commands,
        }

        # Add multi-threading config if enabled
        if self.enable_multi_threading:
            ha_config["multi-threading"] = {
                "enable-multi-threading": True,
                "http-dedicated-listener": self.http_dedicated_listener,
                "http-listener-threads": self.http_listener_threads,
                "http-client-threads": self.http_client_threads,
            }

        # Add peers configuration (all servers in this relationship)
        #
        # With a local reverse proxy in front of KEA, every URL in this list is a
        # loopback URL: this server's own entry is where its HA listener binds, and
        # each other entry is the local egress port the proxy forwards from. TLS is
        # then entirely the proxy's business — never emit trust-anchor/cert-file/
        # key-file here, because KEA speaks plain HTTP in both directions.
        proxied = bool(this_server and self.ha_proxy_enabled)

        password_file = None
        if self.has_password:
            from netbox_dhcp_kea_plugin.secret_files import ha_password_path

            password_file = ha_password_path(self)

        peers_config = []
        for server in self.servers.select_related("ip_address"):
            if proxied and server.pk == this_server.pk:
                url = f"http://127.0.0.1:{this_server.ha_port or 8080}/"
            elif proxied:
                url = f"http://127.0.0.1:{this_server.ha_egress_port(server)}/"
            else:
                url = server.ha_url

            peer_dict = {
                "name": server.name,
                "url": url,
                "role": server.ha_role,
                "auto-failover": server.ha_auto_failover,
            }
            # The relationship's shared credentials go on every entry, this server's
            # own included: that entry configures its listener, the others what it
            # presents when dialing. Anything less is authentication in one direction.
            # The password is a file the deployment writes, the same on every peer.
            if self.ha_basic_auth_user:
                peer_dict["basic-auth-user"] = self.ha_basic_auth_user
            if password_file:
                peer_dict["basic-auth-password-file"] = password_file
            peers_config.append(peer_dict)

        ha_config["peers"] = peers_config

        return ha_config

    def get_primary_server(self):
        """Get the primary server in this HA relationship.

        Returns:
            DHCPServer: The primary server, or None if not found.
        """
        # A list of servers asks this for each of them: no query where the members are loaded already
        if "servers" in getattr(self, "_prefetched_objects_cache", {}):
            return next((server for server in self.servers.all() if server.ha_role == "primary"), None)
        return self.servers.filter(ha_role="primary").first()

    def get_synced_subnet_count(self):
        """Get the number of subnets synced across this HA relationship.

        Returns:
            int: Number of subnets on the primary server.
        """
        primary = self.get_primary_server()
        if primary:
            return primary.subnet_items.count()
        return 0

    def get_synced_client_class_count(self):
        """Get the number of client classes synced across this HA relationship.

        Returns:
            int: Number of client classes on the primary server.
        """
        primary = self.get_primary_server()
        if primary:
            return primary.client_classes.count()
        return 0

    def get_synced_option_data_count(self):
        """Get the number of global option data synced across this HA relationship.

        Returns:
            int: Number of option data on the primary server.
        """
        primary = self.get_primary_server()
        if primary:
            return primary.option_data.count()
        return 0

    def migrate_configs_to_new_primary(self, new_primary_server):
        """Migrate all subnets, client classes, and options to a new primary server.

        Use this method when changing which server is the primary in an HA relationship.
        It transfers all DHCP configurations from the current primary to the new one.

        Args:
            new_primary_server: The DHCPServer that will become the new primary.

        Returns:
            dict: Summary of migrated items {'prefixes': int, 'client_classes': int, 'options': int}
        """
        current_primary = self.get_primary_server()
        if not current_primary or current_primary.pk == new_primary_server.pk:
            return {"prefixes": 0, "client_classes": 0, "options": 0}

        migrated = {"prefixes": 0, "client_classes": 0, "options": 0}

        # Migrate Subnets
        subnet_items = list(current_primary.subnet_items.all())
        for config in subnet_items:
            config.snapshot()
            config.server = new_primary_server
            config.save()
            migrated["prefixes"] += 1

        # Migrate client classes (ManyToMany - need to update the servers relation)
        client_classes = list(current_primary.client_classes.all())
        for cc in client_classes:
            cc.servers.remove(current_primary)
            cc.servers.add(new_primary_server)
            migrated["client_classes"] += 1

        # Migrate global option data (ManyToMany)
        options = list(current_primary.option_data.all())
        for opt in options:
            current_primary.option_data.remove(opt)
            new_primary_server.option_data.add(opt)
            migrated["options"] += 1

        return migrated

    def primary_candidates(self):
        """The members that can take over as primary: every member but the current primary.

        Empty when the relationship has no primary; there is nothing to hand over then,
        and a member is made primary by setting its role.
        """
        primary = self.get_primary_server()
        if primary is None:
            return self.servers.none()
        return self.servers.exclude(pk=primary.pk)

    def change_primary(self, new_primary):
        """Make ``new_primary`` the primary of this relationship, in one step.

        The current primary's subnets, client classes, global option data and boot
        fields move to the new one, and the two servers swap roles: the former primary takes the role
        the new primary had. Done as a whole or not at all, since a primary cannot give
        up its role while it holds anything, and nothing can be assigned to a
        non-primary member.

        The new primary also takes over what the primary sets for every member
        (PRIMARY_SETTINGS: lease handling, reservation modes, the DDNS queue size and
        user context), so the configurations stay as they were. The former primary keeps
        its values stored.

        Args:
            new_primary: The member DHCPServer that becomes the primary.

        Returns:
            dict: What moved, as from migrate_configs_to_new_primary(), and ``boot_fields``:
                whether the former primary had any.

        Raises:
            ValidationError: If the relationship has no primary, the server is not a
                member or already is the primary, or either server fails validation.
        """
        current_primary = self.get_primary_server()
        if current_primary is None:
            raise ValidationError(
                f"HA relationship '{self.name}' has no primary to change. Set a member's role to Primary instead."
            )
        if new_primary.ha_relationship_id != self.pk:
            raise ValidationError(f"Server '{new_primary.name}' is not a member of HA relationship '{self.name}'.")
        if new_primary.pk == current_primary.pk:
            raise ValidationError(f"Server '{new_primary.name}' already is the primary of '{self.name}'.")

        with transaction.atomic(using=router.db_for_write(DHCPServer)):
            migrated = self.migrate_configs_to_new_primary(new_primary)

            # Reload both: the caller's instances may be stale, and the role each takes depends on the other's
            former_primary = DHCPServer.objects.get(pk=current_primary.pk)
            promoted = DHCPServer.objects.get(pk=new_primary.pk)
            former_role = promoted.ha_role
            promoted.snapshot()

            # The boot fields too. The new primary takes them with its role below, as a
            # non-primary member can't hold them.
            migrated["boot_fields"] = former_primary.has_boot_fields
            if former_primary.has_boot_fields:
                former_primary.snapshot()
                former_primary.move_boot_fields_to(promoted)
                former_primary.full_clean()
                former_primary.save()

            # The new primary first, so the relationship is never without one in between.
            # The former primary holds nothing by now, which lets both changes through.
            # With the role it becomes the one that sets these for every member.
            for name in PRIMARY_SETTINGS:
                setattr(promoted, name, getattr(former_primary, name))
            promoted.ha_role = "primary"
            promoted.full_clean()
            promoted.save()

            former_primary.snapshot()
            former_primary.ha_role = former_role
            former_primary.full_clean()
            former_primary.save()

        return migrated
