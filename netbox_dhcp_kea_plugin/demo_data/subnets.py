"""Subnets, pools and static reservations."""

import netaddr
from dcim.models import MACAddress
from ipam.models import IPAddress, IPRange

from netbox_dhcp_kea_plugin.models import (
    StaticReservation,
    Subnet,
    SubnetPool,
)

from .common import (
    DEMO_MAC_PREFIX,
    DEMO_RESERVATION_OFFSETS,
)


class SubnetsMixin:
    """Mixed into the generate_kea_demo_data command; uses its stdout, style and rng."""

    def create_dhcp_subnets(
        self, count, prefixes, servers_with_roles, option_data_list, client_classes, demo_tag, dry_run=False
    ):
        """Create prefix DHCP configurations.

        Only assigns prefixes to primary servers (ha_role='primary' or not in HA).
        This mirrors the constraint enforced in the GUI where non-primary servers
        are automatically redirected to their primary.

        Args:
            servers_with_roles: List of (server, role) tuples from create_dhcp_servers.
        """
        self.stdout.write(f"\nCreating {count} Subnet objects...")

        if not prefixes:
            self.stdout.write(self.style.WARNING("  Skipping DHCP Subnet creation - no suitable prefixes available"))
            return []

        if not servers_with_roles:
            self.stdout.write(self.style.WARNING("  Skipping DHCP Subnet creation - no DHCP servers available"))
            return []

        # Extract just the servers from tuples
        servers = [s for s, _ in servers_with_roles]

        # Only servers configured from their own subnets: not in HA, the primary, or a
        # member of a relationship that has no primary
        primary_servers = [s for s in servers if s.get_ha_primary() is None]
        if not primary_servers:
            self.stdout.write(self.style.WARNING("  Skipping DHCP Subnet creation - no primary DHCP servers available"))
            return []

        self.stdout.write(
            f"  Using {len(primary_servers)} primary server(s): {', '.join(s.name for s in primary_servers)}"
        )

        created_configs = []
        for i, prefix in enumerate(prefixes[:count]):
            if dry_run:
                self.stdout.write(f"  [DRY-RUN] Would create config for: {prefix}")
                continue

            server = primary_servers[i % len(primary_servers)]
            valid_lifetime = self.rng.choice([3600, 7200, 14400])

            config, created = Subnet.objects.get_or_create(
                prefix=prefix,
                defaults={
                    "server": server,
                    "valid_lifetime": valid_lifetime,
                    # A subnet refuses a max lifetime below its valid lifetime
                    "max_lifetime": self.rng.choice([m for m in (7200, 14400, 28800) if m >= valid_lifetime]),
                    "routers_option_offset": 1,
                },
            )

            # Add option data and client classes
            if created:
                self.tag_object(config, demo_tag)
                if option_data_list:
                    options_to_add = self.rng.sample(
                        option_data_list, min(self.rng.randint(0, 2), len(option_data_list))
                    )
                    config.option_data.set(options_to_add)
                if client_classes:
                    classes_to_add = self.rng.sample(client_classes, min(self.rng.randint(0, 2), len(client_classes)))
                    config.evaluate_additional_classes.set(classes_to_add)

            created_configs.append(config)
            status = "Created" if created else "Already exists"
            self.stdout.write(f"  {status}: {prefix} -> {config.server.name}")

        return created_configs

    def create_subnet_pools(self, dhcp_subnets, client_classes, option_data_list, demo_tag, dry_run=False):
        """Create IP Ranges and SubnetPool configurations for demo subnets.

        For each subnet, creates 2-3 IP Ranges within the prefix and optionally
        configures them with restricting client classes, evaluate-additional-classes,
        and pool-specific option data.

        Demonstrates correct KEA semantics:
        - Normal classes (only_in_additional_list=False) can be used as pool
          restrictions directly since they are globally evaluated.
        - only_in_additional_list classes can be used as pool restrictions ONLY
          when the parent subnet lists them in evaluate_additional_classes
          (which triggers their evaluation before pool selection).
        """
        self.stdout.write("\nCreating IP Ranges and SubnetPool configurations...")

        if not dhcp_subnets:
            self.stdout.write(self.style.WARNING("  Skipping SubnetPool creation - no subnets available"))
            return []

        import netaddr

        # Separate client classes by type for correct assignment
        normal_classes = [cc for cc in client_classes if not cc.only_in_additional_list]
        only_additional_classes = [cc for cc in client_classes if cc.only_in_additional_list]

        created_pools = []
        for subnet in dhcp_subnets:
            prefix_network = subnet.prefix.prefix
            if isinstance(prefix_network, str):
                prefix_network = netaddr.IPNetwork(prefix_network)

            # Skip if prefix is too small for multiple pools
            if prefix_network.size < 32:
                self.stdout.write(f"  Skipping {subnet}: prefix too small for demo pools")
                continue

            # Check if this prefix already has child IP ranges
            existing_ranges = subnet.prefix.get_child_ranges().count()
            if existing_ranges > 0:
                self.stdout.write(f"  Skipping {subnet}: already has {existing_ranges} IP range(s)")
                continue

            if dry_run:
                self.stdout.write(f"  [DRY-RUN] Would create IP ranges and pools for: {subnet}")
                continue

            network_addr = int(prefix_network.network)
            broadcast_addr = int(prefix_network.broadcast)
            usable_start = network_addr + 10  # Skip .0-.9 (network, router, static)
            usable_end = broadcast_addr - 5  # Leave .251-.255 (broadcast, reserved)
            usable_size = usable_end - usable_start

            if usable_size < 30:
                self.stdout.write(f"  Skipping {subnet}: not enough usable space for demo pools")
                continue

            # Split usable space into 2-3 pools with gaps between them
            pool_count = 2 if usable_size < 100 else 3
            pool_size = usable_size // (pool_count + 1)  # +1 for gaps
            gap_size = max(5, pool_size // 4)

            ip_ranges = []
            current_start = usable_start
            for p_idx in range(pool_count):
                pool_end = min(current_start + pool_size - 1, usable_end)
                if pool_end <= current_start:
                    break

                start_ip = netaddr.IPAddress(current_start)
                end_ip = netaddr.IPAddress(pool_end)
                prefix_len = prefix_network.prefixlen

                ip_range, range_created = IPRange.objects.get_or_create(
                    start_address=netaddr.IPNetwork(f"{start_ip}/{prefix_len}"),
                    end_address=netaddr.IPNetwork(f"{end_ip}/{prefix_len}"),
                    defaults={
                        "description": f"Demo pool {p_idx + 1} for {subnet.prefix}",
                    },
                )
                if range_created:
                    self.tag_object(ip_range, demo_tag)
                ip_ranges.append(ip_range)
                self.stdout.write(f"    Created IP Range: {str(start_ip)} - {str(end_ip)}")

                current_start = pool_end + gap_size + 1

            if not ip_ranges:
                continue

            # We demonstrate several patterns across the pools:
            #
            # Pool 0 (first pool): Restricted by a normal class (globally
            #   evaluated, so no special subnet config needed).
            #
            # Pool 1 (second pool): Restricted by an only_in_additional_list
            #   class — requires the parent subnet to list the class in
            #   evaluate_additional_classes so KEA evaluates it before pool
            #   selection. Also gets pool-level option data.
            #
            # Pool 2 (third pool, if exists): No restriction, but has
            #   evaluate_additional_classes at pool level to trigger extra
            #   class evaluation for clients in this pool.

            for p_idx, ip_range in enumerate(ip_ranges):
                pool_kwargs = {
                    "subnet": subnet,
                    "ip_range": ip_range,
                }
                pool_eval_classes = []
                pool_description = ""

                if p_idx == 0 and normal_classes:
                    # Scenario 1: Normal class as pool restriction
                    restricting_class = self.rng.choice(normal_classes)
                    pool_kwargs["client_class"] = restricting_class
                    pool_description = f"Restricted to '{restricting_class.name}' (globally evaluated class)"
                    self.stdout.write(f"    Pool {p_idx + 1}: restricted by normal class '{restricting_class.name}'")

                elif p_idx == 1 and only_additional_classes:
                    # Scenario 2: only_in_additional_list class as pool restriction
                    # Must add to subnet's evaluate_additional_classes first!
                    restricting_class = self.rng.choice(only_additional_classes)
                    pool_kwargs["client_class"] = restricting_class

                    # Ensure the parent subnet evaluates this class
                    subnet.evaluate_additional_classes.add(restricting_class)
                    self.stdout.write(
                        f"    Pool {p_idx + 1}: restricted by only-in-additional "
                        f"class '{restricting_class.name}' "
                        f"(added to subnet evaluate-additional-classes)"
                    )
                    pool_description = (
                        f"Restricted to '{restricting_class.name}' "
                        f"(only-in-additional-list — subnet triggers evaluation)"
                    )

                    # Also add pool-level option data
                    if option_data_list:
                        pool_opts = self.rng.sample(
                            option_data_list,
                            min(self.rng.randint(1, 2), len(option_data_list)),
                        )

                elif p_idx == 2:
                    # Scenario 3: No restriction, but pool-level evaluate-additional
                    if only_additional_classes:
                        pool_eval_classes = self.rng.sample(
                            only_additional_classes,
                            min(1, len(only_additional_classes)),
                        )
                        class_names = ", ".join(c.name for c in pool_eval_classes)
                        self.stdout.write(
                            f"    Pool {p_idx + 1}: no restriction, evaluate-additional classes: [{class_names}]"
                        )
                        pool_description = f"Open pool with additional class evaluation: {class_names}"
                    else:
                        pool_description = "Open pool (no restrictions)"
                        self.stdout.write(f"    Pool {p_idx + 1}: open (no restrictions)")
                else:
                    pool_description = "Open pool (no restrictions)"
                    self.stdout.write(f"    Pool {p_idx + 1}: open (no restrictions)")

                pool_kwargs["description"] = pool_description

                subnet_pool, pool_created = SubnetPool.objects.get_or_create(
                    subnet=subnet,
                    ip_range=ip_range,
                    defaults={k: v for k, v in pool_kwargs.items() if k not in ("subnet", "ip_range")},
                )

                if pool_created:
                    self.tag_object(subnet_pool, demo_tag)

                    # Set evaluate_additional_classes M2M
                    if pool_eval_classes:
                        subnet_pool.evaluate_additional_classes.set(pool_eval_classes)

                    # Set pool-level option data for scenario 2
                    if p_idx == 1 and option_data_list:
                        pool_opts = self.rng.sample(
                            option_data_list,
                            min(self.rng.randint(1, 2), len(option_data_list)),
                        )
                        subnet_pool.option_data.set(pool_opts)
                        self.stdout.write(f"      Added {len(pool_opts)} pool-level option data entries")

                created_pools.append(subnet_pool)

            self.stdout.write(f"  Configured {len(ip_ranges)} pool(s) for {subnet}")

        return created_pools

    def apply_subnet_features(self, dhcp_subnets, delivery_class, ddns_policy, demo_tag, dry_run=False):
        """Give the first demo subnets settings that show subnet features.

        - the first: timers, user-context, the delivery class in its additional classes, and
          the DDNS policy when there is one;
        - the second: reservation flags set on the subnet instead of inherited from the server.
        """
        subnets = [s for s in dhcp_subnets if demo_tag is not None and s.tags.filter(pk=demo_tag.pk).exists()]
        if dry_run or not subnets:
            return
        self.stdout.write("\nSetting subnet features on demo subnets...")

        first = subnets[0]
        valid = first.valid_lifetime or 3600
        first.renew_timer = valid // 2
        first.rebind_timer = valid * 7 // 8
        first.user_context = {"site": "demo-site-1", "contact": "noc@example.com"}
        if ddns_policy is not None:
            first.ddns_policy = ddns_policy
        if self.save_validated(first, f"settings of {first}"):
            features = "renew/rebind timers, user-context"
            if delivery_class is not None:
                first.evaluate_additional_classes.add(delivery_class)
                features += f", additional class '{delivery_class.name}'"
            if ddns_policy is not None:
                features += f", DDNS policy '{ddns_policy.name}'"
            self.stdout.write(f"  {first}: {features}")

        if len(subnets) > 1:
            second = subnets[1]
            second.reservations_in_subnet = True
            second.reservations_out_of_pool = False
            if self.save_validated(second, f"reservation flags of {second}"):
                self.stdout.write(f"  {second}: reservations in subnet, in-pool reservations allowed (overrides)")

    def assign_subnet_classes_to_servers(self, dhcp_subnets, dry_run=False):
        """Assign every class a demo subnet or its pools use to the subnet's server.

        The forms and the REST API accept only the server's classes on a subnet or pool, so
        demo data that lists others could not be edited there.
        """
        if dry_run:
            return
        for subnet in dhcp_subnets:
            server = subnet.server.get_ha_primary() or subnet.server
            used = set(subnet.evaluate_additional_classes.all())
            if subnet.client_class:
                used.add(subnet.client_class)
            for pool in subnet.subnet_pools.all():
                used.update(pool.evaluate_additional_classes.all())
                if pool.client_class:
                    used.add(pool.client_class)
            for client_class in used:
                client_class.servers.add(server)

    def create_static_reservations(self, dhcp_subnets, demo_tag, dry_run=False):
        """Create static reservations in the first two demo subnets, below their pools.

        Each pairs a new IPAM address with a standalone MAC address from the documentation
        range (00:00:5E:00:53:xx). An address already in IPAM is left alone: it may belong
        to a device, or to a demo server when the demo management network is a demo subnet.
        """
        self.stdout.write("\nCreating StaticReservation objects...")
        subnets = [s for s in dhcp_subnets if demo_tag is not None and s.tags.filter(pk=demo_tag.pk).exists()][:2]
        if dry_run:
            self.stdout.write("  [DRY-RUN] Would create static reservations in the first two demo subnets")
            return []

        reservations = []
        counter = 0
        for subnet in subnets:
            network = netaddr.IPNetwork(str(subnet.prefix.prefix))
            for offset in DEMO_RESERVATION_OFFSETS:
                counter += 1
                if network.size <= offset + 1:
                    continue
                host = network.network + offset
                vrf = subnet.prefix.vrf
                existing_ip = IPAddress.objects.filter(address__net_host=str(host), vrf=vrf).first()
                if existing_ip is not None:
                    reservation = StaticReservation.objects.filter(ip_address=existing_ip).first()
                    if reservation is not None:
                        reservations.append(reservation)
                        self.stdout.write(f"  Already exists: {host} -> {reservation.mac_address}")
                    else:
                        self.stdout.write(f"  Skipping {host}: already in IPAM")
                    continue

                ip_address = IPAddress.objects.create(
                    address=f"{host}/{network.prefixlen}", vrf=vrf, description="Demo static reservation"
                )
                self.tag_object(ip_address, demo_tag)

                # Reuse only a demo MAC address; NetBox allows several rows with one address
                mac_string = f"{DEMO_MAC_PREFIX}:{counter:02X}"
                mac_address = MACAddress.objects.filter(mac_address=mac_string, tags=demo_tag).first()
                mac_created = mac_address is None
                if mac_created:
                    mac_address = MACAddress.objects.create(
                        mac_address=mac_string, description="Demo static reservation"
                    )
                    self.tag_object(mac_address, demo_tag)

                reservation = StaticReservation(
                    subnet=subnet,
                    ip_address=ip_address,
                    mac_address=mac_address,
                    hostname=f"demo-host-{counter}",
                    source="demo",
                    external_id=f"demo-{subnet.pk}-{offset}",
                    description="Demo static reservation, out of pool",
                )
                if self.save_validated(reservation, f"reservation of {host}"):
                    self.tag_object(reservation, demo_tag)
                    reservations.append(reservation)
                    self.stdout.write(f"  Created: {host} -> {mac_address.mac_address} ({reservation.hostname})")
                    continue
                # Refused: drop what was created for it
                ip_address.delete()
                if mac_created:
                    mac_address.delete()
        return reservations
