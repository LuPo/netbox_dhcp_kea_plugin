---
title: NetBox Branching
description: How the plugin works with NetBox Branching.
---

# NetBox Branching

The plugin works with [NetBox Branching](https://github.com/netboxlabs/netbox-branching), but does not need it. CI runs every test both without it and with netbox-branching 1.2, the release for NetBox 4.7.

## What follows a branch

Every model of the plugin can be branched. In a branch, its pages, the REST API and GraphQL read and write the branch's copy: the branch picked in NetBox, or in the API, the one whose schema ID the `X-NetBox-Branch` header gives. So a branch's configuration can be rendered and checked before it is merged:

```bash
curl \
  --header "Authorization: Bearer $NETBOX_TOKEN" \
  --header "X-NetBox-Branch: $SCHEMA_ID" \
  https://netbox.example.com/api/plugins/netbox_dhcp_kea_plugin/dhcp-servers/1/kea-config/
```

The same goes for `config-problems/` and `secret-files/`. Deploy from main, though, not from a branch: see the generated secrets below.

## Stored secrets

A merge rebuilds each object in main from the branch's change log, and a sync does the same in the branch with main's. The change log holds a fingerprint in place of a stored secret (see [Usage](usage.md#secret-files)), so a secret cannot travel either way. In a branch, stored secrets therefore stay those of main:

- **Not set in a branch.** A TSIG key's secret, an HA relationship's basic-auth password and a DHCP server's control socket password cannot be set, changed or cleared in a branch, in the forms, the REST API or an import. Moving one to OpenBao is refused too, since it clears the stored one. Do it in main. A reference to OpenBao can be set in a branch like any other field.
- **Main's secret.** An object that main has takes main's secret in the branch, whenever it is saved there or the branch is synced. So a secret changed in main reaches the branch, and syncing a branch does not fail on an HA relationship with a password that main created after the branch.
- **Generated secrets.** A new TSIG key or DHCP server in a branch, its secret left empty, gets a generated one as usual. Main generates its own when the branch is merged, so a configuration rendered in the branch has another secret than main's.

## Management commands

`generate_kea_demo_data`, `repair_dhcp_services` and `remove_logged_secrets` work on main, whatever branch is picked in NetBox.

## Upgrading

When an upgrade of the plugin brings migrations, existing branches need them as well. NetBox Branching shows such a branch as *Pending Migrations*: migrate it from the branch's page before working in it again. The changelog's upgrade notes say when a release brings migrations.
