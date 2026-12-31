---
title: Usage
description: Task-oriented walkthroughs — quick start, relay configuration, Kea config generation, Stork env files, demo data.
---

# Usage

## Quick start

1. **Create DHCP servers** — Navigate to *DHCP KEA → DHCP Servers* and add your Kea server instances.
2. **Configure HA** *(optional)* — Set up HA relationships, assign server roles, configure HA peer address / port / TLS, and optionally set the relationship's shared basic-auth credentials.
3. **Configure control sockets** *(optional)* — Enable HTTP and/or Unix control sockets on DHCP servers.
4. **Configure Stork** *(optional)* — Set up Stork servers and agent groups for monitoring.
5. **Define options** — Create option definitions for vendor-specific options, or use standard DHCP options.
6. **Create option data** — Define option values to apply to servers, client classes, subnets or pools. See [Guides — Class-conditional option delivery](guides/class-conditional-option-delivery.md) for the right attachment scope.
7. **Set up client classes** — Configure client classification rules with Kea test expressions, and assign each class to the servers that use it (*Servers*). A subnet or pool can only use classes of its own server.
8. **Create subnets** — Link NetBox prefixes to DHCP servers, with pools and options. For a worked example, see [Guides — Wireless controller per subnet](guides/wireless-controller-per-subnet.md).

## Relay configuration

When configuring DHCP relay on Layer 3 switches or routers, you need the DHCP server IP addresses to use as helper addresses. The plugin exposes this through three equivalent endpoints.

### Method 1 — query the Prefix API directly

The plugin extends NetBox's Prefix API with a `dhcp_config` field:

```bash
GET /api/ipam/prefixes/{id}/
```

```json
{
    "id": 123,
    "prefix": "10.0.100.0/24",
    "vrf": null,
    "dhcp_config": {
        "server": {
            "name": "kea-dhcp-primary"
        },
        "relay_targets": ["192.168.1.10", "192.168.1.11"]
    }
}
```

### Method 2 — lookup by prefix CIDR

```bash
# Global VRF
GET /api/plugins/netbox_dhcp_kea_plugin/relay-config/?prefix=10.0.100.0/24

# Specific VRF
GET /api/plugins/netbox_dhcp_kea_plugin/relay-config/?prefix=10.0.100.0/24&vrf=CustomerA
```

```json
{
    "prefix": "10.0.100.0/24",
    "dhcp_config": {
        "server": {
            "name": "kea-dhcp-primary"
        },
        "relay_targets": ["192.168.1.10", "192.168.1.11"]
    }
}
```

### Method 3 — from a Subnet

```bash
GET /api/plugins/netbox_dhcp_kea_plugin/subnets/{id}/relay-config/
```

### Permissions

All three need `view_subnet` for the subnet, as well as `view_prefix` for the first two. Viewing the prefix alone is not enough:

- **Method 1** returns `"dhcp_config": null` for a prefix whose subnet the user may not view.
- **Method 2** answers **403** to a user with no `view_subnet` permission at all, so that a script does not read a missing permission as "no DHCP here" and take the relay off its routers. A subnet outside the user's permission reads as `"dhcp_config": null`, and a prefix outside it as **404**.
- **Method 3** answers **404** for a subnet the user may not view.

The *DHCP Configuration* panel on a prefix's page follows the same rule.

### Using relay targets in network configs

The `relay_targets` array contains every DHCP server IP that should receive relayed requests. For HA configurations, this includes all servers in the relationship — configure them all as helpers so failover is transparent.

=== "Cisco IOS / IOS-XE"

    ```text
    interface Vlan100
      ip helper-address 192.168.1.10
      ip helper-address 192.168.1.11
    ```

=== "Juniper Junos"

    ```text
    set forwarding-options dhcp-relay server-group DHCP-SERVERS 192.168.1.10
    set forwarding-options dhcp-relay server-group DHCP-SERVERS 192.168.1.11
    set forwarding-options dhcp-relay group RELAYS active-server-group DHCP-SERVERS
    set forwarding-options dhcp-relay group RELAYS interface vlan.100
    ```

=== "Arista EOS"

    ```text
    interface Vlan100
      ip helper-address 192.168.1.10
      ip helper-address 192.168.1.11
    ```

## Kea configuration generation

Generate a Kea-compatible configuration for a DHCP server:

```bash
GET /api/plugins/netbox_dhcp_kea_plugin/dhcp-servers/{id}/kea-config/
```

The endpoint returns a `Dhcp4` dictionary including the items below. Its `interfaces-config` is a placeholder, `["*"]`: set the interfaces in the deployment.

It takes `view_dhcpserver` for the server and renders everything the server uses, whatever the user may view of its subnets, classes and options one by one: a configuration with parts left out is not one to deploy. So viewing a server means reading everything it renders.

- Global options
- Client class definitions: the server's classes, and the ones its reservations name through their [reservation profiles](#reservation-profiles)
- Subnet configurations with pools
- Host reservations: the subnet's static reservations, and with its *Auto Reservations* on, the primary and OOB IPs of device and VM interfaces in its prefix. A static reservation wins on the same IP, and an entry without a MAC address is left out. Kea refuses one MAC address twice in a subnet, or twice in the global reservations: the first is kept, a static reservation over a device's and otherwise the lowest address, and the others are left out and listed as [configuration problems](#configuration-problems). A reservation also gets what its [reservation profiles](#reservation-profiles) give: next server, server hostname, boot file name and client classes.
- Hook libraries from the server's hook groups, plus the HA libraries for a member of an HA relationship
- Control sockets (if configured)
- HA configuration (if applicable)
- DDNS keys: the `dhcp-ddns` block when the server has a D2 daemon, and the `ddns-*` overrides when it has a DDNS policy. A member of an HA relationship takes both from the relationship, never from the server itself (see [Settings the members share](#settings-the-members-share)). With `enable_ddns` off none of them render, at server, subnet or pool level: turning it off stops DDNS and hides its fields, and what is set renders again when it is turned back on.
- a top-level `DhcpDdns` with this host's own `kea-dhcp-ddns` configuration, when the server uses a local D2 daemon with updates on

The server's *KEA Configuration* tab shows the same `Dhcp4` configuration as a tree that folds; a local D2's `DhcpDdns` is on its *D2 Configuration* tab. It opens with `Dhcp4`'s sections (`subnet4`, `client-classes`, `option-def`, ...) folded; click a line that ends in `{` or `[` to open or fold it, or use *Expand all* and *Collapse all*. A folded subnet or class still shows its `subnet` or `name`. *Copy* copies the whole configuration, folded parts included, and *Download* saves it as a file. The other Kea JSON panels (subnet, pool, reservation, option definition, option data, D2) fold by clicking a line too, and start fully open; they have no *Expand all* or *Collapse all*.

### Configuration problems

Above the configuration, the *KEA Configuration* tab has a *Configuration problems* panel when there is something to fix. Each line is marked *Kea refuses* for what makes Kea refuse the whole configuration, or *Not as set* for what Kea runs otherwise than it reads:

- **Kea refuses:** a lease or logging setting Kea does not take, a hook library that lacks [a parameter it needs to load](features.md#what-a-library-needs-to-load), what the server's HA relationship lacks (such as a primary), what its D2 daemon lacks, a `member()` of a class the server does not render, and a secret file name that can't be built.
- **Not as set:** a reservation left out because another one in the subnet, or in the global reservations, has its MAC address; a reservation inside a pool of a subnet whose reservations are out of pool, which Kea does not look up, so the host gets a pool address; a subnet on an IPv6 prefix, which the `Dhcp4` configuration leaves out; a reservation profile's boot file name that could not be rendered for some reservations, which then get none; a class or a restricted subnet or pool that no client can match; a class with no test, which matches every client; a hook left out because it names `libdhcp_ha.so`, which only the HA relationship gives; and the PKI advisories.

Each line links the object to change. The same list is in the REST API:

```bash
GET /api/plugins/netbox_dhcp_kea_plugin/dhcp-servers/{id}/config-problems/
```

```json
[
  {
    "severity": "warning",
    "message": "printer-1 (192.0.2.20) is inside the pool 192.0.2.10 - 192.0.2.99, ...",
    "object": {"object_type": "netbox_dhcp_kea_plugin.subnet", "id": 4, "display": "192.0.2.0/24"}
  }
]
```

`severity` is `error` for *Kea refuses* and `warning` for *Not as set*. An empty list means nothing was found. It takes `view_dhcpserver`, as `kea-config/` does, which returns the configuration alone.

### Kea version

Each DHCP server records the Kea version it runs, in `kea_version`: a release train such as `3.0`, or a full version such as `3.2.1`. Leave it blank to follow the [`default_kea_version`](configuration.md#core-settings) setting, which defaults to `3.0`.

In an HA relationship a member with a blank `kea_version` runs the relationship's, so a pair on one version has it in one place. A member with a version of its own runs that one. To upgrade a pair one host at a time, set the new version on the member you upgrade first: each member then gets a configuration for the Kea it runs, and the relationship's page says that its members differ. When all run the new version, set it on the relationship and blank the members'.

A setting that only a newer Kea takes is refused while a member that would get it runs a version without it. That goes for the [adaptive lease time threshold](#adaptive-lease-times) of the primary and its subnets, and for an HTTP control socket without a user, which Kea 3.2 refuses.

The server API returns both values:

| Field | Description |
|---|---|
| `kea_version` | The server's own value, as stored. Blank means the HA relationship or the default decides. |
| `effective_kea_version` | *(read-only)* The version the server runs: its own, its HA relationship's, or the default, in that order. A deployment installs Kea from this one. |

A client that reads a server and writes it back keeps a blank `kea_version` blank, so the server still follows the setting when it changes. The configuration the plugin renders depends on the version in one place: a server on a Kea before 3.1.1 gets no [adaptive lease time threshold](#adaptive-lease-times), which it would refuse.

### Secret files

The rendered configuration holds no secret. Kea reads each one from a file:

| Secret | In the configuration | File |
|---|---|---|
| A TSIG key's secret | `secret-file` | `<dir>/tsig/<key name>` |
| An HA relationship's password | each peer's `basic-auth-password-file` | `<dir>/ha/<relationship>` |
| An HTTP control socket's user and password | `authentication` with `user-file` and `password-file` | `<dir>/control/<server>/user` and `…/password` |

`<dir>` is the [`kea_secret_dir`](configuration.md#core-settings) setting, `/etc/kea/secrets` by default. A name keeps its letters, digits, `.`, `_` and `-`; anything else becomes `-`, a TSIG key's trailing dot goes, and so do leading dots. Both HA peers name the same file.

So `site a` and `site-a` give the same file name. A TSIG key, an HA relationship or a DHCP server is refused a name that gives the file name another of its kind has, or no file name at all, such as `@@@`. A name saved before this check is not checked again until it changes. If it gives no file name, `kea-config/` and `secret-files/` answer 409 with the name, and the *KEA Configuration* tab says why it shows no configuration.

The deployment writes the files before it installs the configuration, because Kea reads them while it parses. It gets the list from:

```bash
GET /api/plugins/netbox_dhcp_kea_plugin/dhcp-servers/{id}/secret-files/
GET /api/plugins/netbox_dhcp_kea_plugin/d2-daemons/{id}/secret-files/
```

```json
{
  "directory": "/etc/kea/secrets",
  "files": [
    {"path": "/etc/kea/secrets/control/kea-a/user", "kind": "control-user", "value": "stork-api"},
    {"path": "/etc/kea/secrets/control/kea-a/password", "kind": "control-password", "value": "…"},
    {"path": "/etc/kea/secrets/ha/site-a-pair", "kind": "ha-password", "reference": "${BAO:dhcp/site-a/ha-auth#password}"}
  ]
}
```

- **What's listed.** Exactly the files the server's configurations name: its `Dhcp4`, and the `DhcpDdns` of its local D2 daemon. A remote D2 daemon has its own list; a local one answers 409, as its `kea-config/` does.
- **What each file holds.** A `reference` to OpenBao, for the deployment to resolve, or the `value` NetBox stores. Write the content exactly, with no trailing newline.
- **Who may read it.** A `value` needs the permission for its kind: `view_secret_tsigkey`, `view_secret_dhcpharelationship` or `view_secret_dhcpserver`. Without one of them, the whole list answers **403**, never a partial list, since the deployment removes files it doesn't find listed. The same when the permission is limited to some objects and the list has a value of another. A reference, and the control socket's user, need no permission.
- **The paths.** Every path is absolute, normalised and inside `directory`, so the deployment can remove anything under it that isn't listed.

The `kea-config/` endpoints and the configuration tabs need no secret permission, since there is nothing to hide. The *KEA Configuration* tab lists the server's secret files, with where each comes from, but never their content.

**A permission limited to some objects.** NetBox can limit a permission to some objects by its constraints, and the `view_secret_*` permissions follow that wherever a stored secret is read. The REST API returns the secret only with the objects the permission covers, and a TSIG key's page shows it only for those keys. The *All Data* export writes a secret's column only when the permission covers every object in the file: a blank cell for the others would empty their secret when the file is imported again.

**The edit forms.** An edit form shows a row of dots where a secret is stored. They are not the secret, which the page never holds, so a user who may change an object cannot read its secret from the form. Leave the dots to keep the secret. Emptying the field, or typing a new value in it, works as it does on a new object.

**The change log.** NetBox's change log and the data an event rule sends never hold a stored secret, so reading them needs no secret permission. Each entry has a fingerprint in its place, such as `secret_plaintext_fingerprint`: a short hash keyed with NetBox's `SECRET_KEY`, which changes when the secret does and cannot be turned back into it. So the change log still shows who changed a secret and when.

- **Older entries.** Entries written by a version before this still hold the secret. `python manage.py remove_logged_secrets` takes it out of them and keeps the rest of each entry; with `--dry-run` it only counts them. Replace a secret that was logged where others could read it.
- **NetBox Branching.** A merge rebuilds each object in main from the branch's change log, which holds the fingerprint, not the secret. So a stored secret cannot be set, changed or cleared in a branch: do it in main. See [NetBox Branching](branching.md#stored-secrets).

### Logging

A DHCP server and a D2 daemon each render a `loggers` section, so Kea logs to a file that Stork can show, and to stdout as before:

```json
"loggers": [
  {
    "name": "kea-dhcp4",
    "severity": "INFO",
    "output-options": [
      {"output": "/var/log/kea/kea-dhcp4.log", "maxsize": 20971520, "maxver": 5, "flush": true},
      {"output": "stdout"}
    ]
  }
]
```

| Field | Default | |
|---|---|---|
| *Log to file* | on | `<dir>/kea-dhcp4.log`, or `kea-dhcp-ddns.log` for D2. Kea rotates it at `kea_log_maxsize` bytes and keeps `kea_log_maxver` old files, so it needs no logrotate rule. |
| *Log to stdout* | on | systemd keeps stdout in the journal. |
| *Log severity* | Info | The least severe messages logged. |
| *Log debug level* | 0 | 0 to 99, more verbose as it rises. Only with the Debug severity, and rendered only then. |

`<dir>` is the [`kea_log_dir`](configuration.md#core-settings) setting, `/var/log/kea` by default. Kea 3.0 and later write log files only in their own log directory, `/var/log/kea` or `KEA_LOG_FILE_DIR`, and refuse to start with any other path; `kea-dhcp4 -t` doesn't catch it. So the file name and directory are not fields: the setting has to match what Kea uses.

With both outputs off, no `loggers` section is rendered and Kea uses its own default, stdout. A local D2 daemon's settings apply on every host that runs it.

Kea creates the log file readable by its group only. For Stork to show it, the Stork agent has to be in Kea's group.

### HA fields on DHCPServer

When updating DHCP servers via the API (`PATCH`), HA peer connection details are split across discrete fields. The API can't create a server or put it in a relationship: `ip_address`, `service_template` and `ha_relationship` are read-only there. Do both in the UI or by CSV import.

| Field | Type | Default | Description |
|---|---|---|---|
| `ha_address` | string | `""` | IP address for HA communication (validated as IPv4 / IPv6). |
| `ha_port` | integer | `8080` | Port for HA communication. |
| `ha_tls` | boolean | `false` | Not supported yet, and refused: Kea's HA TLS needs a trust anchor, certificate and key, which the plugin doesn't set. Use the [HA reverse proxy](#ha-reverse-proxy) for TLS. |
| `ha_url` | string | *(read-only)* | Computed URL from address / port / TLS (e.g. `http://192.168.1.1:8080/`). |

`ha_url` is read-only in API responses — it's reconstructed from `ha_address`, `ha_port`, and `ha_tls`. The emitted Kea configuration uses this computed URL in `high-availability` peer entries, so downstream Kea configs require no changes when you move the port.

**Validation rules:**

- `ha_address` and `ctrl_socket_http_address` must be valid IP addresses when provided.
- `ha_port` must differ from `ctrl_socket_http_port` when the HTTP control socket is enabled.

### Settings the members share

The members of an HA relationship have to agree on more than their subnets, or a failover changes what clients get. Each such setting is set in one place, and every member's configuration is rendered from there:

| Set on | Settings |
|---|---|
| The primary | Lease handling: `valid_lifetime`, `max_valid_lifetime`, `min_valid_lifetime`, `allocator`, `adaptive_lease_time_threshold`, `renew_timer`, `rebind_timer`, `decline_probation_period`. The reservation mode defaults: `reservations_global`, `reservations_in_subnet`, `reservations_out_of_pool`. And `ddns_max_queue_size` and `ddns_user_context`. |
| The HA relationship | `d2_daemon`, `ddns_enable_updates` and `ddns_policy`, the [Kea version](#kea-version) of the members that set none, the reverse proxy and its [shared port](#one-port-with-paths). |
| Each member | Its own Kea version if it has one, its addresses and ports, control socket, logging, PKI identity and Stork agent group. |

Where a setting is set elsewhere for a server:

- its edit form leaves the field out;
- its page shows the value in effect, marked *from primary* or *from HA relationship*;
- the REST API returns the value in effect. A write with another value is refused, and the message names where to set it. A write with the value in effect is accepted and stores nothing, so a client can send back what it read.

The server list, the CSV export and GraphQL give what the server has stored itself.

What a server has stored of these settings stays as it is while it is a member. Nothing uses it, and it applies again when the server leaves the relationship. A server added as a member brings its own along, so they are checked then as on a server outside HA. A D2 daemon and a DDNS policy list a member among their servers when its relationship has them. In a relationship without a primary nobody sets the primary's settings, so each member keeps its own, as it does its subnets.

The relationship is the only place for the D2 daemon, DDNS updates and the DDNS policy of its members. A member that has a D2 daemon or a DDNS policy of its own, in a relationship that sets none, sends no DDNS updates or applies no policy. Its page and its [configuration problems](#configuration-problems) say so.

### Changing the primary

The members of an HA relationship are all configured from the primary's subnets, client classes and global options. That is why a primary cannot simply be given another role while it holds any, why another member cannot be made primary beside it, and why nothing can be assigned to a standby in advance.

To hand the role over, open the HA relationship and use **Change primary** in the *HA Servers* panel. Pick the member that takes over; the page lists what will move. On confirmation:

- every subnet, client class and global option data of the primary moves to the new primary;
- the new primary takes over what the primary [sets for every member](#settings-the-members-share): lease handling, the reservation mode defaults, the DDNS queue size and the DDNS user context. The former primary keeps its values stored;
- the two servers swap roles — the former primary takes the role the new one had (standby, secondary or backup).

It is done as a whole or not at all: if either server fails validation, nothing changes. The button appears once the relationship has a primary and at least one other member, and needs the `change` permission on the HA relationship and on DHCP servers. A `change` permission limited to some servers has to cover both the current primary and the new one, on the page and through the API.

The same through the API:

```bash
curl -s -X PATCH https://netbox.example.com/api/plugins/netbox_dhcp_kea_plugin/ha-relationships/3/change-primary/ \
  -H "Authorization: Bearer $NETBOX_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
        "new_primary": 8
      }'
```

The answer is the relationship, with `moved` counting what changed hands:

```json
{
  "moved": { "prefixes": 42, "client_classes": 5, "options": 3 },
  "relationship": { "id": 3, "name": "site-a", "…": "…" }
}
```

!!! note "Deploy every member afterwards"
    The change is made in NetBox only. Every member's generated configuration changes — each lists all members with their roles — so deploy every member.

### HA reverse proxy

`ha_proxy_enabled` is a field on **`DHCPHARelationship`**, not on the individual servers. When it is on, every member's rendered peer list is all-loopback: its own entry binds `127.0.0.1:<ha_port>`, and each peer entry points at a local egress port the proxy forwards from. No `trust-anchor` / `cert-file` / `key-file` is ever emitted, because KEA speaks plain HTTP in both directions and the proxy owns TLS.

This is all-or-nothing by design. A relationship proxied on one member only fails in both directions: the unproxied peer dials plain HTTP at the other's proxy listener, while that proxy originates TLS to a KEA that speaks none. Making it a relationship field removes the possibility.

Each server keeps its own `ha_egress_base_port` (default `18080`) — one consecutive loopback port per peer, ordered by peer name — because which local ports are free is a per-host question.

Every member needs an `ha_address`, an `ha_egress_base_port` and a `pki_fqdn`, with `ha_tls` off. Turning the proxy on is refused until they all have them, and the error lists what each member lacks. Once it is on, a member saved without one is refused, and the relationship's page lists any member that lacks one.

`DHCPServer.ha_proxy_enabled` is still readable in the API as a read-only field inherited from the relationship, alongside the computed `ha_proxy` plan that Ansible consumes.

#### The `ha_proxy` plan

`ha_proxy` is a read-only field on the `DHCPServer` serializer. It is the contract the deployment builds Envoy's configuration from — both the Kea configuration and the proxy configuration derive from it, so the two cannot disagree. When the relationship does not enable the proxy it is exactly `{"enabled": false}`.

```json
{
  "enabled": true,
  "public_address": "10.0.0.1",
  "public_port": 8080,
  "internal_address": "127.0.0.1",
  "internal_port": 8080,
  "ctrl_port": 8000,
  "exporter_port": null,
  "paths": null,
  "peers": [
    {
      "name": "kea-b",
      "egress_port": 18080,
      "upstream_address": "10.0.0.2",
      "upstream_port": 8080,
      "fqdn": "kea-b.pki.example.net",
      "sni": "kea-b.pki.example.net"
    }
  ]
}
```

| Key | Meaning |
|---|---|
| `enabled` | Whether this host runs the proxy. Inherited from the relationship; the whole dict is `{"enabled": false}` when off. |
| `public_address` / `public_port` | Where Envoy binds for inbound HA traffic — the member's own `ha_address` / `ha_port`. |
| `internal_address` / `internal_port` | Where Kea's own HA listener binds. Always loopback, on the same port. |
| `ctrl_port` | The HTTP control-socket port to publish, or `null` when the control-socket proxy is off or the socket is published [by path](#one-port-with-paths). |
| `exporter_port` | The Stork agent's Prometheus exporter port to publish, or `null` when the *Exporter reverse proxy* of the server's Stork agent group is off, the server has no Stork agent group, or the exporter is published [by path](#one-port-with-paths). The exporter itself moves to `127.0.0.1` so the proxy can bind the public address on that port. |
| `paths` | The shared port and its routes, or `null` when each service has its own port. See [One port with paths](#one-port-with-paths). |
| `peers[].name` | The peer `DHCPServer`'s name. |
| `peers[].egress_port` | Loopback port Kea dials to reach that peer; base port plus an index over peers **ordered by name**. It is the same on every render for the same members, but a new peer whose name sorts earlier moves the later peers' ports. |
| `peers[].upstream_address` / `upstream_port` | The peer's public endpoint, for reference. Envoy dials `fqdn`. |
| `peers[].fqdn` | The peer's PKI identity — the egress cluster address, and the exact SAN to accept. |
| `peers[].sni` | The TLS SNI to send. Identical to `fqdn`; it is **never** an address. |

`peers` lists only the *other* members of this server's relationship, which is what scopes a cluster: an Envoy built from this plan accepts exactly those names and no others.

#### One port with paths

The control socket and the Stork exporter can share one public port, each under a path. Each setting is on the object it belongs to:

| Field | On | Default | Meaning |
|---|---|---|---|
| `proxy_path_port` | HA relationship | blank | The shared public port of every member, e.g. `443`. Blank publishes each service on its own port. In the form while *HA reverse proxy* is on. |
| `ctrl_socket_proxy_enabled` | DHCP server | off | Puts this server's HTTP control socket behind the proxy. |
| `ctrl_socket_proxy_path` | DHCP server | `/control` | Path of the control socket. In the form while the switch above is on. |
| `prometheus_exporter_proxy_enabled` | Stork agent group | off | Puts the Prometheus exporter behind the proxy, for all the group's servers. It takes effect on a server whose HA relationship has the reverse proxy on. On any other server the exporter stays on the group's address. |
| `prometheus_exporter_proxy_path` | Stork agent group | `/metrics` | Path of the exporter. In the form while the switch above is on. |

Without a shared port, the paths are not used.

The plan then lists the routes in `paths`, and `ctrl_port` and `exporter_port` are `null`, so nothing is bound twice:

```json
"ctrl_port": null,
"exporter_port": null,
"paths": {
  "port": 443,
  "routes": [
    {"name": "control", "path": "/control", "upstream_port": 8000, "upstream_path": "/"},
    {"name": "exporter", "path": "/metrics", "upstream_port": 9547, "upstream_path": "/metrics"}
  ]
}
```

The proxy listens on `public_address` and forwards each `path` to `internal_address` on `upstream_port`, asking for `upstream_path`. The exporter answers on `/metrics` only; Kea's control socket answers on any path.

- The shared port can't be one that something else on a member has on its public address: the HA port, the Stork agent's port, or a control socket or exporter that isn't proxied. Every member is checked, whichever of the three objects is saved.
- The two paths must differ, and neither can lie under the other.
- HA traffic and the Stork agent's own port are not published by path. The Stork server connects to the agent by host and port.
- As with the rest of the plan, `paths` is there only for a member of an HA relationship with the proxy on.

!!! warning "The deployment has to read `paths`"
    Set a shared port only once your deployment builds the proxy from `paths`. One that reads just `ctrl_port` and `exporter_port` finds both `null` and stops publishing the two services.

### PKI identity (`pki_fqdn`)

When the reverse proxy is enabled, each Envoy verifies its peers by pinning the **exact** subject alternative name it will accept. `pki_fqdn` on `DHCPServer` is that name, and the same string is used three ways: the egress cluster address Envoy dials, the TLS SNI it sends, and the SAN matcher it accepts. It must therefore match the certificate byte for byte.

| Field | Type | Default | Description |
|---|---|---|---|
| `pki_fqdn` | string | `""` | The host's DNS name in the internal PKI — certificate CN, pinned SAN, and TLS SNI. |

It is published per peer in the `ha_proxy` plan as `peers[].fqdn` (and as `peers[].sni`), which is what the deployment builds Envoy's configuration from.

**It must be a DNS name, never an address.** TLS SNI cannot carry an IP address at all ([RFC 6066](https://www.rfc-editor.org/rfc/rfc6066)), so a certificate can never match one; `clean()` rejects a `pki_fqdn` that parses as IPv4 or IPv6. A server in a relationship with the proxy enabled must have one, and saving without it fails rather than rendering a configuration that cannot complete a handshake.

**Normalisation.** The value is stored lower-case with any trailing dot stripped, on every path in — the form, the API, an import. A DNS record's absolute `kea-a01.example.net.` and a typed `Kea-A01.Example.NET` therefore produce one pin, not two that differ by a dot or by case.

**Bound to a DNS record, with the DNS integration on.** With `enable_netbox_dns` on, the server form shows a **PKI DNS record** picker (active, unmanaged `A` / `AAAA` / `CNAME` records of [netbox-plugin-dns](https://github.com/peteeckel/netbox-plugin-dns)) *instead of* the text field, and the chosen record is recorded in `pki_record_id`. That binding is enforced:

| Action | Result |
|---|---|
| Delete a bound DNS record | **Refused** — the error names the servers using it. A certificate pinned to a name nothing serves would fail, and PKI onboarding refuses names that do not resolve. |
| Delete the DHCP server | The bound record is deleted with it, unless another DHCP server or a Stork server is bound to the same one. Its PTR record goes too and the zone's serial is updated, as when the record is deleted in netbox-plugin-dns. |
| Rename the bound record | `pki_fqdn` is re-derived, so the published pin cannot drift from the certificate. |

The binding is a soft reference rather than a database foreign key, so the integrity above is supplied by signals, not by the database.

**Binding over the REST API.** `pki_record_id`, and a Stork server's `endpoint_record_id`, take the ID of a record the picker would offer: an active, unmanaged `A`, `AAAA` or `CNAME` record that the user may view. Any other ID is refused with a 400. The record's name is then checked like a typed one, against `pki_allowed_zone_suffixes`. A binding is checked when it is made, so a record that becomes inactive later does not block other changes to the server.

!!! tip "With the DNS integration off"

    With `enable_netbox_dns` off, the form shows `pki_fqdn` as a plain text field and the stored string is authoritative. Nothing is bound, so nothing is protected or cascaded — a typed name is just a name.

!!! note "Restricting to your issuable zones"

    The optional `pki_allowed_zone_suffixes` plugin setting lists the zones your CA will issue certificates for. It is **empty by default**, which turns the restriction off entirely. Once you set it:

    - The **record picker only offers records in those zones**, so you cannot pick a name that would then be refused. If no zone matches, the picker is empty rather than full of unusable choices.
    - A `pki_fqdn` outside them is **rejected at save time**, with an error naming the zones and pointing at the setting. That covers the API, imports, and scripts that call `full_clean()`, which have no picker. `save()` alone doesn't validate.
    - A zone matches by whole labels: `kea-a.pki.example.net` is in `pki.example.net`, `kea-a.evilpki.example.net` is not.

    Adding a zone to your CA means adding it here too.

The server detail page shows the **PKI FQDN**, linked to its DNS record when one is bound. With the DNS integration on, a name that is *not* bound is shown as plain text with an **unbound** marker — the form binds every name it sets, so an unbound one arrived by another route (the API, an import, or before the integration was enabled). Without the integration every name is unbound, so no marker is shown. It also shows a **warning banner** when the identity has no matching unmanaged DNS record in NetBox, or when that record is not active. That one is advisory and never blocks a save: the record may legitimately live in DNS that NetBox does not manage.

### HA basic-auth fields on DHCPHARelationship

The HA channel's HTTP basic-auth credentials belong to the **relationship**, not to its members — Kea treats them as one shared secret for the cluster.

| Field | Type | Default | Description |
|---|---|---|---|
| `ha_basic_auth_user` | string | `""` | Username every member requires on its HA listener and presents to its peers. |
| `ha_basic_auth_password_backend` | `plaintext` / `vault` | `plaintext` | Where the password comes from: stored in NetBox, or an OpenBao reference. |
| `ha_basic_auth_password` | string | `""` | The paired password, with the `plaintext` backend. |
| `ha_basic_auth_password_ref` | string | `""` | OpenBao reference `<path>#<field>`, with the `vault` backend. |

Both values are written onto **every** peer entry in the emitted `high-availability` hook configuration, including the entry whose `name` matches `this-server-name`. That is deliberate, and it reflects how Kea reads the peer list:

- The entry matching `this-server-name` configures the member's **own listener** — the credentials there are what it *requires* from incoming connections.
- Every other entry configures a connection it *makes* — the credentials there are what it *presents* to that peer.

Writing the same pair everywhere therefore makes the channel authenticated symmetrically. Leaving both blank is valid and yields an unauthenticated HA channel; setting only one of the two is rejected.

**What the values may contain.** HTTP basic auth ([RFC 7617](https://www.rfc-editor.org/rfc/rfc7617#section-2)) splits the decoded credentials on the *first* colon, so the rules are asymmetric:

| | `:` | Control characters (tab, newline, `\x00`–`\x1f`, `\x7f`) |
|---|---|---|
| User | **rejected** | rejected |
| Password | allowed | rejected |

The colon rule is not cosmetic: Kea refuses to load the HA hook when the user contains one, and without the hook the server does not start at all. Both rules are enforced on save — through the form, the REST API and CSV import — and a relationship saved before they existed shows the problem on its detail page instead.

The form's credential fields also tell browsers and password managers not to fill them. A user field next to a password field otherwise reads as a login form, which is how a generated password ends up in the *user* field.

!!! warning "Changing these changes every member at once"

    Because each member's listener requirement comes from the same field, editing the pair alters both sides of the channel. Fetch and deploy every member of the relationship **together** — a half-applied rollout leaves one server requiring credentials its partner is not yet sending, which surfaces as HTTP 401 on the HA channel and, after `max-response-delay`, a spurious `partner-down`.

**The password is a file.** Every peer entry names `basic-auth-password-file`, the same [secret file](#secret-files) on both members, and the configuration never carries the password itself.

**Keeping the password out of NetBox.** With the `vault` backend, the file's entry in `secret-files/` is a reference, such as `${BAO:dhcp/site-a/ha-auth#password}`, built through the same [`ddns_secret_reference_template`](configuration.md#core-settings) as TSIG keys and checked against the same `ddns_secret_reference_pattern`. The deployment resolves it, exactly as for a [TSIG secret](#tsig-secrets-stored-or-referenced). The form shows the password or the reference field, whichever the backend uses, and switching to `vault` clears the stored password.

**Who may see a stored password.** The `view_secret_dhcpharelationship` permission gates it:

- the server's `secret-files/` answers **403** without it;
- the relationship's REST representation accepts the password but does not return it.

A reference needs no permission: it is not a secret.

### Stork agent endpoint

`STORK_AGENT_SERVER_URL` in the generated agent env is built from an explicit choice, not a preference order, because getting it wrong fails registration outright — **the Stork agent has no skip-verification option for registration**, only for its connection to Kea.

| Field | Meaning |
|---|---|
| `endpoint_type` | `dns` (default) or `ip` — how agents address this server. |
| `endpoint_record_id` | The netbox-plugin-dns record the name is bound to, with `enable_netbox_dns` on. |
| `endpoint_fqdn` | The name agents dial: the bound record's name, or one typed in when no record is bound. Normalised lower-case with any trailing dot stripped. |

With `endpoint_type: dns` the name is taken from the bound record, then from a name typed into `endpoint_fqdn`, falling back to the `dns_name` on the IPAM address. That fallback keeps existing deployments working, but it is deliberately the *second* choice: IPAM's `dns_name` records the **host**, which is not necessarily the **service** name the certificate was issued for. Preferring it silently is how a URL that looks correct fails verification.

Saving with `endpoint_type: dns` and no name available anywhere is rejected — there would be nothing to render.

!!! warning "TLS over an IP address"

    Choosing `endpoint_type: ip` with `use_tls` is allowed but flagged on the detail page. Agents cannot verify the certificate unless it carries an IP subject alternative name, which most internal CAs will not issue. It is permitted rather than blocked because such a certificate is possible, if unusual.

The endpoint name and the certificate on the Stork listener are **one decision, not two**. Server trust has exactly two real answers, and neither is a skip flag: the endpoint name must match a SAN on the certificate, and the agent host must trust the issuing CA.

!!! note "`skip_tls_cert_verification` is about Kea, not the server"

    That field on the agent group renders `STORK_AGENT_SKIP_TLS_CERT_VERIFICATION`, which governs the agent's connection to **Kea's control API**. It has no effect on registration with the Stork server. It appears under its own *Kea Connection* heading for that reason.

## Declines and pool starvation

A client that sends `DHCPDECLINE` puts the address into probation, and Kea's default
`decline-probation-period` is **86400 seconds** — a full day per declined address. A
client stuck in a decline loop therefore walks a pool: the declined lease is gone, so its
next `DHCPDISCOVER` is answered with a *fresh* address, and so on.

### Lease timers

`valid-lifetime` can be set at **three** levels, and Kea resolves it in this order:
**client class → subnet → global**. `renew-timer` (T1) and `rebind-timer` (T2) can be set
globally and per subnet only: Kea refuses them in a client class.

| Level | Fields |
|---|---|
| `DHCPServer` (global) | `valid_lifetime` (default 3600), `max_valid_lifetime` (7200), `min_valid_lifetime`, `renew_timer`, `rebind_timer` |
| `Subnet` | `valid_lifetime`, `max_lifetime`, `min_valid_lifetime`, `renew_timer`, `rebind_timer` |
| `ClientClass` | `valid_lifetime` — needs Kea 1.9.5+ |

The timers are optional; left blank, nothing is emitted and the client picks its own T1/T2
from the lease time.

`min_valid_lifetime` is optional too: left blank on the server, Kea's minimum is the valid
lifetime; left blank on a subnet, the subnet takes the server's. Kea refuses a configuration
unless min ≤ valid ≤ max holds in every subnet, counting a minimum the subnet takes from
the server, and the plugin checks the same when a server or a subnet is saved.

### Adaptive lease times

With adaptive lease times, a busy pool gives new clients shorter leases, so it gets its
addresses back sooner, for example on guest Wi-Fi with many short visits. When the share of
a subnet's pool addresses in use goes above the *adaptive lease time threshold*, a new client
gets the min valid lifetime, and a renewing client keeps at least the rest of its lease.

| Field | On | Rendered as |
|---|---|---|
| `allocator` | server, subnet | `allocator`: `iterative`, `random` or `flq`; blank is Kea's default, iterative, and on a subnet the server's |
| `adaptive_lease_time_threshold` | server, subnet | `adaptive-lease-time-threshold`, above 0 up to 1; blank is off, and on a subnet the server's |
| `min_valid_lifetime` | server, subnet | `min-valid-lifetime`, the lease a new client gets above the threshold |

Each key is rendered only when it is set. The plugin refuses a threshold:

- unless the allocator in effect is the free lease queue, `flq`. Kea takes the threshold with
  another allocator but ignores it, without a warning.
- unless every server that gets it runs Kea 3.1.1 or later. Kea 3.0 refuses the key and
  does not start. In an HA relationship the thresholds of the primary and its subnets go to
  every member, so each member's [Kea version](#kea-version) counts. Lowering the version
  of a server or an HA relationship under a threshold is refused too.

A version can still drop under a saved threshold, for example when the `default_kea_version`
setting is lowered for servers with a blank version. The configuration then leaves the
threshold out for a server before Kea 3.1.1, and renders it again once the server's
version is raised.

Set the min valid lifetime as well: without it, the minimum is the valid lifetime, and the
threshold changes nothing. Kea 3.0 takes `allocator` and `min-valid-lifetime`.

!!! warning "Set the parameters, not the options"

    Kea *generates* the wire options from these values — option 51 from `valid-lifetime`,
    58 from `renew-timer`, 59 from `rebind-timer` — and applies conditions when doing so: it
    sends option 59 only when `rebind-timer` is below `valid-lifetime`, and option 58 only
    when `renew-timer` is below `rebind-timer`. Misordered values are **not** an error in
    Kea; the options are simply not sent, so the configuration looks right and does nothing.
    This plugin rejects that ordering at save time instead.

    For the same reason the option definitions shipped here deliberately exclude codes
    **50, 51, 53, 55, 58, 59** and **61** — the protocol machinery. They cannot be set as
    option data, and should not be. Kea defines them itself and refuses another definition,
    so a custom dhcp4 definition on one of them is refused too.

### `decline_probation_period` on DHCPServer

Global only — `decline-probation-period` appears in Kea's `GLOBAL4_PARAMETERS` and in
neither `SUBNET4_PARAMETERS` nor `SHARED_NETWORK4_PARAMETERS`, which is why it lives on the
server rather than the subnet alongside `valid_lifetime`. It has no wire option at all; it
is purely server-side behaviour. Leave it blank to omit the key
and take Kea's default; set it to shorten the window. `0` is a legitimate value meaning
"return the address immediately", and is emitted as such rather than treated as blank.

Shortening probation bounds how long a declined address is unusable. It does **not** bound
the walk — see below.

### `user_context` on ClientClass and Subnet

A free-form JSON object emitted as Kea's `user-context`. Hook libraries read their
configuration from it; `libdhcp_limits.so` takes its limits from here:

```json
{"limits": {"rate-limit": "10 packets per second"}}
```

It must be a JSON **object** — Kea reads it as a map and refuses to start otherwise, so a
list or scalar is rejected at save time instead.

!!! tip "Rate-limiting declines is ISC's own recommendation"

    ISC's [Limiting DHCP DECLINE](https://kb.isc.org/docs/limiting-dhcp-decline) describes
    exactly this: a client class that matches DECLINE messages, plus the limits hook, to stop
    "any single client (MAC address) from declining more than three IP addresses per hour".
    Combine it with `template_test` so the class spawns one subclass per MAC and the budget
    is per client rather than shared:

    ```
    test expression:  ifelse(pkt4.msgtype == 4, hexstring(pkt4.mac, ':'), '')
    template class:   yes
    user context:     {"limits": {"rate-limit": "3 packets per hour"}}
    ```

    ISC pairs it with a shorter probation: the 24-hour default is "excessive for public
    networks", where "values well under an hour are often appropriate".

### `template_test` on ClientClass

Renders the test expression as `template-test` instead of `test`. Kea evaluates it per
packet and spawns a subclass named `SPAWN_<class>_<value>` for each distinct result — one
class definition yielding one class per client. Both the template name and the spawned name
are associated with the packet, so a subnet or pool may restrict on either: the template
name matches any client the expression yields a value for, a spawned name matches one
specific value.

### What actually bounds the walk

Neither of the above stops one device eating a pool. Two existing features do:

- **Contain the offenders.** Restrict a small, dedicated pool to a client class matching
  the misbehaving device types (by MAC OUI or vendor class) using a subnet pool's
  **client class**. A device that declines in a loop then exhausts that pool, not the whole
  subnet.
- **Pin them.** A static reservation makes a looping client re-offered the *same* address
  every time, so the loop costs one address instead of a pool.

`libdhcp_ping_check.so` is in the hook catalogue and configurable through a hook's
parameters, but temper expectations: it helps when an address is genuinely occupied, and
declines from dual-homed hosts answering ARP for their own other interface are false
conflicts that a ping check will not see.

## D2 daemon configuration generation

A D2 configuration is derived from the DHCP servers that use the daemon (see
[Derived D2 domains](features.md#derived-d2-domains)). Where it is served depends on the
daemon's `listener_mode`:

- **local** — each DHCP host runs its own D2 with only its own server's domains and keys.
  The server's `kea-config` returns it beside `Dhcp4`:

    ```bash
    GET /api/plugins/netbox_dhcp_kea_plugin/dhcp-servers/{id}/kea-config/
    # → {"Dhcp4": {...}, "DhcpDdns": {...}}
    ```

    `DhcpDdns` is absent when the server has no D2 daemon, uses a remote one, or has DDNS
    updates off — a deployment can stop `kea-dhcp-ddns` on that host. The daemon's own
    endpoint answers **409** for a local daemon, which has no single configuration.

- **remote** — one shared D2 serves every server using the daemon:

    ```bash
    GET /api/plugins/netbox_dhcp_kea_plugin/d2-daemons/{id}/kea-config/
    ```

The output includes the listener block (`ip-address` resolved from `listener_mode` — `127.0.0.1` for local, the IPAM-pinned IP for remote), the control socket, the TSIG key ring (deduplicated across the derived domains and their server overrides), the forward / reverse `ddns-domains` arrays partitioned by zone name, and `hooks-libraries` from any hook group attached to the daemon. `dns-server-timeout` is emitted when set on the daemon; left blank, Kea applies its default of 500 ms.

### Scoping a domain

A DDNS domain applies to every server unless it is limited to one **HA relationship** or
one **DHCP server**. A zone may have one entry of each scope; for a given server the
narrowest wins (server, then HA relationship, then every server). Typical uses:

- a zone two sites both update, each with its own key — one entry per HA relationship;
- one key shared by several servers — point their entries at the same TSIG key;
- names clients choose themselves — an entry scoped to the server with *always include*.

The *Add* form takes several zones and creates a domain for each, all with the same key and
scope. A zone that already has a domain in that scope is refused, and the error names it:
change that domain on its own page, or with bulk edit.

A shared (remote) D2 cannot hold two entries for one zone, so its detail page reports it
when two of its servers resolve the same zone to different entries.

Each TSIG key in the configuration names a `secret-file`, so the configuration needs no
permission to render. The secret itself is in the [secret files](#secret-files) list,
behind `view_secret_tsigkey` when NetBox stores it.

### Per-server port and TSIG key

A domain's `dns-servers` are derived from its zone's nameservers, so each is sent updates
on port 53 under the domain's TSIG key. A **DDNS Server Override** changes that for one
nameserver: its `port`, its `key-name`, or both. The DDNS domain page lists every
nameserver with the address, port and key it renders, and links to add an override.

### TSIG secrets: stored, or referenced

Each `TSIGKey` picks how its secret is sourced:

| Backend | Its secret file's entry in `secret-files/` | Where the secret lives |
|---|---|---|
| `plaintext` | `value`: the secret itself | the NetBox database |
| `vault` | `reference`: built from `secret_ref` | wherever your secret store keeps it — never NetBox |

Either way the configuration names the key's `secret-file`; see [Secret files](#secret-files).

**NetBox does not talk to the secret store.** The `vault` backend renders `secret_ref`
through the [`ddns_secret_reference_template`](configuration.md#core-settings) setting, and
the deployment resolves that reference into the file on the target. This keeps the secret
out of the NetBox database and its API responses, and means there is no token, credential
or renewal to manage in NetBox.

!!! note "References must be resolvable"

    A `vault` key's `secret_ref` must match the
    [`ddns_secret_reference_pattern`](configuration.md#core-settings) setting. The default is
    `<path>#<field>` relative to the KV mount, such as `dhcp/site-a/tsig-key#key` — a reference
    the deployment could not substitute is refused when the key is saved.

### Validation worth knowing about

- **A DDNS domain needs a nameserver that resolves.** `dns-servers` is built from the
  zone's nameservers via their A/AAAA records; Kea requires at least one server per domain
  and rejects the whole configuration given an empty list. A zone with no resolvable
  nameserver is refused at save time rather than rendering `"dns-servers": []`.
- **`ddns-ttl` excludes the other TTL keys.** Kea treats an absolute `ddns-ttl` as mutually
  exclusive with `ddns-ttl-percent`, `ddns-ttl-min` and `ddns-ttl-max`, and refuses to load
  a configuration setting both. A `DDNSPolicy` combining them is rejected here instead.
- **NCRs travel over UDP.** Kea accepts `TCP` as a value and then refuses to load it, in
  `kea-dhcp-ddns` and in the DHCP server's `dhcp-ddns` block alike, so UDP is the only choice.
- **The D2 control socket cannot live in `/tmp`.** Kea 3.0 only creates control sockets in
  its run directory (usually `/var/run/kea`, or `KEA_CONTROL_SOCKET_DIR`) and refuses to
  start otherwise. A path in `/tmp` or `/var/tmp` is rejected.
- **A D2 port or DNS server timeout of 0 is refused**, as Kea refuses both.

D2 daemons saved before these checks existed are not re-validated; their detail page lists
anything Kea would refuse.

## Stork configuration

When Stork integration is enabled ([`enable_stork: True`](configuration.md#core-settings)), the plugin can generate environment files for ISC Stork server and agent deployment.

### Stork server env file

```bash
GET /api/plugins/netbox_dhcp_kea_plugin/stork-servers/{id}/config/
```

Returns plain text (`text/plain`) with environment variables suitable for `/etc/stork/server.env` — database connection, REST API, and metrics settings. A base URL other than `/` is written as `STORK_REST_BASE_URL`, with the slash at both ends that Stork asks for.

### Stork agent env file

```bash
# Generic template with placeholder for STORK_AGENT_HOST
GET /api/plugins/netbox_dhcp_kea_plugin/stork-agent-groups/{id}/config/

# Resolved for a specific DHCP server (placeholder replaced with that server's IP)
GET /api/plugins/netbox_dhcp_kea_plugin/stork-agent-groups/{id}/config/?server={dhcp_server_id}
```

Returns plain text for `/etc/stork/agent.env` — server connection, operating mode, Prometheus exporter, and logging settings. The *Prometheus Only* and *Stork Only* modes are written as `STORK_AGENT_LISTEN_PROMETHEUS_ONLY` and `STORK_AGENT_LISTEN_STORK_ONLY`, which switch the agent's other role off.

With the group's *Exporter reverse proxy* on, the exporter of a server behind the [HA reverse proxy](#ha-reverse-proxy) binds `127.0.0.1` and leaves the public address to the proxy. One group can serve such servers and others, so their files differ: ask for each server's own with `?server=`.

### Ansible integration

The config endpoints respond with `text/plain`, so Ansible's `ansible.builtin.uri` module consumes them directly:

```yaml
- name: Fetch Stork agent env file
  ansible.builtin.uri:
    url: "https://netbox.example.com/api/plugins/netbox_dhcp_kea_plugin/stork-agent-groups/1/config/?server=5"
    headers:
      Accept: "text/plain"
      Authorization: "Bearer {{ netbox_token }}"
    return_content: yes
  register: stork_agent_env

- name: Write agent env file
  ansible.builtin.copy:
    content: "{{ stork_agent_env.content }}"
    dest: /etc/stork/agent.env
```

## Reservation profiles

A reservation profile gives the reservations of the hosts it matches a next server, a server hostname, a boot file name and client classes. [Features — Reservation profiles](features.md#reservation-profiles) has the rules, and the guide [Boot file and firmware per host](guides/boot-file-and-firmware-per-host.md) a full example.

Create one under *DHCP Configuration → Reservation Profiles*: pick the hosts in the *Hosts* section, and set what their reservations get under *Boot Options* and *Options*. The profile's page then counts the devices and virtual machines it matches, and each subnet's *Reservations* tab shows the profiles of every reservation, and the boot file name in the KEA configuration next to them.

In the REST API the pickers and the classes are lists of IDs, read back as brief objects:

```bash
# Devices of manufacturer 12 fetch a file named after their MAC address from 192.0.2.5
curl -s -X POST https://netbox.example.com/api/plugins/netbox_dhcp_kea_plugin/reservation-profiles/ \
  -H "Authorization: Bearer $NETBOX_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
        "name": "example-switches",
        "weight": 1000,
        "manufacturers": [12],
        "next_server": "192.0.2.5",
        "boot_file_name": "cfg/{{ mac.format() }}.cfg"
      }'
```

| Field | Write |
|---|---|
| `manufacturers`, `device_types`, `roles`, `platforms`, `sites`, `tenants` | lists of IDs of the NetBox objects |
| `host_tags` | list of tag IDs: the tags of the hosts, while `tags` are the profile's own |
| `client_classes` | list of client class IDs |
| `next_server_address` | IP address ID, or `null` to clear; `next_server` is the typed address, and both together are refused |
| `boot_file_name` | the template; one with a syntax error is refused |

A list replaces the stored one: send `[]` to clear it, leave the field out to keep it.

An object a profile picks cannot be deleted while the profile picks it: the delete page names the profiles, and the REST API answers `409`. Take it out of the profile first.

The list filters by what a profile picks and gives: `manufacturer_id`, `device_type_id`, `role_id`, `platform_id`, `site_id`, `tenant_id`, `host_tag_id`, `client_class_id` and `next_server_address_id`. `client-classes/` filters by `reservation_profile_id`.

A static reservation takes its profiles in `profiles`, and `static-reservations/` filters by `profile_id`:

```bash
# Attach profile 3 to a printer's reservation
curl -s -X PATCH https://netbox.example.com/api/plugins/netbox_dhcp_kea_plugin/static-reservations/41/ \
  -H "Authorization: Bearer $NETBOX_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
        "profiles": [3]
      }'
```

`static-reservations/provision/` takes no profiles: attach them to the reservation it returns.

## Static reservation provisioning

When an automation tool knows a client's **MAC** and the **subnet** it belongs to, but wants NetBox
to choose the address, post to the provisioning endpoint. NetBox allocates the next available
out-of-pool address, creates the `IPAddress`, and writes the reservation — atomically, under a
per-prefix lock (see [Features — Allocate-and-reserve provisioning](features.md#allocate-and-reserve-provisioning)).

```bash
curl -s https://netbox.example.com/api/plugins/netbox_dhcp_kea_plugin/static-reservations/provision/ \
  -H "Authorization: Bearer $NETBOX_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
        "subnet": 12,
        "mac_address": "00:53:00:11:22:33",
        "hostname": "printer-lobby",
        "source": "nac",
        "external_id": "nac-rec-4567"
      }'
```

Request fields:

| Field | Required | Description |
|---|---|---|
| `subnet` | yes | Plugin `Subnet` id to allocate within |
| `mac_address` | yes | Client MAC, as a string (a standalone MAC record is created) |
| `hostname` | no | Reservation hostname (defaults to the IP's DNS name) |
| `dns_name` | no | DNS name to set on the newly created IP address |
| `source` | no | Origin tag stored on the reservation (e.g. `nac`) |
| `external_id` | no | Identifier in the originating system — **makes the call idempotent** |
| `description` | no | Free-form description |

Permissions:

| Permission | For |
|---|---|
| `add_staticreservation` | the reservation |
| `ipam.add_ipaddress` | the IP address created with it |
| `dcim.add_macaddress` | the MAC address created with it |
| `view_subnet` | the subnet to allocate in |
| `view_staticreservation` | reading back the reservation an `external_id` already has |

Where one of them is limited to some objects by its constraints, what the call would create has
to be inside them, or nothing is created.

Responses:

- **`201 Created`** — a new reservation; the body is the full reservation, including the allocated
  `ip_address`.
- **`200 OK`** — an `external_id` that already exists; the body is the **existing** reservation,
  unchanged (safe to retry).
- **`403 Forbidden`** — one of the three `add` permissions is missing or does not cover what
  would be created, or the reservation an `external_id` already has is not one the user may view.
  A subnet the user may not view reads as an unknown subnet, with a **400**.
- **`400 Bad Request`** — no out-of-pool capacity, the MAC is already reserved in that subnet, or
  the MAC is invalid: the body is `{"errors": …}`. A payload that is missing a field or names an
  unknown subnet gets the usual per-field body, such as `{"subnet": ["…"]}`.

```json
{
  "id": 87,
  "url": "https://netbox.example.com/api/plugins/netbox_dhcp_kea_plugin/static-reservations/87/",
  "display": "192.0.2.2/24 → 00:53:00:11:22:33",
  "subnet": { "id": 12, "display": "192.0.2.0/24" },
  "ip_address": { "id": 904, "address": "192.0.2.2/24" },
  "mac_address": { "id": 511, "mac_address": "00:53:00:11:22:33" },
  "hostname": "printer-lobby",
  "source": "nac",
  "external_id": "nac-rec-4567"
}
```

!!! tip "Reading back capacity and reservations"
    Use the [GraphQL API](graphql.md) to read a subnet's `available_out_of_pool_count` *before*
    provisioning, and its `static_reservations` afterwards — both in one round-trip.

## Import and export

Every list has NetBox's **Import** button and **Export** menu. The menu's two entries write
different files:

- **All Data** writes the CSV file the list's import reads. Its columns are `id`, then the
  import's columns in the import's format, then the tags and custom fields. It has no
  timestamps and no columns computed for display.
- **Current View** writes the table as shown, with the columns you chose and their headings.
  It is for reading, and the import refuses it.

An *All Data* file can go back through **Import** unchanged:

- with its `id` column, each row updates the object it came from;
- without the `id` column, each row creates a new object, for example on another NetBox
  instance or after you delete the objects.

A file you write yourself needs only the columns you want to set. A new object gets the
field's default for a column the file leaves out or leaves blank, such as an HA
relationship's timings or a subnet's lifetimes. A few columns are required even though the
field has a default: a DHCP server's and a Stork server's `status`, an HA relationship's
`mode` and a hook's `allowed_processes`. A row that updates an object changes only the
columns the file has.

The export follows the list's filters and search, and has only the objects you may view.
It leaves out:

- standard option definitions and standard hooks, which the plugin creates when it is
  installed;
- a TSIG key's `secret_plaintext`, an HA relationship's `ha_basic_auth_password` and a DHCP
  server's `ctrl_socket_auth_password`, unless your `view_secret_tsigkey`,
  `view_secret_dhcpharelationship` or `view_secret_dhcpserver` permission covers every object
  in the file.

Settings that the import doesn't take aren't in the file either, such as a server's hook
groups and option data; set them on the object's edit form. DDNS server overrides have no
import, so their *All Data* is NetBox's table export.

!!! note "Option data: which definition a row means"
    A row names its option definition by `definition` (the name), by `code`, or by both.
    A definition is unique by vendor option space and code, not by name, so one name can be
    in the standard space and in several vendor spaces. When the name and code fit more
    than one definition, the row means the one in its `vendor_option_space`, or a standard
    definition when it has none. A name and a code that do not belong together are refused.

!!! note "Reservation profiles: which hosts a row picks"
    A profile's `manufacturers`, `device_types`, `roles`, `platforms`, `sites`, `tenants` and
    `host_tags` columns take slugs, separated by commas, and `client_classes` takes class names.
    NetBox keeps the slug of a device type, a role, a platform and a tenant unique only within
    its manufacturer, parent or group. A slug that two objects share is refused: pick those in
    the profile's form, or set them by ID through the REST API. A static reservation's
    `profiles` column takes profile names.

!!! note "Columns that take an ID"
    Most columns name the related object: a server by name, a prefix by its CIDR and `vrf`,
    an IP address by its address. A few take the related object's ID instead:

    - a DHCP server's `service_template`;
    - a subnet pool's `subnet` and `ip_range`;
    - a static reservation's `subnet` (its `profiles` are named);
    - a DDNS domain's `zone`;
    - a Stork server's `ip_address` and a Stork agent group's `stork_server`.

    These IDs belong to the NetBox instance the file came from. Before importing the file into
    another instance, change them to that instance's IDs.

## REST API endpoints

| Endpoint | Description |
|---|---|
| `/api/plugins/netbox_dhcp_kea_plugin/dhcp-servers/` | DHCP server management |
| `/api/plugins/netbox_dhcp_kea_plugin/dhcp-servers/{id}/kea-config/` | Generate Kea config for a DHCP server |
| `/api/plugins/netbox_dhcp_kea_plugin/dhcp-servers/{id}/secret-files/` | The [secret files](#secret-files) the server's configurations name |
| `/api/plugins/netbox_dhcp_kea_plugin/dhcp-servers/{id}/config-problems/` | What Kea would refuse in the server's configuration, or not do as set: [configuration problems](#configuration-problems) |
| `/api/plugins/netbox_dhcp_kea_plugin/vendor-option-spaces/` | Vendor option spaces |
| `/api/plugins/netbox_dhcp_kea_plugin/option-definitions/` | Option definitions |
| `/api/plugins/netbox_dhcp_kea_plugin/option-data/` | Option data / values |
| `/api/plugins/netbox_dhcp_kea_plugin/client-classes/` | Client classifications |
| `/api/plugins/netbox_dhcp_kea_plugin/subnets/` | Subnet configurations |
| `/api/plugins/netbox_dhcp_kea_plugin/subnets/{id}/relay-config/` | Relay config for a subnet |
| `/api/plugins/netbox_dhcp_kea_plugin/subnets/{id}/pools/` | Pool configurations of a subnet, those `view_subnetpool` covers |
| `/api/plugins/netbox_dhcp_kea_plugin/subnet-pools/` | Subnet-pool configurations |
| `/api/plugins/netbox_dhcp_kea_plugin/static-reservations/` | Explicit host reservations (CRUD) |
| `/api/plugins/netbox_dhcp_kea_plugin/static-reservations/provision/` | Allocate the next out-of-pool address and reserve it for a MAC |
| `/api/plugins/netbox_dhcp_kea_plugin/reservation-profiles/` | [Reservation profiles](#reservation-profiles) |
| `/api/plugins/netbox_dhcp_kea_plugin/ha-relationships/` | HA relationships |
| `/api/plugins/netbox_dhcp_kea_plugin/ha-relationships/{id}/change-primary/` | Hand the primary role to another member (`PATCH`) |
| `/api/plugins/netbox_dhcp_kea_plugin/hooks/` | Hook libraries |
| `/api/plugins/netbox_dhcp_kea_plugin/hook-groups/` | Hook groups |
| `/api/plugins/netbox_dhcp_kea_plugin/relay-config/?prefix=…` | Lookup relay config by prefix |
| `/api/plugins/netbox_dhcp_kea_plugin/stork-servers/` | Stork server management *(if `enable_stork`)* |
| `/api/plugins/netbox_dhcp_kea_plugin/stork-servers/{id}/config/` | Stork server env file *(if `enable_stork`)* |
| `/api/plugins/netbox_dhcp_kea_plugin/stork-agent-groups/` | Stork agent group management *(if `enable_stork`)* |
| `/api/plugins/netbox_dhcp_kea_plugin/stork-agent-groups/{id}/config/` | Stork agent env file *(if `enable_stork`)* |
| `/api/plugins/netbox_dhcp_kea_plugin/d2-daemons/` | D2 daemon management *(if `enable_ddns`)* |
| `/api/plugins/netbox_dhcp_kea_plugin/d2-daemons/{id}/kea-config/` | Generate `kea-dhcp-ddns.conf` for a remote D2 daemon *(if `enable_ddns`; local daemons are served per server)* |
| `/api/plugins/netbox_dhcp_kea_plugin/d2-daemons/{id}/secret-files/` | The TSIG key files of a remote D2 daemon *(if `enable_ddns`)* |
| `/api/plugins/netbox_dhcp_kea_plugin/tsig-keys/` | TSIG keys *(if `enable_ddns`)* |
| `/api/plugins/netbox_dhcp_kea_plugin/ddns-domains/` | DDNS domains *(if `enable_ddns`)* |
| `/api/plugins/netbox_dhcp_kea_plugin/ddns-server-overrides/` | DDNS server overrides *(if `enable_ddns`)* |
| `/api/plugins/netbox_dhcp_kea_plugin/ddns-policies/` | DDNS policies *(if `enable_ddns`)* |

!!! note
    Stork API endpoints are only available when `enable_stork: True` in plugin settings; DDNS API endpoints only when `enable_ddns: True`.

!!! note "API tokens"
    The examples on this page send a v2 token, `Authorization: Bearer nbt_<key>.<token>`. A legacy v1 token is sent as `Authorization: Token <token>`; NetBox deprecated those in 4.6.

### Writing related objects

Option definitions, option data, client classes, subnets and subnet pools take their related objects as IDs and return them as objects:

| Endpoint | Field | Write | Read |
|---|---|---|---|
| `option-definitions/` | `vendor_option_space` | vendor option space ID, or `null` for none | brief object |
| `option-data/` | `definition` | option definition ID | brief object |
| `option-data/` | `vendor_option_space` | vendor option space ID, or `null`; left out, it follows the definition | brief object |
| `option-data/` | `ip_sources` | list of `{"object_type", "object_id"}` pairs, in order | the pairs, with the resolved address |
| `client-classes/` | `option_data` | list of option data IDs | full objects |
| `client-classes/` | `servers` | list of DHCP server IDs | brief objects |
| `subnets/` | `server` | DHCP server ID | brief object |
| `subnets/`, `subnet-pools/` | `client_class` | client class ID, or `null` to clear | brief object |
| `subnets/`, `subnet-pools/` | `evaluate_additional_classes` | list of client class IDs | brief objects |
| `subnets/`, `subnet-pools/` | `option_data` | list of option data IDs | full objects |
| `subnet-pools/` | `ip_range` | IP range ID | brief object |

A list replaces the stored one: send `[]` to clear it, leave the field out to keep it.

The rules of the forms apply, and a refused write answers `400` with the reason on the field:

- **Option definition** — a code is used once in a vendor option space; outside one, it cannot be the code of a standard option, or of a dhcp4 option Kea defines itself without a standard definition here, such as 53 or 82. Standard definitions (`is_standard: true`) cannot be changed or deleted. An import row that names one by `id` is refused too, unless it changes only tags and custom fields.
- **Hook** — a standard hook (`is_standard: true`) changes only its `parameters` and tags, and cannot be deleted. `is_standard` is read-only. No hook takes `libdhcp_ha.so` as its library: [the HA relationship gives it](features.md#hook-libraries).
- **Option data value** — `definition` is required on create, and `vendor_option_space` has to be the definition's. `data` is read back as it goes into the Kea configuration: for option data with IP sources or record fields that is the value assembled from those, and a write that would change it is refused.
- **IP sources** — `object_type` is `ipam.ipaddress`, or `netbox_dns.record` (A, AAAA or CNAME) when `enable_netbox_dns` is on. The definition has to be an IP address type, or a record with an address field whose other fields are set in the UI; one that is not an array takes one source. Every source has to give addresses of the option's family (IPv4 or IPv6), a CNAME by what it resolves to.
- **Option data** — no two with the same space and code; on a client class, one vendor option space through option 43. A DHCP server's global options follow the first rule on its edit form.
- **Restricting class** — `client_class` cannot also be among `evaluate_additional_classes`, and a class with "only in additional list" enabled has to be reachable: never on a subnet, and on a pool only when the subnet lists it.
- **Server's classes** — a subnet's or pool's `client_class` and `evaluate_additional_classes` have to be client classes assigned to the subnet's server (for an HA pair, its primary). Assign the class first, through its `servers`.
- **Pool IP range** — a child of the subnet's prefix, with no pool configuration yet.
- **HA** — a `server` (on a subnet) or an entry of `servers` (on a client class) that is a non-primary member of an HA relationship is replaced by that relationship's primary. The response shows the server actually assigned.

For example, to make a subnet evaluate a delivery class (see [Guides — Class-conditional option delivery](guides/class-conditional-option-delivery.md)). Class 7 has to be assigned to the subnet's server:

```bash
curl -s -X PATCH https://netbox.example.com/api/plugins/netbox_dhcp_kea_plugin/subnets/12/ \
  -H "Authorization: Bearer $NETBOX_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
        "evaluate_additional_classes": [7]
      }'
```

A vendor option is written in two steps, the definition and then a value for it:

```bash
# A suboption in vendor option space 4
curl -s -X POST https://netbox.example.com/api/plugins/netbox_dhcp_kea_plugin/option-definitions/ \
  -H "Authorization: Bearer $NETBOX_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
        "name": "controller-name",
        "code": 1,
        "option_type": "string",
        "vendor_option_space": 4
      }'

# A value for it, delivered through option 43 (the definition got ID 31)
curl -s -X POST https://netbox.example.com/api/plugins/netbox_dhcp_kea_plugin/option-data/ \
  -H "Authorization: Bearer $NETBOX_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
        "distinctive_name": "controller-name-site-a",
        "definition": 31,
        "delivery_type": "option43",
        "data": "controller.example.com"
      }'
```

An option that follows IPAM takes its addresses from `ip_sources` instead of `data`:

```bash
# NTP servers from two IPAM addresses, in this order (option definition 42 is ntp-servers)
curl -s -X POST https://netbox.example.com/api/plugins/netbox_dhcp_kea_plugin/option-data/ \
  -H "Authorization: Bearer $NETBOX_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
        "distinctive_name": "ntp-site-a",
        "definition": 42,
        "ip_sources": [
          {"object_type": "ipam.ipaddress", "object_id": 118},
          {"object_type": "ipam.ipaddress", "object_id": 119}
        ]
      }'
```

!!! note
    `option-definitions/` lists only the definitions outside vendor option spaces. Add `?vendor_option_space_id=<id>` for those of one space.

## Demo data

The plugin ships a management command to generate demo data for testing:

```bash
# Generate demo data
python manage.py generate_kea_demo_data --force

# Put the demo data on an existing server or HA relationship
python manage.py generate_kea_demo_data --force --destination test-pair

# The same random choices every time, on an empty database
python manage.py generate_kea_demo_data --force --seed 1

# Clear and regenerate
python manage.py generate_kea_demo_data --clear --force

# Preview without creating
python manage.py generate_kea_demo_data --dry-run --force

# Remove all demo data
python manage.py generate_kea_demo_data --purge-demo-data
```

Quantities are configured through `PLUGINS_CONFIG['demo_data']` — see [Configuration — Demo data](configuration.md#demo-data). Every object the command creates is tagged `dhcp-kea-demo-data`; `--clear` and `--purge-demo-data` delete only tagged objects.

### What the demo data contains

- Vendor option spaces, option definitions and option data, sent as standard options, in option 43 and in VIVSO (option 125).
- Global options whose addresses come from IPAM addresses (IP sources): two DNS servers and an NTP server in `198.51.100.0/24`.
- Client classes, including:
    - a template class that spawns one subclass per relay agent circuit ID;
    - a class with its own lease lifetime, and a rate limit in `user-context`;
    - a class evaluated only where a subnet lists it in its additional classes.
- DHCP servers on virtual machines, with an HTTP control socket on `127.0.0.1:8000`, and an HA relationship.
- Subnets on /26 blocks of the documentation networks `192.0.2.0/24` and `203.0.113.0/24` (RFC 5737), at most 8, with pools, timers, `user-context` and reservation flags set on the subnet. The command creates these prefixes in IPAM and removes them again with the demo data; a block that already is a DHCP subnet outside the demo data is skipped.
- Static reservations: IPAM addresses paired with MAC addresses from the documentation range `00:00:5E:00:53:xx`, below the pools.
- Reservation profiles: one attached to the static reservations of the first subnet, which gives them a next server, a boot file named after the MAC address and a client class without a test, and one that picks the demo manufacturer's devices.
- Hook groups.
- With `enable_stork`: a Stork server, and an agent group with the Prometheus exporter, linked to the demo servers.
- With `enable_ddns`: a netbox-dns zone `ddns-demo.example.com`, a TSIG key, a D2 daemon, a DDNS policy on a subnet, and a DDNS domain.

The feature client classes, and the class of the demo reservation profile, are created when `client_classes` is above 0, and the IPAM-sourced global options when `option_data` is above 0.

The command runs in one transaction, so a run that stops on an error saves nothing. Custom field defaults are filled in on the objects it creates. When NetBox still refuses a DDNS demo object, for example because netbox-dns name servers have a required custom field without a default, the DDNS demo is skipped with a warning naming the object, and the rest of the demo data is created.

### On an existing server or HA pair

`--destination NAME` puts the demo data on an existing DHCP server or HA relationship, instead of creating servers and HA relationships:

- An HA relationship's demo data goes on its primary, which the other members take their subnets, classes and global options from. Naming a standby or secondary member does the same. A relationship without a primary is refused; name one of its servers instead.
- The demo subnets, client classes and global options are added to the server. A global option the server already has (same option space and code) is kept, and the demo one is skipped.
- The server's own settings are not changed: it gets no hook groups, Stork agent group or D2 daemon. With `enable_ddns`, the demo DDNS domain is scoped to the HA relationship, or to the server when it is not in one.
- The destination is not tagged, so `--purge-demo-data` removes the demo data from it and leaves the server and the relationship in place.
