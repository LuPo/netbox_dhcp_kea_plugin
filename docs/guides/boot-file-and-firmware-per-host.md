---
title: Boot file and firmware per host (reservation profiles)
description: Step by step — give each switch a boot file named after its MAC address and a firmware path in option 125, from the devices NetBox already has.
---

# Boot file and firmware per host (reservation profiles)

Switches that provision themselves ask DHCP for two things besides an address: a configuration file to fetch, often named after the switch's own MAC address, and a firmware image, often a path inside option 125. In a `dhcpd.conf` both sit in a host declaration per switch, written by a script or a template.

This guide sets that up with **reservation profiles**: the switches are devices in NetBox, their reservations are derived from IPAM, and a profile adds the boot file and the firmware to the reservations of the hosts it matches. No host is listed by hand. For the rules behind it, see [Features — Reservation profiles](../features.md#reservation-profiles).

## What you build

| Object | How many | Example | Job |
|---|---|---|---|
| Vendor option space | 1 per vendor | `example-switches`, enterprise ID 32473 | Holds the suboption definition. |
| Option definition | 1 | `firmware-path`, code 1, `string` | The suboption the switches read. |
| Option data | 1 per firmware | `es24-firmware` = `/fw/es24-1.2.bin` | A firmware path, sent through option 125. |
| Client class | 1 per firmware | `es24-firmware`, no test | Carries one firmware's option data. |
| Reservation profile | 1 for the vendor, 1 per firmware | `example-switches`, `es24-firmware` | Says which hosts get the boot file, and which the class. |

The number of classes follows the number of **firmware images**, not the number of switches. Three hundred switches of two models need two classes and three profiles.

```mermaid
flowchart LR
    device["Device sw-floor1<br>manufacturer Example Switches<br>type ES-24, MAC 00:00:5E:00:53:11"]
    vendor["Profile example-switches<br>picks the manufacturer<br>boot file named after the MAC address"]
    family["Profile es24-firmware<br>picks device type ES-24<br>class es24-firmware"]
    reservation["Reservation 192.0.2.11<br>boot-file-name cfg/00-00-5E-00-53-11.cfg<br>client-classes: es24-firmware"]
    device --> vendor --> reservation
    device --> family --> reservation
```

## Before you start

You need three facts, all in the old `dhcpd.conf`:

- **The boot file name's pattern**, from the `filename` lines. This guide uses `cfg/<MAC>.cfg` with the MAC address in upper case and dashes.
- **The enterprise number, the suboption code and its type**, from the bytes of the option 125 lines, decoded below. This guide uses enterprise 32473, code 1, type `string`.
- **The TFTP server**, from `next-server`. This guide uses `192.0.2.5`.

The switches have to be devices in NetBox whose primary IPv4 address (or out-of-band address) is on an interface with a MAC address: that is what a subnet with *Auto Reservations* derives a reservation from. For a switch NetBox has no device for, see [Hosts that are not devices](#hosts-that-are-not-devices).

## Step 1 — the vendor option space

*DHCP KEA → Vendor Option Spaces → Add*

| Field | Value |
|---|---|
| Name | `example-switches` |
| Enterprise ID | `32473`, the vendor's IANA enterprise number |
| Manufacturer | optional |

## Step 2 — the suboption definition

*DHCP KEA → Option Definitions → Add*

| Field | Value |
|---|---|
| Name | `firmware-path` |
| Code | `1`, the suboption code |
| Option type | `string` |
| Vendor option space | `example-switches` |

## Step 3 — one option data per firmware

*DHCP KEA → Option Data → Add*, once for each firmware image:

| Field | Value |
|---|---|
| Distinctive name | `es24-firmware` |
| Vendor option space | `example-switches` |
| Definition | `firmware-path` |
| Delivery type | Option 125 (VIVSO) |
| Data | `/fw/es24-1.2.bin`, as plain text |
| Always send | ticked |

The plugin encodes the bytes: the enterprise number, the lengths and the suboption code that a `dhcpd.conf` spells out in hex.

!!! warning "Tick *Always send*"
    Kea puts a suboption into option 125 only when its option data has *Always send*. Without it, a switch that asks for option 125 gets one with the enterprise number and nothing inside.

## Step 4 — one client class per firmware

*DHCP KEA → Client Classes → Add*, once for each firmware image:

| Section | Field | Value |
|---|---|---|
| Client Class | Name | `es24-firmware` |
| Client Class | Test expression | leave empty |
| Assignments | Servers | leave empty |
| Assignments | Option data | `es24-firmware` |

- **No test.** The reservations name the class, and that is how a host gets it. Kea does not evaluate a class without a test, so no other client gets its options.
- **No server.** A server's configuration defines the class when one of its reservations names it.

## Step 5 — the profiles

*DHCP KEA → Reservation Profiles → Add*

One profile for everything the vendor's switches share:

| Section | Field | Value |
|---|---|---|
| Reservation Profile | Name | `example-switches` |
| Reservation Profile | Weight | `1000` |
| Hosts | Manufacturers | `Example Switches` |
| Boot Options | Next server (IPAM) | the TFTP server's address, `192.0.2.5` |
| Boot Options | Boot file name | `cfg/{{ mac.format() }}.cfg` |

And one for each firmware image:

| Section | Field | Value |
|---|---|---|
| Reservation Profile | Name | `es24-firmware` |
| Reservation Profile | Weight | `1000` |
| Hosts | Device types | `ES-24` |
| Options | Client classes | `es24-firmware` |

A host matches a profile when it has one of the picked values in **every** field of *Hosts* that has any. An `ES-24` switch matches both profiles, and its reservation gets what both give.

The boot file name is a Jinja2 template, rendered for each reservation. `{{ mac.format() }}` gives the MAC address as `00-00-5E-00-53-11`, `{{ mac }}` as `00:00:5E:00:53:11`, and `{{ mac | lower }}` in lower case. `{{ hostname }}` and `{{ device.name }}` are there too: [Features — Reservation profiles](../features.md#reservation-profiles) lists the variables.

## Step 6 — check the result

Each profile's page counts the devices it matches and links to NetBox's list of them. The *Reservations* tab of a switch subnet shows the profiles of every reservation, and the boot file in the KEA configuration next to them.

Then open *DHCP KEA → DHCP Servers →* your server *→ KEA Configuration*. The classes and the reservations look like this:

```json
{
  "option-def": [
    { "name": "firmware-path", "code": 1, "type": "string", "space": "example-switches" },
    { "name": "firmware-path", "code": 1, "type": "string", "space": "vendor-32473" }
  ],
  "client-classes": [
    {
      "name": "es24-firmware",
      "option-data": [
        { "name": "vivso-suboptions", "data": "32473" },
        { "name": "firmware-path", "space": "vendor-32473", "code": 1, "data": "/fw/es24-1.2.bin", "always-send": true }
      ]
    }
  ],
  "subnet4": [
    {
      "subnet": "192.0.2.0/24",
      "reservations": [
        {
          "ip-address": "192.0.2.11",
          "hw-address": "00:00:5e:00:53:11",
          "hostname": "sw-floor1",
          "next-server": "192.0.2.5",
          "boot-file-name": "cfg/00-00-5E-00-53-11.cfg",
          "client-classes": ["es24-firmware"]
        },
        {
          "ip-address": "192.0.2.13",
          "hw-address": "00:00:5e:00:53:13",
          "hostname": "sw-core",
          "next-server": "192.0.2.5",
          "boot-file-name": "cfg/00-00-5E-00-53-13.cfg"
        }
      ]
    }
  ]
}
```

- `sw-floor1` is an `ES-24`: it gets the boot fields of `example-switches` and the class of `es24-firmware`.
- `sw-core` is another model of the same manufacturer: it gets the boot fields only.
- The class has no `test`, and holds the option 125 container and the firmware path.

Validate the configuration with `kea-dhcp4 -t <file>` on the Kea host, and capture a reply to a switch. Option 125 should hold the same bytes as from the old server.

## Another firmware for a few hosts

To try firmware 1.3 on a few `ES-24` switches while the others stay on 1.2:

1. Add an option data `es24-firmware-pilot` with `/fw/es24-1.3.bin`, and a client class `es24-firmware-pilot` that carries it, as in steps 3 and 4.
2. Add a profile `es24-firmware-pilot` with weight `2000`, *Tags of hosts* `fw-pilot`, and that client class.
3. Tag the switches `fw-pilot` in NetBox.

A tagged switch matches three profiles, and the classes of the one with the highest weight come first:

```json
{
  "ip-address": "192.0.2.12",
  "hw-address": "00:00:5e:00:53:12",
  "hostname": "sw-floor2",
  "next-server": "192.0.2.5",
  "boot-file-name": "cfg/00-00-5E-00-53-12.cfg",
  "client-classes": ["es24-firmware-pilot", "es24-firmware"]
}
```

Kea takes an option from the first class in the list that sets it, so the switch gets firmware 1.3. Its boot file still comes from `example-switches`. Remove the tag to put it back on 1.2.

## Hosts that are not devices

A switch that NetBox has no device for gets a **static reservation**: its IP address and its MAC address, under *DHCP KEA → Static Reservations*. Pick its profiles in the reservation's *Profiles* field. A profile attached this way applies whatever it picks under *Hosts*, so the profiles of this guide serve here too.

A profile that picks nothing under *Hosts* matches no device and exists only to be attached.

In such a reservation `{{ device }}` is empty, so a template that reads `{{ device.name }}` fails for it. `{{ mac }}` and `{{ hostname }}` always work.

## Translating a `dhcpd.conf`

A typical `dhcpd` setup defines option 125 as a string of bytes, and has a host declaration per switch:

```text
option firmware-vivso code 125 = string;

host sw-floor1 {
    hardware ethernet 00:00:5e:00:53:11;
    fixed-address 192.0.2.11;
    option host-name "sw-floor1";
    option firmware-vivso 00:00:7e:d9:12:01:10:2f:66:77:2f:65:73:32:34:2d:31:2e:32:2e:62:69:6e;
    filename "cfg/00-00-5E-00-53-11.cfg";
}
```

The bytes of the option read:

| Bytes | Meaning |
|---|---|
| `00:00:7e:d9` | The enterprise number, 32473 |
| `12` | The length of what follows, 18 bytes |
| `01` | The suboption code, 1 |
| `10` | The suboption's length, 16 bytes |
| `2f:66:77:2f:…:6e` | The value, `/fw/es24-1.2.bin` as text |

| `dhcpd` | NetBox |
|---|---|
| `hardware ethernet`, `fixed-address` and `option host-name` of each host | Nothing to enter: the reservation is derived from the device's address in IPAM |
| The enterprise number and the suboption code in the bytes | One vendor option space and one definition (steps 1 and 2) |
| Each distinct value in the bytes | One option data and one client class (steps 3 and 4), and a profile that picks its hosts (step 5) |
| `filename "cfg/<MAC>.cfg";` in every host | One template, `cfg/{{ mac.format() }}.cfg`, on the vendor's profile (step 5) |
| `next-server`, wherever it is set | *Next server* on the profile, or on the subnet when every client of the subnet uses it |

To find the firmware images you need, list the distinct option 125 values in the old file:

```bash
grep -o 'option firmware-vivso [0-9a-f:]*' dhcpd.conf | sort | uniq -c
```

## Things to know

- **A profile follows the hosts, not a server.** It applies on every DHCP server whose subnets hold reservations of its hosts. For an HA pair there is nothing to assign: both members render the same reservations.
- **A reservation's boot fields win.** Kea 3.0 and 3.2 send the next server and the boot file name of the reservation, where the subnet or a class of the client sets one too.
- **Weight decides between profiles.** Each boot field comes from the profile with the highest weight that sets it, and the classes of all matching profiles are combined, highest weight first. At the same weight the profiles go by name.
- **Option 125 is sent when the switch asks for it** in its parameter request list (option 55), as switches that read it do.
- **A reservation without a MAC address gets nothing**: it is left out of the configuration anyway.
- **An out-of-band address.** For a reservation on a device's out-of-band address, `{{ mac }}` is that interface's MAC address, and `{{ primary_mac }}` the one of the interface with the primary IPv4 address.
- **A template reads the host, not lists.** `{{ device.serial }}` and `{{ device.site.slug }}` work. `{{ device.interfaces }}` or `{{ device.tags }}` do not: the template then fails for every reservation.
- **What a profile picks cannot be deleted** while the profile picks it: a profile of device type and site that lost its site would match the device type at every site. Take it out of the profile first.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| The profile's page counts no devices | A host has to fit every field of *Hosts* that has a value. Open the linked device list and remove one field at a time. A profile that picks a manufacturer or a device type matches no virtual machine. |
| A switch matches, and its subnet's *Reservations* tab has no line for it | The profile adds to reservations and does not create them. The switch needs a primary IPv4 or out-of-band address in the subnet's prefix, and the subnet *Auto Reservations*; or give it a static reservation. |
| A reservation has no boot file name, and *Configuration problems* names the profile | The template failed for that reservation: it reads a variable the reservation does not have, such as `{{ device.name }}` on a static reservation, it goes through a list such as `{{ device.interfaces }}`, or the name has more than 127 bytes. The problem's text says which. |
| Saving the profile fails on the boot file name | The template has a syntax error, such as an unclosed `{{`. |
| The switch gets option 125 with nothing inside | *Always send* is not ticked on the option data (step 3). |
| The switch gets no option 125 | It does not ask for option 125 in its parameter request list. Check a capture of its request. |
| The switch gets the firmware of the wrong profile | Two profiles give a class with the same option. The one with the higher weight wins: raise the weight of the profile that should (see [Another firmware for a few hosts](#another-firmware-for-a-few-hosts)). |
