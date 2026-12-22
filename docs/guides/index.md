---
title: Guides
---

# Guides

In-depth guides that go beyond the reference documentation to cover *how* and *why* to model specific DHCP configurations with this plugin.

- [Class-conditional option delivery](class-conditional-option-delivery.md) — modelling DHCP options that are only meaningful to specific device classes (wireless APs, IP phones, PXE clients, kiosks…), including the per-subnet and per-class value variation cases.
- [Wireless controller per subnet (option 43)](wireless-controller-per-subnet.md) — step by step in the NetBox UI: send access points their WLAN controller through option 43, a different controller on different subnets, translated from a `dhcpd.conf`.
- [Boot file and firmware per host (reservation profiles)](boot-file-and-firmware-per-host.md) — step by step in the NetBox UI: give each switch a boot file named after its MAC address and a firmware path in option 125, from the devices NetBox already has, translated from the host declarations of a `dhcpd.conf`.
