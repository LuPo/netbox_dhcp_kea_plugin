# NetBox DHCP-KEA Plugin

> **Warning:** This project was developed using AI-assisted coding tools. It is undergoing review for accuracy, stability, security, and performance. If you encounter any problems, please feel free to open an issue or contribute a pull request!

A NetBox plugin that models the **ISC Kea DHCPv4 configuration** — DHCP servers, HA relationships, subnets, pools, static reservations, reservation profiles, client classes, option definitions and data, hooks, control sockets, Stork agents, and (optionally) the Kea 3.0+ Dynamic DNS subsystem (D2 daemons, TSIG keys, DDNS domains and policies) — and renders it as a complete Kea JSON configuration available through the REST API.

NetBox becomes the source of truth for *what Kea should be*; deploying the rendered config to the actual servers is left to your own IaC / CaC tooling (Ansible, GitLab CI, AWX, etc.).

- Free software: GPL-3.0-only
- Documentation: <https://lupo.github.io/netbox_dhcp_kea_plugin/>

## Compatibility

| NetBox | Plugin           | netbox-plugin-dns |
|--------|------------------|-------------------|
| 4.7    | 0.10.3 and later | 1.7               |
| 4.6    | 0.9.0 to 0.10.4  | 1.6               |
| 4.5.4+ | 0.8.x            | 1.5               |

The rendered configuration is for Kea 3.0 and 3.2, and CI checks it with both. Set each server's Kea version, or the `default_kea_version` setting, to the one it runs.

[netbox-plugin-dns](https://github.com/peteeckel/netbox-plugin-dns) is required since 0.8.0. Install the release that matches your NetBox version, and enable it alongside this plugin.

[NetBox Branching](https://lupo.github.io/netbox_dhcp_kea_plugin/branching/) is optional. CI runs every test both without it and with netbox-branching 1.2, the release for NetBox 4.7.

## Quick install

```bash
pip install netbox-dhcp-kea-plugin "netbox-plugin-dns~=1.7.0"
```

On NetBox 4.6, install `netbox-dhcp-kea-plugin==0.10.4` with `netbox-plugin-dns~=1.6.0` instead. Add `netbox_dns` and `netbox_dhcp_kea_plugin` to `PLUGINS` in your NetBox configuration, run `python manage.py migrate`, and restart NetBox.

Full installation, configuration, feature reference, usage walkthroughs, and design guides live in the documentation site linked above.

## Contributing

Contributions are welcome — see the [contributing guide](https://lupo.github.io/netbox_dhcp_kea_plugin/contributing/).

## Credits

This package was created with [Cookiecutter](https://github.com/audreyr/cookiecutter) and the [`netbox-community/cookiecutter-netbox-plugin`](https://github.com/netbox-community/cookiecutter-netbox-plugin) project template.

Based on the NetBox plugin tutorial:

- [Demo repository](https://github.com/netbox-community/netbox-plugin-demo)
- [Tutorial](https://github.com/netbox-community/netbox-plugin-tutorial)

## License

Released under the GNU General Public License, version 3 only (`GPL-3.0-only`). See [LICENSE](https://github.com/LuPo/netbox_dhcp_kea_plugin/blob/main/LICENSE) for the full text.
