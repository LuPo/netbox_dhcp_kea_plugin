---
title: GraphQL API
description: Query the plugin's DHCP objects and traverse to native NetBox objects through NetBox's GraphQL endpoint.
---

# GraphQL API

The plugin registers types in NetBox's GraphQL schema, so you can query DHCP objects and
traverse to the related native NetBox objects (prefixes, IP addresses, IP ranges, services) in a
single request. This is convenient for provisioning and automation tools that need, for example,
to find the Kea subnets for a given prefix role and read their server and pools at once.

## Endpoint and authentication

- **Endpoint:** `POST /graphql/`
- **Auth:** a NetBox **API token** (`Authorization: Bearer nbt_<key>.<token>`; a legacy v1 token is sent as `Token <token>`) or an authenticated session.
- **Field naming:** NetBox runs strawberry with `auto_camel_case=False`, so all field and query
  names are **snake_case** exactly as shown below.

## Query roots

Each exposed model provides a single-object lookup and a `_list` field (the list field accepts
`filters` and `pagination`):

| Query root | Returns |
|---|---|
| `netbox_dhcp_kea_dhcp_server` / `_list` | DHCP servers |
| `netbox_dhcp_kea_subnet` / `_list` | Subnets |
| `netbox_dhcp_kea_subnet_pool` / `_list` | Subnet pools |
| `netbox_dhcp_kea_client_class` / `_list` | Client classes |
| `netbox_dhcp_kea_static_reservation` / `_list` | Static (explicit) host reservations |
| `netbox_dhcp_kea_reservation_profile` / `_list` | Reservation profiles |
| `netbox_dhcp_kea_ha_relationship` / `_list` | HA relationships |
| `netbox_dhcp_kea_option_data` / `_list` | Option data |
| `netbox_dhcp_kea_option_definition` / `_list` | Option definitions |
| `netbox_dhcp_kea_vendor_option_space` / `_list` | Vendor option spaces |
| `netbox_dhcp_kea_hook` / `_list` | Hooks |
| `netbox_dhcp_kea_hook_group` / `_list` | Hook groups |
| `netbox_dhcp_kea_stork_server` / `_list` | Stork servers *(Stork)* |
| `netbox_dhcp_kea_stork_agent_group` / `_list` | Stork agent groups *(Stork)* |
| `netbox_dhcp_kea_tsig_key` / `_list` | TSIG keys *(DDNS)* |
| `netbox_dhcp_kea_d2_daemon` / `_list` | D2 daemons *(DDNS)* |
| `netbox_dhcp_kea_ddns_domain` / `_list` | DDNS domains *(DDNS)* |
| `netbox_dhcp_kea_ddns_server_override` / `_list` | DDNS server overrides *(DDNS)* |
| `netbox_dhcp_kea_ddns_policy` / `_list` | DDNS policies *(DDNS)* |

!!! note "Scope"
    Every object of the plugin has a query root. The DDNS roots exist only with
    [`enable_ddns`](configuration.md#core-settings) on and the Stork roots only with
    `enable_stork` on, like their REST routes. So that they are out of the schema when off, the
    other types have no field that leads to them: read a DHCP server's Stork agent group from the
    agent group (`servers`), and its D2 daemon and DDNS policy from those (`servers`).

## Types and traversals

Each type exposes its own scalar fields plus typed relations you can traverse — both to other
plugin types and to **native NetBox types**:

| Type | Native traversals | Plugin traversals |
|---|---|---|
| `DHCPServerType` | `ip_address` → IPAM IP address, `service` → IPAM service | `subnet_items` → subnets, `ha_relationship`, `client_classes`, `option_data` (its global options), `hook_groups` |
| `SubnetType` | `prefix` → IPAM prefix (→ `role`, `scope`) | `server`, `client_class`, **`pools`** (all emitted pools — see [Computed fields](#computed-fields)), `subnet_pools` (configured pools only), `static_reservations`, `option_data` |
| `SubnetPoolType` | `ip_range` → IPAM IP range | `subnet`, `client_class`, `option_data` |
| `ClientClassType` | — | `servers`, `option_data`, `reservation_profiles` (the profiles that give it) |
| `StaticReservationType` | `ip_address` → IPAM IP address, `mac_address` → DCIM MAC address | `subnet`, `profiles` (the reservation profiles attached to it) |
| `ReservationProfileType` | what it picks: `manufacturers`, `device_types`, `roles`, `platforms`, `sites`, `tenants`, `host_tags` → the DCIM, tenancy and tag objects; `next_server_address` → IPAM IP address | `client_classes`, `static_reservations` (the ones it is attached to) |
| `DHCPHARelationshipType` | — | `servers` (its members); computed `effective_kea_version`, the version of the members that set none |
| `OptionDataType` | — | `definition`, `vendor_option_space`, and where it is used: `dhcp_servers`, `subnet_items`, `pool_configs`, `client_classes`; computed `name`, `code`, `kea_space` |
| `OptionDefinitionType` | — | `vendor_option_space`, `option_data_instances` |
| `VendorOptionSpaceType` | `manufacturer` → DCIM manufacturer | `option_definitions`, `option_data_instances` |
| `HookType` | — | `hook_groups` (`allowed_processes` is a list, `parameters` JSON) |
| `HookGroupType` | — | `hooks`, `servers` |
| `StorkServerType` | `ip_address` → IPAM IP address | `agent_groups`; computed `endpoint_url` |
| `StorkAgentGroupType` | — | `stork_server`, `servers` |
| `D2DaemonType` | `ip_address` → IPAM IP address | `hook_groups`; computed `servers` (the DHCP servers using it) |
| `DDNSDomainType` | `zone` → netbox-dns zone | `dhcp_server`, `ha_relationship`, `tsig_key`, `server_overrides`; computed `is_reverse`, `scope`, `ha_relationship_id` (`always_include` is a Boolean field) |
| `DDNSServerOverrideType` | `nameserver` → netbox-dns nameserver | `ddns_domain`, `tsig_key` |
| `DDNSPolicyType` | — | `servers`, `subnets`, `pools` |
| `TSIGKeyType` | — | — |

!!! note "No secrets in GraphQL"
    `TSIGKeyType` exposes the key's name, algorithm, backend and `secret_ref`, never the
    plaintext secret. `DHCPHARelationshipType` exposes the basic-auth user, backend and
    `ha_basic_auth_password_ref`, never the password, and `DHCPServerType` has no control socket
    credentials. GraphQL has no equivalent of the REST API's per-field `view_secret_*` checks, so
    these fields are left out rather than gated.

`DHCPServerType` gives what a server has stored. For a member of an HA relationship, the
reservation mode defaults, `min_valid_lifetime`, `allocator` and `adaptive_lease_time_threshold`
in effect are those of the primary: read them from the server with `ha_role: "primary"` among
`ha_relationship { servers }`. The REST API returns the values in effect. See
[Settings the members share](usage.md#settings-the-members-share).

`OptionDataType` has three computed fields beside the stored ones: `name` and `code` come from
the option's definition, and `kea_space` is the option space Kea gets the option in
(`vendor-<enterprise id>` when it is sent in option 125, else its vendor option space, else its
own space).

`StaticReservationType` also exposes the reservation's stored fields — `hostname`, `source`,
`external_id`, `last_synced`, `description`. Filter the list root by `subnet`, `ip_address`, or
`mac_address` (e.g. find the reservation for a known MAC across the estate).

!!! warning "Use `pools`, not `subnet_pools`, to list a subnet's pools"
    These are **two different fields** and the difference matters:

    - **`pools`** *(computed)* — **every** pool the subnet emits, configured or not, each with a
      `configured` flag. **This is the one you almost always want.**
    - **`subnet_pools`** *(raw relation)* — only the **`SubnetPool` config objects**, which exist
      solely when an operator has *configured* a pool (to attach a client class, extra classes, or
      option data to an IP Range). It is **sparse**: a subnet with a plain dynamic pool and no such
      config returns `[]` — so it will **not** show that pool.

### Computed fields

`SubnetType` exposes two computed fields beyond the stored columns:

- **`available_out_of_pool_count: Int`** — how many addresses can still be allocated for a
  **static reservation** on the subnet. It starts from the prefix's available IPs (NetBox already
  excludes assigned IPs and the network/broadcast), then applies the subnet's **effective
  `reservations-out-of-pool`** policy (which inherits from the DHCP server when not set on the
  subnet):
    - the dynamic pool does **not** constrain reservations — `reservations_only` (there is no
      pool) or `reservations-out-of-pool = False` (in-pool reservations are allowed; Kea resolves
      any overlap at runtime) → **every** available address counts, including when no IP Range is
      defined;
    - `reservations-out-of-pool = True` (reservations must stay out of pool) → the subnet's
      dynamic pool ranges are subtracted; with no IP Range the pool spans the available space, so
      the count is `0`.

  This lets the caller show, per subnet, how many addresses can still be reserved — without
  fetching the address list.

- **`pools: [SubnetPoolEntryType!]`** — every DHCP pool the subnet emits, in one list, whether or not
  it has a `SubnetPool` config. Each entry has:
    - `pool_range: String` — the emitted `"start - end"` range;
    - `configured: Boolean` — `true` when a `SubnetPool` config is attached to the backing IP
      Range, `false` for a bare IP-Range pool or a computed pool;
    - `ip_range: IPRangeType` — the backing IPAM IP Range (`null` for computed pools that have no IP
      Range);
    - `config: SubnetPoolType` — the attached config when `configured` (else `null`).

  Pools come from the subnet's `mark_utilized=False` child IP Ranges; when none are defined, the
  computed pool(s) from the available/usable space are returned instead (always `configured:
  false`). A `reservations_only` subnet emits no pools.

### Filtering

List fields accept a `filters` argument. Plugin filters include relation filters into native
NetBox filters — most usefully `SubnetFilter.prefix`, which lets you filter subnets by their
prefix's **role** and **scope/site**:

```graphql
query {
  netbox_dhcp_kea_subnet_list(
    filters: { prefix: { role: { name: { exact: "Workstations" } } } }
  ) {
    prefix { prefix }
  }
}
```

The other filters with relations: DHCP servers by `ha_relationship`; option data by
`definition`, `vendor_option_space` and `dhcp_servers`; option definitions by
`vendor_option_space`; hook groups by `hooks` and `servers`; Stork agent groups by
`stork_server`; reservation profiles by `client_classes`, and by `weight`. Every object that has a name is filtered by `name` (option data by
`distinctive_name`), with the string lookups `exact`, `i_contains`, `starts_with` and the like:

```graphql
query {
  netbox_dhcp_kea_option_data_list(
    filters: { vendor_option_space: { name: { exact: "example-phones" } } }
  ) {
    distinctive_name
    name
    code
    kea_space
    data
    dhcp_servers { name }
    subnet_items { prefix { prefix } }
    client_classes { name }
  }
}
```

## Worked example

Find the Kea subnets whose prefix role is `Workstations` **and** whose prefix is scoped to a
**Site**, and read — in one request — each one's prefix and site, owning server, dynamic pools,
and how many addresses are free for a static reservation:

```graphql
query {
  netbox_dhcp_kea_subnet_list(
    filters: {
      prefix: {
        role: { name: { exact: "Workstations" } }
        scope_type: { app_label: { exact: "dcim" }, model: { exact: "site" } }
      }
    }
  ) {
    prefix {
      prefix
      role { name }
      scope {
        ... on SiteType { name slug }
      }
    }
    server {
      name
      ip_address { address }
    }
    pools {
      pool_range
      configured
      ip_range { start_address end_address }
      config { id }
    }
    available_out_of_pool_count
  }
}
```

`prefix.scope_type` is a **content-type** filter, so `{ model: { exact: "site" } }` restricts the
result to Site-scoped prefixes — which is why each `scope` below resolves to a `SiteType` and is
read with the `... on SiteType` fragment alone. In general `scope` is a **union**: a prefix may
instead be scoped to a Location, Region, or Site Group, or be unscoped (`null`). To handle those,
drop the `scope_type` filter and query each variant with `__typename`, then dispatch in the client
(e.g. `scope.name` for a `SiteType`, `scope.site.name` for a `LocationType`). Response:

```json
{
  "data": {
    "netbox_dhcp_kea_subnet_list": [
      {
        "prefix": {
          "prefix": "192.0.2.0/24",
          "role": { "name": "Workstations" },
          "scope": { "name": "Headquarters", "slug": "hq" }
        },
        "server": { "name": "dhcp-1", "ip_address": { "address": "192.0.2.10/24" } },
        "pools": [
          {
            "pool_range": "192.0.2.50 - 192.0.2.200",
            "configured": true,
            "ip_range": { "start_address": "192.0.2.50/24", "end_address": "192.0.2.200/24" },
            "config": { "id": "42" }
          }
        ],
        "available_out_of_pool_count": 101
      },
      {
        "prefix": {
          "prefix": "198.51.100.0/24",
          "role": { "name": "Workstations" },
          "scope": { "name": "Branch Office", "slug": "branch" }
        },
        "server": { "name": "dhcp-2", "ip_address": { "address": "192.0.2.11/24" } },
        "pools": [
          {
            "pool_range": "198.51.100.200 - 198.51.100.250",
            "configured": false,
            "ip_range": { "start_address": "198.51.100.200/24", "end_address": "198.51.100.250/24" },
            "config": null
          }
        ],
        "available_out_of_pool_count": 203
      }
    ]
  }
}
```

`pools` lists every pool each subnet emits with a `configured` flag: subnet 1's pool has a
`SubnetPool` config attached (`configured: true`, `config` populated), while subnet 2's is a bare
IP-Range pool (`configured: false`, `config: null`). Use `subnet_pools` instead if you only want
the configured ones.

The `available_out_of_pool_count` values above assume the default **`reservations-out-of-pool =
True`**, under which it reflects only out-of-pool space: subnet 1 has a 151-address pool and
holds both servers' addresses, which IPAM counts as used (`254 − 151 − 2 = 101`), and subnet 2
a 51-address pool (`254 − 51 = 203`). With
`reservations-out-of-pool = False` (in-pool reservations allowed) each would instead report every
available address. See [Computed fields](#computed-fields).

Example call with a token (one inline fragment on the scope union):

```bash
curl -s https://netbox.example.com/graphql/ \
  -H "Authorization: Bearer $NETBOX_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"query": "{ netbox_dhcp_kea_subnet_list { prefix { prefix scope { ... on SiteType { name } } } available_out_of_pool_count } }"}'
```

### Reading host reservations

Look up the reservation for a known MAC and read its allocated address, owning subnet, and sync
metadata in one request:

```graphql
query {
  netbox_dhcp_kea_static_reservation_list(
    filters: { mac_address: { mac_address: { exact: "00:53:00:11:22:33" } } }
  ) {
    hostname
    source
    external_id
    ip_address { address dns_name }
    subnet { prefix { prefix } server { name } }
  }
}
```

Or list every reservation on a subnet (explicit only — the merged, derived-plus-explicit set that
Kea receives is rendered by the server's `kea-config` endpoint, not GraphQL):

```graphql
query {
  netbox_dhcp_kea_subnet_list(filters: { prefix: { prefix: { exact: "192.0.2.0/24" } } }) {
    prefix { prefix }
    available_out_of_pool_count
    static_reservations {
      hostname
      ip_address { address }
      mac_address { mac_address }
    }
  }
}
```

Read the reservation profiles, what each picks and what it gives. Which hosts a profile matches, and
the boot file name rendered for each, are in the server's `kea-config`, not in GraphQL:

```graphql
query {
  netbox_dhcp_kea_reservation_profile_list(filters: { name: { starts_with: "es24" } }) {
    name
    weight
    boot_file_name
    device_types { model }
    host_tags { name }
    client_classes { name option_data { distinctive_name data } }
    static_reservations { hostname ip_address { address } }
  }
}
```

### Reading a server's options, classes and hooks

One request gives what a DHCP server is configured with beside its subnets: its HA relationship
and the other members, its global options, its client classes with their options, and its hook
libraries.

```graphql
query {
  netbox_dhcp_kea_dhcp_server_list(
    filters: { ha_relationship: { name: { exact: "dhcp-hq" } } }
  ) {
    name
    ha_role
    ha_relationship { name mode servers { name ha_role } }
    option_data { name code kea_space data }
    client_classes { name test_expression option_data { name data } }
    hook_groups { name hooks { library_name parameters } }
  }
}
```

In an HA relationship the primary's options, classes and subnets configure every member, so they
are in the primary's answer; the other members normally have none of their own.

!!! tip "REST is still available"
    The same objects remain available through the [REST API](usage.md#rest-api-endpoints). Use
    GraphQL when you want to fetch related objects in one round-trip; use REST for simple CRUD or
    the config-generation endpoints.
