# Changelog

## Unreleased

### Added — the control socket and the Stork exporter by path on one proxy port
A DHCP server behind the reverse proxy published its HTTP control socket and its Stork agent's Prometheus exporter on a port each. With a *Shared proxy port* on the HA relationship, its members publish both on that one, under a path each (`/control` and `/metrics` by default). The control socket's path is set on the DHCP server, the exporter's on the Stork agent group. The `ha_proxy` plan lists them in `paths`, and its `ctrl_port` and `exporter_port` are then `null`, so set the port only once the deployment reads `paths`. Without a shared port nothing changes but a new `"paths": null`. A form shows the port or a path only while the proxy it belongs to is on.

### Added — a hook library that lacks a parameter Kea needs is named
Lease Query, Flexible Option, Run Script and, before Kea 3.2, Flexible Identifier don't load without a parameter, and Kea then refuses the whole configuration. The hooks in the catalogue have none, so a server with one of them in a hook group got a configuration that failed at deployment, with nothing in NetBox saying why. Such a hook is now an error among the configuration problems of every server that loads it, on the *KEA Configuration* tab and in the REST API, and the hook's page says which parameter is missing. The hook stays in the configuration, and saving it is not refused.

### Changed — a subnet's *Reservations* tab is easier to read
The table ends with the *Profiles* column. The *Boot File* column is gone: a long name made every row several lines high, and the KEA configuration next to the table has it. The note on reservations without a MAC address is above the table and the configuration, across the page.

### Changed — the High Availability hook is gone from the catalogue
The plugin gives Kea `libdhcp_ha.so` itself for the members of an HA relationship, with the relationship's parameters, and Kea refuses the library without them. The catalogue still had a *High Availability* hook, and a server outside an HA relationship with that hook in a hook group got a configuration Kea refused, unless the hook's parameters had been filled in by hand. The hook is removed from the catalogue and from the hook groups it was in, and a hook can't name the library any more. A custom hook that already names it is left out of every configuration, and the configuration problems of the DHCP servers it is on say so until you delete it.

If you set HA up by hand in that hook's parameters, move it to an HA relationship before you upgrade: the hook is deleted with its parameters, and the server then runs without HA.

A member's configuration stays the same, with one exception: where its hook groups have different directories and one of them listed the hook, the library is now looked up in Kea's own hooks directory.

### Changed — the members of an HA relationship take each shared setting from one place
Lease handling, the reservation mode defaults, *DDNS max queue size* and *DDNS user context* were each member's own, so a standby could give out other lease times than its primary. They now come from the primary, as the subnets, client classes and global options do, and *Change primary* hands them to the new one. The D2 daemon, DDNS updates and the DDNS policy could be set on a member and on its relationship, and the relationship's won where it had one. They now come from the relationship alone.

On a server that takes a setting from elsewhere, the edit form leaves the field out and the page shows the value in effect and where it comes from. The REST API returns the value in effect, `d2_daemon` and `ddns_policy` included, and refuses another value with a message that names where to set it. What the server has stored stays, unused, and applies again when it leaves the relationship. In a relationship without a primary each member keeps its own lease handling and reservation modes. A D2 daemon and a DDNS policy list a member among their servers when its relationship has them, not when the member has stored them itself.

Before upgrading:

- Set the D2 daemon, DDNS updates and the DDNS policy on every HA relationship whose members have them on the servers only. Nothing is copied. Without them on the relationship its members send no DDNS updates after the upgrade, and each member's page and configuration problems say so.
- Compare lease handling and the reservation modes of the non-primary members with their primary's. Where they differ, the member's configuration changes with the next deployment.

### Changed — a member of an HA relationship can have its own Kea version
The relationship held the Kea version of all its members, and a member's own had to stay blank. A member's own version now counts while it has one, and a blank one follows the relationship. A pair can so be upgraded one host at a time, each member with a configuration for the Kea it runs. While the members differ, the relationship's page says so, and its member list shows each one's version. What only a newer Kea takes is held against every member that gets it: an adaptive lease time threshold is refused while a member is on a Kea before 3.1.1, and only a member on 3.2 needs a user for its HTTP control socket. `effective_kea_version` of a server in the REST API is its own first, then the relationship's.

### Changed — the exporter's reverse proxy is set on the Stork agent group
`DHCPServer.stork_proxy_enabled` is gone. `StorkAgentGroup.prometheus_exporter_proxy_enabled` puts the exporter behind the proxy for the group's servers that are behind the HA reverse proxy, and on any other server the exporter stays on the group's address. The setting is not carried over: after upgrading, turn on *Exporter reverse proxy* on every group whose servers had it. The `ha_proxy` plan and `agent.env` keep their shape.

### Removed — the DDNS sender address and port
`DHCPServer.ddns_sender_ip` and `ddns_sender_port` are gone from the form, the REST API and the `dhcp-ddns` block. Kea picks the source address of its updates itself, so a configuration that had a sender loses `sender-ip` and `sender-port`.

### Fixed — the note on a non-primary member's edit form came a page late
The note that a standby's options and classes are managed on its primary was added after the form was drawn, so it showed on the page that came next. It is on the form now, and names what else is set on the primary and on the relationship.

### Fixed — the DHCP server form showed two DDNS fields with DDNS off
With `enable_ddns` off the form still had *DDNS max queue size* and *DDNS user context*, under a heading of their own.

### Fixed — a Stork agent group's operating mode had no effect on the agent
The generated `agent.env` left the mode out, so an agent of a *Prometheus Only* group still listened for the Stork server, and one of a *Stork Only* group still ran its exporters. The file now sets `STORK_AGENT_LISTEN_PROMETHEUS_ONLY` or `STORK_AGENT_LISTEN_STORK_ONLY`. Check the mode of each group before the next deployment: from then on the agent stops doing what its mode leaves out.

### Fixed — a Stork server's base URL was missing from its env file
Agents were given the base URL, but `server.env` had no `STORK_REST_BASE_URL`, so they called a path the server didn't serve. A base URL typed without its leading slash also ran into the port, as in `http://stork.example.com:8080stork`.

### Fixed — the DHCP server form crashed when a member of a proxied HA relationship had no PKI record
With the DNS integration, saving a server whose HA relationship uses the reverse proxy gave a server error when its PKI record was cleared, and when a server without one was added to the relationship. The form now says on the PKI record field that a PKI identity is required.

### Fixed — DDNS Tuning and Ping Check could not be loaded with their defaults
`libdhcp_ddns_tuning.so` and `libdhcp_ping_check.so` need a `parameters` map in their entry, even an empty one. The plugin left it out for a hook without parameters, and Kea refused the configuration with `params must not be null`. Their entry now has `"parameters": {}`.

### Fixed — forms showed a heading or a label for fields they had left out
The D2 daemon form kept the label "Listener" in listener mode *Local*, and the form of a DHCP server that is not the primary of its HA relationship kept the headings "DHCP Configuration" and "Boot Options", each with nothing under it. A group or a row without fields is no longer drawn, in any form.

## 1.1.0 (2026-12-22)

Boot fields wherever Kea takes them. DHCP servers and subnets have a next server, a server hostname and a boot file name, and the next server can follow an address in IPAM. Reservation profiles give the same to the reservations of the hosts they match, with a boot file name per host and client classes, so a `dhcpd.conf` that sets a `filename` per host or a firmware path in option 125 can be moved over. Switching off *Only in additional list* on a class that subnets or pools list is refused. It completes the v1.1 milestone, whose fixes went out in 1.0.1, 1.0.2 and 1.0.3.

### Upgrading from 1.0.3
Run `python manage.py migrate` (migrations `0028` and `0029`) and restart NetBox. The rendered configurations stay the same until a server or subnet gets boot fields, or a reservation profile is created.

### Added — next server, server hostname and boot file name on servers and subnets, and the next server from IPAM
Kea takes these three header fields globally and on a subnet as well as on a client class, but the plugin had them on client classes only. A dhcpd global stanza or subnet that sets `next-server` and `filename` for every client needed a client class, listed in each subnet's *Evaluate additional classes*, just to carry them. DHCP servers and subnets have them now, in the form, the import, the REST API and GraphQL, and their lists can show them. A server's go in the global `Dhcp4` section. In HA every member renders the primary's, as with its global options, so the other members can't hold their own, and *Change primary* moves them.

The next server of a subnet or a class can also come from IPAM: *Next server (IPAM)* links an IPv4 address, and the configuration follows the address when it changes there. The address can't be deleted while a server, subnet or class uses it, and the REST API filters all three by `next_server_address_id`. The typed *Next server* stays for an address outside IPAM: the edit form shows it only while no IPAM address is chosen, and the REST API and the import refuse both. Server hostname stays text: it holds at most 63 bytes, and a DNS record's name could grow past that unnoticed.

### Added — reservation profiles: a boot file name per host, and client classes, for the reservations of the hosts they match
A Kea reservation takes `next-server`, `server-hostname`, `boot-file-name` and `client-classes` next to its address, but the plugin's reservations held an address, a MAC address and a hostname only. A `dhcpd.conf` host declaration with its own `filename` or its own option, as for switches that fetch a configuration file named after their MAC address and a firmware path from option 125, had no counterpart. A *Reservation Profile* gives these four to the reservations of the hosts it matches, derived and static alike.

A profile picks hosts by manufacturer, device type, role, platform, site, tenant and tag, as a NetBox config context does: a host matches when it has one of the picked values in every field that has any, and a picked role or platform stands for those under it. A profile that picks nothing matches no host, and an object a profile picks cannot be deleted while the profile picks it, as a profile that lost every value of one field would match on its other fields alone. A static reservation has a *Profiles* field, for a host NetBox has no device for, and also gets the profiles that match the device or virtual machine its address is assigned to.

The boot file name is a Jinja2 template rendered for each reservation, e.g. `cfg/{{ mac.format() }}.cfg`, with the MAC address, the hostname, the address, the interface and the device or virtual machine. A template reads their fields and those of the objects they point at, such as `{{ device.site.slug }}`, and can neither go through lists of related objects, run queries of its own nor change the database. The result can have 127 bytes. Where a template fails for a reservation, that reservation gets no boot file name and the profile is listed among the server's configuration problems, once, with the number of reservations. Options go through client classes: a class a profile gives needs no test and no server, and a server's configuration defines every class its reservations name, without its test where the server has the class for its reservations only.

Several profiles on one host are merged by weight: each boot field comes from the profile with the highest weight that sets it, and the classes are combined, highest weight first. Kea takes an option from the first class of a reservation's list that sets it, so a tag and a profile with a higher weight are enough to give a few hosts another firmware. This, and that a reservation's boot fields win over a class's and the subnet's, was checked with requests against Kea 3.0.5 and 3.2.1.

Profiles are in the menu, the REST API (`reservation-profiles/`, and `profiles` on static reservations), GraphQL, the import and export, the global search and the demo data. A subnet's *Reservations* tab shows the profiles and the boot file name of each reservation, a profile's page counts the devices and virtual machines it matches, and a client class's page lists the profiles that give it. The guide *Boot file and firmware per host* walks through it and translates the `dhcpd.conf`. A render loads the profiles once and matches each with at most two queries, whatever the number of hosts, and what a template follows to, as `{{ device.site.slug }}` does, in one query for all its reservations.

### Fixed — switching off *Only in additional list* sent a class's options to every subnet
A subnet or pool lists a client class in *Evaluate additional classes* so that Kea evaluates it there only, as for a WLAN controller sent through option 43 to one group of subnets. Without *Only in additional list*, Kea evaluates the class for every client on every subnet, so its option data goes to every client it matches. The flag could be switched off on a class that subnets list, in the form, an import or the REST API, and one group's controller then went to the access points of all of them. That is now refused while a subnet or pool lists the class, and the message names them. A class saved so before stays editable: the check runs only when the flag is switched off.

The *Redundant Evaluate-Additional-Classes* panel of a subnet or pool, which shows such classes, says where their option data goes and lists it.

### Fixed — switching on *Only in additional list* never warned
The class edit view meant to warn when the flag was switched on for a class that no subnet or pool lists, which Kea then never evaluates, but the check never ran. It does now.

## 1.0.3 (2026-12-21)

The plugin works with NetBox Branching: a stored secret is no longer lost in a merge or a sync, provisioning works in a branch, and a DHCP server created in a branch keeps its Application Service. The rendered configurations are the same as in 1.0.2.

### Upgrading from 1.0.2
No migration, so NetBox Branching's existing branches need no migrating either. Restart NetBox. With NetBox Branching, a stored secret is now set, changed or cleared in main only: a branch refuses it.

### Fixed — with NetBox Branching, a stored secret was lost in a merge, and could stop a merge or a sync
A merge rebuilds each object in main from the branch's change log, which since 1.0.1 holds a fingerprint in place of a stored secret. A TSIG key created in a branch reached main with another random secret, an HA relationship with basic auth could not be merged at all, a typed control socket password was replaced, and a secret changed alone in a branch was dropped. None of this showed until after the merge. A stored secret can no longer be set, changed or cleared in a branch, in the forms, the REST API or an import: do it in main, or keep the secret in OpenBao. A secret left empty is still generated, and generated again in main at the merge.

A sync, which brings main's changes into a branch the same way, had the same gap. A branch could not be synced once main had an HA relationship with a stored password that the branch did not, nor after a stored password was moved to OpenBao in main, and a secret changed in main stayed old in the branch. In a branch, an object that main has now takes main's secret, when the branch is synced or the object is saved there.

### Fixed — with NetBox Branching, provisioning failed in a branch and changing the primary was not one step
The plugin opened its transactions on NetBox's main database, while in a branch NetBox Branching writes through the branch's own connection. Those writes ran outside any transaction. `static-reservations/provision/` answered 500 in a branch, since locking the prefix needs a transaction, and its rollback when the user's add permission did not cover what it created undid nothing. *Change primary*, and creating a DHCP server's Application Service, could stop part way. Each transaction now opens on the database the branch uses, and a test fails when one does not.

### Fixed — a DHCP server's link to its Application Service was missing from the change log
A server was linked to the Service its template creates after its change log entry had been written, so no entry showed the link. NetBox Branching merges a server by that entry, so a server created in a branch reached main without its Service, until it was saved again or `repair_dhcp_services` ran. The Service is now found or created first, and the server's own entry holds the link.

### Added — a NetBox Branching page, and the tests run with NetBox Branching
The documentation has a *NetBox Branching* page: what follows a branch, how stored secrets behave, and that existing branches need migrating after an upgrade that brings migrations. CI runs every test twice: without NetBox Branching on Kea 3.0, and with netbox-branching 1.2 on Kea 3.2, where it used to run only the tests that check configurations with Kea. `tests/test_branching.py` makes real branches, merges and syncs them, and checks that the plugin never imports NetBox Branching when it is not installed. The test settings enable it unless `NETBOX_BRANCHING=off`, so install it next to netbox-plugin-dns to run the tests, as CONTRIBUTING.md says.

### Changed — the client class warnings sit above a DHCP server's panels
The cards on unreachable subnets and pools, unused and unconditional client classes, and the HA standby note were at the top of the right column, where they pushed the server's own panels down. They now span the page above both columns, under the HA and PKI alerts, and still show only when they apply.

### Development — CI waits until a pull request is ready for review
The tests, the documentation build and the package build skip a draft pull request. Marking it ready for review starts them, and they run on every push after that. The package is built on pushes to main, on tags and on pull requests, no longer on a push to any branch.

## 1.0.2 (2026-12-18)

Lists, client classes, NetBox's prefix API and the server API take far fewer queries. Every object of the plugin is in GraphQL, and subnets, pools and DDNS domains are in the search. The rendered configurations are the same as in 1.0.1, except that two options of one client class with the same code now always come in the same order.

### Upgrading from 1.0.1
No migration. Restart NetBox, then run `python manage.py reindex netbox_dhcp_kea_plugin` once, so that existing subnets, pools, DDNS domains and DDNS server overrides are found in the search. Run it after the restart: a process still on 1.0.1 has no index for them, and its search page fails when a result is one of them.

### Added — every object in GraphQL; subnets, pools and DDNS domains in the search
- **GraphQL** had types for ten of the plugin's objects. HA relationships, option data, option definitions, vendor option spaces, hooks, hook groups, Stork servers and Stork agent groups have theirs now, each with a single-object and a `_list` query root and with filters. The types that were there lead to them: a DHCP server gives its `ha_relationship`, `client_classes`, `option_data` and `hook_groups`, a subnet, a pool and a client class their `option_data`, a D2 daemon its `hook_groups` and a DDNS domain its `ha_relationship`. Option data says where it is used (`dhcp_servers`, `subnet_items`, `pool_configs`, `client_classes`) and gives its `name`, `code` and `kea_space`. No type has a secret: an HA relationship gives its basic-auth user and where the password is kept, not the password. The Stork roots exist only with `enable_stork` on, like the Stork REST routes. The *GraphQL API* page of the documentation lists them.
- **Filters by name.** DHCP servers, client classes, TSIG keys, D2 daemons and DDNS policies could not be filtered by `name` in GraphQL. They can now, like the new types.
- **Search.** A subnet is found by its prefix or by an address inside it, a pool by either end of its range or by its description, a DDNS domain by its zone, and a DDNS server override by its name server or description. Those saved before the upgrade are found after `python manage.py reindex netbox_dhcp_kea_plugin`, run once NetBox has been restarted on the new version. NetBox stores what it searches when an object is saved, so after a prefix, a range or a zone is renumbered or renamed, its subnet, pool or domain is found by the old value until it is saved again or reindexed.

A test now fails when a model has no GraphQL type or no search index, unless it is listed as left out on purpose, and the examples of the GraphQL page are run as queries.

### Development — one place each for pool ranges, the vendor sub-option space and an HA member's source
Three rules were written out wherever they were needed, so a change to one had to be made in all of them. Each has one method now:

- **The IP ranges that are a subnet's pools.** `Subnet.pool_address_set()` gives the addresses a reservation stays out of, and `Subnet.range_pool_entries()` the rows of the *Pools* tab. A static reservation's check and the tab queried and built them themselves. A range's "first - last" text, put together in eight places, is `range_text()`.
- **The option space of a sub-option sent in option 125.** `VendorOptionSpace.vivso_space` is the `vendor-<enterprise id>` name, and `OptionData.kea_space` the space an option is rendered in. The option data and the client class built them in four places.
- **The server whose subnets, client classes and options an HA member renders.** `DHCPServer.config_source()` is the relationship's primary, or the server itself outside HA and in a relationship without a primary. The models, the server form and its view, the client class filter and the demo data each looked the primary up themselves.

`DHCPServer.to_kea_dict()` was about 250 lines, with one block written out six times and another four. It is 63 lines now and calls six methods of one part each: the server's own keys, the options and the classes in use, the option definitions, the subnets with the global reservations, and the hooks libraries. The rendered configurations are the same, down to the order of their keys.

### Development — the tests of client classes and reservation modes use real objects
`tests/test_models.py` and `tests/test_reservation_modes.py` built their objects from mocks and patched the methods under test, so a change that moved a query broke them, and a mistake in those methods could pass. They now render real servers, subnets, option data and devices, and assert on the configuration. A client class is rendered both ways it is read: from the database, and from what a server's render loaded.

`Subnet.get_kea_global_reservations()` is gone: only those tests called it. The server strips the address from global reservations itself.

The API client, an HA pair and the devices and VMs that give a subnet its reservations are fixtures in `tests/conftest.py` (`api_client`, `ha_pair`, `ha_pair_factory`, `hosts`), where nine and four test files each had their own.

### Development — Kea's own check runs locally, and covers what the plugin refuses
- `make kea-image` builds a container image with Kea 3.0 or 3.2 (`KEA=kea-3-2`), installed by the script CI uses. `make test-kea` runs the tests marked `kea` against it. Before, Kea's check ran only in CI, so a configuration Kea refuses was found after the push.
- `tests/test_kea_agreement.py` gives Kea the values the plugin refuses when they are saved, and the configurations it renders around a duplicate MAC address, an address inside a pool, an IPv6 subnet and an HA relationship without a primary. Kea refuses the first and accepts the second, on 3.0 and 3.2. CI's Kea 3.2 job runs every test marked `kea`, not only the demo data's check.
- The tests found two places where the plugin is stricter than Kea, both kept: Kea lets a boot file name of 128 bytes through although it names 127 as the most, and skips an empty element in an option definition's record types.

### Fixed — the Pools column was empty on the Subnets tabs
The *Subnets* tab of a DHCP server, a client class and a DDNS policy showed a dash in the *Pools* column for every subnet. Only the main subnet list counted the pools. The tabs count them now.

### Changed — the DHCP server REST list, pools over GraphQL and D2 rendering take fewer queries
- **The DHCP server list of the REST API,** which a deployment's inventory reads, looked up each server's HA relationship and its members, its D2 daemon and DDNS policy, and each global option's definition and IP sources one by one. They are loaded for the page together: a list of 31 servers went from 115 queries to 49.
- **A subnet's pools and out-of-pool addresses** read the prefix's IP ranges once where they read them twice, and no longer work out the available addresses of a subnet that has no room outside its pool anyway. The GraphQL fields `pools` and `available_out_of_pool_count` share the ranges when both are asked for: for 407 subnets the answer went from 2.8 seconds to 1.7. The subnet's *Pools* tab reads them once as well.
- **A D2 configuration** read each domain's per-server overrides twice. They are loaded for all its domains in one query.
- **An option whose data follows a CNAME record** takes one query per name, not two.

What these return is the same.

### Changed — lists and a subnet's pages no longer query for every row or load every host
- **The option data list,** which the pages of servers, subnets, pools and client classes embed too, looked up each row's IP sources, their addresses and its vendor space's manufacturer one by one. They are loaded for the page together: a list of 71 options went from 208 queries to 48. The REST API's option data list is loaded the same way.
- **The pool and static reservation lists,** in the UI and the REST API, looked up each row's prefix to name its subnet. The prefix now comes with the row.
- **Every page of a subnet,** its changelog and journal included, derived all its reservations to show their number on the *Reservations* tab: every address in the prefix with its interface and its device or VM. The number is now counted in the database. The *Reservations* tab itself loaded them three times, and loads them once.

### Changed — client classes render from the options already loaded
A server's render loads every class's options together, but each class then asked the database again: whether it has option 43 or option 125 data, for its vendor spaces and their definitions, and for its options in order. That was about six queries per class, and one more for every vendor space's definitions. The classes now read what the render loaded, so more classes cost no more queries. A client class's page, which shows the class's entry twice, loads its options once: a class with five options went from 43 queries to 24. The rendered configuration is the same, except that two options of one class with the same code now always come in the same order.

### Changed — NetBox's prefix API no longer pays a query per prefix for `dhcp_config`
The plugin adds a `dhcp_config` field to NetBox's own prefix API. Each prefix in a list cost one query for its subnet, and more for the relay targets of an HA relationship, whether or not the caller used DHCP at all. A page's subnets, servers and HA members are now loaded together: on a NetBox with about 400 subnets, a page of 500 prefixes went from 736 queries and 1.4 seconds to 20 queries and 0.3 seconds. The field's values and its `view_subnet` check are the same.

## 1.0.1 (2026-12-17)

Fixes found in a review of 1.0.0: secrets and permissions, the import, the API and the option data pages, and configurations Kea refused or ran otherwise than set. The server page and the rendering of a configuration are faster.

### Upgrading from 1.0.0
Run `python manage.py migrate` (migration `0027`, validators and help texts only) and restart NetBox. Then:

- **Take secrets out of the change log.** Entries written before still hold them: run `python manage.py remove_logged_secrets`, with `--dry-run` first to count them. See *Fixed — stored secrets are no longer written to the change log*.
- **API tokens need more permissions.** A token that calls `static-reservations/provision/` needs `ipam.add_ipaddress`, `dcim.add_macaddress` and `view_subnet` beside `add_staticreservation`, and `view_staticreservation` to read a reservation back by `external_id`. One that reads relay targets from the prefix side, the prefix API's `dhcp_config` or `relay-config/?prefix=`, needs `view_subnet`.
- **`kea-config/` can answer 409** for a TSIG key, HA relationship or server whose name gives no secret file name. Rename it.
- **Some configurations change once:** a MAC address that was in a subnet's reservations twice is now there once, with the others left out; with `enable_ddns` off, `Dhcp4` has no DDNS keys; VIVSO sub-options get full definitions. Check a server's *Configuration problems* panel, on its *KEA Configuration* tab, or `config-problems/` before deploying.
- **Values saved before** that Kea refuses are not changed. Each shows as an error the next time its object is edited.

### Added — a server's configuration problems, on its KEA Configuration tab and in the REST API
Some configurations NetBox rendered were refused by Kea, or run otherwise than set, and nothing said so before the deploy:

- **The same MAC address twice in a subnet,** such as two devices with one MAC, or a static reservation for a device's MAC at another address. Kea refuses the whole configuration. The same goes for the global reservations, where every subnet's reservations meet. Now the first is rendered, a static reservation over a device's and otherwise the lowest address, and the others are left out.
- **A device's address inside a pool** of a subnet whose reservations are out of pool. Kea does not look up a reservation for an address in a pool, so the host gets a pool address.
- **A subnet on an IPv6 prefix,** which the `Dhcp4` configuration leaves out.

These are listed now with what the server's page already checked, such as an HA relationship without a primary or a class no client can match, and a `member()` of a class the server does not render. They are in a *Configuration problems* panel on the server's *KEA Configuration* tab and at `dhcp-servers/{id}/config-problems/`, each with its severity, a message and the object to change. `kea-config/` is unchanged.

### Fixed — a member of an HA relationship without a primary rendered objects nobody could edit
In a relationship with a primary, every member is configured from the primary's subnets, client classes and global options. Without one, each member is configured from its own, but it was treated as a standby all the same: its edit form left out its global options and client classes, its *Subnets*, *Global Option Data* and *Global Client Classes* tabs were hidden, and the client class checks skipped it. What it rendered could be neither seen nor changed from its page.

Such a member is now treated as a server outside HA, and its page no longer carries the *HA Standby* badge. Every member's page also lists what its relationship lacks for Kea, such as *Hot standby needs exactly one primary server; found 0.*: Kea 3.0 and 3.2 refuse an HA configuration without a primary in every mode.

### Fixed — turning `enable_ddns` off left Dhcp4 sending DDNS updates
With `enable_ddns` off, the local D2's `DhcpDdns` and its TSIG key files were no longer rendered, but `Dhcp4` kept its `dhcp-ddns` block and the `ddns-*` keys of the server's, subnets' and pools' DDNS policies. kea-dhcp4 went on sending updates to a D2 nobody configured. Now none of it renders while the flag is off. The settings stay in the database and render again when it is turned back on.

### Fixed — values Kea refuses were saved, and failed only when Kea loaded the configuration
Each of these made Kea 3.0 and 3.2 refuse the whole configuration it was in. They are now refused when they are saved, in the forms, the REST API and the CSV import:

- **Hook parameters** that are not a JSON object, such as a list or a string. Kea reads a hook's parameters as a map.
- **A client class's boot fields** longer than a DHCP packet holds: a server host name over 63 bytes, a boot file name over 127. A letter outside ASCII counts as two bytes or more.
- **Option definition and vendor option space names** with anything but letters, digits, hyphens and underscores, or starting or ending with a hyphen or underscore. That includes a dot or a space. The same goes for the space a definition encapsulates.
- **Option definitions Kea cannot build:** dhcp4 code 0 or 255, a code over 255 in any DHCPv4 space, an array of strings, binary data or empty options, an array that encapsulates a space, and a record with fewer than two fields or a field type Kea has no record field of. A definition changed from a record to another type no longer keeps its record types; they used to stay in the database and be rendered, and Kea refused them.
- **A client class test with `member()` of a class that does not exist,** or of the class itself. Kea's own classes are taken: `ALL`, `KNOWN`, `UNKNOWN`, `BOOTP`, and those starting with `VENDOR_CLASS_`, `HA_`, `AFTER_` or `EXTERNAL_`. A test saved before is checked when it changes.
- **TSIG key names Kea's D2 cannot read as a DNS name:** with a colon, an empty label (two dots in a row, or a dot first), a label over 63 bytes, or more than 255 bytes in all.

A TSIG key, an HA relationship and a DHCP server each name a secret file. Two names such as `site a` and `site-a` gave the same file name, and the secret files clashed only at deploy time; a name with no letters or digits made `kea-config/` fail with a server error. Both are refused now. `kea-config/` answers 409 for a name saved before, as `secret-files/` does, and the *KEA Configuration* tab says why it shows no configuration.

Stork's env files are written line by line from a Stork server's database host, name and user, its base URL and endpoint name, and an agent group's Prometheus exporter address. A line break in one of them added a line, which could set another variable. These fields now refuse spaces, line breaks, quotes and backslashes.

The checks apply to values entered from now on. A value saved before shows as an error on the form the next time the object is edited.

### Fixed — vendor sub-options sent in option 125 (VIVSO) were defined incompletely, or not at all
Kea reads the sub-options of option 125 from the space `vendor-<enterprise id>` and needs each one defined there. The plugin wrote that definition from the client class that sends the sub-option, with the name, code and type only. An array sub-option was defined as a single value, and Kea refused the whole configuration over a record sub-option: `invalid number of data fields: 0 specified for the option of type 'record'`. A sub-option that encapsulates a space lost that too.

A VIVSO sub-option set on a DHCP server, a subnet or a pool got no definition unless a client class on the server happened to send the same one. Kea refused that configuration as well: `definition for the option 'vendor-<id>.<name>' having code '<code>' does not exist`.

The definition is now written for every VIVSO sub-option a server's configuration uses, wherever it is set, and carries `array`, `record-types` and `encapsulate` as the definition in the vendor's own space does. A configuration that rendered correctly before renders the same.

### Fixed — a subnet's Auto Reservations could only be read and set on its edit form
The setting decides whether the addresses of devices and VMs in the subnet's prefix are rendered as reservations, but it was missing everywhere except the edit form. `auto_reservations` is now in the REST API, where it is also a filter, in GraphQL, and in the CSV import and its *All Data* export. The subnet's page shows it under *Reservation Mode*, and the list has an *Auto Res.* column to add.

Two more fields were missing from the REST API. A static reservation's `last_synced` can be read and set, so a sync source can record its runs. An option data's `record_manual_fields` is returned read-only: the fields of a record option are set on the edit form. A test now fails when a model field is in no serializer.

### Added — an option data's page shows where it is used
The page had one tab, *Client Classes*, although option data is also assigned to DHCP servers as a global option, to subnets and to pools. To see where a value was used before changing or deleting it, each of those had to be opened. The page now has the tabs *DHCP Servers*, *Subnets* and *Pools* as well, each with a count and the list's filters, listing the objects the user may view.

### Fixed — adding DDNS domains for several zones changed the domains some already had
The *Add* form of DDNS domains takes several zones. A zone after the first that already had a domain in the chosen scope was not refused: the form replaced that domain's TSIG key, user context, *Always include* and tags with its own. A user with only the `add` permission could change existing domains that way, and a form without a key took the key off them. The form now refuses every zone that has a domain in the scope and names it.

### Fixed — a CSV import could change a standard option definition
The edit page and the REST API refuse to change the option definitions the plugin ships. The rule was in the views and the serializer, not in the model, so an import row with the `id` of a standard definition changed its name, type or code. The model holds the rule now, as it does for standard hooks, so every way of writing keeps it. A definition also cannot be turned into a standard one.

### Fixed — a DHCP server took two values for one option
A subnet, a pool and a client class refuse two option data with the same space and code. A server's global options were not checked, so its configuration could carry one option twice. The server's edit form refuses it now.

### Fixed — the option data import had no Code column and refused a name two definitions share
The option data list shows and exports a *Code*, but the import refused a `code` column. It found the option definition by name alone, although a definition is unique by vendor option space and code: one name can be in the standard space and in several vendor spaces. A row naming such a definition was refused, so its option data could not be imported at all.

The import now takes `code`, and the *All Data* export writes it. A row names its definition by name, by code, or by both. When they fit more than one definition, it means the one in the row's `vendor_option_space`, or a standard definition when the row has none, as the selector on the edit form does. A row whose definition name is the only one of its kind imports as before.

### Fixed — the plugin's own endpoints skipped a permission's constraints
NetBox can limit a permission to some objects by its constraints. Its generic views and API endpoints follow that; several places where the plugin checks a permission itself asked only whether the user had the permission at all:

- **Stored secrets.** A `view_secret_*` permission limited to some objects showed the secret of every object: in the REST API, in `secret-files/`, in the *All Data* export and on a TSIG key's page. Each now asks for the object. The export writes a secret's column only when the permission covers every object in the file, since a blank cell would empty a secret on the next import.
- **`static-reservations/provision/`** asked for `add_staticreservation` alone, though it also creates an IP address and a MAC address. It took any subnet, and an `external_id` returned the reservation that has it, wherever that is. It now takes `ipam.add_ipaddress` and `dcim.add_macaddress` as well, only allocates in a subnet the user may view, creates nothing that an `add` permission's constraints leave out, and returns an existing reservation only to a user who may view it.
- **`subnets/{id}/pools/`** lists the pool configurations the user may view. The address picker of the static reservation form offers nothing for a subnet the user may not view, and otherwise only the addresses the user may view.
- **Change primary**, on the page and as `change-primary/`, asks that the user's `change` permission covers both servers.

`kea-config/` still renders everything a server uses: a configuration with parts left out is not one to deploy. Viewing a server means reading everything it renders.

After upgrading, give a token that calls `provision/` these permissions beside `add_staticreservation`: `ipam.add_ipaddress`, `dcim.add_macaddress`, `view_subnet`, and `view_staticreservation` if it sends an `external_id` again to read the reservation back. Without the first two the call answers 403.

### Fixed — a prefix's DHCP data was shown without `view_subnet`
The *DHCP Configuration* panel on a prefix's page, the `dhcp_config` field the plugin adds to NetBox's prefix API, and the `relay-config/?prefix=` lookup showed a subnet's server, relay targets, classes and options to anyone who could view the prefix. All three now ask for `view_subnet` on the subnet. The lookup also found prefixes the user's own permission hides; it no longer does.

After upgrading, give `view_subnet` to the users and API tokens that read relay targets from the prefix side. Without it the prefix API returns `"dhcp_config": null` and the `relay-config/` lookup answers 403.

### Fixed — the REST API accepted any DNS record ID as a bound record
A DHCP server's `pki_record_id` and a Stork server's `endpoint_record_id` took any number over the REST API, while the forms offer only active, unmanaged `A`, `AAAA` and `CNAME` records. Since deleting the server deletes the record it is bound to, a user who could change and delete servers could delete any DNS record. The models now hold the picker's rule, so the API refuses another record with a 400, and a user can bind only a record they may view. A bound record's name is checked against `pki_allowed_zone_suffixes` as a typed name is. The bound record is also deleted the way netbox-plugin-dns deletes one: its PTR record goes with it and the zone's serial is updated, which a server's deletion skipped before.

### Fixed — edit forms no longer send a stored secret to the page
The edit forms of a TSIG key, an HA relationship and a DHCP server filled the secret's field with the stored value. The field was masked, but the value was in the page source, so a user who could change the object could read a secret without its `view_secret_*` permission. The forms now show a row of dots that are not the secret. Leave them to keep it; emptying the field or typing a new value works as before.

### Fixed — stored secrets are no longer written to the change log
A TSIG key's secret, an HA relationship's basic-auth password and a DHCP server's control socket password were recorded in NetBox's change log with every change to the object, and event rules sent them to webhooks. Anyone who could view object changes could read them without a `view_secret_*` permission. Both now leave them out. Each entry has a fingerprint instead, such as `secret_plaintext_fingerprint`: a short keyed hash that shows that a secret changed without giving it away.

After upgrading:

- Entries written before still hold the secrets. Run `python manage.py remove_logged_secrets` to take them out; `--dry-run` counts them first. Replace any secret NetBox stored while people who should not have it could view changes, or while an event rule sent these objects to a webhook.
- With NetBox Branching, a secret set in a branch no longer reaches main with a merge. Set it again after merging, or keep it in OpenBao.

### Added — the filter forms' lookup pickers
The *Filters* tab of every list now has NetBox's lookup picker next to the fields that support one, so a filter can be *is not*, *contains*, *starts with*, *greater than* or *is empty* as well as *is*: a server's name, status and HA role, an option definition's name, code and type, a reservation's subnet and MAC address, and so on. NetBox adds the picker only for models whose filterset is registered, and the plugin's were not. Yes/no filters and the computed ones (a DDNS domain's scope, an option definition's option space, a hook's allowed processes) have no picker.

### Changed — a DHCP server's page checks its client classes in a few queries
Each time it opens, a server's page looks for pools and subnets no client can reach and for classes nothing uses. The pool check ran a query for every subnet. The unused-classes check ran four for every subnet when the server has a class with *Only in additional list*. Both now take the same few queries for any number of subnets: on a server with 52 subnets the page's checks went from 61 queries to 9. What the checks report is the same.

### Changed — rendering a server's configuration takes far fewer database queries
Rendering a configuration, for the `kea-config` endpoint and the *KEA Configuration* tab, looked up each address's interface, device and MAC address one query at a time, about ten queries per reservation. Each subnet's prefix, options, classes, pools and static reservations, and each option's IP sources, were looked up the same way. They are now loaded for all of a server's subnets together. A server with 52 subnets, 112 pools and 205 reservations went from about 2.3 seconds and 2,750 queries to about 0.35 seconds and under 200. What is left is two to four queries per subnet, for its addresses and IP ranges, however many pools and reservations it has. The rendered configuration is the same.

### Removed — the Configuration Summary panel on a DHCP server's page
To show five counts, the page rendered the server's whole Kea configuration, every pool and reservation included. On a server with 52 subnets and 205 reservations that took over two seconds and 2,700 database queries each time the page opened. The panel is gone and the page no longer renders the configuration. The *Subnets*, *Global Option Data* and *Global Client Classes* tabs show the same counts; the option definitions and hook libraries are in the *KEA Configuration* tab.

## 1.0.0 (2026-12-14)

The first stable release. It targets NetBox 4.7 with netbox-plugin-dns 1.7, and Kea 3.0 and 3.2: CI checks the rendered configuration with `kea-dhcp4 -T` and `kea-dhcp-ddns -t` on both.

### Upgrading from 0.13
Run `python manage.py migrate` (migrations `0018` to `0026`), restart NetBox, then `python manage.py reindex netbox_dhcp_kea_plugin`. Every server's configuration changes once. Before deploying it:

- **Secrets are files.** The configuration names files under `kea_secret_dir` instead of holding TSIG secrets and passwords. The deployment has to write them from the new `secret-files/` endpoints first. See *Changed — secrets are files Kea reads*.
- **Hook libraries are bare file names** that Kea finds in its hooks directory. Clear a hook group's `library_path` unless it is that directory on every server.
- **New keys and orders:** `loggers` (Kea logs to `/var/log/kea`), HA `restrict-commands: true`, the `client-classes` and `control-sockets` lists in place of `client-class` and `control-socket`, and client classes and option definitions in a stable order. Anything parsing the configuration for the old keys has to read the lists.
- **Kea 3.2:** a server on Kea 3.2 needs a control socket user when its HTTP control socket is on. Set *Kea version* on each server or HA relationship, or the `default_kea_version` setting, which is `3.0`.
- **Removed:** `renew_timer` and `rebind_timer` on client classes, which Kea refused (their values are dropped); `kea-ctrl-agent` as a hook process; the `is_standard` column of the hook CSV import.

### Added — adaptive lease times, the allocator and the min valid lifetime
A server and a subnet have *Min valid lifetime*, *Allocator* (iterative, random or flq) and *Adaptive lease time threshold*, rendered as `min-valid-lifetime`, `allocator` and `adaptive-lease-time-threshold` when set; a subnet takes the server's where its own are blank. Above the threshold, the share of a subnet's pool addresses in use, new clients get the min valid lifetime, so a busy pool such as guest Wi-Fi gets its addresses back sooner. The threshold needs Kea 3.1.1 or later, by the server's *Kea version*, and the flq allocator: Kea 3.0 refuses the key, and later Kea ignores it with another allocator. A server before Kea 3.1.1 never gets the threshold in its configuration, even one saved before its version, or the `default_kea_version` setting, was lowered: the first part of the configuration that depends on the version. Saving a server or a subnet now checks min ≤ valid ≤ max lifetime as Kea does, counting a minimum a subnet takes from its server; a server's valid lifetime above its max was not checked before. Nothing changes in a configuration until the fields are set. Needs migration `0026`.

### Changed — a CSV import may leave out columns that have a default
A new object's row had to give every column whose field has a default, or the import refused it with "This field is required": a new HA relationship needed all its timing and thread columns and the password backend. Such a column may now be left out or blank, and the object gets the default. This covers DHCP servers, HA relationships, subnets, option data, D2 daemons, TSIG keys, Stork servers and Stork agent groups. A DHCP server's and a Stork server's `status`, an HA relationship's `mode` and a hook's `allowed_processes` stay required. A row that updates an object still changes only its columns.

### Removed — the Control Agent as a hook process
Kea 3.0 deprecated the Control Agent and Kea 3.2 removed it; the plugin never rendered a configuration for it. A hook can no longer list `kea-ctrl-agent` among its processes, and the migration removes it from the hooks that did. The standard *Role-Based Access Control* hook (`libdhcp_rbac.so`), which listed only the Control Agent, now lists `kea-dhcp4`, `kea-dhcp6` and `kea-dhcp-ddns`, which is where Kea 3.0 and 3.2 load it. It is available to ISC support subscribers only. Needs migration `0025`.

### Added — Kea logs to a file, which Stork can show
A DHCP server and a D2 daemon render a `loggers` section. By default Kea logs at INFO to `/var/log/kea/kea-dhcp4.log` or `kea-dhcp-ddns.log`, which it rotates at 20 MiB keeping 5 files, and to stdout as before. Stork's agent finds the file there and shows it; without `loggers` it logged that it found none on every poll. Each server and daemon has *Log to file*, *Log to stdout*, *Log severity* and *Log debug level*; with both outputs off no `loggers` is rendered. New settings: `kea_log_dir`, which has to be Kea's log directory since Kea 3.0 refuses any other, `kea_log_maxsize` and `kea_log_maxver`. Every server's configuration changes once. Needs migration `0024`.

### Added — HA `restrict-commands`, on by default
An HA relationship has *Restrict commands*, on by default, rendered as `restrict-commands`. The HA listener then accepts only the commands HA peers send each other. Kea 3.2 changed its own default to true; rendered for every version, a Kea 3.0 server gets the same behaviour now rather than at its upgrade. Anything that sends other commands to the HA port has to use the control socket instead. Needs migration `0023`.

### Changed — secrets are files Kea reads, for every Kea version
A rendered configuration no longer holds a secret. Kea reads each one from a file under the new `kea_secret_dir` setting, `/etc/kea/secrets` by default:
- a TSIG key renders `secret-file`, not `secret`;
- an HA peer renders `basic-auth-password-file`, not `basic-auth-password`;
- an HTTP control socket with a user renders `authentication` with `user-file` and `password-file`.

The deployment writes the files from two new endpoints, `dhcp-servers/{id}/secret-files/` and `d2-daemons/{id}/secret-files/`. Each file has the value NetBox stores, which needs the matching `view_secret_*` permission, or an OpenBao reference. See *Secret files* in the usage guide. Kea 3.0 and 3.2 both accept these forms, so every server's configuration changes once, whatever its version.

Since the configuration holds no secret, `kea-config/` and the configuration tabs need no secret permission any more, and nothing is redacted. The KEA Configuration tab lists the server's secret files. `requires_secret_substitution` is gone from the D2 daemon API and GraphQL, because a configuration no longer carries references to substitute.

### Added — authentication on the HTTP control socket
A DHCP server's HTTP control socket takes a user and a password, stored in NetBox or as an OpenBao reference. A blank stored password is generated. The form suggests `stork-api`, since Stork's agent uses a user starting with `stork`. The new `view_secret_dhcpserver` permission gates the stored password. Kea 3.2 refuses an HTTP control socket without authentication, so a server running 3.2 or later, or an HA relationship raised to 3.2, is refused while an HTTP control socket has no user. The demo data's servers have one, and its HA pairs a password, so the Kea 3.2 CI check now runs with its security checks on. Needs migration `0022`.

### Added — the Kea version a server runs
A DHCP server has a *Kea version*: a release train such as `3.0`, or a full version such as `3.2.1`. Blank follows a new setting, `default_kea_version`, which defaults to `3.0`. An HA relationship has the field too and sets the version for all its members, so a pair is upgraded in one edit; a member's own version must stay blank. The server API has `kea_version`, the stored value, and `effective_kea_version`, the version the server runs, which is what a deployment installs from. The rendered configuration doesn't depend on it. Needs migration `0021`.

### Changed — a list's "All Data" export is the CSV its import reads
No list's export could be imported back. The headings mixed field names and display names, which the import refuses, and the file had timestamps and other columns the import doesn't take.

*All Data* now writes `id`, then the import's columns in the import's format, then the tags and custom fields. Imported with its `id` column, each row updates the object it came from; without it, each row creates one. The file follows the list's filters, leaves out standard option definitions and hooks, and has a TSIG key's secret or an HA relationship's password only for a user with the permission to view it. DDNS server overrides have no import and keep NetBox's export. See *Import and export* in the usage guide.

*Current View* writes the table as shown. The table headings that were field names, such as `ip_address`, are now readable, such as *IP Address*. The separate export tables of subnets, option definitions and option data are gone, so their *Current View* now has the columns you chose.

### Fixed — the "Current View" export of option definitions and option data failed
Exporting either list's current view failed with a server error.

### Fixed — the option definition CSV import
- A row without an `option_space` column skipped the check that a definition outside a vendor option space doesn't take a standard option's code, so it could import a custom dhcp4 definition on a standard code, which the edit form and the API refuse and Kea rejects. The row gets `dhcp4`, the default, and the check.
- A `space` that is neither `dhcp4`, `dhcp6` nor a vendor option space's name put the definition in `dhcp4`. It is now refused: `No vendor option space is named '...'`.
- Updating a definition (a row with `id`) that left out `option_type` failed with a server error, and one in a vendor option space that left out the space columns could be refused as a clash with a standard option. Both now use the definition's own values for what the row leaves out.

### Fixed — a custom dhcp4 definition on a code Kea defines itself
Kea defines 30 dhcp4 options that have no standard definition here, among them the protocol options 50, 51, 53, 55, 58, 59 and 61, and 81 and 82. A custom definition on one of their codes was accepted, and Kea refused the configuration: `unable to override definition of option '53' in standard option space 'dhcp4'`. The form, the import and the API now refuse it. A definition saved before is refused when next saved: move it into a vendor option space, or delete it.

### Fixed — the DDNS panel showed the server's own "Updates Enabled"
A server whose HA relationship sets the D2 daemon takes `ddns_enable_updates` from the relationship, and its DDNS panel marks the value as inherited. The value shown was the server's own, so the page could show updates off while the configuration had them on. It now shows the relationship's.

### Fixed — a PKI zone suffix matched part of a label
With `pki_allowed_zone_suffixes` set to `[".pki.example.net"]`, the name `kea-a.evilpki.example.net` was accepted. A name now matches a zone by whole labels, and a suffix may end with a dot. Names saved before are not checked again until their server is saved.

### Fixed — the `ddns_secret_backend` setting had no effect
A new TSIG key started with `plaintext` whatever the setting said. It now starts with the setting's backend, on the add form and in the API. Existing keys keep theirs. Needs migration `0020`.

### Fixed — a CSV import set left-out checkbox columns to false
A new object's checkbox column left out of a CSV import was saved as false, even where the field defaults to true. It now gets the default. This affected:
- option data `csv_format`: a row without it wanted its data in hex;
- an HA relationship's `enable_multi_threading` and `http_dedicated_listener`;
- a server's `ha_auto_failover`;
- a Stork agent group's `prometheus_per_subnet_stats`.

Objects imported before keep false. Check them if their CSV left the column out.

### Fixed — `ha_tls` rendered a configuration Kea refuses
A server with `ha_tls` on got `https://` HA peer URLs, but the plugin sets none of the files Kea's HA TLS needs, so Kea refused the configuration: `https scheme is not supported for server kea-a where TLS is disabled`. `ha_tls` is now refused until the plugin supports HA TLS; the HA reverse proxy provides TLS instead. A server saved with it on is listed in its relationship's configuration errors: turn it off. (#73)

### Fixed — a client class sent option data without its IP sources
A client class wrote its option data's stored value, where a server and a subnet assemble it from the IP sources and record fields. Option data with IP sources went out with whatever value was typed by hand, and a record option with an IP field went out empty. A class now sends the same data as a server or a subnet. Its *KEA Configuration Preview* in ASCII still decodes hex data. (#74)

### Fixed — turning on the HA reverse proxy didn't check the members
A member of a relationship with the proxy needs an `ha_address`, an `ha_egress_base_port` and a `pki_fqdn`, with `ha_tls` off. Its own form checks that, but turning the proxy on in the relationship checked none of its members. It is now refused until every member is ready, and the error lists what each lacks. With the proxy on, the relationship's page lists a member that lacks one. (#75)

### Fixed — a pasted TSIG secret was silently replaced
A secret that wasn't base64 of the algorithm's exact length was replaced with a random one on save, without a word: a pasted `tsig-keygen` key statement, a typo, or a valid key of another length. The DNS server didn't have the new secret, so every update failed with BADSIG. Now the secret of a pasted key statement is kept, a secret of any length is kept, and anything else that isn't base64 is refused, as is a key statement for another algorithm. A secret is generated only when the field is empty. Check keys that were created by pasting: their secret may not be the DNS server's. (#76)

### Fixed — a new HA standby kept the client classes chosen for it
An HA standby takes its client classes from the primary, so client classes chosen when adding a standby go to the primary. They stayed on the standby instead, where Kea's configuration ignores them, and the page didn't show its note about the move. They now go to the primary, and the note shows. A standby added before keeps them: assign them to its primary.

### Changed — hook libraries load from Kea's own hooks directory
Kea 3.0 and later load hook libraries only from their hooks directory, and refuse any other: `invalid path specified: '/usr/lib64/kea/hooks', supported path is '/usr/lib/x86_64-linux-gnu/kea/hooks'`. That directory differs between platforms, so a hook group's old default, RHEL's `/usr/lib64/kea/hooks`, failed on Debian and Ubuntu.

A hook group's `library_path` is now empty by default, and its libraries render as bare file names such as `libdhcp_lease_cmds.so`, which Kea looks up in its hooks directory (`kea-dhcp4 -W` prints it; `KEA_HOOKS_PATH` overrides it). The HA libraries the plugin adds use bare file names too when the server's hook groups name no common directory, where they used `/usr/lib64/kea/hooks`. The demo data's hook groups have no directory.

Existing hook groups keep their `library_path`. Clear it, unless it is Kea's hooks directory on every server the group is assigned to. Needs migration `0019`.

### Fixed — HA libraries rendered as `/libdhcp_ha.so`
A server in an HA relationship whose hook groups all had an empty `library_path`, and did not list the HA libraries, got `/libdhcp_ha.so` and `/libdhcp_lease_cmds.so`, which Kea refuses. They are now bare file names.

### Fixed — a standard hook's page showed a Delete button
A standard hook can't be deleted, but its page and its Hook Groups tab still showed the Delete button, which only led to the refusal message. A standard hook's pages no longer show it.

### Changed — the hook CSV import has no `is_standard` column
Only the hooks the plugin ships are standard, so `is_standard` in a hook import could only be false. The column is gone, and an import creates custom hooks. A CSV that still has the column fails with `Unrecognized header: is_standard`: remove the column.

### Changed — the demo data uses open source hooks only
The demo data's "Extended DHCP4 Hooks" group had "Config Backend Commands" (`libdhcp_cb_cmds.so`), a premium hook that ISC's `isc-kea-hooks` package doesn't ship, so Kea refused the demo configuration on a plain install. The group now has "Class Commands" (`libdhcp_class_cmds.so`) in its place. Demo data generated before keeps the old hook; `generate_kea_demo_data --clear` recreates it.

### Changed — `generate_kea_demo_data` stops on an error
The command printed a warning when it failed to create an object and carried on, so a broken run could still end with "Demo data generation complete!". It now stops with the error, and since the run is one transaction, none of it is kept. An object that NetBox refuses on a validation rule, such as a required custom field with no default, is still skipped with a message, as before.

### Fixed — subnets, pools and the D2 daemon used keys newer Kea refuses
A subnet's or pool's restricting class rendered as `client-class`, and a D2 daemon's control socket as `control-socket`. Kea 3.0 deprecated both for the lists `client-classes` and `control-sockets`, and Kea's newer grammar no longer has the singular keys, so a configuration using them would fail `kea-dhcp4 -t` or `kea-dhcp-ddns -t` after an upgrade. The plugin now renders the lists, which Kea 3.0 already takes:

```json
"client-classes": ["VOIP_phones"]
"control-sockets": [{"socket-type": "unix", "socket-name": "/var/run/kea/kea-ddns-ctrl-socket"}]
```

Anything that reads the rendered configuration and looks for the old keys has to look for the lists.

### Fixed — a server's client classes and option definitions rendered in a shifting order
A server's `client-classes` and `option-def` came out in an order that followed the objects' database IDs, so the same objects could render in a different order after an unrelated change, and a deployment would see a configuration change where there was none. Worse, Kea evaluates client classes in the order they are listed and refuses a test that uses `member('X')` when class X comes later, so a configuration could fail `kea-dhcp4 -t` depending on the IDs.

Client classes are now listed by name, except that a class comes after the classes its test uses with `member()`. Option definitions are sorted by space and code. Expect a one-time reordering of both in every server's configuration.

### Fixed — a standard option definition's page showed Edit and Delete
A standard option definition can't be changed or deleted, but its page showed both buttons, which only led to a refusal message. The template meant to hide them overrode a block NetBox's object page no longer has. The view now leaves the buttons out, and the page keeps its read-only badge.

### Added — `generate_kea_demo_data --seed`
`--seed N` makes the command's random choices (lifetimes, which options and classes go on which subnet and pool) the same on every run, so the same seed on an empty database creates the same demo data.

### Development — mypy is gone
`make mypy` crashed inside django-stubs, and CI never ran it. NetBox has no type hints, so there was little for it to check. mypy and django-stubs are out of the `dev` extra, and the `make mypy` target is gone.

### Development — more tests
The list searches and custom filters, the option definition and option data forms, and the `repair_dhcp_services` command have tests. `tests/test_clientclass_redirect.py` tested a copy of the client class form's HA logic; it now submits the form.

### Development — the demo data command is split by object type
The 2400-line `generate_kea_demo_data` command is now a package, `netbox_dhcp_kea_plugin/demo_data/`, with one mixin per object type: `options`, `client_classes`, `servers`, `ha`, `hooks`, `subnets`, `stork` and `ddns`, plus `prerequisites`, `cleanup` and `common` for the shared helpers and constants. The command keeps its arguments, `handle()` and `generate()`, which runs the steps in order. The methods moved unchanged, and the demo data comes out the same for a given seed.

### Development — a snapshot of the demo data's rendered configuration
`tests/test_demo_config_snapshot.py` generates the demo data with a fixed seed and compares each server's rendered configuration with the files in `tests/snapshots/demo_data/`. A change to how the plugin renders a configuration now shows in the pull request's diff; `make snapshots` rewrites the files after an intended change.

### Development — `models.py`, `forms.py` and `views.py` are packages
The 6100-line `models.py` is now `models/`, one module per area: `servers`, `subnets`, `client_classes`, `options`, `hooks`, `ha`, `stork` and `ddns`, plus `common` for shared validation and `defaults` for the field defaults read from `model_defaults`. The code moved unchanged and needs no migration. `netbox_dhcp_kea_plugin.models` still exports every model and helper, so existing imports, and the migrations that refer to the default functions, keep working. A test that patches a name in a model's module has to patch it in the new module, e.g. `netbox_dhcp_kea_plugin.models.subnets.ContentType`.

`forms.py` and `views.py` are split the same way, into `forms/` and `views/`. The forms are now grouped by model rather than by kind (import, edit, filter), and `netbox_dhcp_kea_plugin.forms` still exports every form. `netbox_dhcp_kea_plugin.views` imports its modules, which registers every view as before; the registered views and the URLs come out the same and in the same order.

### Development — subnet and pool rules only in the models
`SubnetForm` and `SubnetPoolForm` repeated rules that `Subnet.clean()` and `SubnetPool.clean()` already enforce: a pool's IP range within the subnet's prefix, a restricting class that isn't also an additional class, and a restricting class with "only in additional list" that nothing would evaluate. The form copies are gone. The model sees the classes a form is about to save, so the errors still show on the same fields with the same text, and `tests/test_subnet_form_validation.py` checks that. One difference: the model stops at the first broken rule, so a form that breaks two of them shows one error at a time.

### Development — formatted and linted, and CI checks it
- The code is formatted with `ruff format` and passes `ruff check`. The formatting is one commit, listed in `.git-blame-ignore-revs`.
- A *Lint* job runs the pre-commit hooks on every file, so ruff's release is pinned in one place, `.pre-commit-config.yaml`.
- Migrations are excluded from ruff and stay as `makemigrations` writes them.

### Development — faster tests
- CI spent about five of its seven minutes building the test database, which runs every NetBox migration. It now caches a dump of the migrated database, keyed on NetBox's tag, the netbox-plugin-dns release and the plugin's migrations, and loads it in seconds. A change to any of them builds it once again.
- CI runs the suite on four workers with `pytest-xdist`, now in the `test` extra. `make test N=<workers>` does the same locally; each worker builds its own test database on its first run.
- Coverage is no longer measured on every run: `make test-cov` and CI measure it.

### Development — CI checks the rendered configuration with Kea
`tests/test_kea_config_check.py` renders every server of the demo data and checks it with `kea-dhcp4 -T`, which also loads the hook libraries and parses their parameters, and every D2 configuration with `kea-dhcp-ddns -t`. It is skipped where Kea is not installed. CI installs Kea from ISC's packages (`.github/scripts/install-kea.sh`): the whole suite runs with Kea 3.0, the LTS, and the check alone with Kea 3.2. Only ISC's stable releases are tested, not Kea's development series: the plugin aims to work with the released versions.

Kea 3.2 and later refuse an HTTP control socket without TLS or authentication, and a TSIG secret written into the configuration. The plugin cannot render either otherwise yet, so the Kea 3.2 job runs Kea with `-X`, which turns the security checks off; the configuration is still checked against the newer grammar. The features page says so under *Control sockets*.

### Development — more CI checks
- CI fails on a model change without a migration (`makemigrations --check`).
- The strict docs build runs on pull requests too, so a broken link fails the pull request instead of the deploy after the merge.
- The version is set only in `netbox_dhcp_kea_plugin/__init__.py`; `pyproject.toml` reads it from there.
- `.flake8` is gone; ruff does the linting.
- The plugin declares NetBox 4.7 as its minimum instead of 4.7.0. NetBox's check treats the two alike.

### Fixed — a standard hook could be changed or deleted outside its edit form
The edit form locks a standard hook's name, library, description and processes, but the REST API, the CSV import and the delete views did not. A standard hook can now change only its parameters and tags, on every path, and cannot be deleted: the REST API answers `400`, and a bulk delete that includes one deletes nothing. `is_standard` is read-only in the REST API, and a CSV import can no longer mark a hook as standard.

### Changed — the Kea configuration panels fold
The Kea JSON on the server's *KEA Configuration* tab, and in the other Kea JSON panels, was one long block of text. It is now a tree in which every object and array folds. The server's tab opens with `Dhcp4`'s sections folded and has *Expand all* and *Collapse all*; a folded subnet or class still shows its `subnet` or `name`. The other panels start fully open. *Copy* still copies the whole JSON, folded parts included. No JavaScript library is loaded: folding uses the browser's own `<details>` element.

### Added — demo data on an existing server or HA pair
`generate_kea_demo_data --destination NAME` puts the demo data on an existing DHCP server or HA relationship instead of creating servers and HA relationships. An HA relationship, or a non-primary member of one, resolves to its primary, which the members take their configuration from; a name that matches no server or relationship, or both, stops the command before anything is created. The destination gets the demo subnets, client classes and global options, keeps a global option it already has with the same space and code, and is not tagged, so `--purge-demo-data` leaves it in place. Its hook groups, Stork agent group and DDNS settings are not changed.

### Added — the demo data covers more of the plugin
- Global options whose addresses come from IPAM addresses (IP sources).
- A template client class, a class with its own lease lifetime and a rate limit in `user-context`, and a class evaluated only through a subnet's additional classes.
- Subnet timers, `user-context` and reservation flags set on the subnet.
- Static reservations with MAC addresses from the documentation range.
- An HTTP control socket on the demo servers.
- With `enable_stork`, a Stork server and agent group; with `enable_ddns`, a netbox-dns zone, a TSIG key, a D2 daemon, a DDNS policy and a DDNS domain.

`--clear` and `--purge-demo-data` remove these as well.

### Changed — the demo data uses documentation addresses
The demo subnets used to go on existing IPv4 prefixes from /22 to /28 without a DHCP configuration, which in a real IPAM are real networks. They now go on /26 blocks of `192.0.2.0/24` and `203.0.113.0/24` (RFC 5737), which the command creates and removes with the demo data, so `dhcp_subnets` is at most 8. A block that already is a DHCP subnet outside the demo data is skipped.

The addresses in the demo option values and the PXE class's next server moved from private ranges to `198.51.100.0/24`, the demo management network.

### Fixed — the demo data command skipped some subnets
A subnet's maximum lifetime was picked at random apart from its valid lifetime, so about one subnet in nine got a maximum below the valid lifetime, failed validation and was left out with a warning. The maximum is now at least the valid lifetime.

### Fixed — a demo data run that failed left half of its data behind
The command now runs in one transaction, so a run that stops on an error saves nothing. `--purge-demo-data` does too.

### Fixed — a dry run of the demo data command saved some objects
`--dry-run` still created the demo tag, a manufacturer, a cluster type and a cluster, the management prefix and a service template. A dry run is now rolled back, so it saves nothing.

### Fixed — NetBox's global search did not find the plugin's objects
The plugin registered no search indexes, so searching for a DHCP server or an HA relationship by name found nothing of the plugin's. These are now in the global search, under *DHCP KEA*:

- DHCP servers, by name, PKI FQDN and HA address;
- HA relationships, client classes, option definitions, vendor option spaces, hooks, hook groups, Stork servers and agent groups, TSIG keys, D2 daemons and DDNS policies, by name;
- option data by name and value, client classes also by test expression, boot file and server host name, static reservations by host name and external ID.

Secrets (TSIG key secrets, the HA basic-auth credentials, the Stork database settings) are not indexed. Objects saved before the upgrade are found after one `python manage.py reindex netbox_dhcp_kea_plugin`, run after NetBox has been restarted on the new version: an old process has no index for the new entries, and its search page fails on them.

### Fixed — a client class with renew or rebind timers made Kea refuse the configuration
Kea does not take `renew-timer` or `rebind-timer` in a client class, only `valid-lifetime`, `min-valid-lifetime`, `max-valid-lifetime` and `offer-lifetime`, so a class with either timer set failed `kea-dhcp4 -t` with `got unexpected keyword "renew-timer" in client-classes map`. 0.10.2 added them on the claim that Kea had taken them since 1.9.5, which was wrong. `renew_timer` and `rebind_timer` are removed from client classes: the model, the form, the REST API and the detail page. Their values are dropped. The server's and the subnet's timers stay.

### Fixed — a subnet or pool could use a client class its server doesn't have
The subnet form offers only the additional classes assigned to the subnet's server, but the REST API, CSV import and bulk edit took any class. The server's configuration then used a class missing from the server's client classes. A subnet's or pool's `client_class` and `evaluate_additional_classes` now have to be classes assigned to the subnet's server (for an HA pair, its primary). Any other is refused, naming the class and the server; the REST API answers `400`.

- The subnet's client class and the pool's classes are now offered from the server's classes too.
- `client-classes/` takes `subnet_id`, which lists the classes of that subnet's server.
- Saves from code, such as moving the subnets to a new HA primary, are not checked. A subnet saved before keeps its classes, and its next edit asks for them to be assigned first.
- The demo data assigns its classes to the servers whose subnets use them.

### Changed — the server's global option data and client classes are tabs
The server page listed its global option data and client classes in two panels. They are now the *Global Option Data* and *Global Client Classes* tabs, beside *Subnets*, with a count, filters and the usual table controls. The option data tab has a button to the server's edit form, where option data is assigned; the client classes tab has that and *Add Client Class*, which opens the class form with the server already selected. A non-primary HA member has neither tab, as it has no *Subnets* tab.

The warnings on the server page about classes that are never evaluated or that match every client now name those classes. The panel used to mark them with an icon.

*Configuration Summary* and *Reservation Mode Defaults* moved to the right column of the server page, below the warnings and above *Lease Handling*.

### Added — guide: wireless controller per subnet
A step-by-step guide in the NetBox UI for sending access points their WLAN controller through option 43, a different controller on different subnets, with a `dhcpd.conf` translation.

### Added — the REST API can create option definitions in a vendor option space, and option data
Vendor options could only be entered in the UI or by CSV import: `vendor_option_space` on `option-definitions/` was read-only, and on `option-data/` so were `definition`, `vendor_option_space` and `data`, which left nothing to create an option data from.

- **`vendor_option_space`** on `option-definitions/` takes a vendor option space ID, or `null` for none, and still returns a brief object. A code can be used once in a vendor option space, and outside one it cannot be the code of a standard option, as in the form.
- **`definition`** on `option-data/` takes an option definition ID and still returns a brief object. It is required on create, as in the form.
- **`vendor_option_space`** on `option-data/` can be left out: it follows the definition. One that is not the definition's is refused.
- **`data`** on `option-data/` takes the value. It is still read back as it goes into the Kea configuration, so option data with IP sources or record fields shows the value assembled from those, and a write that would change such a value is refused instead of being ignored.

### Added — the REST API can set the IP sources of option data
An option data that takes its addresses from IPAM or DNS could only be set up in the UI: `ip_sources` on `option-data/` was read-only.

- **`ip_sources`** takes a list of `{"object_type": ..., "object_id": ...}` pairs, the way NetBox writes its own generic relations: `ipam.ipaddress`, or `netbox_dns.record` (A, AAAA or CNAME) when `enable_netbox_dns` is on. The order of the list is the order of the addresses in the option. A list replaces the stored one; `[]` clears it.
- The rules of the form apply: the definition has to be an IP address type, or a record with an address field whose other fields are already set in the UI, and a definition that is not an array takes one source. A definition change that leaves sources the new definition cannot take is refused until they are dropped.
- Each source now also shows `object_type`. `content_type`, the numeric ID, is still there.

### Fixed — an option could take an address of the wrong family from its IP sources
Nothing checked that an IP source gives addresses of the option's family, so an IPv6 address could be linked to an `ipv4-address` option, or the reverse, and KEA would refuse the whole configuration. The option data form and the REST API now refuse such a source, naming it and the address it gives. The address field of a record counts too, and a CNAME is checked by the addresses it resolves to when it is saved.

### Fixed — the option data form took two IP sources for an option that takes one
For an IP option that is not an array, the IPAM and DNS selectors each take one object, but both could be filled, so the option got two addresses. The form now refuses that and asks for one or the other, as the REST API does.

### Fixed — standard option definitions could be changed and deleted through the REST API
The UI refuses both for the RFC options the plugin ships, but `option-definitions/` did not. A change or delete of a standard definition, single or bulk, is now refused with `400`. `is_standard` is now in the response, read-only.

### Fixed — an option definition in a vendor option space answered 404 by its ID in the REST API
`option-definitions/` lists only the definitions outside vendor option spaces unless `vendor_option_space_id` is given. The same filter applied to `option-definitions/{id}/`, so a definition in a vendor option space could not be read, changed or deleted through the API. It now applies to the list only.

### Documentation — corrected against the code
The docs were checked claim by claim against the code, and against Kea 3.0 and 3.2 where Kea's behaviour mattered. Corrected:
- The plugin renders `Dhcp4` only; the docs also claimed `Dhcp6`.
- HA peers talk to the HA hook's dedicated listener, not to the control socket.
- The class guide said classes aren't ordered by their `member()` tests; they are.
- The REST API can update a DHCP server's HA fields but can't create a server or put it in a relationship.
- The *KEA Configuration* tab has no `DhcpDdns`; a local D2's is on the *D2 Configuration* tab.
- The provision response's subnet has `display`, not `prefix`, and only refusals by the model answer `{"errors": …}`.
- `generate_kea_demo_data --dry-run` needs `--force` while demo data is disabled.
- HA egress ports move when a peer whose name sorts earlier joins.
- Reservations render inside a subnet whenever `reservations-global` isn't in effect, and derived ones aren't checked against IP Range pools.
- `model_defaults` sets only lease lifetimes per scope.
- The GraphQL list fields take no `ordering`, the type names end in `Type`, and a worked example's count was 103 where it is 101.
- The wireless controller guide's example config defined one of its two classes.
- Smaller wording fixes: a Stork endpoint name can be typed, the Prefix page has a panel not a tab, an info icon not a banner, and others.

## 0.13.0 (2026-12-10)

### Added — the REST API can attach option data and servers to a client class
A class created through the API could only get its options and its servers in the UI: `option_data` on `client-classes/` was read-only and `servers` was missing.

- **`option_data`** takes a list of option data IDs on create and update, and still returns the full objects. The rules of the form apply: no two option data with the same space and code, and one vendor option space through option 43.
- **`servers`** is new. It takes a list of DHCP server IDs and returns brief server objects. As in the form, a server that is a non-primary member of an HA relationship is replaced by that relationship's primary, which is where HA members take their classes from; the response shows the server actually assigned.

### Added — the REST API can set a subnet's and a pool's client classes and option data, and create pools
`client_class`, `evaluate_additional_classes` and `option_data` on `subnets/` and `subnet-pools/` were read-only, and so was a pool's `ip_range`, which made it impossible to create a pool through the API at all.

- **`client_class`** takes a client class ID, or `null` to clear it, and still returns a brief object.
- **`evaluate_additional_classes`** takes a list of client class IDs and still returns brief objects.
- **`option_data`** takes a list of option data IDs and still returns the full objects. As in the forms, no two option data may have the same space and code.
- **`ip_range`** on `subnet-pools/` takes an IP range ID. The range has to be a child of the subnet's prefix, and a range that already has a pool is refused.
- The checks on the restricting class are the ones the forms run: it cannot also be among the additional classes, and one with "only in additional list" enabled has to be reachable.

### Added — an HA relationship's primary can be changed in one step
A primary cannot give up its role while it holds subnets, client classes or global options, and nothing can be assigned to a non-primary member, so there was no way to change the primary once it held anything. The refusal pointed to a "Migrate Configs to New Primary" action that did not exist.

- **Change primary** on the HA relationship's page (in the *HA Servers* panel) picks another member. Everything the primary holds moves to it, and the two servers swap roles: the former primary takes the role the new one had. It is done as a whole or not at all.
- **REST API:** `PATCH ha-relationships/{id}/change-primary/` with `{"new_primary": <server id>}` does the same and returns the relationship with a count of what moved.
- Both need the `change` permission on the HA relationship and on DHCP servers.

### Fixed — HA changes could silently drop a server's subnets from every configuration
The members of a relationship that has a primary are configured from the primary's subnets, client classes and global options; without a primary, each member is configured from its own. Only a primary giving up its role was checked against that. Two more changes are now refused when they would stop objects from being served, with a message that says what to move where:

- **Joining under a primary:** a server that holds any cannot join a relationship that has a primary as standby, secondary or backup. A relationship with no primary yet still takes it.
- **Becoming primary:** a server cannot be made primary while the relationship's primary holds any (use *Change primary*), or, in a relationship with no primary, while another member still does.

### Fixed — a class could not move between "client class" and "evaluate additional classes" in one save
Making a class the restricting class of a subnet or pool while removing it from the additional classes was refused, because the check looked at the additional classes stored before the save. It took two saves. The check now uses the classes being saved, in the forms and in the REST API.

### Fixed — a subnet given to a non-primary HA member through the API or CSV import was never served
HA members serve the subnets of their relationship's primary, so the subnet form moves a subnet assigned to a standby, secondary or backup onto the primary. The REST API and the CSV import did not: the subnet stayed on the member, where no server's configuration picked it up. Both now assign it to the primary, and the API response shows the server actually assigned. A member of a relationship with no primary keeps the subnet, as in the form.

### Fixed — a client class lost a server whose HA relationship has no primary
Selecting a non-primary member of an HA relationship that has no primary dropped that server from the client class on save, without a message. The configuration generator already falls back to such a server's own classes, so the assignment would have taken effect. The form now keeps the server, and so does the REST API.

### Changed — each client class carries its own option 43 definition
A server's configuration had one global `vendor-encapsulated-options` definition, so only one vendor option space per server could be delivered through option 43: with two, the suboptions of every class but the first were encoded against the wrong space. The definition is now written into the client class that uses it (`option-def` inside the class, which KEA accepts for option 43 only), so classes for different vendors each encapsulate their own space. Suboption definitions stay in the global `option-def`.

- A class whose option data use KEA's built-in `vendor-encapsulated-options-space` gets no definition; KEA's own covers it.
- A client class can deliver one vendor option space through option 43. The form refuses option data from two.
- **The generated configuration changes** for every class with Option 43 delivery: the definition moves from `Dhcp4.option-def` into the class.

### Fixed — an empty user context turned into "null" and could not be saved
The JSON fields in the forms (a server's DDNS user context, the user context of client classes, subnets and DDNS domains, and hook parameters) used Django's plain JSON field. It showed an empty value as the text `null`, and when the DHCP server form re-rendered itself — after changing the control socket type — it fed that text back and quoted it into the JSON string `"null"`. Saving then failed with "User context must be a JSON object, not JSONString". They now use NetBox's JSON field: empty shows blank, and a value survives a re-render unchanged.

### Development — dependencies updated
- CI runs the tests against NetBox 4.7.7.
- The `test` extra asks for pytest 9 and pytest-cov 7, the versions the suite runs on.
- `pre-commit` is pinned to 4.7.0 and `check-manifest` to 0.51; the ruff hook is at v0.17.7.
- `uv.lock` is refreshed, and the docs workflow uses the same action releases as the other two.

## 0.12.0 (2026-11-25)

### Added — the HA basic-auth password can come from OpenBao
An HA relationship's password was stored in NetBox and printed in clear on every member's *KEA Configuration* tab, and in its `kea-config/` response, to anyone who could view the server.

- **OpenBao backend.** `ha_basic_auth_password_backend` chooses `plaintext` (the default, as before) or `vault`. With `vault`, `ha_basic_auth_password_ref` is rendered on every peer as `${BAO:<path>#<field>}`, through the same template and reference check as TSIG keys, and the deployment substitutes it. The form shows the password or the reference, whichever the backend uses; switching to `vault` clears the stored password.
- **A stored password is gated** by the new `view_secret_dhcpharelationship` permission. Without it the *KEA Configuration* tab redacts it, and its Download and `kea-config/` answer 403; the relationship's REST representation no longer returns it.
- **Breaking for deployments:** a token that fetches `kea-config/` for a server whose relationship stores its password now needs `view_secret_dhcpharelationship`, or the relationship moved to OpenBao.

### Migration
`0017_alter_dhcpharelationship_options_and_more` adds `DHCPHARelationship.ha_basic_auth_password_backend` and `ha_basic_auth_password_ref`, and the `view_secret_dhcpharelationship` permission. Existing relationships keep the `plaintext` backend.

### Changed — pages use NetBox 4.7's declarative UI
Every detail page and tab is now declared with NetBox's own layouts, panels and attributes (`netbox.ui`), as NetBox's core apps are, instead of hand-written templates. Pages look and behave like the rest of NetBox:

- **Tags, custom fields and plugin content** appear on every page; most templates left them out.
- **A Journal tab** on every object, from NetBox's automatic registration. Views are registered with `register_model_view` and routed with `get_model_urls`; URL names and paths are unchanged.
- **Related objects are NetBox tables.** Tabs such as a hook group's servers or a policy's subnets are child tables with filtering, column choice and bulk actions. Panels on detail pages, such as a subnet's option data or a vendor space's definitions, load the filtered list view.
- **Configuration blocks** (Kea JSON, D2, Stork `.env`) are panels with a copy button, and a Download button where there was one. They no longer load highlight.js from a CDN.
- **Labels are Title Case**, as in NetBox. Rows that only matter in context (HA URL, socket addresses, HA egress port) still show only then, and Stork and DDNS rows follow their settings without a restart.
- The agent group's *TLS Cert Verification* row always showed a tick because of a typo in its template; it now reflects the setting.

Two tests that asserted the old templates' pinned label column were removed, since NetBox's attribute panels do not pin it. A new test renders every page and tab of every model, and checks the filters of each embedded table.

## 0.11.0 (2026-11-25)

Every Kea rule below was checked against Kea 3.0's own grammar and parsers (`dhcp4_parser.yy`, `d2_parser.yy`, `d2_client_cfg.cc`, `d2_config.cc`), not against prose.

### Changed — NetBox 4.7 is required (breaking)
NetBox 4.6 is no longer supported; 0.10.4 is the last release for it. The plugin now sets `min_version = "4.7.0"`, so an older NetBox starts without it and warns that it "requires NetBox minimum version 4.7.0". Install netbox-plugin-dns 1.7 alongside it.

- The `compat` module drops its NetBox 4.6 code: `service_port_fields` and `port_fields_from` always write `port_mappings`, and `has_port_mappings()` is gone.
- CI tests NetBox 4.7.6 with netbox-plugin-dns 1.7 and Python 3.14. The NetBox 4.6 job is gone.
- The compatibility table now says NetBox 4.5 needs 4.5.4 or later. Since 0.7.0, the plugin's first migration depends on `dcim` 0226, which 4.5.4 added.

### Changed — D2 domains are derived per server (breaking)
A DDNS domain was attached to a D2 daemon, and every host using that daemon got all of its domains and TSIG keys — one site's keys on another site's servers. Domains now belong to no daemon. Each server's D2 domains are derived from what it hands out:

- **forward**: the `ddns-qualifying-suffix` in effect for each subnet and pool that sends updates picks the domain whose zone is its longest match;
- **reverse**: each such subnet's prefix picks every reverse zone it overlaps (a `/22` brings in its four `/24` zones);
- **always included**: a domain scoped to the server or its HA relationship, regardless of suffixes.

A suffix or subnet that no domain covers is reported as a warning, since D2 would drop those updates.

- **`DDNSDomain.d2_daemon` is removed.** A domain is scoped instead by `dhcp_server` or `ha_relationship` (neither means every server), and the narrowest scope wins for a server. A zone can have one entry per scope, so each HA pair can update a shared zone with its own key, while one key can still serve several servers. `always_include` is new, and only allowed on a scoped entry.
- **`dhcp-servers/<id>/kea-config/` returns `DhcpDdns` beside `Dhcp4`** when the server uses a local D2 daemon with updates on, holding only that host's domains and keys. Like the daemon endpoint, it answers 403 without `view_secret_tsigkey` when a key's secret is held in NetBox.
- **`d2-daemons/<id>/kea-config/` answers 409 for a local daemon**, which has no single configuration. A remote daemon serves the domains of every server using it, and its page reports a zone two of its servers resolve to different entries.
- **UI:** the server has a new *D2 Configuration* tab showing each derived domain and what brought it in, plus its rendered `DhcpDdns`. The daemon's *Domains* tab is now *Servers & Domains*, listing this per server.
- **API and GraphQL:** `D2Daemon.domains_count` is replaced by `servers`. `DDNSDomain` gains `scope`, `dhcp_server`, `ha_relationship` and `always_include`, and loses `d2_daemon`, both in REST and in GraphQL.
- **Upgrading:** existing domains become entries for every server. A zone that was attached to two daemons would violate the new one-entry-per-scope rule, so give one of them a scope, or delete it, before migrating. Then scope each site's domains to its server or HA relationship.

### Added — the format of OpenBao references is checked
A `vault` TSIG key's `secret_ref` must fully match the new `ddns_secret_reference_pattern` setting. The default is `<path>#<field>` relative to the KV mount, without `kv/`, such as `dhcp/site-a/tsig-key#key`. A reference the deployment could not substitute is now refused when the key is saved, not at deploy time. Set your own pattern to match another store, or an empty string to turn the check off.

### Removed — DDNS policies on client classes (breaking)
`ClientClass.ddns_policy` rendered `ddns-*` keys into the client-class entry. Kea's client-class grammar has no such keys: it answers `got unexpected keyword` and refuses the whole configuration, so a server with a class-level policy did not start.

- The field, its form field, the `ddns_policy` key of `ClientClassSerializer` and the policy's *Client Classes* tab are gone. Any value stored there is dropped by the migration.
- Scope DDNS for a group of clients to the **pool** they draw from instead (below).

### Added — DDNS policies on pools
`SubnetPool.ddns_policy` emits the policy's keys inside the pool entry. Kea has accepted all 14 at pool level since 2.7.6. The policy gains a *Pools* tab, and its list and filters count and filter by pool instead of client class.

### Fixed — TSIG secrets were readable by anyone who could view a D2 daemon
The TSIG key page, form and API hide the secret without `view_secret_tsigkey`, but the D2 daemon's *Configuration* tab and `d2-daemons/<id>/kea-config/` printed every plaintext secret to anyone with `view_d2daemon`.

- **API.** A configuration carrying a plaintext secret now answers **403** without the permission. It is refused rather than redacted, because a redacted copy is what a deployment would install, and D2 would then fail TSIG authentication with nothing pointing back here.
- **Configuration tab.** Shows the configuration with secrets replaced by a placeholder, and says so.
- Vault-backed keys render a reference, not a secret, and need no permission.

### Fixed — D2 values Kea refuses to load
- **NCR protocol `TCP`** was offered on the D2 daemon. Both `kea-dhcp-ddns` and the DHCP server's `dhcp-ddns` parser reject it, so UDP is now the only choice.
- **The default control socket was `/tmp/kea-dhcp-ddns-ctrl.sock`.** Kea 3.0 creates control sockets only in its run directory and refuses to start otherwise. `d2_default_control_socket_path` now defaults to `/var/run/kea/kea-ddns-ctrl-socket`, and a path in `/tmp` or `/var/tmp` is rejected.
- **Port 0 and a DNS server timeout of 0** are rejected, as Kea rejects both.
- Daemons saved before these checks are not re-validated; their detail page lists what Kea would refuse.

### Fixed — a DDNS sender Kea refuses could be saved
`DHCPServer.ddns_sender_ip` was free text. It must now be an IP address of the same family as the D2 listener (Kea's `address family mismatch`), and not the listener's own address and port.

### Fixed — creating several DDNS domains at once
The multi-zone create form validated only the first zone, so a later zone whose nameservers resolve to nothing rendered `"dns-servers": []`. Every zone is now validated. It also dropped `user_context`, which now reaches every row created.

### Added — per-server port and TSIG key
A domain's DNS servers come from its zone's nameservers, so each was sent updates on port 53 under the domain's key. **`DDNSServerOverride`** sets the `port` and `key-name` of one nameserver's entries; its key joins the daemon's `tsig-keys`. The DDNS domain page now lists each nameserver with the address, port and key it renders, and shows `user_context`.

### Added — hooks for kea-dhcp-ddns
`HookGroup.d2_daemons` attaches a group to D2 daemons, which render its `kea-dhcp-ddns` hooks as `hooks-libraries`. The GSS-TSIG hook was in the catalogue with nowhere to load it.

### Fixed — a vault-backed D2 config was said to pass `kea-dhcp-ddns -t`
The docs, the vault backend and the *Configuration* tab said Kea would load a config whose TSIG secret is still a `${BAO:…}` reference. D2 builds each key from its base64 secret while parsing, so it won't: substitute first, then validate. `D2DaemonSerializer` now carries `requires_secret_substitution`, which the docs already told deployments to check but the API did not expose.

### Changed — a taken subnet prefix names its server
A prefix carries one DHCP subnet, and saving a second one only said "Subnet with this Prefix already exists". The message now names the server that has it and the existing subnet's ID. On the form, the ID links to that subnet; the REST API and CSV import get the same text without the link.

### Fixed — DDNS domains could not be created through the REST API
`DDNSDomainSerializer` marked `d2_daemon`, `tsig_key` and `zone` read-only, so a domain could be read but never written; likewise `D2DaemonSerializer.ip_address`, so no remote-mode daemon could be created. All four are writable now, by ID. `zone` still reads as `{"id", "name"}`, and the model's checks (a resolvable nameserver, the remote listener address) apply to API writes.

### Added — DDNS in GraphQL
Query roots and types for TSIG keys, D2 daemons, DDNS domains, server overrides and policies, registered with `enable_ddns`. Domains traverse to netbox-dns zones and overrides to nameservers. The TSIG key type carries no secret.

### Changed
- The `vault` secret backend is labelled *OpenBao / Vault (by reference)*, matching its `${BAO:…}` default.
- `D2DaemonImportForm` accepts `dns_server_timeout`.
- The *When to use which pattern* table in the class-conditional option delivery guide is now a flowchart.

### Migration
`0015_remove_clientclass_ddns_policy_hookgroup_d2_daemons_and_more` adds `SubnetPool.ddns_policy`, `HookGroup.d2_daemons` and the `DDNSServerOverride` model, and removes `ClientClass.ddns_policy`. The choice changes need no migration.

`0016_alter_ddnsdomain_options_and_more` removes `DDNSDomain.d2_daemon` and adds `dhcp_server`, `ha_relationship` and `always_include`, with one constraint allowing at most one scope and three allowing one entry per zone and scope. Existing domains become entries for every server; it fails if a zone was attached to two D2 daemons. Like `0006` and `0015`, it depends only on long-standing `extras` and `netbox_dns` migrations, so it runs on every NetBox 4.7 release.

## 0.10.4 (2026-10-22)

### Fixed — an HA basic-auth user Kea refuses could be saved
A password manager filled a relationship's basic-auth **user** with a generated string containing colons. Kea refused the HA hook (`user ... must not contain a ':'`), and without the hook the server would not start — but the plugin had accepted the value and rendered it into every member's config.

- **Validation.** The user may not contain `:` — RFC 7617 splits basic-auth credentials on the first colon, which is also what Kea enforces — and neither field may contain control characters. A colon in the password stays legal. Because the check is in `DHCPHARelationship.clean()`, it covers the form, the REST API and CSV import.
- **Existing rows.** Relationships saved before the check are not re-validated, so `configuration_errors()` reports the same problems and the detail page marks the relationship invalid with the reason.
- **Password managers.** The credential fields, and the TSIG key's plaintext secret, now carry `autocomplete="off"` / `"new-password"` plus the ignore hints 1Password, LastPass, Bitwarden and Dashlane recognise, so browsers stop treating the form as a login.

No migration: validation and widget attributes only.

### Fixed — a bound DNS record could be deleted, and renaming it was not followed
`connect_dns_signals()` defines its `pre_delete` and `post_save` receivers as nested functions, and Django holds receivers by weak reference by default. Nothing else referred to them, so they could be garbage-collected right after startup and never run: a record bound as a server's PKI identity or a Stork endpoint could be deleted, and renaming it left the stored FQDN stale. Whether it happened depended on what else was installed. Both are now connected with `weak=False`.

### Documentation — install, compatibility and license
- **Compatibility.** The table listed only NetBox 4.5 with 0.8.x. It now covers NetBox 4.5 to 4.7, with the netbox-plugin-dns release for each.
- **netbox-plugin-dns is required**, and has been since 0.8.0. The DDNS models reference its zones and a migration depends on it, so NetBox neither starts nor migrates without it. The installation steps now install it and add `netbox_dns` to `PLUGINS`, and the docs no longer call it optional.
- **Install from PyPI.** The instructions use the published package; installing from git is kept for the unreleased state of `main`.
- **License.** `LICENSE` was empty. It now holds the GPL-3.0 text, and the package metadata declares `GPL-3.0-only`.
- The contributing guide describes the current setup, tests, docs build and release steps.

### Development — tests run in CI
- `.github/workflows/tests.yaml` runs the suite on pushes to `main` and on pull requests, against NetBox 4.6 (netbox-plugin-dns 1.6, Python 3.12) and NetBox 4.7 (netbox-plugin-dns 1.7, Python 3.14).
- It uses `tests/netbox_configuration.py`, selected with `NETBOX_CONFIGURATION=tests.netbox_configuration`, so results no longer depend on a developer's `configuration.py`.
- A tag is published to PyPI only after those tests pass, and only if it matches the package version. The workflow actions are on their Node 24 releases.
- The docs workflow builds in strict mode, so a broken link fails it instead of being deployed.
- `pytest-django` is in the `test` extra; `pre-commit` moved to `dev`.
- New make targets: `docs` (live preview), `docs-build`, `docs-check` (the strict build), `test-ci` (the suite under the CI configuration, in a database of its own) and `dist` (build and check the package). `make help` groups the targets and shows each variable with its current value.

## 0.10.3 (2026-10-13)

### Fixed — saving a DHCP server with a service template failed on NetBox 4.7
NetBox 4.7 replaced the `protocol` and `ports` columns of `Service` and `ServiceTemplate` with a single `port_mappings` list of `"protocol/port"` strings, keeping `protocol` and `ports` only as read-only properties. Saving a `DHCPServer` that links its Application Service filtered on `protocol` and created the Service with `ports`, so it raised `FieldError: Cannot resolve keyword 'protocol' into field` whenever a new server was created. `repair_dhcp_services` had the same lookup, and `generate_kea_demo_data` created its template with the old fields.

- The new `compat` module finds the matching Service by parent and name, then compares `protocol` in Python. Reading it works on every version, so the lookup needs no version check.
- Writing ports goes through `service_port_fields` / `port_fields_from`, which emit `port_mappings` on 4.7 and `protocol`/`ports` before it. **NetBox 4.6 and 4.7 are both supported.**

### Fixed — the `vault` TSIG backend was selectable but unimplemented
`TSIGKey.secret_backend` offered `"vault"`, the form switched fields on it, and `clean()` required a `secret_ref` for it — but no resolver was registered, so choosing it made `kea-dhcp-ddns.conf` generation raise `TSIGSecretBackendError`.

- **NetBox never contacts the secret store.** The backend renders `secret_ref` through the new `ddns_secret_reference_template` setting (default `"${BAO:{ref}}"`) and emits that reference; the deployment substitutes it on the target. No client, no credentials, no token renewal in NetBox, and the secret stays out of the database, the API and every archived config.
- A vault-backed config is therefore a **template**. It remains valid JSON, but `D2Daemon.requires_secret_substitution` now reports when substitution is outstanding, and the Configuration tab says so.

### Fixed — a DDNS domain could render a config Kea refuses to load
`dns-servers` is built from the zone's nameservers by resolving their A/AAAA records, silently skipping any that do not resolve. A zone with none produced `"dns-servers": []`, which Kea rejects — the configuration looked correct in NetBox and failed on the server. `DDNSDomain.clean()` now refuses it.

Similarly, `DDNSPolicy` could emit `ddns-ttl` alongside `ddns-ttl-percent` / `-min` / `-max`, which Kea treats as mutually exclusive and refuses. That combination is now rejected at save time.

### Added — DDNS keys the plugin never emitted
- **`D2Daemon.dns_server_timeout`** → `dns-server-timeout` (Kea default 500 ms).
- **`DHCPServer.ddns_max_queue_size`** → `max-queue-size` in the `dhcp-ddns` block (Kea default 1024).
- **`user-context`** on the `dhcp-ddns` block and on each `ddns-domain` entry.

All are optional and omitted when unset, so no rendered configuration changes on upgrade.

### Added — lease defaults from plugin config, per scope
`model_defaults` gains a `DHCPServer` section — `valid_lifetime`, `max_valid_lifetime` and `decline_probation_period` — alongside the existing `Subnet` one. They are separate keys because they are separate scopes in Kea: a subnet's lifetime overrides the global one. The shipped defaults are the values that were previously hardcoded, so nothing rendered moves. `renew_timer` and `rebind_timer` are deliberately not seeded, since a default would start sending options 58 and 59 to clients that were choosing their own T1/T2.

## 0.10.2 (2026-09-01)

### Added — lease timers at every level Kea accepts them
`valid-lifetime`, `renew-timer` and `rebind-timer` may be set globally, per subnet and per client class (the last since Kea 1.9.5), resolved class → subnet → global. Previously the plugin modelled only a per-subnet `valid_lifetime`, and **hardcoded** `valid-lifetime: 3600` / `max-valid-lifetime: 7200` in the global block, so neither the global lifetimes nor T1/T2 could be expressed at all.

- **`DHCPServer`** gains `valid_lifetime`, `max_valid_lifetime`, `renew_timer`, `rebind_timer`. The lifetimes default to the values that were hardcoded, so no rendered config changes on upgrade.
- **`Subnet`** and **`ClientClass`** gain `renew_timer` and `rebind_timer`; `ClientClass` also gains `valid_lifetime`.
- **Ordering is validated.** Kea emits option 58 only when `renew-timer` is below `rebind-timer`, and option 59 only when `rebind-timer` is below `valid-lifetime` — and it does not complain when they fail those tests, it just stops sending them. A misordered set is rejected here rather than silently doing nothing.

Set the parameters rather than options 51/58/59 directly: Kea derives those from the parameters. The shipped option definitions deliberately exclude codes 50, 51, 53, 55, 58, 59 and 61 for that reason.

### Added — levers for decline-driven pool starvation
A client stuck in a `DHCPDECLINE` loop walks a pool: each declined lease enters probation for `decline-probation-period` (Kea's default is 86400s — a day per address), and the client's next request is answered with a fresh address.

- **`DHCPServer.decline_probation_period`** — emitted as the global `decline-probation-period`. Blank omits the key and takes Kea's default; `0` is kept as a real value ("return the address immediately") rather than treated as blank. Global only, since Kea has no per-subnet form.
- **`user_context` on `ClientClass` and `Subnet`** — free-form JSON emitted as `user-context`, which is how hook libraries take their configuration; `libdhcp_limits.so` reads its limits from it. Validated as a JSON object, because Kea reads it as a map and refuses to start otherwise.
- **`ClientClass.template_test`** — renders the expression as `template-test`, so Kea spawns a `SPAWN_<class>_<value>` subclass per distinct result. Both the template and spawned names are associated with the packet, so either can restrict a subnet or pool.

Together these express ISC's own recipe in [Limiting DHCP DECLINE](https://kb.isc.org/docs/limiting-dhcp-decline): a template class matching DECLINE messages, carrying a `user-context` rate limit, so one MAC cannot decline more than N addresses per hour — paired with a probation period well under the 24-hour default. Containment (restricting a small pool to a class matching the offenders) and pinning (a reservation, so a loop costs one address) remain useful alongside it.

### Fixed — `Subnet.get_router_ip()` on an unsaved prefix
It dereferenced `prefix.network` without the `str` guard `Subnet.clean()` already had, so it raised `AttributeError` for a prefix that had not round-tripped through the database. It is reachable from `to_kea_dict()`.

### Changed — detail page layout
- The client class page and every card on the DHCP server page pin the label column, so values line up instead of starting wherever each table's longest value pushes them. *Lease Handling* moves to the right-hand column.
- A multi-line `{# #}` comment at the top of the option definition list rendered as page text. Django's comment tag is single-line only; it is now a `{% comment %}` block.

## 0.10.1 (2026-08-29)

### Fixed — the Stork agent registration URL was guessed, not chosen
`StorkServer.url` preferred `ip_address.dns_name` and silently fell back to the address. Both branches produced a URL that fails TLS verification: an address has no certificate to match against, and IPAM's `dns_name` records the *host*, not necessarily the *service* name the certificate was issued for. The agent has **no skip-verification option for registration**, so it exits and systemd gives up after five restarts.

- **`StorkServer.endpoint_type`** — `dns` or `ip`, an explicit choice of how agents address this server.
- **`endpoint_record_id` / `endpoint_fqdn`** — the same soft-reference-plus-derived-name pattern as `DHCPServer.pki_record_id`, sharing `signals.py`: the record cannot be deleted while bound, deleting the server deletes it, and renaming it re-derives the name.
- The IPAM `dns_name` remains a fallback so nothing breaks for a deployment that never binds a record, but it is now the second choice rather than an invisible first. Saving `dns` with no name available anywhere is rejected.
- Choosing `ip` with `use_tls` is **not** blocked — a certificate may carry an IP SAN — but the detail page warns that agents cannot otherwise verify it.
- The migration sets `endpoint_type` to whatever each server already resolved to, so **no URL changes on upgrade**.

### Changed — `skip_tls_cert_verification` is labelled for the connection it governs
It sat under *Agent gRPC Settings*, reading as though it covered the agent's relationship with the Stork server. It does not: it renders `STORK_AGENT_SKIP_TLS_CERT_VERIFICATION`, which is agent → **Kea**. Moved to its own *Kea Connection* fieldset and relabelled, with help text naming the direction. No companion flag for the server was added — the agent offers none, and a field that cannot be honoured invites the wrong diagnosis.

### Changed — DHCP server page
- A *Reverse Proxy* card shows the HA reverse proxy (inherited from the relationship), the control socket proxy and the Stork exporter proxy, which were configurable but not shown.
- The *DDNS* card moves to the right-hand column, above *Global Option Data*.

## 0.10.0 (2026-08-20)

!!! note

    This release ships as a single migration, `0009_ha_relationship_settings_and_pki`, which carries a 0.9.0 database forward. It moves the HA credentials and reverse-proxy flag onto the relationship before dropping the per-server columns, so upgrade rather than recreate if those values matter.

### Changed — HA basic-auth credentials moved to the relationship (breaking)
The HA channel's HTTP basic-auth credentials were per-server (`DHCPServer.ha_basic_auth_user` / `ha_basic_auth_password`), but Kea uses them as a shared secret for the whole cluster. Nothing kept the members in sync, so a member left blank produced a config authenticated in one direction only — its own listener required nothing, while its partner still sent credentials. Nothing failed and nothing warned.

- **`DHCPHARelationship.ha_basic_auth_user` / `ha_basic_auth_password`** — one pair for the relationship, rendered onto **every** peer entry including the one matching `this-server-name`. That entry configures the member's own listener; the others configure what it presents when dialling. Both blank remains valid (unauthenticated HA); half a pair is now rejected by `clean()`.
- **Removed from `DHCPServer`** — the fields, their form fieldset and `DHCPServerSerializer` entries are gone. This is a **breaking API change** for any consumer reading them off a server; they now live on `DHCPHARelationshipSerializer`.
- **The 0.10.0 migration** copies each relationship's credentials from its primary member, falling back to any member that has them, then drops the server fields. It is reversible, writing the shared pair back onto every member.
- The relationship detail view shows the user and *whether* a password is set — never the password.

### Fixed — the Stork exporter fought the reverse proxy for the public address
The Stork agent's Prometheus exporter is configured from its agent group, which binds `0.0.0.0`. On a host fronted by a local reverse proxy that is the same address and port the proxy wants, so the two clash.

- **`DHCPServer.stork_proxy_enabled`** — when set, the generated agent env binds the exporter to `127.0.0.1` instead of the group's address, leaving the public address free for the proxy. The port is unchanged; only the bind address moves.
- The `ha_proxy` plan gains **`exporter_port`**, so the proxy knows which port to bind publicly and forward — the same contract `ctrl_port` already uses.
- Validation rejects the flag on a server with no Stork agent group, or one whose operating mode runs no exporter.

### Changed — the Stork server URL prefers its DNS name
`StorkServer.url` was built from the IP address, so `STORK_AGENT_SERVER_URL` always pointed at a bare address. It now uses the `dns_name` recorded on the IPAM address when there is one, falling back to the address, and strips a trailing dot. With `use_tls` this matters: a certificate is issued for a name, and a client dialling the address has nothing to match it against.

### Fixed — the reverse-proxy plan published an unusable SNI
`DHCPServer.ha_proxy` set each peer's `sni` to `ha_address`, an IP address. TLS SNI cannot carry an address at all ([RFC 6066](https://www.rfc-editor.org/rfc/rfc6066)), so nothing built from that field could complete a handshake.

- **`DHCPServer.pki_fqdn`** — the host's DNS name in the internal PKI. One string serves as the certificate CN, the SAN each peer pins, and the TLS SNI; `ha_proxy` now publishes it per peer as `peers[].fqdn` and `peers[].sni`. Pinning exact SANs per relationship is what keeps one HA cluster from accepting another's members, so the accept lists are plugin output rather than deployment configuration.
- **Validation** — a `pki_fqdn` that parses as an IPv4/IPv6 address is rejected, and a member of a proxied relationship must have one; without it the proxy cannot be configured at all.
- **Normalisation** — stored lower-case with any trailing dot stripped, so a DNS record's absolute `host.example.net.` and a typed `Host.Example.NET` cannot become two different pins.
- **Bound to the DNS record when the DNS plugin is present.** Picking a record records it in `pki_record_id` and derives `pki_fqdn` from it. The binding is then enforced by signals: the record **cannot be deleted while bound** (the error names the servers), deleting a server deletes its bound record unless another server shares it, and renaming the record re-derives `pki_fqdn` so the pin cannot drift from the certificate. It is a soft reference rather than a foreign key — a real FK to `netbox_dns.Record` is a `fields.E300` system-check error wherever that app is absent, which would abort `migrate` and make the DNS plugin mandatory for everyone.
- **netbox-plugin-dns stays optional.** When it is installed and `enable_netbox_dns` is on, the server form shows the record picker *instead of* the text field; without it the plain text field remains and nothing is bound, protected or cascaded. The 0.10.0 migration seeds it, where it can, from an unmanaged active `A`/`AAAA` record whose address is the server's own IP, and no-ops when the DNS plugin is absent. It deliberately will not adopt a **managed** record — those are regenerated from IPAM and carry the host's IPAM name rather than the service name a certificate is issued for, so adopting one would produce a confidently wrong pin that fails at the TLS handshake, which is worse than a blank field that fails loudly at save time. `CNAME`s cannot be matched by address at all, so hosts following the service-CNAME convention are expected to stay blank and have the name set by an operator.
- New optional `pki_allowed_zone_suffixes` setting names the zones your CA issues for. Empty by default (restriction disabled); once set, the **record picker only offers records in those zones** — empty rather than full of unusable choices when nothing matches — and a name outside them is **rejected at save time** with an error naming the zones and the setting, rather than failing later at certificate request. The server detail page separately shows a non-blocking warning when the identity has no matching active DNS record in NetBox — advisory, since the DNS plugin is optional and records may be managed elsewhere.

`StorkServer` is deliberately untouched: Stork reaches Kea through the per-host agent over its own mutually-authenticated gRPC channel, which does not pass through Envoy, so it belongs in no accept list. Putting it in one would make every new Kea cluster a Stork change.

### Changed — HA reverse proxy moved to the relationship (breaking)
`DHCPServer.ha_proxy_enabled` was the only HA setting read solely from the server whose config is being rendered, so nothing stopped a relationship with the proxy on some members and off others — a state that cannot work in either direction. The unproxied peer dials plain HTTP at the other's Envoy listener (its `ha_url` is necessarily `http://`, since TLS and the proxy are mutually exclusive), while that Envoy originates TLS to a KEA that speaks none.

- **`DHCPHARelationship.ha_proxy_enabled`** — the flag now belongs to the cluster, making the mixed state unrepresentable. `DHCPServer.ha_proxy_enabled` remains as a read-only property inheriting from the relationship, so `ha_proxy` plans and the Ansible inventory are unaffected.
- **`ha_egress_base_port` stays on the server** — loopback port availability is a per-host concern.
- **The 0.10.0 migration** enables the flag on any relationship that had it set on at least one member, and is reversible.
- Removed from `DHCPServerForm` and writable API input; the relationship form and serializer gain it.

**Before deploying:** every rendered HA config changes, and not one-sidedly — a member that previously had no credentials now requires them on its listener. Both members of a relationship must be fetched and deployed **together**; a half-applied rollout gives HTTP 401 on the HA channel and, after `max-response-delay`, a spurious `partner-down`. Note also that the credentials appear in the rendered config file, so deployment diffs will print them on the first run after the migration.

## 0.9.0 (2026-06-09)

### Added — GraphQL API
The plugin now registers types in NetBox's GraphQL schema, so automation can query DHCP objects and traverse to the related native NetBox objects (prefixes, IP/MAC addresses, IP ranges, services) in a single request. NetBox runs strawberry with `auto_camel_case=False`, so all names are snake_case.

- **Query roots** — `netbox_dhcp_kea_dhcp_server`, `…_subnet`, `…_subnet_pool`, `…_client_class`, and `…_static_reservation`, each with a `_list` field accepting `filters` / `pagination` / `ordering`.
- **Types & traversals** — `DHCPServerType` (`ip_address`, `service`, `subnet_items`), `SubnetType` (`prefix`, `server`, `client_class`, `subnet_pools`, `static_reservations`), `SubnetPoolType` (`ip_range`, `subnet`, `client_class`), `ClientClassType` (`servers`), and `StaticReservationType` (`ip_address`, `mac_address`, `subnet`).
- **Computed `SubnetType` fields** — `available_out_of_pool_count` (how many addresses can still be reserved, honouring the subnet's effective `reservations-out-of-pool` policy) and `pools` (every emitted pool — configured *and* computed — each with a `configured` flag, unlike the sparse `subnet_pools` relation).
- **Relation filters** — including `SubnetFilter.prefix`, to filter subnets by their prefix's role and scope/site, and `StaticReservationFilter` by `subnet` / `ip_address` / `mac_address`.
- New **GraphQL API** documentation page with worked examples.

### Added — Static host reservations + NAC provisioning
Explicit DHCP host reservations that pair a native IPAM **IP address** with a native DCIM **MAC address** — no Device/VM modelling required — merged with the existing auto-derived reservations. Suited to endpoints known only by their MAC, such as records fed from a network access control (NAC) system.

- **`StaticReservation` model** — native IP + MAC (standalone MACs with no interface are allowed), an optional per-reservation `hostname`, and sync metadata (`source`, globally-unique `external_id`, `last_synced`). One reservation per MAC per subnet (database constraint + validation); the reserved IP must fall within the subnet's prefix and — when the subnet enforces out-of-pool reservations — is rejected if it falls inside a dynamic IP-Range pool.
- **Merged & ordered emission** — `Subnet.get_reservations()` merges explicit reservations with the device/VM-derived set, explicit winning on collision (same IP), and now emits the result **ordered by IP address** (also stabilising the generated Kea config). A new **Auto Reservations** subnet toggle (default on) controls whether derived reservations are merged in.
- **UI + REST** — full CRUD under *DHCP Configuration → Static Reservations*, a *Static* badge beside explicit entries in each subnet's Reservations tab, and a writable REST serializer. The create form scopes the IP-address picker to the selected subnet's prefix via a plugin endpoint.
- **Allocate-and-reserve provisioning endpoint** — `POST /api/plugins/netbox-dhcp-kea-plugin/static-reservations/provision/` allocates the next available **out-of-pool** address in a subnet and reserves it for a MAC, atomically under a per-prefix lock (the subnet gateway is never handed out). Idempotent on `external_id` — a retry returns the existing reservation with `200` instead of allocating again — so a sync source can replay safely.

### Added — Subnet pools & relay
- **Pools tab** — the IP-range picker is restricted to the subnet, "Add IP Range" links straight to IPAM, and pool add/edit/delete returns to the tab.
- **Relay config** — the relay-config logic was centralized, and token-authenticated prefix lookups (`/relay-config/?prefix=…`) were fixed.

### Fixed
- `DHCPServer.service` foreign key was left null when a matching `Service` already existed; the existing service is now linked, within a transaction.
- The static-reservation migration (`0007`) now depends on stable, long-standing core migrations (the `dcim` migration that introduced `MACAddress`, and the same `ipam`/`extras` pins as the DDNS migration) instead of whatever core migration was newest when it was generated — so it installs on released NetBox 4.6.x rather than raising `NodeNotFoundError` against a dev-only migration.

### Documentation
- Migrated the documentation site to **Zensical** and split the docs into focused pages (installation, configuration, features, usage, GraphQL, guides), including a guide on class-conditional option delivery and expanded reservation-mode coverage.

## 0.8.0 (2026-04-26)

### Added — Dynamic DNS (DDNS) support for Kea 3.0+
Models the full `kea-dhcp-ddns` (D2) configuration surface and the per-server / per-subnet / per-class `ddns-*` knobs that `kea-dhcp4`/`kea-dhcp6` can render. Gated behind the `enable_ddns` plugin setting (which requires `enable_netbox_dns=True` — TSIG keys are plugin-local but zones and nameservers come from `netbox-plugin-dns`).

- **New models**
  - `TSIGKey` — RFC 2845 keys with algorithm choices, optional digest-bits truncation, and a pluggable `secret_backend` registry (v1 ships `plaintext`; `vault` reserved for future). Secret values are auto-generated on save when input is empty or not algorithm-length base64 — paste `tsig-keygen` output verbatim or just save and let the plugin mint one. Plaintext reveal is gated by a dedicated `view_secret_tsigkey` permission.
  - `D2Daemon` — one row per logical D2 service. `listener_mode` chooses between `local` (renders `127.0.0.1`; deploy one D2 instance per peer for HA-pair DDNS redundancy) and `remote` (single shared instance pinned to an IPAM record). Includes NCR transport, control-socket path (defaults from `d2_default_control_socket_path` plugin setting), and a per-daemon `/api/.../d2-daemons/<id>/kea-config/` endpoint that emits a complete `kea-dhcp-ddns.conf`.
  - `DDNSDomain` — binds a `D2Daemon` to a `netbox_dns.Zone`. Forward/reverse direction is derived from the zone name at emission time. Authoritative nameserver IPs are resolved from the zone's `NameServer` records (A/AAAA/CNAME chain) at config-emit time. Create form is multi-zone — pick any combination of forward and reverse zones in one shot.
  - `DDNSPolicy` — reusable `ddns-*` override group (`ddns-send-updates`, `ddns-override-no-update`, `ddns-replace-client-name`, `ddns-generated-prefix`/`-qualifying-suffix`, `hostname-char-set`/`-replacement`, conflict-resolution mode, TTL knobs). All fields nullable — `to_kea_overrides()` emits only the keys the operator set, kebab-cased.

- **Existing model changes** (all nullable FKs, `on_delete=SET_NULL`)
  - `DHCPServer.d2_daemon`, `ddns_enable_updates`, `ddns_sender_ip`, `ddns_sender_port`, `ddns_policy`
  - `DHCPHARelationship.d2_daemon`, `ddns_enable_updates`, `ddns_policy`
  - `Subnet.ddns_policy`
  - `ClientClass.ddns_policy`

- **HA-pair precedence** — `DHCPServer.effective_d2_daemon` and `effective_ddns_policy` properties: when the server's HA relationship has a value set, that wins (peers must agree on the D2 target and the `ddns-*` policy). Sender IP/port stay per-server (the local source endpoint is always per-host). The DHCPServer detail page shows the effective values with an "inherited from HA relationship" badge.

- **Kea config emission** — no Python-side merging of override hierarchies. Each non-null `DDNSPolicy.to_kea_overrides()` is emitted verbatim at the JSON level the policy is attached to (server-level → `Dhcp4`/`Dhcp6` root, subnet-level → subnet dict, class-level → client-class dict). Kea resolves the precedence chain itself when processing packets.

- **Bulk edit** — `DDNSDomain` got a bulk-edit view + form so you can set `d2_daemon` / `tsig_key` on many rows at once.

- **Quick-add** — `tsig_key` field on `DDNSDomain` form has the `+` quick-add button so a new TSIG key can be created inline without leaving the form.

### Plugin settings
- `enable_ddns` (default `False`) — master switch; nav, URLs, API routes, form fields, and serializer fields are all gated by it.
- `ddns_secret_backend` (default `"plaintext"`) — backend identifier for `TSIGKey.get_secret()`.
- `d2_default_control_socket_path` (default `"/tmp/kea-dhcp-ddns-ctrl.sock"`) — pre-fills the control socket field on new `D2Daemon` rows.

## 0.7.3 (2026-04-07)

### Added
- **Record-Type Option Data Form with Individual Fields**
  - Record-type option definitions (e.g., `record(boolean, ipv4-address)`) now show individual form fields for each position in the record instead of a single Data text field
  - Boolean record fields render as a select dropdown (True/False)
  - String and other non-IP fields render as text inputs
  - IP-type fields within records get IPAM/DNS source selectors — single or multi-select based on `is_array` and position (only the last field in a KEA record can be an array)

- **Record-Type IP Source Linking**
  - New `record_manual_fields` JSONField on `OptionData` stores non-IP field values separately (e.g., `{"0": "true"}`)
  - `OptionData.to_kea_dict()` assembles the final data by interleaving manual fields and resolved IPs at correct positions (e.g., `"true, 10.0.0.1, 10.0.0.2"`)
  - `OptionDefinition` gains `parsed_record_types()` and `record_ip_field_index()` helper methods

### Changed
- `OptionData.clean()` skips type validation for IP-position fields in record types — IPs come from validated NetBox objects and need no re-checking
- Record-type options with commas in the data field no longer trigger the "not an array" validation error
- API `data` field on OptionData now returns resolved data from `to_kea_dict()` instead of raw stored value — shows assembled record fields and resolved IP sources

### Migrations
- `0005_optiondata_record_manual_fields` — adds `record_manual_fields` JSONField to `OptionData`

## 0.7.2 (2026-04-01)

### Added
- **DNS CNAME Record Support for IP Source Linking**
  - DNS CNAME records can now be linked as IP sources on Option Data alongside A/AAAA records
  - CNAME records are resolved by following the chain to their target A records at KEA config generation time
  - A single CNAME source can resolve to multiple IPs when the target has multiple A records
  - DNS Record selector now filters to A, AAAA, and CNAME record types

- **Dynamic `record_types` Field on Option Definition Form**
  - The `record_types` field is now hidden when `option_type` is not `record`
  - Uses `HTMXSelect` widget on `option_type` for dynamic form reloading
  - `fieldsets` property conditionally includes `record_types` in the Advanced fieldset

### Changed
- `OptionData.to_kea_dict()` deduplicates resolved IPs while preserving ordinal order — prevents duplicate entries when the same IP is linked via multiple sources (e.g. an A record and a CNAME pointing to it)
- DNS Record IP source field label updated from "DNS A Records" to "DNS Records" to reflect broader type support

### Fixed
- `test_deleted_source_falls_back_to_data` test updated to work with `ProtectedError` on IP source deletion introduced in 0.7.0

## 0.7.0 (2026-03-31)

### Added
- **Option Data Type-Based Validation**
  - `OptionData.clean()` validates the `data` field against the option definition's `option_type` when using CSV format
  - Supported types: `ipv4-address`, `ipv6-address`, `ipv6-prefix`, `boolean`, `uint8/16/32`, `int8/16/32`, `fqdn`
  - Array enforcement: definitions with `is_array=True` accept comma-separated values; single-value definitions reject multiple values
  - `_validate_typed_value()` static method is extensible for future types

- **IP Source Linking for Option Data**
  - New `OptionDataIPSource` through model links `OptionData` to IPAM `IPAddress` or netbox-dns `Record` objects via `GenericForeignKey`
  - `OptionData.to_kea_dict()` resolves current IPs from linked sources at config generation time — no Django signals needed
  - Multiple sources ordered by `ordinal` for array-type options (e.g. `ntp-servers`)
  - Falls back to manual `data` field if all linked sources are deleted
  - `data` field is hidden in the form when an IP-type definition is selected — IP sources replace manual entry
  - IP Sources panel on Option Data detail page shows linked objects with resolved IPs
  - All option data tables (list view, DHCP server, subnet, subnet pool, prefix panel) display resolved IP values

- **netbox-dns Integration (Optional)**
  - New `enable_netbox_dns` plugin setting (default: `False`) to enable linking DNS A records as IP sources
  - When enabled, Option Data form shows DNS A Record selector alongside IPAM IP Address selector
  - Supports both managed records (from IPAM dns_name) and user-created records
  - No hard migration dependency on netbox-dns — uses `GenericForeignKey` via `ContentType`

- **Dynamic Option Data Form**
  - `definition` field triggers HTMX form reload on change
  - IP source fields (IPAM IP Address, DNS A Record) shown/hidden dynamically based on selected definition's `option_type`
  - Single-select vs multi-select automatically chosen based on `is_array` flag
  - Pre-populates IP source fields when editing existing Option Data with linked sources

- **API: IP Sources on Option Data**
  - `OptionDataSerializer` includes nested `ip_sources` field (read-only) with `content_type`, `object_id`, `ordinal`, and `resolved_ip`

### Changed
- `OptionData.data` field is now `blank=True` to support IP-source-only options without dummy data
- `OptionData.ascii_data` property resolves IP sources when linked, so all tables and templates show effective values
- Option Data detail page "KEA Configuration" preview now shows resolved IP data from `to_kea_dict()` instead of raw `data` field
- Makefile test targets now export `PYTHONPATH` alongside `NETBOX_PATH` so `pytest-django` can find the NetBox module

### Fixed
- URL import crash caused by `HTMXSelect` widget on `DynamicModelChoiceField` — `HTMXSelect` doesn't implement `add_query_params()` required by the API select widget; replaced with HTMX attributes on the default widget
- `urlpatterns` assignment in `urls.py` moved before conditional Stork URL block to prevent `ImportError` when URL module import fails
- `OptionDataIPSource.get_absolute_url()` now delegates to parent `OptionData` — prevents `NoReverseMatch` on delete confirmation pages

### Migrations
- `0004_optiondata_ip_source` — creates `OptionDataIPSource` table and makes `OptionData.data` blank/nullable

## 0.6.0 (2026-03-29)

### Added
- **KEA Reservation Mode Flags**
  - Three reservation mode flags on both DHCP Server and Subnet models: `reservations-global`, `reservations-in-subnet`, `reservations-out-of-pool`
  - Server-level flags set the global `Dhcp4` block defaults; subnet-level flags can override per-subnet or inherit from the server
  - Subnet fields are nullable (tri-state): `None` = inherit from server (omitted from KEA subnet config), `True`/`False` = explicit per-subnet override
  - `reservations_only` flag on Subnet disables dynamic pool generation entirely (subnet-only, not a KEA global parameter)
  - `Subnet.get_effective_reservation_flag()` helper and `effective_reservations_*` properties resolve inherited values

- **Global Reservation Placement**
  - When `reservations-global` is effective for a subnet, reservations are placed in the `Dhcp4.reservations` array without `ip-address` (only `hw-address` + `hostname`)
  - `DHCPServer.to_kea_dict()` collects global reservations from all subnets where effective `reservations_global` is `True`

- **Pool Generation Modes**
  - `reservations_out_of_pool=True` (default): pools built from available IPs only, excluding assigned addresses
  - `reservations_out_of_pool=False`: pools cover the full usable prefix range (KEA handles reservation/pool overlap at runtime)
  - `reservations_only=True`: no pools generated — only reserved hosts get IPs
  - IP Ranges defined in NetBox always take priority over computed pools

- **Configurable Defaults**
  - Reservation mode defaults configurable via `PLUGINS_CONFIG` under `model_defaults.Subnet`
  - Applies to new DHCP server instances; new subnets default to "Inherit from Server"

- **UI Updates**
  - Subnet form shows tri-state select (Inherit from Server / Yes / No) for reservation mode fields
  - Subnet detail page shows "Inherit (server: ...)" with resolved effective value when set to inherit
  - DHCP Server form and detail page include "Reservation Mode Defaults" section
  - Filterset and table columns for reservation flags on both Server and Subnet

- **Comprehensive Tests**
  - 38 tests covering all flag combinations, inheritance, pool generation, global reservation collection, and end-to-end KEA config output

### Changed
- Subnet reservation mode fields changed from non-nullable `BooleanField` to nullable `BooleanField(null=True, default=None)` to support server inheritance
- `get_default_reservations_*` functions and `get_model_default` helper moved earlier in `models.py` (before `DHCPServer` class) for reuse

### Migrations
- `0003_subnet_reservation_modes` — adds 4 reservation fields to Subnet
- `0004_alter_subnet_reservations_global_and_more` — switches to callable defaults
- `0005_dhcpserver_reservation_modes` — adds 3 reservation fields to DHCPServer
- `0006_subnet_nullable_reservation_flags` — makes Subnet fields nullable + data migration converting old defaults to `None` (inherit)

## 0.5.5 (2026-03-18)

### Added
- **Stork Server `db_user` Field**
  - New `db_user` field on `StorkServer` model (CharField, default: `"stork"`) for PostgreSQL database user name
  - `to_env_content()` now outputs `STORK_DATABASE_USER_NAME` in the generated environment file
  - Field included across serializer, forms (edit, import), detail template ("Database Connection" card), and tests
  - Database migration (`0021`) adds the field

- **DHCP Reservation MAC Address Validation**
  - `get_kea_reservations()` now filters out reservations that lack a `hw-address` (MAC address), preventing `kea-dhcp4.service` validation failures — KEA requires either `hw-address` or `duid` for each reservation
  - `get_reservations()` still returns all reservations (including those without MAC) for UI display, with a new `has_hw_address` metadata flag
  - Subnet reservations template highlights MAC-less reservations in yellow with a warning icon and tooltip
  - Warning alert below the reservations table explains why highlighted rows are excluded from KEA config and how to fix them (assign a MAC address to the interface in NetBox)
  - KEA Reservations Configuration JSON panel now correctly reflects only valid (MAC-bearing) reservations

- **Stork Server Form Default**
  - `stork_version` field on `StorkServerForm` now pre-populates with `"stable"` when creating a new Stork server instance

- **Plugin `model_defaults` Configuration**
  - New `model_defaults` setting in `PLUGINS_CONFIG` allows operators to configure default field values per model
  - `model_defaults.Subnet.valid_lifetime` — default valid lifetime for new subnets (default: `3600`)
  - `model_defaults.Subnet.max_lifetime` — default max lifetime for new subnets (default: `7200`)
  - Defaults apply to both the model layer (`Subnet.objects.create()`) and the form (pre-populated fields when adding a new subnet)

### Changed
- **Dynamic Control Socket Form Fields**
  - Control socket fields (HTTP address/port, Unix path) now update dynamically when changing the "Control socket type" dropdown — no save/reload required
  - Uses NetBox's `HTMXSelect` widget on `ctrl_socket_type`, matching the same UX pattern NetBox uses for 802.1Q VLAN mode on interfaces
  - Converted `fieldsets` on `DHCPServerForm` from a static class attribute to a `@property` so that `InlineFields` labels (e.g. "HTTP Socket") are omitted when their child fields are not relevant, preventing orphaned labels in the form

### Fixed
- Orphaned "HTTP Socket" label remained visible in the DHCP Server edit form when "Unix" was selected as the control socket type
- Reservations without a MAC address on their interface no longer cause `kea-dhcp4.service` config validation to fail
- **Subnet `valid_lifetime` validation enforced on `save()`** — `valid_lifetime` can no longer exceed `max_lifetime` when saving programmatically (e.g. via API or scripts); previously the check only ran during form validation (`clean()`)

## 0.5.3 (2026-03-18)

### Added
- **HA Address/Port/TLS Fields**
  - Split `ha_url` (URLField) into three separate fields on `DHCPServer`:
    - `ha_address` — IP address for HA communication (CharField)
    - `ha_port` — Port for HA communication (PositiveIntegerField, default: 8080)
    - `ha_tls` — Use TLS/HTTPS for HA communication (BooleanField, default: False)
  - New `ha_url` read-only property reconstructs the full URL (e.g. `http://192.168.1.1:8080/`) from the three fields
  - KEA configuration JSON output (`high-availability` peer `url`) remains a full URL — no downstream config changes required

- **IP Address Validation**
  - `ha_address` is validated as a valid IP address (IPv4 or IPv6) using Python's `ipaddress` module
  - `ctrl_socket_http_address` is validated as a valid IP address when provided

- **Port Collision Validation**
  - `ha_port` and `ctrl_socket_http_port` are validated to be different when the HTTP control socket is enabled, preventing accidental port conflicts on the same server

- **Form Layout Improvements**
  - HA fields use `InlineFields` for compact layout: `ha_address` and `ha_port` inline as "HA Peer", `ha_tls` and `ha_auto_failover` inline as "HA Options"

### Changed
- **BREAKING**: `ha_url` field removed from database — replaced by `ha_address`, `ha_port`, `ha_tls`
  - Migration `0018` parses existing `ha_url` values with `urllib.parse.urlparse` to populate the new fields automatically
  - API serializer exposes `ha_address`, `ha_port`, `ha_tls` as writable fields and `ha_url` as a read-only computed field
  - Import form accepts `ha_address`, `ha_port`, `ha_tls` instead of `ha_url`
  - Table columns updated: `ha_address`, `ha_port`, `ha_tls` replace `ha_url`
- Default HA port changed from 8000 to 8080 (including fallback URLs in relay-config endpoints)
- DHCP Server detail template now shows HA Address, HA Port, HA TLS (badge), computed HA URL, and HA Auto Failover

## 0.5.2 (2026-03-18)

### Added
- **Control Socket Support for DHCP Servers**
  - New `ctrl_socket_http_enabled` (BooleanField), `ctrl_socket_http_address` (CharField, default `127.0.0.1`), and `ctrl_socket_http_port` (PositiveIntegerField, default `8000`) fields for HTTP control socket configuration
  - New `ctrl_socket_unix_enabled` (BooleanField) and `ctrl_socket_unix_path` (CharField, default `/var/run/kea/kea-dhcp4-socket`) fields for Unix domain socket configuration
  - `DHCPServer.get_control_sockets()` method generates KEA-compatible `control-sockets` configuration list
  - `to_kea_dict()` now includes `control-sockets` in the generated `Dhcp4` configuration when sockets are enabled
  - Model validation: required fields enforced when a socket type is enabled (address + port for HTTP; path for Unix)
  - Full integration across serializers, forms (edit, import, filter), filtersets, tables, and detail template
  - Database migration (`0017`) adds the control socket fields to `DHCPServer`
  - Comprehensive test suite (`test_control_sockets.py`) covering model defaults, validation, `to_kea_dict` output, API, forms, filters, and tables

- **Stork Integration Tests**
  - Added comprehensive test coverage for Stork server and agent group models, forms, API, and configuration generation
  - Removed unused import from migration and fixed stray return in `test_clientclass_redirect.py`

### Changed
- **Form Layout with InlineFields**
  - Refactored form `fieldsets` across the plugin to use `InlineFields` for grouping related inputs:
    - `DHCPServerForm`: HTTP socket address/port, HA credentials
    - `StorkServerForm`: DB host/port, version/log level
    - `StorkAgentGroupForm`: Prometheus address/port, version/log level
    - `HookForm`: library name / standard flag
  - Added/adjusted `tags` fieldsets on all applicable forms
  - `fieldsets` placed at class level (not inside `Meta`) to match NetBox rendering expectations
  - Updated tests to collect field names from both top-level strings and `InlineFields` groups

## 0.5.1 (2026-03-18)

### Added
- **Stork Monitoring Integration**
  - New `StorkServer` model for managing ISC Stork monitoring server instances
  - New `StorkAgentGroup` model for configuring Stork agent groups linked to DHCP servers
  - `StorkServer.to_env_content()` generates environment files suitable for `/etc/stork/server.env`
  - `StorkAgentGroup.to_env_content()` generates environment files suitable for `/etc/stork/agent.env`
  - Configurable `log_level` field (DEBUG, INFO, WARN, ERROR) on both Stork models, defaulting to INFO
  - Prometheus exporter settings per agent group (address, port, per-subnet stats)
  - TLS and authentication options for Stork server connections
  - Full CRUD views, forms, serializers, filters, tables, and templates for both Stork models

- **Stork Configuration API Endpoints**
  - `GET /api/plugins/netbox-dhcp-kea-plugin/stork-servers/{id}/config/` returns plain-text server env file
  - `GET /api/plugins/netbox-dhcp-kea-plugin/stork-agent-groups/{id}/config/` returns generic agent env template with `<AGENT_HOST_IP>` placeholder
  - `GET /api/plugins/netbox-dhcp-kea-plugin/stork-agent-groups/{id}/config/?server={id}` returns resolved agent env file with concrete DHCP server IP
  - Custom `PlainTextRenderer` for DRF ensures `Accept: text/plain` works correctly (e.g. Ansible `uri` module)

- **Stork Optionality (`enable_stork` Setting)**
  - New plugin setting `enable_stork` (default: `True`) to toggle all Stork features
  - When disabled: Stork menu items, form fields, filter fields, API endpoints, and UI elements are all hidden
  - Gating applied across navigation, forms (`DHCPServerForm`, `DHCPServerFilterForm`, `DHCPServerImportForm`), filtersets (`DHCPServerFilterSet`), API serializers (`DHCPServerSerializer`), API URL routes, and UI URL routes

- **Plugin Settings Documentation**
  - Added `enable_stork` to README configuration section
  - Added plugin settings reference table to README
  - Added Stork configuration generation and Ansible integration examples to README
  - Added Stork API endpoints to REST API reference table

### Changed
- **BREAKING**: Converted `StorkAgentGroup.servers` from ManyToMany to `DHCPServer.stork_agent_group` ForeignKey — each DHCP server can now belong to at most one Stork agent group
  - Data migration (`0015`) copies existing M2M assignments to the new FK column (first group by PK wins if a server belonged to multiple groups)
  - Migration (`0016`) adds `log_level` fields to both Stork models

## 0.3.0 (2026-02-06)

### Added
- **Subnet Pool Model**
  - New `SubnetPool` model for pool-level DHCP configuration, annotating NetBox `IPRange` objects with KEA pool-level settings
  - Pool-level `client_class` FK for restricting which clients can obtain addresses from a pool (KEA `client-class`)
  - Pool-level `evaluate_additional_classes` M2M for triggering client class evaluation at pool scope (KEA `evaluate-additional-classes`)
  - Pool-level `option_data` M2M for pool-specific DHCP options (KEA `option-data`)
  - `pool_range` property for consistent template-friendly display of pool address ranges
  - Full CRUD views, forms, serializers, filters, and tables for SubnetPool management
  - Database migration (`0009`) creates the SubnetPool model

- **Subnet Client Class Restriction**
  - New `client_class` FK on `Subnet` model for a single restricting client class (KEA `client-class`)
  - Separates the restricting class concept from additional evaluated classes, aligning with KEA semantics
  - Database migration (`0010`) adds the field and renames the existing M2M

- **KEA Client Class Validation**
  - Subnet-level: raises `ValidationError` if restricting `client_class` has `only_in_additional_list=True` (subnet would be permanently unreachable since no higher scope triggers evaluation)
  - Pool-level: raises `ValidationError` if restricting `client_class` has `only_in_additional_list=True` and the parent subnet does not include the class in `evaluate_additional_classes`
  - Cross-field validation: restricting `client_class` cannot also appear in `evaluate_additional_classes` on the same object (both model and form level)

- **Redundant Evaluate-Additional-Classes Notifications**
  - Info notification card on Subnet detail page when `evaluate_additional_classes` contains classes without `only_in_additional_list` enabled (KEA already evaluates these globally, making the listing redundant)
  - Info notification card on Subnet Pool detail page with the same detection
  - Lists each redundant class with its name and test expression, with guidance to enable `only_in_additional_list` or remove the class from `evaluate-additional-classes`

- **Server-Level Misconfiguration Detection**
  - New `DHCPServer.get_unreachable_subnet_restrictions()` method to find subnets with unreachable restricting classes
  - New `DHCPServer.get_unreachable_pool_restrictions()` method to find pools with unreachable restricting classes
  - HA-aware: standby/secondary servers return empty lists (they inherit config from the primary)
  - Danger alert cards on DHCP Server detail page listing unreachable subnets and pools with explanations and links

- **Demo Data Generation for Subnet Pools**
  - `generate_kea_demo_data` command now creates IP Ranges and SubnetPool configurations
  - Demonstrates correct KEA patterns: normal global classes as restrictions, `only_in_additional_list` classes with proper subnet-level evaluation, and pool-level `evaluate-additional-classes`
  - Demo cleanup handles SubnetPool and IPRange objects

- **Test Coverage**
  - New unit tests for SubnetPool behavior, Subnet client class validations, server-level unreachable restriction helpers, KEA output consistency, and redundant evaluate-additional-classes detection.

### Changed
- **BREAKING**: Renamed `client_classes` M2M field on `Subnet` to `evaluate_additional_classes` to align with KEA terminology
- Subnet form: `evaluate_additional_classes` field now filters dropdown to show only client classes assigned to the selected server with `only_in_additional_list` enabled
- Subnet Pool form: `evaluate_additional_classes` field now filters dropdown to show only client classes with `only_in_additional_list` enabled
- Added `server_id` filter to `ClientClassFilterSet` for API-level filtering of client classes by server assignment
  - API consumers must update field references from `client_classes` to `evaluate_additional_classes`
  - Database migration (`0010`) handles the rename automatically
- `Subnet.get_all_subnet_client_classes()` and new `Subnet.get_all_pool_client_classes()` helpers collect client classes across both subnet and pool scopes
- `DHCPServer.to_kea_dict()` now includes pool-level client classes in the generated KEA configuration
- `DHCPServer.get_unused_only_in_additional_list_classes()` now also checks pool-level class references

### Fixed
- Pool address range display mismatch between list view and detail view (detail view was including subnet mask on addresses)

## 0.2.5 (2026-02-06)

### Changed
- **BREAKING**: Renamed `PrefixDHCPConfig` model to `Subnet` to align with KEA subnet terminology and avoid confusion with NetBox's IPAM `Prefix` model
  - All class names updated: `SubnetSerializer`, `SubnetViewSet`, `SubnetFilterSet`, `SubnetForm`, `SubnetTable`, `SubnetView`, etc.
  - URL path segments changed from `prefix-configs/` to `subnets/`
  - API endpoint changed from `prefix-dhcp-configs/` to `subnets/`
  - URL names changed from `prefixdhcpconfig_*` to `subnet_*`
  - Django permissions changed from `*_prefixdhcpconfig` to `*_subnet`
  - Template files renamed: `prefixdhcpconfig.html` → `subnet.html`, `prefixdhcpconfig_reservations.html` → `subnet_reservations.html`
  - Navigation menu label changed from "DHCP Prefixes" to "Subnets"
  - Database migration (`0008`) handles the model and table rename automatically


## 0.2.4 (2026-02-05)

### Added
- **Hook Support**
  - New `Hook` and `HookGroup` models for managing KEA hook libraries
  - Views and UI for configuring hook libraries on DHCP servers
  - Demo data generation now includes sample HookGroups with standard hooks assigned to servers

- **Option Definition Improvements**
  - Collect option-defs at server level for proper VIVSO (Vendor-Identifying Vendor-Specific Options) rendering
  - Add `id` field to Subnet (formerly PrefixDHCPConfig) output for better identification

### Changed
- **BREAKING**: Replaced `is_active` boolean field with `status` CharField on DHCPServer model
  - Uses `DeviceStatusChoices` from NetBox's dcim.choices for consistency with native models
  - Provides more granular status options (active, planned, staged, failed, offline, decommissioning, inventory)
  - Migration automatically converts `is_active=True` to `status="active"` and `is_active=False` to `status="offline"`
- Updated issue templates for versions and Python compatibility
- Linted tests with Ruff for code quality improvements

### Fixed
- Default `csv_format` to `True`; only emit `False` when explicitly set


## 0.2.3 (2026-02-28)

### Fixed
- Client Class server assignment now correctly notifies users when non-primary HA servers are redirected to primary
- Option data and client classes fields are now hidden when editing non-primary HA servers to prevent confusion

## 0.2.2 (2026-02-04)

### Added
- **Client Class Improvements**
  - Added `only_in_additional_list` field to align with KEA 3.0 behavior
  - Support for `evaluate-additional-classes` subnet-level client class evaluation
  - Made `test_expression` optional to support unconditional client classes
  - Removed deprecated `local_definitions` field
  - UI filtering to show only appropriate client classes in subnet configuration
  - Warning indicators for unused `only_in_additional_list` classes on server detail pages
  - Info indicators for unconditional (empty test) client classes

## 0.2.1 (2026-01-30)

### Added
- **Implement Netbox management command to populate plugin with demo data**
    - Command: `python manage.py generate_kea_demo_data`
    - Accepts optional arguments `--clear`, `--force`, `--purge-demo-data`
    - Enable configuration of number of DHCP servers, prefixes, option data, and client classes to generate via plugin settings
    - Creates sample DHCP servers, HA relationships, prefixes, option data, and client classes for testing and demonstration purposes

## 0.2.0 (2026-01-27)

### Added
- **High Availability (HA) Support**
  - New `DHCPHARelationship` model for managing HA relationships between DHCP servers
  - New `DHCPHAPeer` model for defining server roles (primary, secondary, standby, backup) in HA relationships
  - Support for KEA HA modes: hot-standby, load-balancing, passive-backup
  - Automatic config sync from primary to all HA peers via `get_effective_*` methods
  - HA-aware `to_kea_dict()` method that generates consistent configs across HA peers
  - Protection against deleting or changing role of primary peer with existing configs
  - `migrate_configs_to_new_primary()` helper for safely switching primary servers

- **UI Improvements**
  - Renamed "Prefix Configs" to "DHCP Prefixes" in navigation
  - Added view (eye) button alongside edit button in DHCP Prefixes list
  - Added HA Assignment and HA Role fields to DHCP Server detail view
  - HA standby servers show info badge and card explaining config sync
  - Hidden "Subnets" tab, "Global Option Data" and "Client Classes" boxes for non-primary HA servers

- **Form Enhancements**
  - Auto-redirect to primary server when assigning prefixes to non-primary HA servers
  - User notification when config is saved to primary instead of selected server

### Changed
- `SubnetTable` (formerly `PrefixDHCPConfigTable`) now uses custom `ViewEditActionsColumn` for better action buttons
- DHCP Server detail view reorganized for HA information display

## 0.1.0 (2026-01-18)

* Initial implementation of the core models.
