"""Subnets, their pools and static reservations."""

import dataclasses

from django.contrib.contenttypes.models import ContentType
from django.contrib.contenttypes.prefetch import GenericPrefetch
from django.core.exceptions import ValidationError
from django.db import models, router, transaction
from django.urls import reverse
from ipam.models import IPAddress, IPRange, Prefix
from netbox.models import NetBoxModel

from .boot import BootFieldsModel
from .client_classes import ClientClass
from .common import (
    ddns_enabled,
    validate_classes_assigned_to_server,
    validate_lease_timers,
    validate_restricting_class_not_additional,
    validate_user_context,
)
from .defaults import get_default_max_lifetime, get_default_reservations_only, get_default_valid_lifetime
from .leases import (
    ALLOCATOR_CHOICES,
    THRESHOLD_VALIDATORS,
    lifetime_problems,
    render_lease_keys,
    threshold_problem,
)
from .options import OptionData
from .problems import WARNING, ConfigProblem, describe, duplicate_mac_problem, one_per_mac
from .reservation_profiles import ProfileResolver
from .servers import DHCPServer


def prefetch_for_config(subnets):
    """Load what rendering these subnets reads, in a few queries for all of them.

    Without it each subnet looks up its prefix, options, classes, pools and
    static reservations one query at a time. ``subnets`` is a list, and its
    subnets keep what was loaded.
    """
    option_data = OptionData.for_config()
    classes = ClientClass.objects.prefetch_related(models.Prefetch("option_data", queryset=option_data))
    pools = SubnetPool.objects.select_related("ddns_policy").prefetch_related(
        models.Prefetch("option_data", queryset=option_data),
        models.Prefetch("client_class", queryset=classes),
        models.Prefetch("evaluate_additional_classes", queryset=classes),
    )
    reservations = StaticReservation.objects.select_related("ip_address", "mac_address")
    models.prefetch_related_objects(
        subnets,
        models.Prefetch("prefix", queryset=Prefix.objects.select_related("vrf")),
        "ddns_policy",
        "next_server_address",
        models.Prefetch("option_data", queryset=option_data),
        models.Prefetch("client_class", queryset=classes),
        models.Prefetch("evaluate_additional_classes", queryset=classes),
        models.Prefetch("subnet_pools", queryset=pools),
        models.Prefetch("static_reservations", queryset=reservations),
    )


def _reservation_hosts():
    """The prefetch that gives addresses what a derived reservation reads from each.

    An address's interface comes with its MAC address and its device or VM, and
    that host with its primary and out-of-band IPs, which is_primary_ip and
    is_oob_ip compare. Without it each address fetched them one query at a
    time, about ten queries per reservation.
    """
    from dcim.models import Interface
    from virtualization.models import VMInterface

    # Matched by primary key, so the interfaces' default ordering would only cost
    return GenericPrefetch(
        "assigned_object",
        [
            Interface.objects.order_by().select_related(
                "primary_mac_address", "device__primary_ip4", "device__primary_ip6", "device__oob_ip"
            ),
            VMInterface.objects.order_by().select_related(
                "primary_mac_address", "virtual_machine__primary_ip4", "virtual_machine__primary_ip6"
            ),
        ],
    )


def load_reservation_addresses(subnets):
    """Load the addresses these subnets derive reservations from, for a server's render.

    The addresses take a query per prefix. Their interfaces and hosts are then
    loaded for all the subnets together, not once per subnet.
    """
    loaded = [(subnet, list(subnet.prefix.get_child_ips())) for subnet in subnets if subnet.auto_reservations]
    models.prefetch_related_objects([ip for _, ips in loaded for ip in ips], _reservation_hosts())
    for subnet, ips in loaded:
        subnet._reservation_addresses = ips


def load_reservation_profiles(subnets):
    """Load what reservation profiles give these subnets' reservations, for a server's render.

    The profiles are matched against the hosts of all the subnets together, not
    once per subnet. Returns the resolver, which also knows the classes in use.
    """
    resolver = ProfileResolver.for_subnets(subnets)
    for subnet in subnets:
        subnet._reservation_profiles = resolver
    return resolver


def range_bounds(ip_range):
    """The first and the last address of a NetBox IP range, without their mask."""
    return str(ip_range.start_address).split("/")[0], str(ip_range.end_address).split("/")[0]


def range_text(ip_range):
    """An IP range as Kea writes a pool: ``first - last``."""
    return " - ".join(range_bounds(ip_range))


@dataclasses.dataclass
class PoolEntry:
    """One DHCP pool on a subnet.

    ``pool_range`` is the emitted "start - end" range. ``configured`` is True
    when an operator has attached a :class:`SubnetPool` config to the backing
    IP Range (then ``ip_range`` and ``subnet_pool`` are set); for computed
    pools (no IP Range defined) it is False and both are ``None``.
    """

    pool_range: str
    configured: bool
    ip_range: object = None
    subnet_pool: object = None


class Subnet(BootFieldsModel, NetBoxModel):
    """KEA subnet configuration linked to NetBox Prefixes"""

    prefix = models.OneToOneField(Prefix, on_delete=models.CASCADE, related_name="dhcp_config")
    server = models.ForeignKey(DHCPServer, on_delete=models.PROTECT, related_name="subnet_items")
    renew_timer = models.PositiveIntegerField(
        null=True,
        blank=True,
        verbose_name="Renew timer (T1)",
        help_text="Seconds before the client begins renewing (T1). KEA sends it as option 58, and only when it is below the rebind timer. Leave blank to send nothing and let the client pick its own T1.",
    )
    rebind_timer = models.PositiveIntegerField(
        null=True,
        blank=True,
        verbose_name="Rebind timer (T2)",
        help_text="Seconds before the client begins rebinding (T2). KEA sends it as option 59, and only when it is below the valid lifetime. Leave blank to send nothing.",
    )
    user_context = models.JSONField(
        null=True,
        blank=True,
        help_text=(
            'Arbitrary JSON object attached to the subnet as "user-context". Some hook '
            "libraries read it for configuration — libdhcp_limits.so takes per-subnet "
            'limits from here, e.g. {"limits": {"address-limit": 50}}.'
        ),
    )
    option_data = models.ManyToManyField(
        OptionData,
        blank=True,
        related_name="subnet_items",
        help_text="Option data for this subnet",
    )
    client_class = models.ForeignKey(
        ClientClass,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="subnet_restrictions",
        help_text="Client class that restricts which clients can use this subnet (KEA client-class)",
    )
    evaluate_additional_classes = models.ManyToManyField(
        ClientClass,
        blank=True,
        related_name="subnet_evaluations",
        help_text="Additional client classes to evaluate for clients in this subnet (KEA evaluate-additional-classes)",
    )
    valid_lifetime = models.PositiveIntegerField(
        default=get_default_valid_lifetime, help_text="Lease valid lifetime in seconds"
    )
    max_lifetime = models.PositiveIntegerField(
        default=get_default_max_lifetime, help_text="Maximum lease lifetime in seconds"
    )
    min_valid_lifetime = models.PositiveIntegerField(
        null=True,
        blank=True,
        verbose_name="Min valid lifetime",
        help_text=(
            "Lower bound for a client that asks for a shorter lease, and the lease a new client gets "
            "when adaptive lease times apply. Leave blank to inherit from server."
        ),
    )
    allocator = models.CharField(
        max_length=20,
        blank=True,
        choices=ALLOCATOR_CHOICES,
        verbose_name="Allocator",
        help_text="How KEA picks a free address. Adaptive lease times need flq. Leave blank to inherit from server.",
    )
    adaptive_lease_time_threshold = models.DecimalField(
        max_digits=3,
        decimal_places=2,
        null=True,
        blank=True,
        validators=THRESHOLD_VALIDATORS,
        verbose_name="Adaptive lease time threshold",
        help_text=(
            "Share of the pool addresses in use, above 0 up to 1, above which new clients get the min valid "
            "lifetime. Needs KEA 3.1.1 or later and the flq allocator. Leave blank to inherit from server."
        ),
    )
    routers_option_offset = models.PositiveIntegerField(
        default=1,
        help_text="Offset from network address for router IP (e.g., 1 for .1, 254 for .254 in a /24). Set to 0 to disable routers option.",
    )

    # KEA reservation mode flags (per-subnet overrides, None = inherit from server)
    reservations_global = models.BooleanField(
        null=True,
        blank=True,
        default=None,
        verbose_name="Reservations Global",
        help_text="Look for host reservations in the global scope. Leave blank to inherit from server.",
    )
    reservations_in_subnet = models.BooleanField(
        null=True,
        blank=True,
        default=None,
        verbose_name="Reservations In-Subnet",
        help_text="Look for host reservations within this subnet. Leave blank to inherit from server.",
    )
    reservations_out_of_pool = models.BooleanField(
        null=True,
        blank=True,
        default=None,
        verbose_name="Reservations Out-of-Pool",
        help_text="Exclude reserved addresses from dynamic pool allocation. Leave blank to inherit from server.",
    )
    reservations_only = models.BooleanField(
        default=get_default_reservations_only,
        verbose_name="Reservations Only",
        help_text="Disable dynamic pool allocation — only reserved hosts will receive an IP from this subnet",
    )
    auto_reservations = models.BooleanField(
        default=True,
        verbose_name="Auto Reservations",
        help_text=(
            "Derive host reservations from device/VM primary and OOB IPs in this subnet's prefix. "
            "Disable to emit only the subnet's explicit Static Reservations."
        ),
    )
    ddns_policy = models.ForeignKey(
        "DDNSPolicy",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="subnets",
        help_text="Subnet-level DDNS policy overrides (ddns-* tunables)",
    )

    class Meta:
        ordering = ("prefix",)
        verbose_name = "Subnet"
        verbose_name_plural = "Subnets"

    def __str__(self):
        return str(self.prefix)

    def get_absolute_url(self):
        return reverse("plugins:netbox_dhcp_kea_plugin:subnet", args=[self.pk])

    PREFIX_TAKEN_MESSAGE = (
        "{prefix} is already a DHCP subnet on {server} (subnet ID {pk}). A prefix can belong to one DHCP "
        "subnet only. Edit that subnet to move it to another server, or delete it first."
    )

    def subnet_holding_prefix(self, prefix):
        """The other Subnet already serving ``prefix``, or None."""
        return Subnet.objects.filter(prefix=prefix).exclude(pk=self.pk).select_related("server").first()

    def unique_error_message(self, model_class, unique_check):
        """Name the server holding the prefix instead of Django's generic message.

        Reached through the REST API and CSV import. The edit form checks first
        in SubnetForm.clean_prefix() and links the existing subnet.
        """
        if model_class is Subnet and tuple(unique_check) == ("prefix",) and self.prefix_id:
            existing = self.subnet_holding_prefix(self.prefix_id)
            if existing is not None:
                return ValidationError(
                    self.PREFIX_TAKEN_MESSAGE.format(
                        prefix=existing.prefix,
                        server=existing.server.name if existing.server_id else "no server",
                        pk=existing.pk,
                    ),
                    code="unique",
                )
        return super().unique_error_message(model_class, unique_check)

    def get_effective_reservation_flag(self, field_name):
        """Return the effective value of a reservation flag.

        If the subnet has an explicit value (True/False), return it.
        If None, inherit from the parent DHCPServer.
        """
        value = getattr(self, field_name)
        if value is not None:
            return value
        return getattr(self.server, field_name)

    @property
    def effective_reservations_global(self):
        return self.get_effective_reservation_flag("reservations_global")

    @property
    def effective_reservations_in_subnet(self):
        return self.get_effective_reservation_flag("reservations_in_subnet")

    @property
    def effective_reservations_out_of_pool(self):
        return self.get_effective_reservation_flag("reservations_out_of_pool")

    def get_relay_config(self):
        """Return the DHCP relay config for this subnet's server, or None.

        Shape: ``{"server": {"name"}, "relay_targets": [ip, ...]}``.
        Single source of truth for the REST serializer extension, the
        ``relay-config`` API actions, and any future consumers.
        """
        server = self.server
        if server is None:
            return None
        return {
            "server": {
                "name": server.name,
            },
            "relay_targets": server.relay_targets,
        }

    def rendering_servers(self):
        """The servers whose configuration has this subnet: its server, or every member of its HA relationship."""
        server = self.server if self.server_id else None
        if server is None:
            return []
        if server.ha_relationship_id:
            return list(server.ha_relationship.servers.all())
        return [server]

    def lease_problems(self):
        """What KEA would refuse or ignore in the lifetimes and adaptive lease times, keyed by field.

        Blank, the min valid lifetime and the allocator are those in effect on each
        server that serves the subnet, which in an HA relationship are the primary's.
        The threshold needs each server's own Kea version.
        """
        errors = lifetime_problems(self.min_valid_lifetime, self.valid_lifetime, self.max_lifetime)
        for server in self.rendering_servers():
            source = server.settings_source
            if (
                self.min_valid_lifetime is None
                and source.min_valid_lifetime is not None
                and source.min_valid_lifetime > self.valid_lifetime
            ):
                errors.setdefault(
                    "valid_lifetime",
                    f"Valid lifetime ({self.valid_lifetime}) is below the min valid lifetime of server "
                    f"{source} ({source.min_valid_lifetime}), which the subnet takes as it sets none of its own.",
                )
            problem = threshold_problem(
                self.adaptive_lease_time_threshold,
                self.allocator or source.allocator,
                server.effective_kea_version,
            )
            if problem:
                errors.setdefault("adaptive_lease_time_threshold", f"Server {server}: {problem[1]}")
        return errors

    def clean(self):
        super().clean()
        validate_user_context(self.user_context)
        validate_lease_timers(self.renew_timer, self.rebind_timer, self.valid_lifetime)

        lease_problems = self.lease_problems()
        if lease_problems:
            raise ValidationError(lease_problems)

        boot_problems = self.boot_problems()
        if boot_problems:
            raise ValidationError(boot_problems)

        # Validate routers_option_offset is within prefix range
        if self.routers_option_offset and self.prefix_id:  # type: ignore[attr-defined]
            import netaddr

            prefix = self.prefix.prefix
            if isinstance(prefix, str):
                prefix = netaddr.IPNetwork(prefix)
            max_offset = prefix.size - 2  # Exclude network and broadcast
            if self.routers_option_offset > max_offset:
                raise ValidationError(
                    {"routers_option_offset": f"Offset must be between 0 and {max_offset} for this prefix."}
                )

        # Validate that a restricting client_class with only_in_additional_list=True
        # is not used at subnet level. KEA evaluates client-class restrictions AFTER
        # global class evaluation. Classes with only-in-additional-list are skipped
        # during global evaluation and there is no higher scope that could list them
        # in evaluate-additional-classes, so no client would ever match — making the
        # subnet permanently unreachable.
        if self.client_class_id:  # type: ignore[attr-defined]
            # Need to fetch the related object if not already loaded
            cc = self.client_class
            if cc and cc.only_in_additional_list:
                raise ValidationError(
                    {
                        "client_class": f"Client class '{cc.name}' has 'only in additional list' enabled. "
                        "It will not be evaluated globally by KEA, and there is no higher scope that can "
                        "trigger its evaluation via evaluate-additional-classes. No client will ever match "
                        "this class, making the subnet permanently unreachable. Either disable "
                        "'only in additional list' on the class, or use a different restricting class."
                    }
                )

        validate_restricting_class_not_additional(self)
        validate_classes_assigned_to_server(self, self.server if self.server_id else None)

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def get_router_ip(self):
        """Calculate the router IP address based on routers_option_offset.

        Returns:
            str: The router IP address, or None if routers_option_offset is 0.
        """
        if not self.routers_option_offset:
            return None

        prefix = self.prefix.prefix
        if isinstance(prefix, str):
            # Same guard clean() already applies: the field only comes back as an
            # IPNetwork once it has round-tripped through the database, and this
            # is reachable from to_kea_dict() before that happens.
            import netaddr

            prefix = netaddr.IPNetwork(prefix)
        return str(prefix.network + self.routers_option_offset)

    def pool_ip_ranges(self):
        """The prefix's IP ranges that are this subnet's pools: its child ranges not marked utilized.

        The methods that compute from them take the list as ``ip_ranges``, so a
        caller that needs several of them reads the ranges once.
        """
        return list(self.prefix.get_child_ranges().filter(mark_utilized=False))

    def pool_address_set(self, ip_ranges=None):
        """The addresses inside this subnet's IP range pools, as a ``netaddr.IPSet``.

        What a reservation stays out of while reservations are out of pool. Empty
        without IP ranges: the pools are then worked out around the addresses in use.
        """
        import netaddr

        if ip_ranges is None:
            ip_ranges = self.pool_ip_ranges()
        pool_set = netaddr.IPSet()
        for ip_range in ip_ranges:
            pool_set.add(netaddr.IPRange(*range_bounds(ip_range)))
        return pool_set

    def range_pool_entries(self, ip_ranges=None):
        """A ``PoolEntry`` for each IP range pool, with the SubnetPool that configures it when it has one."""
        if ip_ranges is None:
            ip_ranges = self.pool_ip_ranges()
        if not ip_ranges:
            return []
        configs = {
            sp.ip_range_id: sp
            for sp in SubnetPool.objects.filter(subnet=self, ip_range__in=ip_ranges)
            .select_related("client_class")
            .prefetch_related("evaluate_additional_classes", "option_data")
        }
        entries = []
        for ip_range in ip_ranges:
            subnet_pool = configs.get(ip_range.pk)
            if subnet_pool is not None:
                # The range is loaded already: naming the pool would look it up again
                subnet_pool.ip_range = ip_range
            entries.append(
                PoolEntry(
                    pool_range=range_text(ip_range),
                    configured=subnet_pool is not None,
                    ip_range=ip_range,
                    subnet_pool=subnet_pool,
                )
            )
        return entries

    def get_pools(self, ip_ranges=None):
        """Calculate DHCP pools based on NetBox IP ranges or available IPs.

        Returns an empty list when ``reservations_only`` is enabled, so KEA
        will only serve reserved hosts from this subnet.

        Priority:
        1. If the prefix has IPRanges that are NOT mark_utilized, use those ranges
        2. Otherwise, calculate pools from the prefix address space:
           - When ``reservations_out_of_pool`` is True: use only unassigned IPs
             (``prefix.get_available_ips()``) so reserved addresses are excluded.
           - When ``reservations_out_of_pool`` is False: use the full usable range
             (network+1 to broadcast-1, or the entire range when ``prefix.is_pool``
             is True) excluding only the gateway (``routers_option_offset``).
             KEA handles reservation/pool overlap at runtime.

        When IP ranges are used, any associated SubnetPool configuration
        (client class, evaluate-additional-classes, option-data) is merged
        into the pool dictionary.

        Returns:
            list: List of pool dictionaries with 'pool' key containing
                  "start - end" format and optional KEA pool-level config.
        """
        if self.reservations_only:
            return []

        import netaddr

        pools = []

        if ip_ranges is None:
            ip_ranges = self.pool_ip_ranges()

        if ip_ranges:
            # The SubnetPool configs for these ranges, in one query unless a server's render loaded them
            subnet_pools = self._prefetched("subnet_pools")
            if subnet_pools is None:
                subnet_pools = (
                    SubnetPool.objects.filter(subnet=self, ip_range__in=ip_ranges)
                    .select_related("client_class")
                    .prefetch_related("evaluate_additional_classes", "option_data")
                )
            pool_configs = {sp.ip_range_id: sp for sp in subnet_pools}  # type: ignore[attr-defined]

            # Use IPRanges as pools
            for ip_range in ip_ranges:
                pool_dict = {"pool": range_text(ip_range)}

                # Merge SubnetPool configuration if it exists
                subnet_pool = pool_configs.get(ip_range.pk)
                if subnet_pool:
                    subnet_pool.apply_to_pool_dict(pool_dict)

                pools.append(pool_dict)
        elif self.effective_reservations_out_of_pool:
            # Exclude reserved (assigned) IPs from pools — use only available IPs
            available_ips = self.prefix.get_available_ips()

            # Also exclude the gateway IP from the available set
            gateway_offset = self.routers_option_offset
            if gateway_offset:
                prefix_net = self.prefix.prefix
                if isinstance(prefix_net, str):
                    prefix_net = netaddr.IPNetwork(prefix_net)
                gateway_ip = netaddr.IPAddress(prefix_net.network.value + gateway_offset)
                available_ips = available_ips - netaddr.IPSet([gateway_ip])

            # Get all CIDRs and merge contiguous ranges
            cidrs = list(available_ips.iter_cidrs())
            if not cidrs:
                return pools

            cidrs.sort(key=lambda c: c.first)

            # Merge contiguous ranges
            current_start = cidrs[0].first
            current_end = cidrs[0].last

            for cidr in cidrs[1:]:
                if cidr.first == current_end + 1:
                    current_end = cidr.last
                else:
                    first_ip = netaddr.IPAddress(current_start)
                    last_ip = netaddr.IPAddress(current_end)
                    pools.append({"pool": f"{first_ip} - {last_ip}"})
                    current_start = cidr.first
                    current_end = cidr.last

            first_ip = netaddr.IPAddress(current_start)
            last_ip = netaddr.IPAddress(current_end)
            pools.append({"pool": f"{first_ip} - {last_ip}"})
        else:
            # Full usable range — KEA handles reservation/pool overlap at runtime
            prefix = self.prefix.prefix
            if isinstance(prefix, str):
                prefix = netaddr.IPNetwork(prefix)

            if self.prefix.is_pool:
                # is_pool: all addresses are usable (including network/broadcast)
                pool_start = prefix.first
                pool_end = prefix.last
            else:
                # Standard: exclude network and broadcast addresses
                pool_start = prefix.first + 1
                pool_end = prefix.last - 1

            if pool_start > pool_end:
                return pools

            # Exclude the gateway IP by splitting the range around it
            gateway_offset = self.routers_option_offset
            if gateway_offset:
                gateway_int = prefix.network.value + gateway_offset
                if pool_start <= gateway_int <= pool_end:
                    # Range before gateway
                    if gateway_int > pool_start:
                        pools.append(
                            {"pool": f"{netaddr.IPAddress(pool_start)} - {netaddr.IPAddress(gateway_int - 1)}"}
                        )
                    # Range after gateway
                    if gateway_int < pool_end:
                        pools.append({"pool": f"{netaddr.IPAddress(gateway_int + 1)} - {netaddr.IPAddress(pool_end)}"})
                else:
                    # Gateway outside range, use full range
                    pools.append({"pool": f"{netaddr.IPAddress(pool_start)} - {netaddr.IPAddress(pool_end)}"})
            else:
                # No gateway configured
                pools.append({"pool": f"{netaddr.IPAddress(pool_start)} - {netaddr.IPAddress(pool_end)}"})

        return pools

    def get_out_of_pool_available_ips(self, ip_ranges=None):
        """Addresses available for a static reservation on this subnet.

        Starts from the prefix's available IPs (already excluding used IPs and
        network/broadcast). The dynamic pool only *constrains* reservations
        when out-of-pool placement is enforced, so:

        - ``reservations_only`` → no dynamic pool at all; every available IP is
          reservable.
        - ``reservations-out-of-pool=False`` → Kea permits in-pool reservations
          and resolves pool/reservation overlap at runtime, so every available
          IP is reservable (including when no IP Range is defined and the pool
          spans the whole usable range).
        - ``reservations-out-of-pool=True`` → a reservation must sit outside the
          dynamic pools, so subtract the pool ranges (mirroring ``get_pools()``).
          When no IP Range is defined the pool spans the available space, so
          there is no out-of-pool room.

        Returns a ``netaddr.IPSet``.
        """
        import netaddr

        # Pool placement is unconstrained → every available address is allocable.
        if self.reservations_only or not self.effective_reservations_out_of_pool:
            return self.prefix.get_available_ips()

        # out-of-pool enforced: a reservation must avoid the dynamic pools.
        if ip_ranges is None:
            ip_ranges = self.pool_ip_ranges()
        if not ip_ranges:
            # The pool spans the available space (get_pools() fallback), so the
            # available addresses need not be worked out at all.
            return netaddr.IPSet()

        return self.prefix.get_available_ips() - self.pool_address_set(ip_ranges)

    @property
    def available_out_of_pool_count(self):
        """Count of addresses available for a static reservation, honouring the
        subnet's effective out-of-pool policy (see get_out_of_pool_available_ips)."""
        return self.get_out_of_pool_available_ips().size

    def allocate_reservation(
        self,
        mac_address,
        *,
        hostname="",
        dns_name="",
        source="",
        external_id=None,
        description="",
    ):
        """Atomically allocate the next available out-of-pool address in this
        subnet and create a :class:`StaticReservation` for ``mac_address``.

        The prefix row is locked for the duration so two concurrent callers can
        never be handed the same address. ``mac_address`` is a MAC *string*; a
        standalone ``dcim.MACAddress`` is created for it.

        When ``external_id`` is supplied and a reservation already carries it,
        that reservation is returned untouched — the call is idempotent, so a
        sync source (e.g. a NAC) can retry safely. The subnet gateway
        (``routers_option_offset``) is never allocated.

        Returns ``(reservation, created)``. Raises ``ValidationError`` when the
        subnet has no out-of-pool capacity, the MAC is already reserved here, or
        the supplied data is invalid.
        """
        import netaddr
        from dcim.models import MACAddress
        from django.utils import timezone

        external_id = external_id or None

        with transaction.atomic(using=router.db_for_write(Prefix)):
            # Serialise allocations on this prefix so two requests can't be
            # handed the same next address.
            Prefix.objects.select_for_update().get(pk=self.prefix_id)

            # Idempotency: a reservation with this external id already exists.
            if external_id:
                existing = StaticReservation.objects.filter(external_id=external_id).first()
                if existing is not None:
                    return existing, False

            available = self.get_out_of_pool_available_ips()

            # Never hand out the gateway address (mirrors get_pools()).
            prefix_net = self.prefix.prefix
            if isinstance(prefix_net, str):
                prefix_net = netaddr.IPNetwork(prefix_net)
            gateway_int = None
            if self.routers_option_offset:
                gateway_int = prefix_net.network.value + self.routers_option_offset

            next_ip = None
            for candidate in available:  # IPSet iterates addresses ascending
                if gateway_int is not None and int(candidate) == gateway_int:
                    continue
                next_ip = candidate
                break
            if next_ip is None:
                raise ValidationError("No out-of-pool address is available in this subnet.")

            ip_obj = IPAddress(
                address=f"{next_ip}/{prefix_net.prefixlen}",
                vrf=self.prefix.vrf,
                dns_name=dns_name or "",
            )
            ip_obj.full_clean()
            ip_obj.save()

            mac_obj = MACAddress(mac_address=mac_address)
            mac_obj.full_clean()
            mac_obj.save()

            reservation = StaticReservation(
                subnet=self,
                ip_address=ip_obj,
                mac_address=mac_obj,
                hostname=hostname or "",
                source=source or "",
                external_id=external_id,
                description=description or "",
                last_synced=timezone.now() if source else None,
            )
            reservation.full_clean()
            reservation.save()
            return reservation, True

    def get_pool_entries(self, ip_ranges=None):
        """Structured view of this subnet's DHCP pools as ``PoolEntry`` objects.

        Mirrors ``get_pools()``'s pool definition but keeps each pool's backing
        IP Range and (when present) its ``SubnetPool`` config, with a
        ``configured`` flag — so callers can show both explicitly-configured
        pools and bare/computed pools in one list:

        - explicit child IP Ranges (``mark_utilized=False``) → one entry each,
          ``configured`` True when a ``SubnetPool`` row exists for the range;
        - no IP Range defined → the computed pool(s) from the available/usable
          space (always ``configured=False``, no backing range);
        - ``reservations_only`` → no pools.
        """
        if self.reservations_only:
            return []

        if ip_ranges is None:
            ip_ranges = self.pool_ip_ranges()
        if ip_ranges:
            return self.range_pool_entries(ip_ranges)

        # No IP Ranges: surface the computed pools (never "configured").
        return [PoolEntry(pool_range=pool["pool"], configured=False) for pool in self.get_pools(ip_ranges=ip_ranges)]

    def _derived_reservation_ips(self):
        """The addresses in the prefix, each with what a derived reservation reads from it.

        A server's render has loaded them already: see load_reservation_addresses().
        """
        addresses = getattr(self, "_reservation_addresses", None)
        if addresses is not None:
            return addresses
        return self.prefix.get_child_ips().prefetch_related(_reservation_hosts())

    def _get_derived_reservations(self):
        """Reservations derived from device/VM IPs in this subnet's prefix.

        Returns IPs that:
        - Have an assigned object (interface)
        - Are not FHRP groups
        - Are either primary IP or OOB IP

        Returns a list of tuples: (kea_reservation_dict, metadata_dict)
        """
        reservations = []

        # Get the FHRP group content type to filter it out. Django caches the lookup.
        try:
            fhrp_ct = ContentType.objects.get_by_natural_key("ipam", "fhrpgroup")
        except ContentType.DoesNotExist:
            fhrp_ct = None

        for ip in self._derived_reservation_ips():
            # Skip IPs without assigned objects
            if not ip.assigned_object_type_id:
                continue

            # Skip FHRP groups
            if fhrp_ct and ip.assigned_object_type_id == fhrp_ct.id:
                continue

            # Only include primary IPs or OOB IPs
            is_primary = ip.is_primary_ip
            is_oob = ip.is_oob_ip
            if not (is_primary or is_oob):
                continue

            # Get the assigned interface and parent object (device/VM)
            assigned_object = ip.assigned_object
            if not assigned_object:
                continue

            parent_object = getattr(assigned_object, "parent_object", None)
            if not parent_object:
                continue

            # Build the hostname similar to the Jinja template logic
            interface_name = assigned_object.name
            if is_oob and not is_primary:
                # Clean interface name for OOB IPs
                dev_interface = interface_name.replace("/", "-").replace(" ", "").replace(".", "-")
                host_id = f"{parent_object.name}_{dev_interface}"
            else:
                host_id = parent_object.name

            # Get MAC address if available (check primary_mac_address first, then mac_address for compatibility)
            mac_address = None
            primary_mac = getattr(assigned_object, "primary_mac_address", None)
            if primary_mac:
                mac_address = getattr(primary_mac, "mac_address", None)
            if not mac_address:
                # Fallback for older NetBox versions or VMInterface
                mac_address = getattr(assigned_object, "mac_address", None)

            # Build KEA reservation dict
            # Handle both netaddr.IPNetwork objects and string addresses
            ip_addr = ip.address
            if hasattr(ip_addr, "ip"):
                # netaddr.IPNetwork object - extract the IP without prefix
                ip_str = str(ip_addr.ip)
            else:
                # String or other format - strip any prefix notation
                ip_str = str(ip_addr).split("/")[0]

            kea_reservation = {
                "ip-address": ip_str,
            }

            # Add MAC address if available
            if mac_address:
                kea_reservation["hw-address"] = str(mac_address).lower()

            # Determine hostname from dns_name or use host_id
            if ip.dns_name:
                hostname = ip.dns_name.partition(".")[0]
                kea_reservation["hostname"] = hostname
            else:
                kea_reservation["hostname"] = host_id

            # Metadata for display purposes
            metadata = {
                "ip": ip,
                "host_id": host_id,
                "parent_object": parent_object,
                "interface": assigned_object,
                "mac": str(mac_address).lower() if mac_address else "",
                "is_primary": is_primary,
                "is_oob": is_oob,
                "has_hw_address": bool(mac_address),
                "static_reservation": None,
            }

            reservations.append((kea_reservation, metadata))

        return reservations

    def _get_explicit_reservations(self):
        """Reservations from this subnet's explicit StaticReservation rows.

        Each pairs a native IP address with a native MAC address (no device/VM
        modelling required). Returns a list of ``(kea_reservation_dict,
        metadata_dict)`` tuples, mirroring ``_get_derived_reservations()``.
        """
        if self.pk is None:
            return []  # unsaved subnet can have no reservations
        static_reservations = self._prefetched("static_reservations")
        if static_reservations is None:
            static_reservations = self.static_reservations.select_related("ip_address", "mac_address")
        return [res.reservation_entry() for res in static_reservations]

    def get_reservations(self):
        """All reservations for this subnet, with what their reservation profiles give them.

        Returns a list of ``(kea_reservation_dict, metadata_dict)`` tuples.
        A server's render has loaded the profiles already: see load_reservation_profiles().
        """
        # A server's render built them to match the profiles. They are taken once, so that
        # whoever asks again gets entries of its own.
        reservations = self.__dict__.pop("_plain_reservations", None)
        if reservations is None:
            reservations = self.plain_reservations()
        resolver = getattr(self, "_reservation_profiles", None)
        if resolver is None:
            resolver = ProfileResolver()
            resolver.match(reservations)
        resolver.apply(reservations)
        return reservations

    def plain_reservations(self):
        """This subnet's reservations before their profiles: explicit StaticReservations
        merged with the device/VM-derived reservations.

        Explicit reservations win on collision (same ``ip-address``). The
        derived set is included only when ``auto_reservations`` is enabled.

        Returns a list of ``(kea_reservation_dict, metadata_dict)`` tuples.
        """
        import netaddr

        by_ip = {}
        if self.auto_reservations:
            for kea, meta in self._get_derived_reservations():
                by_ip[kea["ip-address"]] = (kea, meta)
        # Explicit reservations overwrite any derived entry for the same IP.
        for kea, meta in self._get_explicit_reservations():
            by_ip[kea["ip-address"]] = (kea, meta)
        # Sort by numeric IP so explicit and derived entries interleave in
        # address order (also gives the emitted Kea reservations a stable order).
        return sorted(
            by_ip.values(),
            key=lambda entry: int(netaddr.IPAddress(entry[0]["ip-address"])),
        )

    def reservation_count(self):
        """How many reservations get_reservations() gives, counted in the database.

        The same rule as _get_derived_reservations(), without loading an address,
        an interface or a host: the primary or out-of-band address of the device or
        VM its interface belongs to, and the static reservations, one per address.
        """
        import netaddr
        from dcim.models import Interface
        from virtualization.models import VMInterface

        if self.pk is None:
            return 0
        addresses = list(self.static_reservations.values_list("ip_address__address", flat=True))
        if self.auto_reservations:
            # Addresses in the prefix are of its family, and a host's primary IP is one per family
            family = netaddr.IPNetwork(str(self.prefix.prefix)).version
            primary = "primary_ip4" if family == 4 else "primary_ip6"
            address = models.OuterRef("pk")
            interface = Interface.objects.filter(pk=models.OuterRef("assigned_object_id")).filter(
                models.Q(**{f"device__{primary}": address}) | models.Q(device__oob_ip=address)
            )
            vm_interface = VMInterface.objects.filter(
                pk=models.OuterRef("assigned_object_id"), **{f"virtual_machine__{primary}": address}
            )
            derived = (
                self.prefix.get_child_ips()
                .alias(_on_device=models.Exists(interface), _on_vm=models.Exists(vm_interface))
                .filter(
                    models.Q(assigned_object_type=ContentType.objects.get_for_model(Interface), _on_device=True)
                    | models.Q(assigned_object_type=ContentType.objects.get_for_model(VMInterface), _on_vm=True)
                )
            )
            addresses.extend(derived.values_list("address", flat=True))
        # A static reservation and a host on one address are one reservation. By host
        # address: two addresses in one network compare equal as networks.
        return len({str(address.ip) for address in addresses})

    def global_reservation_entries(self):
        """The reservations this subnet gives Dhcp4.reservations, with their metadata, before any is left out.

        The server keeps one per MAC address across all its subnets: see one_per_mac().
        """
        return [r for r in self.get_reservations() if "hw-address" in r[0]]

    def _kea_reservation_entries(self, problems=None):
        """The reservations Kea gets in this subnet, with their metadata: one per MAC address.

        KEA requires either hw-address or duid for a valid reservation, so an entry
        without a MAC address is left out. So is a second one with the same MAC
        address, which Kea refuses, and ``problems`` gets one for each.
        """
        kept, left_out = one_per_mac(self.global_reservation_entries())
        if problems is not None:
            problems.extend(duplicate_mac_problem(entry, winner, "a subnet", self) for entry, winner in left_out)
        return kept

    def get_kea_reservations(self, problems=None):
        """Get DHCP reservations in KEA format only (without metadata).

        Only includes reservations that have a hw-address (MAC address), one for
        each: see _kea_reservation_entries().

        Returns a list of KEA reservation dictionaries suitable for
        including in the KEA configuration.
        """
        return [kea for kea, _metadata in self._kea_reservation_entries(problems)]

    def _reservations_in_pools(self, reservations, pools):
        """A problem for each reservation inside a pool, which Kea does not reserve while reservations are out of pool."""
        import netaddr

        if not reservations or not pools or not self.effective_reservations_out_of_pool:
            return []
        ranges = []
        for pool in pools:
            start, end = pool["pool"].split(" - ")
            ranges.append((pool["pool"], netaddr.IPRange(start, end)))
        problems = []
        for kea in reservations:
            address = netaddr.IPAddress(kea["ip-address"])
            for name, ip_range in ranges:
                if address in ip_range:
                    problems.append(
                        ConfigProblem(
                            WARNING,
                            f"{describe((kea, {}))} is inside the pool {name}, and the subnet's reservations are "
                            "out of pool: Kea does not look a reservation up for an address in a pool, so the host "
                            "gets another address. Move the address out of the pool, or turn reservations out of "
                            "pool off for the subnet.",
                            self,
                        )
                    )
                    break
        return problems

    def get_all_pool_option_data(self):
        """Get all OptionData instances used across this subnet's pool configurations.

        Returns:
            set: Set of OptionData instances from all SubnetPool configs.
        """
        option_data = set()
        subnet_pools = self._prefetched("subnet_pools")
        if subnet_pools is None:
            subnet_pools = self.subnet_pools.prefetch_related("option_data")
        for sp in subnet_pools:
            for opt in sp.option_data.all():
                option_data.add(opt)
        return option_data

    def _prefetched(self, relation):
        """What a server's render already loaded for a relation, or None: see prefetch_for_config().

        Asking the related manager for select_related() or prefetch_related()
        would query again and lose it.
        """
        return getattr(self, "_prefetched_objects_cache", {}).get(relation)

    def get_all_pool_client_classes(self):
        """Get all ClientClass instances used across this subnet's pool configurations.

        Returns:
            set: Set of ClientClass instances from all SubnetPool configs
                 (both client_class and evaluate_additional_classes).
        """
        client_classes = set()
        subnet_pools = self._prefetched("subnet_pools")
        if subnet_pools is None:
            subnet_pools = self.subnet_pools.select_related("client_class").prefetch_related(
                "evaluate_additional_classes"
            )
        for sp in subnet_pools:
            if sp.client_class:
                client_classes.add(sp.client_class)
            for cc in sp.evaluate_additional_classes.all():
                client_classes.add(cc)
        return client_classes

    def get_all_subnet_client_classes(self):
        """Get all ClientClass instances used at the subnet level.

        Includes both the restricting client_class (if set) and all
        evaluate_additional_classes.

        Returns:
            set: Set of ClientClass instances from subnet-level config.
        """
        client_classes = set()
        if self.client_class:
            client_classes.add(self.client_class)
        for cc in self.evaluate_additional_classes.all():
            client_classes.add(cc)
        return client_classes

    def to_kea_dict(self, problems=None, kea_version=None):
        """Return a dictionary representation for KEA subnet configuration.

        ``problems``, a list, gets a ConfigProblem for each thing Kea would refuse
        or not do as set: see DHCPServer.to_kea_dict().
        """
        prefix = self.prefix.prefix
        result = {
            "id": self.pk,
            "subnet": str(prefix),
            "valid-lifetime": self.valid_lifetime,
            "max-valid-lifetime": self.max_lifetime,
        }
        # The members of an HA relationship can run different Kea versions, so the one rendering says which
        if kea_version is None:
            kea_version = self.server.effective_kea_version if self.server_id else ""
        render_lease_keys(
            result,
            self.min_valid_lifetime,
            self.allocator,
            self.adaptive_lease_time_threshold,
            kea_version,
        )

        if self.renew_timer is not None:
            result["renew-timer"] = self.renew_timer
        if self.rebind_timer is not None:
            result["rebind-timer"] = self.rebind_timer

        if self.user_context:
            result["user-context"] = self.user_context

        self.render_boot_keys(result)

        # Add pools from available IPs or IP ranges (includes pool-level config)
        pools = self.get_pools()
        if pools:
            result["pools"] = pools

        # Build option-data list
        option_data_list = []

        # Add option data from the multiselect field
        for opt in self.option_data.all():
            option_data_list.append(opt.to_kea_dict())

        # Add routers option if configured (offset > 0)
        router_ip = self.get_router_ip()
        if router_ip:
            option_data_list.append({"space": "dhcp4", "name": "routers", "code": 3, "data": router_ip})

        if option_data_list:
            result["option-data"] = option_data_list

        # The restricting class. KEA 3.0 takes a list here; the singular
        # client-class is deprecated and gone from KEA's newer grammar.
        if self.client_class:
            result["client-classes"] = [self.client_class.name]

        # Add evaluate-additional-classes
        additional_class_names = [cc.name for cc in self.evaluate_additional_classes.all()]
        if additional_class_names:
            result["evaluate-additional-classes"] = additional_class_names

        # Add reservation mode flags only when explicitly set (not None).
        # When None, KEA inherits from the Dhcp4 global block (set by DHCPServer).
        if self.reservations_global is not None:
            result["reservations-global"] = self.reservations_global
        if self.reservations_in_subnet is not None:
            result["reservations-in-subnet"] = self.reservations_in_subnet
        if self.reservations_out_of_pool is not None:
            result["reservations-out-of-pool"] = self.reservations_out_of_pool

        # Add reservations at subnet level only when not using global reservations.
        # When reservations_global is True (explicitly or inherited), reservations
        # are collected by DHCPServer.to_kea_dict() and placed in Dhcp4.reservations.
        if not self.effective_reservations_global:
            reservations = self.get_kea_reservations(problems)
            if reservations:
                result["reservations"] = reservations
            if problems is not None:
                problems.extend(self._reservations_in_pools(reservations, pools))

        if self.ddns_policy_id is not None and ddns_enabled():
            result.update(self.ddns_policy.to_kea_overrides())

        return result


class SubnetPool(NetBoxModel):
    """Pool-level DHCP configuration for a Subnet's IP Range.

    Optionally annotates a NetBox IPRange (child of the Subnet's Prefix) with
    KEA pool-level settings: a restricting client class, additional evaluated
    classes, and pool-specific option data.

    IP Ranges without a SubnetPool are rendered as plain pools in KEA config.
    """

    subnet = models.ForeignKey(
        Subnet,
        on_delete=models.CASCADE,
        related_name="subnet_pools",
    )
    ip_range = models.OneToOneField(
        IPRange,
        on_delete=models.CASCADE,
        related_name="dhcp_pool_config",
        help_text="NetBox IP Range that defines this pool's address boundaries",
    )
    client_class = models.ForeignKey(
        ClientClass,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="pool_restrictions",
        help_text="Client class that restricts which clients can obtain addresses from this pool (KEA client-class)",
    )
    evaluate_additional_classes = models.ManyToManyField(
        ClientClass,
        blank=True,
        related_name="pool_evaluations",
        help_text="Additional client classes to evaluate for clients in this pool (KEA evaluate-additional-classes)",
    )
    option_data = models.ManyToManyField(
        OptionData,
        blank=True,
        related_name="pool_configs",
        help_text="DHCP options specific to this pool (KEA option-data)",
    )
    ddns_policy = models.ForeignKey(
        "DDNSPolicy",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="pools",
        help_text="Pool-level DDNS policy overrides (ddns-* tunables, KEA 2.7.6+)",
    )
    description = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ("subnet", "ip_range")
        verbose_name = "Subnet Pool"
        verbose_name_plural = "Subnet Pools"

    def __str__(self):
        return f"{self.subnet} / {'-'.join(range_bounds(self.ip_range))}"

    @property
    def pool_range(self):
        """Return the pool range as 'start - end' without prefix masks."""
        return range_text(self.ip_range)

    def get_absolute_url(self):
        return reverse("plugins:netbox_dhcp_kea_plugin:subnetpool", args=[self.pk])

    def clean(self):
        super().clean()

        # Validate that the IP range belongs to the subnet's prefix
        if self.ip_range_id and self.subnet_id:
            child_range_ids = set(self.subnet.prefix.get_child_ranges().values_list("pk", flat=True))
            if self.ip_range_id not in child_range_ids:
                raise ValidationError({"ip_range": "The selected IP range must be a child of this subnet's prefix."})

            # Warn if the IP range is mark_utilized (won't be used as a pool)
            if self.ip_range.mark_utilized:
                raise ValidationError(
                    {
                        "ip_range": "This IP range is marked as utilized and will not be rendered as a DHCP pool. "
                        "Remove the 'mark utilized' flag on the IP range to use it as a pool."
                    }
                )

        # Validate that a restricting client_class with only_in_additional_list=True
        # is reachable. At pool level, KEA checks client-class AFTER evaluating the
        # subnet's evaluate-additional-classes. So an only-in-additional-list class
        # used as pool restriction is valid ONLY if the parent subnet explicitly lists
        # it in evaluate_additional_classes (triggering its evaluation before pool
        # selection). Without that, KEA never evaluates the class and no client can
        # obtain addresses from the pool.
        if self.client_class_id and self.subnet_id:
            cc = self.client_class
            if cc and cc.only_in_additional_list:
                # Check if the parent subnet has this class in evaluate_additional_classes
                subnet_evaluates_class = self.subnet.evaluate_additional_classes.filter(pk=cc.pk).exists()
                if not subnet_evaluates_class:
                    raise ValidationError(
                        {
                            "client_class": f"Client class '{cc.name}' has 'only in additional list' enabled. "
                            "KEA will not evaluate it globally. For a pool-level restriction to work, the "
                            "parent subnet must list this class in its 'evaluate additional classes' so that "
                            "KEA evaluates it before pool selection. Either add the class to the subnet's "
                            "evaluate-additional-classes, disable 'only in additional list' on the class, "
                            "or use a different restricting class for this pool."
                        }
                    )

        validate_restricting_class_not_additional(self)
        validate_classes_assigned_to_server(self, self.subnet.server if self.subnet_id else None)

    def apply_to_pool_dict(self, pool_dict):
        """Merge this SubnetPool's configuration into a KEA pool dictionary.

        Args:
            pool_dict: Dictionary with at least a 'pool' key. Modified in place.
        """
        # The restricting class, as a list: see Subnet.to_kea_dict()
        if self.client_class:
            pool_dict["client-classes"] = [self.client_class.name]

        # Add evaluate-additional-classes
        additional_names = [cc.name for cc in self.evaluate_additional_classes.all()]
        if additional_names:
            pool_dict["evaluate-additional-classes"] = additional_names

        # Add pool-level option-data
        option_data_list = [opt.to_kea_dict() for opt in self.option_data.all()]
        if option_data_list:
            pool_dict["option-data"] = option_data_list

        if self.ddns_policy_id is not None and ddns_enabled():
            pool_dict.update(self.ddns_policy.to_kea_overrides())

    def to_kea_dict(self):
        """Return a dictionary representation for this pool in KEA format."""
        pool_dict = {"pool": self.pool_range}
        self.apply_to_pool_dict(pool_dict)
        return pool_dict


class StaticReservation(NetBoxModel):
    """Explicit DHCP host reservation pairing a native IP address with a native
    MAC address — no Device/VM modelling required.

    Merged with the auto-derived reservations at config-emission time
    (see ``Subnet.get_reservations()``); explicit reservations win on collision.
    Suitable for endpoints known only by MAC (e.g. fed from a NAC).
    """

    subnet = models.ForeignKey(
        "Subnet",
        on_delete=models.CASCADE,
        related_name="static_reservations",
        help_text="Subnet this reservation belongs to",
    )
    ip_address = models.OneToOneField(
        IPAddress,
        on_delete=models.PROTECT,
        related_name="dhcp_static_reservation",
        help_text="Reserved IP address (must fall within the subnet's prefix)",
    )
    mac_address = models.ForeignKey(
        "dcim.MACAddress",
        on_delete=models.PROTECT,
        related_name="dhcp_static_reservations",
        help_text="Client hardware (MAC) address",
    )
    hostname = models.CharField(
        max_length=255,
        blank=True,
        help_text="Optional reservation hostname (defaults to the IP's DNS name)",
    )
    profiles = models.ManyToManyField(
        "ReservationProfile",
        blank=True,
        related_name="static_reservations",
        help_text=(
            "Reservation profiles this reservation gets, next to the ones that match "
            "the device or virtual machine its address is assigned to"
        ),
    )
    description = models.CharField(max_length=200, blank=True)
    source = models.CharField(
        max_length=50,
        blank=True,
        default="",
        help_text="Origin of this reservation (e.g. 'manual', 'nac')",
    )
    external_id = models.CharField(
        max_length=255,
        blank=True,
        null=True,
        unique=True,
        help_text="Identifier in the originating system (e.g. a NAC record ID)",
    )
    last_synced = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When this reservation was last synced from its source",
    )

    class Meta:
        ordering = ("subnet", "ip_address")
        verbose_name = "Static Reservation"
        verbose_name_plural = "Static Reservations"
        constraints = [
            models.UniqueConstraint(
                fields=["subnet", "mac_address"],
                name="unique_subnet_mac_reservation",
            ),
        ]

    def __str__(self):
        return f"{self.ip_address} → {self.mac_address}"

    def get_absolute_url(self):
        return reverse("plugins:netbox_dhcp_kea_plugin:staticreservation", args=[self.pk])

    @property
    def reservation_ip(self):
        """The reserved address without its mask, as a string."""
        addr = self.ip_address.address
        if hasattr(addr, "ip"):
            return str(addr.ip)
        return str(addr).split("/")[0]

    def clean(self):
        super().clean()
        errors = {}

        # The reserved IP must fall within the subnet's prefix.
        if self.ip_address_id and self.subnet_id:
            import netaddr

            prefix = netaddr.IPNetwork(str(self.subnet.prefix.prefix))
            if netaddr.IPAddress(self.reservation_ip) not in prefix:
                errors["ip_address"] = "The reserved IP must fall within the subnet's prefix."
            elif self.subnet.effective_reservations_out_of_pool:
                # When the subnet enforces out-of-pool reservations, the address must
                # not sit inside a dynamic pool: Kea skips the in-pool reservation
                # check, so the pool could hand the address to another client.
                # Computed pools adapt to exclude assigned IPs, so only fixed
                # IP-Range pools can actually clash — check those.
                if netaddr.IPAddress(self.reservation_ip) in self.subnet.pool_address_set():
                    errors["ip_address"] = (
                        "This address is inside a dynamic pool, but the subnet "
                        "enforces out-of-pool reservations (reservations-out-of-pool "
                        "= True). Choose an out-of-pool address, or allow in-pool "
                        "reservations on the subnet."
                    )

        # A hw-address must be unique within a subnet — Kea rejects duplicates.
        # The DB constraint guards the MACAddress FK; this guards the MAC string
        # (NetBox allows distinct MACAddress rows sharing the same address).
        if self.subnet_id and self.mac_address_id:
            clash = (
                StaticReservation.objects.filter(
                    subnet_id=self.subnet_id,
                    mac_address__mac_address=self.mac_address.mac_address,
                )
                .exclude(pk=self.pk)
                .exists()
            )
            if clash:
                errors["mac_address"] = "Another reservation in this subnet already uses this MAC address."

        if errors:
            raise ValidationError(errors)

    def reservation_entry(self):
        """The reservation as its subnet lists it: its own Kea entry, and what a page shows next to it."""
        kea_reservation = self.to_kea_dict()
        metadata = {
            "ip": self.ip_address,
            "host_id": kea_reservation.get("hostname", ""),
            "parent_object": None,
            "interface": None,
            "mac": kea_reservation.get("hw-address", ""),
            "is_primary": False,
            "is_oob": False,
            "has_hw_address": "hw-address" in kea_reservation,
            "static_reservation": self,
        }
        return kea_reservation, metadata

    def kea_reservation(self):
        """The reservation as Kea gets it: its own entry, with what its reservation profiles give it.

        Those are the profiles attached to it, and the ones that match the device or
        virtual machine its address is assigned to.
        """
        entry = self.reservation_entry()
        resolver = ProfileResolver()
        resolver.match([entry])
        resolver.apply([entry])
        return entry[0]

    def to_kea_dict(self):
        """This reservation's own Kea ``reservations`` entry, before its reservation profiles."""
        entry = {
            "ip-address": self.reservation_ip,
            "hw-address": str(self.mac_address.mac_address).lower(),
        }
        hostname = self.hostname
        if not hostname and self.ip_address.dns_name:
            hostname = self.ip_address.dns_name.partition(".")[0]
        if hostname:
            entry["hostname"] = hostname
        return entry
