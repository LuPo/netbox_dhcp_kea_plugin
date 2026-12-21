---
title: Installation
description: Install the plugin into a NetBox deployment.
---

# Installation

## Compatibility

| NetBox | Plugin           | netbox-plugin-dns |
|--------|------------------|-------------------|
| 4.7    | 0.10.3 and later | 1.7               |
| 4.6    | 0.9.0 to 0.10.4  | 1.6               |
| 4.5.4+ | 0.8.x            | 1.5               |

The rendered configuration is for Kea 3.0 and 3.2, and CI checks it with both. Set each server's Kea version, or the `default_kea_version` setting, to the one it runs.

On NetBox 4.5, use 4.5.4 or later: the plugin's first migration depends on a `dcim` migration that 4.5.4 added.

The plugin declares NetBox 4.7 as its minimum. An older NetBox starts without it and warns `Unable to load plugin netbox_dhcp_kea_plugin`, so its menus, pages and API are missing.

[netbox-plugin-dns](https://github.com/peteeckel/netbox-plugin-dns) is required since 0.8.0: the DDNS models reference its zones, and a migration depends on it, so NetBox neither starts nor migrates without it. Install the release that matches your NetBox version from the table. Its integration features stay off until you turn them on; see `enable_netbox_dns` in [Configuration](configuration.md).

[NetBox Branching](branching.md) is optional. CI runs every test both without it and with netbox-branching 1.2, the release for NetBox 4.7.

## Install

### With pip

```bash
pip install netbox-dhcp-kea-plugin "netbox-plugin-dns~=1.7.0"
```

On NetBox 4.6, install `netbox-dhcp-kea-plugin==0.10.4` with `netbox-plugin-dns~=1.6.0` instead: it is the last release that supports 4.6. To run the unreleased state of `main`, install the plugin with `pip install git+https://github.com/LuPo/netbox_dhcp_kea_plugin` instead.

### With netbox-docker

Add both packages to your `plugin_requirements.txt`:

```text
netbox-dhcp-kea-plugin
netbox-plugin-dns~=1.7.0
```

See the [netbox-docker plugin instructions](https://github.com/netbox-community/netbox-docker/wiki/Using-Netbox-Plugins) for the full procedure.

## Enable the plugin

Add both plugins to `PLUGINS` in your NetBox configuration (`configuration.py` for bare-metal installs or `plugins.py` for netbox-docker):

```python
PLUGINS = [
    "netbox_dns",
    "netbox_dhcp_kea_plugin",
]
```

## Run migrations

```bash
python manage.py migrate
```

## Index existing objects for search

NetBox's global search finds the plugin's DHCP servers, HA relationships, client classes, option data and the other named objects. A subnet is found by its prefix or an address in it, a pool by either end of its range, and a DDNS domain by its zone. NetBox indexes an object when it is saved, so objects that were saved before the plugin had search indexes need one reindex after an upgrade:

```bash
python manage.py reindex netbox_dhcp_kea_plugin
```

Run it after NetBox has been restarted on the new version. A NetBox process still running the old version has no index for these entries, and its search page fails with `'NoneType' object has no attribute 'display_attrs'` when a result is one of them.

## Configure

Plugin behaviour is controlled through `PLUGINS_CONFIG`. See **[Configuration](configuration.md)** for the complete list of settings, defaults, and per-feature toggles (Stork, netbox-dns linking, DDNS, model defaults, demo data).
