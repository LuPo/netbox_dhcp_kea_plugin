---
title: Features
description: Detailed reference for every model and feature exposed by the plugin.
---

# Features

This page is the reference catalogue of every model and capability the plugin exposes. For task-oriented walkthroughs see [Usage](usage.md); for design-level explanations of specific patterns see the [Guides](guides/index.md).

## Core models

- **DHCP Servers** — ISC Kea DHCP server instances linked to NetBox `IPAddress` objects, with HA peer details and control socket configuration.
- **Vendor Option Spaces** — Named option spaces holding a vendor's suboptions, delivered through option 43 (vendor-encapsulated options) or option 125 (VIVSO, which needs the IANA enterprise number). See [Vendor options](#vendor-options).
- **Option Definitions** — Custom DHCP option definitions (Kea `option-def`).
- **Option Data** — DHCP option values (Kea `option-data`); attachable to servers, client classes, subnets, and subnet pools. Its page has a tab for each of the four, with a count, listing where the value is used.
- **Client Classes** — Client classification rules expressed as Kea test expressions. A server's configuration lists its classes by name, except that a class whose test uses `member('X')` comes after class X: Kea evaluates classes in the order they are listed, and refuses a `member()` of a class listed later.
- **Subnets** — Link NetBox `Prefix` rows to DHCP subnet configurations with pools, options and [boot fields](#boot-fields).
- **Subnet Pools** — Pool-level configuration attached to a NetBox `IPRange` inside a subnet, optionally class-restricted with its own option data.
- **Static Reservations** — Explicit host reservations pairing a NetBox `IPAddress` with a `MACAddress`. See [DHCP reservations](#dhcp-reservations).
- **Reservation Profiles** — Boot fields and client classes for the reservations of a group of hosts, picked as a config context picks its hosts, or attached to static reservations. See [Reservation profiles](#reservation-profiles).
- **HA Relationships** — High-availability groupings of DHCP servers (hot-standby, load-balancing, passive-backup).
- **Hooks and Hook Groups** — Kea hook libraries with their parameters, grouped and assigned to DHCP servers and D2 daemons. See [Hook libraries](#hook-libraries).
- **Stork Servers** — ISC Stork monitoring server instances (optional, gated by `enable_stork`).
- **Stork Agent Groups** — Stork agent configurations linking DHCP servers to a Stork monitoring server.
- **TSIG Keys, D2 Daemons, DDNS Domains, DDNS Server Overrides, DDNS Policies** — Kea 3.0+ Dynamic DNS modelling (optional, gated by `enable_ddns`).

## High Availability (HA)

- Modes supported: `hot-standby`, `load-balancing`, `passive-backup`.
- Per-server roles: `primary`, `secondary`, `standby`, `backup`.
- HA peer connection is split into discrete fields (address, port, TLS toggle); the full URL is reconstructed automatically for Kea config output.
- One source of configuration — every member of a relationship that has a primary is configured from the primary's subnets, client classes, global options and [boot fields](#boot-fields), so the members' generated configurations agree. Without a primary, each member is configured from its own, and its edit form, tabs and checks treat it as a server outside HA. Kea refuses an HA configuration without a primary, so the member's page shows what the relationship lacks.
- Subnets and client classes assigned to a non-primary member land on the relationship's primary — in the forms, the REST API and, for subnets, the CSV import. A member of a relationship that has no primary keeps them.
- **PKI identity for peer pinning** — each server carries a `pki_fqdn`, the DNS name its certificate is issued for. The reverse-proxy plan publishes it per peer so each Envoy pins exactly the peers in its own relationship by SAN, which is what keeps one HA cluster from accepting another's members. Chosen from a netbox-plugin-dns record when `enable_netbox_dns` is on, typed otherwise.
- **One owner for each shared setting** — lease handling, the reservation mode defaults, the DDNS queue size and the DDNS user context come from the primary, and the D2 daemon, DDNS updates and the DDNS policy from the relationship. A member's edit form leaves them out, its page shows the values in effect and where they come from, and the REST API refuses a change with a message that names the place. See [Settings the members share](usage.md#settings-the-members-share).
- **A Kea version per member** — a member with a version of its own runs it and the others follow the relationship, so a pair can be upgraded one host at a time. Each member gets a configuration for the Kea it runs. See [Kea version](usage.md#kea-version).
- **Control socket and Stork exporter on one port** — behind the reverse proxy, a server can publish both under a path on one shared port, e.g. `/control` and `/metrics` on 443, instead of a port each. The port is set on the HA relationship, the exporter's switch and path on the Stork agent group. See [One port with paths](usage.md#one-port-with-paths).
- **Relationship-level reverse proxy** — one toggle turns on the local Envoy sidecar pattern for every member (KEA binds loopback and dials local egress ports; the proxy owns TLS in both directions, so KEA never holds a certificate). It is deliberately all-or-nothing: a partly-proxied cluster cannot form an HA channel. Each server still sets its own **HA egress base port**, since loopback port availability is per host.
- **Shared HA basic-auth credentials** — one optional user/password pair on the relationship, not on each member. It is written onto every peer entry Kea receives, including each server's own, so every member requires the same secret on its HA listener and presents it when dialling its peers. Leaving it blank keeps the HA channel unauthenticated.
- Protection against orphaned configs — an HA change that would stop a server's subnets, client classes or global options from being served is refused: a primary giving up its role while it holds any, a server holding any joining under a primary as a non-primary member, and a server becoming primary while another member's are the ones being served.
- **Change primary** — one action on the relationship's page (or one API call) moves everything the primary holds to another member, hands over the settings the primary sets for every member, and swaps the two roles. See [Usage — Changing the primary](usage.md#changing-the-primary).
- A non-primary member's page carries an *HA Standby* badge and has no *Subnets*, *Global Option Data* or *Global Client Classes* tab, and its edit form names the primary its options and classes are managed on.

## Hook libraries

- **Hooks** — one row per Kea hook library: its file name, the Kea processes that may load it, and optional parameters as a JSON object. The standard Kea libraries are created when the plugin is installed; the form lets you change only the parameters and tags of those. A custom hook takes a file name or a full path.
- **Hook Groups** — a set of hooks, assigned to DHCP servers and, for `kea-dhcp-ddns` hooks such as GSS-TSIG, to D2 daemons. A server's `hooks-libraries` holds the hooks of its groups that `kea-dhcp4` may load, each library once. A group's `library_path` is empty by default, and the libraries render as bare file names such as `libdhcp_lease_cmds.so`.
- **HA libraries are added for you** — a member of an HA relationship gets `libdhcp_lease_cmds.so` and `libdhcp_ha.so`, the latter with the relationship's `high-availability` parameters, without either being in a group. Their directory follows the server's hook groups: the one directory all its groups share, else none, and for `libdhcp_lease_cmds.so` first of all the group that lists it.
- **`libdhcp_ha.so` comes from the HA relationship only** — Kea refuses the library without the relationship's parameters, so the catalogue has no hook for it, a hook can't name it, and a hook group never gives it to Kea. A custom hook that named it before this rule is left out of every configuration, and the [configuration problems](usage.md#configuration-problems) of the DHCP servers it is on say so until you delete it.

### What a library needs to load

Kea refuses a whole configuration when one of its hook libraries does not load, and some libraries don't load without parameters.

`libdhcp_ddns_tuning.so` and `libdhcp_ping_check.so` need a `parameters` map, even an empty one. Their entry gets `"parameters": {}` when the hook sets none, so both work with their defaults.

Four libraries need a parameter that only you can set:

| Library | Parameter | What it holds |
|---|---|---|
| `libdhcp_lease_query.so` | `requesters` | A list with at least one address that lease queries come from, such as `["192.0.2.10"]` |
| `libdhcp_flex_option.so` | `options` | A list of the options to add, change or remove. It may be empty. |
| `libdhcp_run_script.so` | `name` | The path of the script to run |
| `libdhcp_flex_id.so` | `identifier-expression` | The expression that gives a client's identifier. It may be empty, and Kea 3.2 and later load the library without it. |

A hook that lacks its parameter is an error among the [configuration problems](usage.md#configuration-problems) of every server that loads it. The hook's own page says which parameter is missing, whether or not anything loads the hook. The hook stays in the configuration, and saving it is not refused: it is only wrong once a server loads it. The hooks of a D2 daemon are checked the same way, though none of these four is a library `kea-dhcp-ddns` loads.

The check is that the parameter is there and of the right kind, a list or text. What it holds is left to Kea, which still refuses a requester that is not an address, or a script that is not on the host.

The plugin says nothing about the libraries that were not in the Kea builds the check ran on: `libddns_gss_tsig.so`, `libdhcp_cb_cmds.so`, `libdhcp_mysql.so`, `libdhcp_pgsql.so`, `libdhcp_rbac.so` and `libdhcp_user_chk.so`.

!!! note "Kea loads hook libraries from its hooks directory only"
    Kea 3.0 and later look a bare file name up in their hooks directory, and refuse a library anywhere else: `invalid path specified: '/usr/lib64/kea/hooks', supported path is '/usr/lib/x86_64-linux-gnu/kea/hooks'`. The directory differs between platforms, `/usr/lib64/kea/hooks` on RHEL and `/usr/lib/x86_64-linux-gnu/kea/hooks` on Debian and Ubuntu; `kea-dhcp4 -W` prints it, and the `KEA_HOOKS_PATH` environment variable overrides it. Leave a group's `library_path` empty and the same configuration works everywhere. If you set it, it has to be that directory.

## Control sockets

DHCP servers can be configured with Kea control sockets for management access:

- **HTTP control socket** — IP-validated address and port for the HTTP command channel.
- **Unix control socket** — Filesystem path for the Unix domain socket.
- **Dynamic form fields** — Selecting a control-socket type instantly shows or hides the relevant fields (uses the same HTMX pattern as NetBox's 802.1Q VLAN mode selector — no save or page reload required).
- **Authentication** — An HTTP control socket with a user gets HTTP basic authentication. Kea reads the user and password from [secret files](usage.md#secret-files), never from the configuration. The password is stored in NetBox (generated when left blank) and readable with `view_secret_dhcpserver`, or is an OpenBao reference. The form suggests `stork-api`: Stork's agent uses a user starting with `stork`.
- **Validation** — `ha_port` must differ from `ctrl_socket_http_port` when the HTTP control socket is enabled; `ha_address` and `ctrl_socket_http_address` must be valid IP addresses. A server running Kea 3.2 or later needs a user on its HTTP control socket.

The plugin emits Kea 3.0's plural `control-sockets` array (`socket-type: http` with `socket-address` / `socket-port`, and `socket-type: unix` with `socket-name`). The Control Agent (`kea-ctrl-agent`) is deprecated in Kea 3.0 and removed in Kea 3.2. The DHCP daemons open their HTTP and Unix control sockets themselves, which is what this block models, so the plugin renders no Control Agent configuration and a hook can't be loaded into one.

!!! warning "Kea 3.2 and later"

    Kea 3.2 refuses an HTTP control socket that has neither TLS nor authentication ("Unsecured HTTP control channel"), a clear-text user or password in its authentication, and a TSIG key whose `secret` is written into the configuration. The plugin renders every secret as a file, for every Kea version, so a configuration passes these checks once the HTTP control socket has a user. The plugin refuses to save a Kea 3.2 server whose HTTP control socket has none.

### Is a control socket necessary?

It depends entirely on what you want Kea to *do*. A control socket is **not** required to serve DHCP. It **is** required for the following:

| Use case | Control socket | Why |
|---|---|---|
| Plain DHCP leasing | Not needed | `kea-dhcp4` serves leases with no command channel at all. |
| **High Availability** | Not needed with the dedicated listener | HA peers communicate over HTTP. With the relationship's multi-threading and dedicated listener on, the defaults, each server's HA hook listens on its own `ha_address:ha_port`, apart from any control socket, and lease updates and HA state sync flow through it. |
| **Stork monitoring** | Required (Unix or HTTP) | The Stork agent connects to the daemon's control socket to pull config and statistics — a Unix socket is the usual local choice. Without it, Stork sees nothing. |
| **Live management** — `config-reload`, lease commands, statistics via the command API | Required | All command-channel operations go through it. If you only push a full config file and restart the service, you don't need it. |

!!! note "HA port vs. control-socket port"

    Each peer URL (`ha_url`) is the HA hook's own listener, `ha_address:ha_port`, which the dedicated listener provides. The plugin refuses an `ha_port` equal to `ctrl_socket_http_port`, as both would bind it. Without the dedicated listener, Kea takes HA traffic on the HTTP control socket instead, so keep the relationship's multi-threading and dedicated listener on.

!!! note "The HA listener takes only HA commands"

    The relationship's *Restrict commands*, on by default, renders `restrict-commands: true`: the HA listener then accepts only the commands peers send each other. Kea 3.2 made that its own default; the plugin renders it for every version, so a Kea 3.0 server behaves the same before and after an upgrade. Send `status-get`, `config-get`, lease commands and the like to the control socket, not to `ha_port`. Turning it off lets the HA listener take any command again, and Kea 3.2 logs a warning.

D2 daemons have their own separate control socket (`control_socket_path`) — see [Dynamic DNS (DDNS)](#dynamic-dns-ddns).

## Reservation modes

Kea's reservation-mode flags are supported at both the **server** (global) and **subnet** (per-subnet) level, following Kea's native inheritance model.

### Server-level defaults

Every DHCP server has three reservation-mode flags that surface in the `Dhcp4` global block:

| Flag | Default | Meaning |
|---|---|---|
| `reservations-global` | `False` | Look for host reservations in the global scope. |
| `reservations-in-subnet` | `True` | Look for host reservations within each subnet. |
| `reservations-out-of-pool` | `True` | Exclude reserved addresses from dynamic pool allocation. |

Defaults are configurable through `PLUGINS_CONFIG` — see [Configuration — Model defaults](configuration.md#model-defaults).

### `reservations-in-subnet`

Controls whether Kea looks for **subnet-scoped** host reservations (reservations attached to a
specific subnet) when servicing a request. The plugin emits each subnet's reservations inside
that subnet's config block unless `reservations-global` is in effect, whatever this flag says. Those reservations are discovered
automatically from NetBox — IP addresses assigned to device/VM interfaces and flagged Primary or
OOB (see [DHCP reservations](#dhcp-reservations)) — and, where configured, from explicit
host-reservation records. Set it to `False` only if a subnet should ignore subnet-level
reservations entirely (e.g. a pure dynamic subnet, or one relying solely on global reservations).

### `reservations-out-of-pool`

This is a **performance** switch, not a placement rule. It tells Kea where reservations live
relative to the dynamic pools:

- **`True` (plugin default)** — every reservation is guaranteed to be **outside** the dynamic
  pools, so Kea can skip the per-lease "is this pool address reserved for someone else?" check.
  On busy subnets this measurably reduces lease-time work.
- **`False`** — reservations **may sit inside** a pool, so Kea must check each in-pool lease
  against the reservation list before handing it out.

The plugin keeps its reservations **out of the pools** where it can. A computed pool leaves out
every address already in IPAM, and a static reservation inside an IP Range pool is refused
while the subnet enforces out-of-pool reservations. Derived reservations aren't refused, since
they come from devices and VMs: the server's
[configuration problems](usage.md#configuration-problems) list each one inside a pool. Keep
device and VM Primary/OOB IPs outside the IP Ranges used as pools. Keeping
`reservations-out-of-pool=True` therefore matches how the plugin models addressing and is the
recommended default. Only flip a subnet to `False` if you deliberately intend to reserve an
address that falls **inside** one of its dynamic pools.

!!! note "How the plugin keeps reservations out-of-pool"

    With `reservations-out-of-pool=True` (the default) the plugin actively keeps explicit
    reservations outside the dynamic pools:

    - the [provisioning endpoint](#allocate-and-reserve-provisioning) only ever allocates from the
      subnet's out-of-pool space (available addresses minus the dynamic pool ranges); and
    - a **manually-entered** Static Reservation whose address falls **inside a dynamic pool range
      is rejected** at validation time.

    Only *fixed* IP-Range pools can clash this way — when a subnet has no explicit IP Range, its
    computed pool is derived from the prefix's available space and automatically excludes every
    assigned (reserved) address. If a subnet sets `reservations-out-of-pool=False` to deliberately
    place an in-pool reservation, that validation steps aside and the in-pool address is accepted.

### Subnet-level overrides

Each subnet can inherit the server defaults or override them:

- **Inherit from server** *(default)* — The flag is omitted from the subnet config and Kea inherits from `Dhcp4`.
- **Yes / No** — Explicit override emitted in the subnet config.

Subnets also expose a `reservations_only` flag (not a Kea global) that disables dynamic pool generation entirely — only reserved hosts receive an IP.

### Global vs. subnet reservation placement

When `reservations-global` is effective for a subnet (either set explicitly or inherited from the server):

- Reservations are placed in the `Dhcp4.reservations` array **without** `ip-address` (only `hw-address` + `hostname`, and what its [reservation profiles](#reservation-profiles) give).
- The subnet's own `reservations` key is omitted.

When `reservations-global` is not active, reservations sit at the subnet level with full `ip-address`, `hw-address`, and `hostname`.

## Vendor options

A vendor's suboptions are defined in a **Vendor Option Space** and reach the client inside a carrier option. Which carrier is chosen on each Option Data row, through its **delivery**:

| Delivery | Carrier | What the plugin writes |
|---|---|---|
| Standard | none — the option is sent as itself | The option data, in its own option space. |
| Option 43 | `vendor-encapsulated-options` | The option 43 container and its definition, inside the client class. |
| Option 125 (VIVSO) | `vivso-suboptions` | The container with the space's enterprise number, inside the client class; suboptions in `vendor-<enterprise id>`. |

### Option 43

- **Attached to a client class** — the option 43 container and its definition are written only for option data on a client class. On a subnet, a pool or a server the suboption is rendered without them.
- **One definition per class** — each class carries its own `vendor-encapsulated-options` definition (`option-def` inside the class, which Kea accepts for option 43), encapsulating the class's vendor space. Classes for different vendors therefore coexist on one server. The suboption definitions stay in the global `option-def`.
- **One vendor space per class** — a client class can deliver a single vendor option space through option 43. The form and the REST API refuse option data from two.
- **Kea's built-in space** — a class whose option data use `vendor-encapsulated-options-space` gets no definition of its own; Kea's covers it.

For a value that differs per subnet, and for translating the ISC `dhcpd` `vendor-option-space` idiom, see [Guides — Vendor suboptions through option 43](guides/class-conditional-option-delivery.md#vendor-suboptions-through-option-43).

## Option data validation & IP source linking

### Type-based validation

Option Data values are validated against the option definition's type when CSV format is used:

- **IP addresses** — `ipv4-address`, `ipv6-address`, `ipv6-prefix` checked as proper addresses or prefixes.
- **Integers** — `uint8` / `uint16` / `uint32` / `int8` / `int16` / `int32` range-checked.
- **Booleans** — must be `true`, `false`, `0`, or `1`.
- **FQDN** — validated as a proper domain name.
- **Arrays** — definitions flagged `is_array=True` accept comma-separated values; single-value definitions reject multiples.

### IP source linking

For IP-typed options (e.g. `routers`, `ntp-servers`), the form takes the addresses from NetBox objects and has no Data field; CSV import and the REST API still accept typed addresses in `data`:

- **IPAM IP addresses** — link to NetBox IPAM `IPAddress` rows.
- **DNS A / AAAA records** — link to `netbox-plugin-dns` `Record` rows (requires `enable_netbox_dns: True`).
- **DNS CNAME records** — link to CNAME records; the chain is followed to target A records at config-generation time.

When IP sources are linked:

- IPs are resolved from the linked objects at Kea config-generation time.
- Changes to the linked address propagate automatically (no Django signals — the relationship is read at render time).
- Array-type options support multiple sources ordered by `ordinal`.
- Every source has to give addresses of the option's family: an IPv6 address in an `ipv4-address` option, or the reverse, is refused, as KEA would refuse the whole configuration. A CNAME is checked by what it resolves to when the option data is saved.
- A linked IP address or DNS record can't be deleted while an option uses it. If the sources resolve to no address, the option falls back to its stored `data`.

Enable netbox-dns integration:

```python
PLUGINS_CONFIG = {
    "netbox_dhcp_kea_plugin": {
        "enable_netbox_dns": True,
    },
}
```

## Boot fields

Next server (`siaddr`), server hostname (`sname`) and boot file name (`file`) are fields of the DHCPv4 packet's header, not options. Network-boot clients fetch the boot file from the next server over TFTP. Kea takes them globally, on a subnet, on a client class and on a host reservation, and so does the plugin:

- **On a DHCP server**, they go in the global `Dhcp4` section, as with dhcpd's global `next-server` and `filename`. In an HA relationship that has a primary, every member renders the primary's, as with its global options: a failover doesn't change where clients boot from. The edit form of the other members leaves them out, and the forms, the REST API and the import refuse them there. *Change primary* moves them to the new primary.
- **On a subnet**, every client of the subnet gets them, and a subnet's value wins over the global one.
- **On a client class**, only the clients that match it get them, e.g. PXE clients.
- **On a reservation profile**, the reservations of the hosts it matches get them, and the boot file name is a template rendered for each host. See [Reservation profiles](#reservation-profiles).

Kea's manual doesn't say which value a client gets when more than one of these sets a field. Kea 3.0.5 and 3.2.1 send the reservation's, else the value of the client's class, else the subnet's.

The next server is one of:

- **Next server (IPAM)**: an IPv4 address in NetBox IPAM. The configuration follows the address when it changes there, and the address can't be deleted while a server, subnet or class uses it. The REST API filters servers, subnets and classes by it, with `next_server_address_id`.
- **Next server**: a typed IPv4 address.

The edit form shows the typed field only while no IPAM address is chosen, and choosing one replaces a typed address. The REST API and the import refuse both. The server hostname holds at most 63 bytes and the boot file name 127, as the packet's fields do.

## DHCP reservations

A subnet's Kea host reservations come from two sources that are **merged** at config-emission time: reservations **auto-derived** from NetBox infrastructure, and **explicit Static Reservations** you (or an automation tool) create. The merged set is keyed by IP address — an explicit reservation **wins** over a derived one on the same address — and is emitted **ordered by IP**.

### Auto-derived reservations

The plugin auto-discovers reservations from NetBox IP address assignments:

- **Auto-discovery** — IP addresses assigned to device or VM interfaces and flagged as Primary IP or OOB IP are collected as Kea host reservations.
- **MAC address validation** — Only reservations carrying a `hw-address` (MAC on the interface) are included in the emitted Kea configuration. Kea requires either `hw-address` or `duid` on every reservation and will refuse to load any reservation where neither is set.
- **UI warnings** — The reservations tab highlights entries without a MAC in yellow with an explanatory note (they will be excluded from the generated config).
- **FHRP filtering** — FHRP group addresses are automatically excluded.
- **Per-subnet toggle** — the subnet's **Auto Reservations** flag (default **on**) controls whether derived reservations are merged in. Turn it off to emit *only* the subnet's explicit Static Reservations. It is `auto_reservations` in the REST API (where it is also a filter), in GraphQL and in the CSV import, and the subnet's page and list show it.

### Static reservations

`StaticReservation` is an explicit host reservation that pairs a native NetBox **IP address** with a native **MAC address** — no Device or VM modelling required. This suits endpoints known only by their MAC, such as records fed from a network access control (NAC) system.

- **Native objects** — `ip_address` references an `ipam.IPAddress`, `mac_address` a `dcim.MACAddress` (which may be a standalone MAC with no interface assignment). The reserved IP must fall within the subnet's prefix.
- **One MAC per subnet** — a database constraint plus validation prevent two reservations sharing the same MAC within a subnet (Kea rejects duplicate `hw-address` entries).
- **Hostname** — an optional per-reservation `hostname`; when blank it falls back to the first label of the IP's DNS name. Emitted as the Kea `hostname`.
- **Sync metadata** — `source` (a free-form origin tag, e.g. `nac`), `external_id` (the record's identifier in the originating system — globally unique), and `last_synced` support keeping reservations in step with an external source of truth.
- **In the UI** — managed under **DHCP Configuration → Static Reservations**, and surfaced (with a **Static** badge) alongside derived entries in each subnet's **Reservations** tab. The reservation form's IP-address picker is scoped to the selected subnet's prefix.

### Allocate-and-reserve provisioning

When the automation does *not* pick the address itself — it just needs *an* address for a MAC — the plugin exposes an atomic provisioning endpoint. Given a subnet and a MAC, NetBox allocates the next available **out-of-pool** address and creates the reservation in a single transaction:

- **Server-side allocation** — the lowest available out-of-pool address (per the subnet's effective `reservations-out-of-pool` policy — see [Reservation modes](#reservation-modes)) is chosen and created as an `IPAddress`; the **gateway** (`routers_option_offset`) is never handed out.
- **Concurrency-safe** — the subnet's prefix row is locked for the duration, so two simultaneous callers can never receive the same address.
- **Idempotent** — pass an `external_id` and a retry returns the *existing* reservation (HTTP `200`) instead of allocating again (`201`), so a sync source can replay safely.
- **Capacity-aware** — when the subnet has no out-of-pool room (e.g. `reservations-out-of-pool = True` with no dedicated pool range), the call is rejected rather than encroaching on the dynamic pool.

See [Usage — Static reservation provisioning](usage.md#static-reservation-provisioning) for the API call, and the [GraphQL API](graphql.md) to read reservations and each subnet's remaining free-address count in one request.

### Reservation profiles

A Kea reservation takes more than an address and a name: `next-server`, `server-hostname`, `boot-file-name`, and `client-classes`, the classes Kea assigns to the host whatever their test says. A **Reservation Profile** gives these to the reservations of a group of hosts, derived and static alike. It models a `dhcpd.conf` host declaration that has its own `filename` or its own option, such as switches that fetch a configuration file named after their MAC address. For a walkthrough see [Guides — Boot file and firmware per host](guides/boot-file-and-firmware-per-host.md).

**Which hosts.** A profile picks hosts by manufacturer, device type, role, platform, site, tenant and tag, as a NetBox config context does:

- A host matches when it has one of the picked values in **every** field that has any. Device types `ES-24` and `ES-48` with site `Site A` match both models, at that site only.
- A picked role or platform also stands for the roles and platforms under it.
- Virtual machines match on role, platform, site, tenant and tag. A profile that picks a manufacturer or a device type matches no virtual machine.
- A profile that picks nothing matches no host: it applies only to the static reservations it is attached to.
- An object a profile picks cannot be deleted while the profile picks it. A profile that lost every value of one field would match on its other fields alone, and reach more hosts. NetBox names the profiles, as for any object in use.

The profile's page counts the devices and virtual machines it matches, among those you may view, and links to NetBox's lists of them.

A **static reservation** has a *Profiles* field, for a host NetBox has no device for, such as a printer known by its MAC address. When its IP address is assigned to an interface of a device or a virtual machine, the reservation also gets the profiles that match that host.

**What they get.**

- **Next server and server hostname**, as on a subnet: see [Boot fields](#boot-fields).
- **Boot file name**, a Jinja2 template rendered for each reservation, e.g. `cfg/{{ mac.format() }}.cfg`.
- **Client classes**, which carry the options for these hosts. Such a class needs no test and no server: the reservation assigns it, and a server's configuration defines every class its reservations name. Kea does not evaluate a class without a test, so only the hosts whose reservations name it get it (checked on Kea 3.0.5 and 3.2.1). A class that has a test is defined **without it** on a server that has the class for its reservations only, so no other client of that server gets it. On a server the class is assigned to, it keeps its test, and the clients that match the test get it too.

The template has these variables, and the filters NetBox gives its own templates:

| Variable | Value |
|---|---|
| `mac` | The reservation's MAC address. `{{ mac }}` gives `00:00:5E:00:53:11`, `{{ mac.format() }}` gives `00-00-5E-00-53-11`, and `{{ mac \| lower }}` gives lower case. |
| `primary_mac` | The MAC address of the interface with the primary IPv4 address of the device or virtual machine, when the reservation is for another of its addresses, such as the out-of-band one. Otherwise the same as `mac`. |
| `hostname` | The reservation's hostname. |
| `ip` | The IPAM address: `{{ ip.address.ip }}` gives `192.0.2.11`. |
| `interface` | The interface the address is on. Empty for a static reservation whose address is on none. |
| `device`, `virtual_machine` | The host, e.g. `{{ device.name }}` or `{{ device.serial }}`. Both are empty for a static reservation whose address is on no interface. |

A template reads the fields of these objects and of the objects they point at, such as `{{ device.site.slug }}` or `{{ device.device_type.model }}`. It cannot go through a list of related objects, such as `{{ device.interfaces }}` or `{{ device.tags }}`, and it can neither run queries of its own nor change the database: such a template fails for every reservation. Two things follow:

- What a template follows to in so many words, as `{{ device.site.slug }}` does, is loaded in one query for all its reservations. The host's config context, `{{ device.get_config_context() }}`, takes a few queries for each reservation.
- A template reads any field of the host, whatever its author may view in NetBox, and the result shows in the configuration. Give the permission to change reservation profiles accordingly.

The rendered name can have at most 127 bytes, as the packet's field does. Where a template fails for a reservation, for a name too long or a variable that doesn't exist, that reservation gets no boot file name, and the profile is listed once among the server's [configuration problems](usage.md#configuration-problems) with the number of reservations and one of them as an example. A template with a syntax error is refused when the profile is saved.

**Several profiles on one host** are merged by **weight**, the higher first, and by name at the same weight:

- Next server, server hostname and boot file name each come from the first profile that sets it.
- The client classes of all of them are combined, those of the first profile first. Kea takes an option from the first class in a reservation's list that sets it (checked on Kea 3.0.5 and 3.2.1), so a profile with a higher weight overrides the same option of a lower one, for the hosts it matches.

**Options go through client classes.** A reservation profile holds no option data of its own. For an option 125 (VIVSO) suboption, tick *Always send* on the option data: Kea puts a suboption into option 125 only then, and sends option 125 to a client that asks for it.

**Where it shows.** A subnet's *Reservations* tab has a *Profiles* column, and next to the table the reservations as Kea gets them, with what the profiles give. A static reservation's page shows its reservation the same way. A client class's page lists the profiles that give it. Profiles are under *DHCP Configuration → Reservation Profiles*, in the REST API (`reservation-profiles/`), in GraphQL and in the import and export.

## DHCP relay support

The plugin surfaces DHCP relay target information so it can be consumed by Layer 3 network device configuration (the classic `ip helper-address` line).

- **Integrated with the Prefix API** — query `/api/ipam/prefixes/{id}/` to receive relay targets inline.
- **Dedicated lookup endpoint** — query by prefix CIDR with VRF support.
- **HA-aware** — returns all server IPs in an HA relationship so redundant helpers can be configured downstream.

See [Usage — Relay configuration](usage.md#relay-configuration) for the API examples and vendor snippets.

## Stork monitoring integration

When [`enable_stork: True`](configuration.md#core-settings) (the default):

- Full management of ISC Stork server and agent group configurations from NetBox.
- Generates environment files suitable for `/etc/stork/server.env` and `/etc/stork/agent.env`.
- Configurable log levels (`DEBUG`, `INFO`, `WARN`, `ERROR`) on server and agent.
- Prometheus exporter settings per agent group: bind address, port, per-subnet statistics toggle.
- TLS and authentication options for Stork server connections.
- All `text/plain` config endpoints are Ansible-friendly via `ansible.builtin.uri` — see [Usage — Stork configuration](usage.md#stork-configuration).

To disable Stork entirely, set `enable_stork: False` in `PLUGINS_CONFIG`.

## Dynamic DNS (DDNS)

Optional Kea 3.0+ DDNS support — models the `kea-dhcp-ddns` (D2) configuration surface and the `ddns-*` policy knobs `kea-dhcp4` renders at server / subnet / pool scope.

Gated by `enable_ddns: True` and requires `enable_netbox_dns: True` (zones and nameservers are sourced from `netbox-plugin-dns`; TSIG keys are plugin-local).

### Models

- **`TSIGKey`** — RFC 2845 keys with algorithm choices (`HMAC-MD5` / `SHA1` / `SHA224` / `SHA256` / `SHA384` / `SHA512`), optional digest-bits truncation, and a pluggable `secret_backend` registry (`plaintext` stores the secret; `vault` emits a reference for the deployment to substitute). Paste the base64 secret or the key statement `tsig-keygen` prints, or leave the secret empty and the plugin generates one on save. A value that isn't base64 is refused, as is a key statement for another algorithm. Plaintext reveal is gated by the `view_secret_tsigkey` permission — on the key itself and in every rendered D2 configuration.
- **`D2Daemon`** — the D2 settings a server or HA relationship points at: listener, control socket, NCR transport, DNS server timeout, hooks. `listener_mode` chooses between **local** (D2 on `127.0.0.1` on every DHCP host, each configured with only its own server's domains) and **remote** (one shared instance pinned to an IPAM record, serving every server that uses it). Hook groups can attach `kea-dhcp-ddns` hooks such as GSS-TSIG.
- **`DDNSDomain`** — how D2 updates one `netbox_dns.Zone`: its TSIG key and nameserver settings. A domain is **not** attached to a daemon; it is scoped to every server, one HA relationship or one DHCP server, and the narrowest scope wins for a server. That gives each HA pair its own key for a shared zone, while one key can still serve several servers. Forward / reverse direction is derived from the zone name. Authoritative nameserver IPs are resolved from the A / AAAA records of the zone's `NameServer` rows. The create form is multi-zone — pick any combination of forward and reverse zones in one shot.
- **`DDNSServerOverride`** — the port and TSIG key for one nameserver's entries in a domain's `dns-servers`. Without one, a server is sent updates on port 53 under the domain's key.
- **`DDNSPolicy`** — reusable `ddns-*` override group attachable at server / subnet / pool scope (`ddns-send-updates`, `ddns-override-no-update`, `ddns-replace-client-name`, `ddns-generated-prefix` / `-qualifying-suffix`, `hostname-char-set` / `-replacement`, conflict-resolution mode, TTL knobs). All fields nullable — only the keys you set are emitted, kebab-cased.

### DDNS in an HA relationship

The members of an HA relationship take `d2_daemon`, `ddns_enable_updates` and `ddns_policy` from the relationship, so they agree on the D2 target and the policy. A member's own are not used, also where the relationship sets none: the member's page then says that it sends no updates. `ddns_max_queue_size` and `ddns_user_context` come from the primary. Kea picks the source address of its updates itself. A server's page shows the values in effect, each marked *from HA relationship* or *from primary* where it is not the server's own.

### Derived D2 domains

A server's D2 domains are worked out from what it hands out, the way D2 itself matches names:

- **forward** — the `ddns-qualifying-suffix` in effect for each subnet and pool that sends updates (pool → subnet → server policy) picks the domain whose zone is its longest match;
- **reverse** — each such subnet's prefix picks every reverse zone it overlaps, so a `/22` brings in its four `/24` zones;
- **always included** — a domain scoped to the server or its HA relationship can be included regardless, e.g. for client-supplied names.

Nothing else reaches the host: another site's zones and TSIG keys stay off it. A suffix or subnet no domain covers is listed as a warning — D2 would drop those updates. The server's *D2 Configuration* tab shows each domain and what brought it in.

### Local-D2 redundancy (recommended for HA)

Set `listener_mode: local` on the `D2Daemon` used by an HA pair, then deploy `kea-dhcp-ddns` on every peer host. Peers serve the same subnets, so they derive the same domains. Each peer's `kea-dhcp4` posts NCRs to its own `127.0.0.1:53001`. If the active peer reboots, the standby's local D2 takes over with zero DDNS gap.

### Kea config emission rules

No Python-side merging of override hierarchies. Each non-null `DDNSPolicy.to_kea_overrides()` is emitted verbatim at the JSON level the policy is attached to:

- server-level → `Dhcp4` root
- subnet-level → subnet dict
- pool-level → pool dict (Kea 2.7.6+)

Kea resolves the precedence chain itself when processing packets. Client classes take no `ddns-*` keys at all — Kea's parser refuses the whole configuration on one — so a policy for a group of clients belongs on the pool those clients draw from.

### Bulk edit + quick-add

- `DDNSDomain` has a bulk-edit form for setting `tsig_key` / `always_include` on many rows at once.
- The `tsig_key` field on the DDNS Domain form carries a `+` quick-add button so a new key can be created inline without leaving the form.

## NetBox integration

- DHCP Configuration panel on Prefix detail pages.
- Direct integration with NetBox's Prefix API (adds the `dhcp_config` field).
- Full REST API surface for every model.
- Tag support on every model.
- Change logging and audit trail.
- Bulk import / export through NetBox's standard CSV machinery. A list's *All Data* export is the CSV file its import reads, so it can be imported back ([Import and export](usage.md#import-and-export)).
