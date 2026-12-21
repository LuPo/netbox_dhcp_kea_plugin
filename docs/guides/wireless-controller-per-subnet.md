---
title: Wireless controller per subnet (option 43)
description: Step by step — send wireless access points their controller through option 43, with a different controller on different subnets.
---

# Wireless controller per subnet (option 43)

Wireless access points often learn which WLAN controller to join from DHCP: a suboption inside option 43 carries the controller's name or address. On a campus, each AP subnet usually points at one controller, and different subnets point at different controllers.

This guide sets that up step by step, in the order you create the objects in NetBox. It also shows how the usual ISC `dhcpd` configuration translates. For the reasoning behind the model, see [Class-conditional option delivery](class-conditional-option-delivery.md#vendor-suboptions-through-option-43).

## What you build

| Object | How many | Example | Job |
|---|---|---|---|
| Vendor option space | 1 | `wlan-ap` | Holds the suboption definition. |
| Option definition | 1 | `wlan-controller`, code 43, `string` | The suboption the APs read. |
| Option data | 1 per controller | `wlan-controller-a` = `wlc-a.example.com` | A controller name, sent through option 43. |
| Client class | 1 per controller | `wlc-a` | Matches APs and carries one controller's option data. |
| Subnet setting | 1 per AP subnet | *Evaluate additional classes* = `wlc-a` | Picks the controller for that subnet. |

The number of classes follows the number of **controllers**, not the number of subnets or AP models. A hundred AP subnets spread over five controllers need five classes.

```mermaid
flowchart LR
    ap["AP on subnet 192.0.2.0/26<br>option 60 = 'Access Point ModelA'"]
    subnet["Subnet 192.0.2.0/26<br>evaluate additional classes: wlc-a"]
    class["Client class wlc-a<br>test: vendor class starts with 'Access Point '<br>option data: wlan-controller-a"]
    reply["Reply: option 43<br>suboption 43 = wlc-a.example.com"]
    ap --> subnet --> class --> reply
```

## Before you start

You need two facts about your APs. Both are in the old `dhcpd.conf`, and a packet capture confirms them.

- **The vendor class identifier** (option 60) the APs send, from the `match if option vendor-class-identifier = "..."` lines. This guide assumes every model sends a string starting with `Access Point `, such as `Access Point ModelA`.
- **The suboption code and type**, from the `option <Space>.<name> code <N> = <type>;` lines. This guide uses code 43, type `string`.

!!! tip "Capture a reply first"
    Capture one reply from the old server for an AP. Option 43 shows the suboption code and length in front of the controller name, as explained in [What the ISC `dhcpd` idiom sends](class-conditional-option-delivery.md#what-the-isc-dhcpd-idiom-sends). The new configuration has to put the same bytes on the wire.

## Step 1 — the vendor option space

*DHCP KEA → Vendor Option Spaces → Add*

| Field | Value |
|---|---|
| Name | `wlan-ap` |
| Enterprise ID | leave empty; it is only needed for option 125 (VIVSO) |
| Manufacturer | optional |

One space serves every AP model whose suboption has the same code and type. `dhcpd` needed a space per model only because `vendor-option-space` was how its classes picked their options.

## Step 2 — the suboption definition

*DHCP KEA → Option Definitions → Add*

| Field | Value |
|---|---|
| Name | `wlan-controller` |
| Code | `43`, the suboption code from your capture |
| Option type | `string` |
| Vendor option space | `wlan-ap` |

## Step 3 — one option data per controller

*DHCP KEA → Option Data → Add*, once for each controller:

| Field | Controller A | Controller B |
|---|---|---|
| Distinctive name | `wlan-controller-a` | `wlan-controller-b` |
| Vendor option space | `wlan-ap` | `wlan-ap` |
| Definition | `wlan-controller` | `wlan-controller` |
| Delivery type | Option 43 (Vendor-Encapsulated-Options) | Option 43 (Vendor-Encapsulated-Options) |
| Data | `wlc-a.example.com` | `wlc-b.example.com` |

## Step 4 — one client class per controller

*DHCP KEA → Client Classes → Add*, once for each controller:

| Section | Field | Value for controller A |
|---|---|---|
| Client Class | Name | `wlc-a` |
| Client Class | Test expression | `substring(option[60].hex,0,13) == 'Access Point '` |
| Assignments | Servers | the DHCP server whose subnets will use the class |
| Assignments | Option data | `wlan-controller-a` |
| Evaluation | Only in additional list | ticked |

All controller classes get the **same test**. What tells them apart is the subnets that list them.

- **Only in additional list** is what keeps the classes apart. Without it, Kea checks every class for every client on every subnet, and an AP would match all of them. With it, Kea checks a class only on the subnets that list it. So the plugin refuses to switch it off while a subnet or pool lists the class.
- **Servers** has to include the subnet's server. A subnet can only use the classes of its own server: the subnet form offers only those, and the form, CSV import and REST API refuse any other. For an HA pair, choose the primary; picking another member assigns the primary, which both members take their configuration from. When AP subnets sit on several servers, assign the class to each of them.
- **The test** `substring(option[60].hex,0,13) == 'Access Point '` matches every vendor class identifier that starts with `Access Point ` (13 characters, the space included).

## Step 5 — pick the controller on each AP subnet

*DHCP KEA → Subnets → edit the subnet → Client Classes*

| Field | Value |
|---|---|
| Evaluate additional classes | the class of this subnet's controller, e.g. `wlc-a` |
| Client class | leave empty |

List **one** controller class per subnet. To move a subnet to another controller, replace its class here.

!!! warning "Client class is something else"
    *Client class* on a subnet restricts who may get a lease there at all: set to `wlc-a`, only APs would get an address. The controller is picked with *Evaluate additional classes*, which leaves every client's lease alone.

## Step 6 — check the result

Open *DHCP KEA → DHCP Servers →* your server *→ KEA Configuration*. The classes and the subnets look like this:

```json
{
  "option-def": [
    { "name": "wlan-controller", "code": 43, "type": "string", "space": "wlan-ap" }
  ],
  "client-classes": [
    {
      "name": "wlc-a",
      "test": "substring(option[60].hex,0,13) == 'Access Point '",
      "only-in-additional-list": true,
      "option-def": [
        { "name": "vendor-encapsulated-options", "code": 43, "type": "empty", "encapsulate": "wlan-ap" }
      ],
      "option-data": [
        { "name": "vendor-encapsulated-options", "code": 43 },
        { "name": "wlan-controller", "space": "wlan-ap", "code": 43, "data": "wlc-a.example.com" }
      ]
    },
    {
      "name": "wlc-b",
      "test": "substring(option[60].hex,0,13) == 'Access Point '",
      "only-in-additional-list": true,
      "option-def": [
        { "name": "vendor-encapsulated-options", "code": 43, "type": "empty", "encapsulate": "wlan-ap" }
      ],
      "option-data": [
        { "name": "vendor-encapsulated-options", "code": 43 },
        { "name": "wlan-controller", "space": "wlan-ap", "code": 43, "data": "wlc-b.example.com" }
      ]
    }
  ],
  "subnet4": [
    { "subnet": "192.0.2.0/26", "evaluate-additional-classes": ["wlc-a"] },
    { "subnet": "192.0.2.64/26", "evaluate-additional-classes": ["wlc-b"] }
  ]
}
```

- The global `option-def` defines the suboption.
- Each class carries its own definition of option 43 (`option-def` inside the class), which tells Kea to build option 43 from the `wlan-ap` space for the clients in that class. Classes of other vendors can carry their own.
- Each class's `option-data` holds the option 43 container and its controller's name.
- Each subnet lists its controller's class.

Then validate the configuration with `kea-dhcp4 -t <file>` on the Kea host, and capture a reply to an AP. Option 43 should read `2b <length> 2b <length>` followed by the controller name, as from the old server.

## Translating a `dhcpd.conf`

A typical `dhcpd` setup has one option space and one class per AP model, and sets the controller per model in each subnet:

```text
option space ModelA;
option ModelA.wlan-controller code 43 = string;
class "ModelA" {
    match if (option vendor-class-identifier = "Access Point ModelA");
    vendor-option-space ModelA;
}

option space ModelB;
option ModelB.wlan-controller code 43 = string;
class "ModelB" {
    match if (option vendor-class-identifier = "Access Point ModelB");
    vendor-option-space ModelB;
}

subnet 192.0.2.0 netmask 255.255.255.192 {
    option ModelA.wlan-controller "wlc-a.example.com";
    option ModelB.wlan-controller "wlc-a.example.com";
}

subnet 192.0.2.64 netmask 255.255.255.192 {
    option ModelA.wlan-controller "wlc-b.example.com";
    option ModelB.wlan-controller "wlc-b.example.com";
}
```

| `dhcpd` | NetBox |
|---|---|
| `option space ModelA;` and `option ModelA.wlan-controller code 43 = string;`, once per model | One vendor option space `wlan-ap` and one definition `wlan-controller`, shared by every model with the same code and type (steps 1 and 2) |
| `class "ModelA" { match if ...; vendor-option-space ModelA; }`, once per model | No class per model: the controller classes' test matches all models (step 4) |
| Each distinct controller name in the `option ...wlan-controller "..."` lines | One option data and one client class (steps 3 and 4) |
| The `option ...wlan-controller "wlc-a.example.com";` lines in a subnet | The subnet lists `wlc-a` in *Evaluate additional classes* (step 5) |

To find the classes you need, list the distinct controller names in the old file:

```bash
grep -o 'wlan-controller "[^"]*"' dhcpd.conf | sort | uniq -c
```

Each line of the output is one option data and one client class.

## Things to know

- **One controller class per subnet.** All controller classes have the same test, so an AP on a subnet that lists two matches both. Kea puts option 43 in the reply only once, so the AP still learns a single controller.
- **Every AP model on the subnet gets the controller.** `dhcpd` gave it only to the models with a line in that subnet. If a model must not get it, narrow the test, e.g. `option[60].text == 'Access Point ModelA' or option[60].text == 'Access Point ModelB'`.
- **Different controllers for different models on one subnet** need one class per model and controller, each with a test for its model, and the subnet lists both. See [Pattern C](class-conditional-option-delivery.md#pattern-c-per-subnet-and-per-class-delivery-classes).
- **Option 43 is sent when the AP asks for it** in its parameter request list (option 55), as APs that use it do. For one that does not ask, tick *Always send* on the option data.
- **HA pairs.** Assign the classes and the subnets to the primary; the standby is configured from it, and both render the same classes and subnets.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| The class is missing from *Evaluate additional classes* | The list shows only classes assigned to the subnet's server with *Only in additional list* ticked. Add the server to the class's *Servers*, and check the tick. |
| Saving the subnet fails with "Client class '…' is not assigned to DHCP server '…'" | Same cause: assign the class to that server (for an HA pair, the primary), then save again. |
| The client class form refuses option data with Option 43 delivery from a second vendor option space | A class carries option 43 from one vendor option space only. Put the other vendor's option 43 on a class of its own. |
| APs get no option 43 | Check that the vendor class identifier the AP sends starts with `Access Point `, that the subnet lists a controller class, and that the AP requests option 43 (or *Always send* is ticked). |
| APs get the wrong controller | The subnet lists more than one controller class; keep only one. |
