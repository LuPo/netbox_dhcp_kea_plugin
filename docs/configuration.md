---
title: Configuration
description: PLUGINS_CONFIG reference — every setting, default value, and per-feature toggle.
---

# Configuration

All plugin behaviour is controlled through `PLUGINS_CONFIG` in your NetBox configuration:

```python
PLUGINS_CONFIG = {
    "netbox_dhcp_kea_plugin": {
        "top_level_menu": True,
        "menu_name": "DHCP KEA",
        "enable_stork": True,
        "enable_netbox_dns": False,
        "default_kea_version": "3.0",
        "kea_secret_dir": "/etc/kea/secrets",
        "kea_log_dir": "/var/log/kea",
        "kea_log_maxsize": 20971520,
        "kea_log_maxver": 5,
        "enable_ddns": False,
        "pki_allowed_zone_suffixes": [],
        "ddns_secret_backend": "plaintext",
        "ddns_secret_reference_template": "${BAO:{ref}}",
        "ddns_secret_reference_pattern": r"(?!kv[/#])[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*#[A-Za-z0-9._-]+",
        "d2_default_control_socket_path": "/var/run/kea/kea-ddns-ctrl-socket",
        "model_defaults": {
            "DHCPServer": {
                "valid_lifetime": 3600,
                "max_valid_lifetime": 7200,
                "decline_probation_period": None,
            },
            "Subnet": {
                "valid_lifetime": 3600,
                "max_lifetime": 7200,
                "reservations_global": False,
                "reservations_in_subnet": True,
                "reservations_out_of_pool": True,
                "reservations_only": False,
            },
        },
    },
}
```

Every setting is optional; omitted keys fall back to their default. The values above are the defaults.

## Core settings

| Setting | Default | Description |
|---|---|---|
| `top_level_menu` | `True` | Display the plugin as a top-level menu in NetBox's navigation rather than nested under "Plugins". |
| `menu_name` | `"DHCP KEA"` | Label used for the plugin menu. |
| `enable_stork` | `True` | Toggle ISC Stork monitoring integration. When `False`, all Stork-related menu entries, form fields, filters, API endpoints, and UI affordances are hidden. |
| `enable_netbox_dns` | `False` | Toggle the [`netbox-plugin-dns`](https://github.com/peteeckel/netbox-plugin-dns) integration: DNS A / AAAA / CNAME records as IP sources on `OptionData`, and the DNS record picker for a server's `pki_fqdn`. Required for `enable_ddns`. With it off, those fields fall back to plain values. netbox-plugin-dns itself must still be installed and enabled — see [Installation](installation.md). |
| `default_kea_version` | `"3.0"` | The Kea version a DHCP server runs when neither it nor its HA relationship sets `kea_version`: a release train such as `"3.2"`, or a full version such as `"3.2.1"`. NetBox refuses to start with anything else. A server's API shows the result as `effective_kea_version`; the deployment installs Kea from it. See [Kea version](usage.md#kea-version). |
| `kea_secret_dir` | `"/etc/kea/secrets"` | The directory Kea reads its secrets from: TSIG keys, HA passwords and control socket credentials are files under it, which the deployment writes from the `secret-files/` endpoints. It must be an absolute, normalised path; NetBox refuses to start otherwise. The deployment removes what is under it and not listed, so give it a directory of its own. See [Secret files](usage.md#secret-files). |
| `kea_log_dir` | `"/var/log/kea"` | The directory Kea writes its log files in: `kea-dhcp4.log` and `kea-dhcp-ddns.log`. Kea 3.0 and later write log files only in their own log directory, `/var/log/kea` or `KEA_LOG_FILE_DIR`, and refuse to start otherwise, so this has to match it. It must be an absolute, normalised path; NetBox refuses to start otherwise. See [Logging](usage.md#logging). |
| `kea_log_maxsize` | `20971520` | The size in bytes, 20 MiB by default, at which Kea rotates a log file. |
| `kea_log_maxver` | `5` | How many rotated log files Kea keeps. |
| `enable_ddns` | `False` | Toggle the optional Kea 3.0+ Dynamic DNS subsystem (D2 daemons, TSIG keys, DDNS domains, DDNS policies). Requires `enable_netbox_dns: True`. With it off, no configuration carries DDNS: no `dhcp-ddns` block, no `ddns-*` keys, no `DhcpDdns` and no TSIG key files. |
| `ddns_secret_backend` | `"plaintext"` | The backend a new `TSIGKey` starts with: the add form's choice, and the API's when a request leaves `secret_backend` out. `"plaintext"` reads the secret from the NetBox database; `"vault"` emits a reference for the deployment to substitute. |
| `ddns_secret_reference_template` | `"${BAO:{ref}}"` | The `reference` a [secret file](usage.md#secret-files) gets when its secret is in OpenBao: a `vault`-backed TSIG key, HA basic-auth password or control socket password. `{ref}` is replaced with the object's reference. NetBox never contacts the secret store, so this only has to match whatever resolves the reference on the target. |
| `ddns_secret_reference_pattern` | `<path>#<field>` | Regular expression a `vault`-backed TSIG key's `secret_ref`, and an HA relationship's password reference, must fully match. The default accepts a path relative to the KV mount (without `kv/`) and one field, in letters, digits, `.`, `_` and `-` — e.g. `dhcp/site-a/tsig-key#key`. Set your own to match a different store; an empty string turns the check off. |
| `pki_allowed_zone_suffixes` | `[]` | DNS zone suffixes your internal CA will issue certificates for, e.g. `[".pki.example.net"]`. A leading dot is optional; a name matches by whole labels. **Empty disables the check.** When set, a `DHCPServer.pki_fqdn` outside these zones is rejected on save — see [PKI identity](usage.md#pki-identity-pki_fqdn). |
| `d2_default_control_socket_path` | `"/var/run/kea/kea-ddns-ctrl-socket"` | Pre-fills the control socket field on new `D2Daemon` rows. Kea 3.0 accepts control sockets only in its run directory, so a path in `/tmp` is rejected. |
| `model_defaults` | *(see below)* | Per-model default values for new objects, keyed by model. Lease lifetimes are settable separately for the **global** scope (`DHCPServer`) and the **local** one (`Subnet`); the decline probation period is global only, and the reservation flags under `Subnet` are the ones a new server starts with (see [Reservation defaults](#reservation-defaults)). |

## Model defaults

`model_defaults` seeds **new** objects; it never rewrites existing ones, and any value can
still be overridden per object in the UI. It is keyed by model, `DHCPServer` for the global
scope and `Subnet` for the local one, and a key left out keeps its default.

### Lease defaults, per scope

The two scopes are separate keys because Kea treats them as separate scopes — a subnet's
lifetime overrides the global one, and the two often want different starting points:

| Key | Applies to | Notes |
|---|---|---|
| `DHCPServer.valid_lifetime` / `max_valid_lifetime` | the global `Dhcp4` block | Rendered on every server. |
| `DHCPServer.decline_probation_period` | the global `Dhcp4` block | `None` omits the key, leaving Kea's 86400 — a full day per declined address. Set a shorter window here to have every new server start with it. Global-only in Kea; there is no subnet form of it. |
| `Subnet.valid_lifetime` / `max_lifetime` | each subnet | Overrides the global values above. |

`renew_timer` and `rebind_timer` are deliberately not seeded: they are optional at every
level, and a default would start sending options 58/59 to clients that were previously
choosing their own T1/T2.

### Reservation defaults

```python
PLUGINS_CONFIG = {
    "netbox_dhcp_kea_plugin": {
        "model_defaults": {
            "Subnet": {
                "reservations_out_of_pool": False,
            },
        },
    },
}
```

`reservations_global`, `reservations_in_subnet` and `reservations_out_of_pool` under `model_defaults.Subnet` are the **server-level defaults**: the flags a new DHCP server starts with. Individual subnets inherit from their server and may override per-subnet — see [Features — Reservation modes](features.md#reservation-modes) for the inheritance rules. `reservations_only` is the value a new subnet starts with.

## Disabling optional features

To turn off Stork integration entirely:

```python
PLUGINS_CONFIG = {
    "netbox_dhcp_kea_plugin": {
        "enable_stork": False,
    },
}
```

When a feature flag is off, the corresponding nav entries, URL patterns, API routes, form fields, and serializer fields are suppressed, except three DHCP server fields that stay: `stork_proxy_enabled` with `enable_stork` off, and `ddns_max_queue_size` and `ddns_user_context` with `enable_ddns` off. The underlying database tables remain in place but are unused; flipping the flag back on restores access.

## Demo data

The plugin ships a `generate_kea_demo_data` management command that populates a fresh install with realistic example objects. Configure the data quantities through `PLUGINS_CONFIG`:

```python
PLUGINS_CONFIG = {
    "netbox_dhcp_kea_plugin": {
        "demo_data": {
            "enabled": True,  # Required unless using --force on the CLI
            "vendor_option_spaces": 3,
            "option_definitions_per_space": 5,
            "option_data": 10,
            "client_classes": 5,
            "dhcp_servers": 3,
            "ha_relationships": 1,
            "dhcp_subnets": 5,  # At most 8: /26 blocks of 192.0.2.0/24 and 203.0.113.0/24
        },
    },
}
```

With `--destination`, the demo data goes on an existing server or HA relationship, and `dhcp_servers` and `ha_relationships` are not used. Stork and DDNS demo objects are created only with `enable_stork` and `enable_ddns` on.

See [Usage — Demo data](usage.md#demo-data) for the CLI invocation and what the demo data contains.
