---
title: Class-conditional option delivery
description: Modelling DHCP options that should only reach specific device classes — and that may vary per subnet or per class within a subnet.
---

# Class-conditional option delivery

Many DHCP options are only meaningful to one kind of device — wireless access points fetching a controller FQDN, IP phones fetching a SIP server, PXE clients fetching a boot file, thin clients fetching a connection broker. The pattern in all these cases is the same:

1. Identify the device by **vendor-class-identifier** (DHCP option 60) or another classifier.
2. Deliver a **specific option** only to the matched clients.
3. Sometimes the *value* of that option depends on **where** the client lands — controller-per-site, TFTP-server-per-floor, broker-per-region.

This page describes the three patterns the plugin supports for this, when to use each, and how the ISC `dhcpd` option-space-per-vendor idiom for option 43 maps onto them.

!!! info "Terminology used in this guide"

    - **Vendor matcher class** — a `ClientClass` whose `test_expression` matches a specific vendor-class-identifier string (e.g. `option[60].text == 'Access Point ModelA'`). Carries no option data.
    - **Delivery class** — a `ClientClass` whose only job is to associate option data with a `member()`-test gate. Typically `only_in_additional_list=True` so it's not auto-evaluated for every packet.
    - **Umbrella class** — a `ClientClass` whose `test_expression` is a chain of `member()` calls over several vendor matcher classes. Useful for explicit gating via `Subnet.evaluate_additional_classes`.

!!! important "Subnet *selection* vs. class *evaluation* — two different things"

    Two `Subnet` fields look similar but do very different things:

    - **`Subnet.client_class`** (single FK) → Kea's `client-classes` on subnet, as a list of that one class. **Restricts subnet selection** — clients outside this class cannot get a lease from this subnet at all.
    - **`Subnet.evaluate_additional_classes`** (M2M) → Kea's `evaluate-additional-classes` on subnet. **Triggers class evaluation** for clients already being served by this subnet. The classes listed here are evaluated; their `option_data` is delivered only if their tests pass. It does **not** restrict who can get a lease.

    All option-gating in this guide uses `evaluate_additional_classes` (delivery gating). Use `client_class` only when you actually want to refuse leases to non-matching clients — e.g. a VLAN dedicated to wireless APs.

!!! important "Vendor suboptions (option 43) are attached to a client class"

    The three patterns below are described for options with **Standard** delivery. Option data with **Option 43** delivery has to sit on a client class: only there does the plugin write the option 43 container and its definition. Attached to a subnet, a pool or a server, the suboption is rendered without the option that carries it. See [Vendor suboptions through option 43](#vendor-suboptions-through-option-43) for how the patterns apply.

---

## When to use which pattern

```mermaid
flowchart TD
    q1{"Does the option value<br>vary across subnets?"}
    q2{"Within one subnet, do all matched<br>device classes share the same value?"}
    a["Pattern A<br>attach to the class"]
    b["Pattern B<br>attach to the subnet"]
    c["Pattern C<br>delivery classes"]

    q1 -- No --> a
    q1 -- Yes --> q2
    q2 -- Yes --> b
    q2 -- No --> c

    click a "#pattern-a-uniform-value-attach-to-the-class"
    click b "#pattern-b-per-subnet-value-attach-to-the-subnet"
    click c "#pattern-c-per-subnet-and-per-class-delivery-classes"
```

Each pattern box links to its section: [Pattern A](#pattern-a-uniform-value-attach-to-the-class), [Pattern B](#pattern-b-per-subnet-value-attach-to-the-subnet), [Pattern C](#pattern-c-per-subnet-and-per-class-delivery-classes).

---

## Pattern A — Uniform value: attach to the class

Use when the option's value is the same wherever the matching client class lands. Example: a fleet of thin clients that always fetch their broker from `https://broker.example.com/v1`, regardless of subnet.

### Model objects

- **1 `OptionDefinition`** for the option (`name`, `code`, `option_type`, `option_space`).
- **1 `ClientClass`** with the vendor-class-identifier test expression *and* the `OptionData` attached via the `option_data` M2M.

### Rendered Kea (illustrative)

```json
{
  "client-classes": [
    {
      "name": "ThinClient-VendorA",
      "test": "option[60].text == 'ThinClient-VendorA'",
      "option-data": [
        { "name": "broker-url", "data": "https://broker.example.com/v1" }
      ]
    }
  ]
}
```

!!! tip "Why this is the simplest pattern"
    The option-data lives on a single row and travels with the class. No per-subnet wiring, no gating logic, no `evaluate-additional-classes` plumbing. Reach for this first.

---

## Pattern B — Per-subnet value: attach to the subnet

Use when every matched device gets the same value *within* a subnet, but different subnets carry different values. Example: a wireless access-point fleet where each building's APs register to that building's controller FQDN, sent as an option of its own. When the controller travels as a suboption of option 43 instead, follow [Vendor suboptions through option 43](#vendor-suboptions-through-option-43).

### Model objects

- **1 `OptionDefinition`** for the option.
- **N `ClientClass` rows** for the individual vendor matchers (one per model / vendor string). No option data attached.
- **M `OptionData` rows**, one per distinct *value* across the estate (e.g. 6 unique controller FQDNs covering 100 subnets).
- For each subnet: attach the appropriate `OptionData` via the subnet's `option_data` M2M.

### Rendered Kea (illustrative)

```json
{
  "subnet4": [
    {
      "subnet": "10.0.71.0/25",
      "option-data": [
        { "name": "controller-host", "data": "controller-a.example.com" }
      ]
    },
    {
      "subnet": "10.0.72.0/25",
      "option-data": [
        { "name": "controller-host", "data": "controller-b.example.com" }
      ]
    }
  ]
}
```

### What about gating to AP-only clients?

The option is now on the subnet, so technically it's offered to every client in the subnet — but Kea only puts an option on the wire if the client requested it in the parameter-request-list (PRL) **or** the option-data carries `always-send=true`.

For typical class-specific options (option 66/67 for PXE, option 150 for VoIP TFTP servers), the targeted devices request the option and other devices do not. PRL filtering achieves the gating without further configuration.

!!! warning "When PRL filtering is not enough"

    If your option might be requested by clients that *shouldn't* receive it (a misbehaving phone asking for option 66, a sloppy PXE stack…), you can gate **option delivery** without restricting subnet access:

    1. Create an **umbrella class** with `only_in_additional_list=True` and a test chaining `member('VendorA') or member('VendorB') or …`.
    2. Move the `OptionData` from the subnet onto that umbrella class (`ClientClass.option_data` M2M).
    3. List the umbrella class in the subnet's `evaluate_additional_classes`.

    Now every client in the subnet still gets a lease normally, but Kea evaluates the umbrella class for each lease and only emits the option-data when the `member()` test passes.

    This is **purely an option-delivery gate**, not a subnet-membership gate. The subnet's `client_class` FK is what restricts which clients can lease from the subnet at all — don't confuse the two.

    For per-class value variation, skip the umbrella entirely and use [Pattern C](#pattern-c-per-subnet-and-per-class-delivery-classes).

---

## Pattern C — Per-subnet *and* per-class: delivery classes

Use when clients in the same subnet need *different* values for the same option depending on which class matched. Example: a mixed-vendor wireless deployment where Vendor A APs register to one controller and Vendor B APs register to another, but both share the building's subnet.

### Why the simpler patterns don't fit

- Pattern A puts the value on the class globally — can't differ per subnet.
- Pattern B puts one value on the subnet — can't differ per class within the same subnet.
- Kea pools cannot overlap address ranges, so creating two pools just to attach different option-data to the same address space doesn't work.

The Kea-native answer is per-entry **`client-classes` qualifier** inside the subnet's `option-data` array. Today's plugin doesn't carry that qualifier on the `Subnet.option_data` M2M, so we express the same semantics via *delivery classes*.

### Model objects

- **1 `OptionDefinition`** for the option.
- **N vendor matcher `ClientClass` rows** (test expression only, no option data).
- **K `OptionData` rows**, one per distinct value.
- For each unique `(subnet, value)` pair that needs gating, **one delivery class**:
    - `test`: `member('VendorClassA') or member('VendorClassB') or …` — list the vendor matchers that should receive this value in this subnet
    - `option_data` M2M: the `OptionData` for that value
    - `only_in_additional_list = True`
- For each subnet: list the relevant delivery classes in `evaluate_additional_classes`.

### Example

Subnet `10.0.71.0/25` houses APs from two vendors. Vendor A devices should get `controller-x.example.com`; Vendor B devices should get `controller-y.example.com`.

| Object | Test | Attached `OptionData` |
|---|---|---|
| `VendorA-AP` (matcher) | `option[60].text == 'Access Point ModelA'` | — |
| `VendorB-AP` (matcher) | `option[60].text == 'Access Point ModelB'` | — |
| `delivery-subnet71-cx` (delivery, `only_in_additional_list=True`) | `member('VendorA-AP')` | `controller-host = controller-x.example.com` |
| `delivery-subnet71-cy` (delivery, `only_in_additional_list=True`) | `member('VendorB-AP')` | `controller-host = controller-y.example.com` |

Subnet `10.0.71.0/25`'s `evaluate_additional_classes` lists both `delivery-subnet71-cx` and `delivery-subnet71-cy`.

### Evaluation flow

1. Client lands in the subnet.
2. The matching vendor class fires automatically (e.g. `VendorA-AP`).
3. Subnet-level `evaluate_additional_classes` triggers evaluation of `delivery-subnet71-cx` and `delivery-subnet71-cy`.
4. The `member()` test in each delivery class checks against the vendor classes the client already belongs to. Only the relevant one fires.
5. That delivery class's `option_data` is included in the response.

### Rendered Kea (illustrative)

```json
{
  "client-classes": [
    { "name": "VendorA-AP", "test": "option[60].text == 'Access Point ModelA'" },
    { "name": "VendorB-AP", "test": "option[60].text == 'Access Point ModelB'" },
    {
      "name": "delivery-subnet71-cx",
      "test": "member('VendorA-AP')",
      "only-in-additional-list": true,
      "option-data": [{ "name": "controller-host", "data": "controller-x.example.com" }]
    },
    {
      "name": "delivery-subnet71-cy",
      "test": "member('VendorB-AP')",
      "only-in-additional-list": true,
      "option-data": [{ "name": "controller-host", "data": "controller-y.example.com" }]
    }
  ],
  "subnet4": [
    {
      "subnet": "10.0.71.0/25",
      "evaluate-additional-classes": ["delivery-subnet71-cx", "delivery-subnet71-cy"],
      "pools": [{ "pool": "10.0.71.3 - 10.0.71.118" }]
    }
  ]
}
```

!!! warning "Class order and `member()`"

    Kea requires a class to be defined before any class whose test refers to it through `member()`. The plugin does not sort the generated `client-classes` list by these dependencies, so a delivery class can be written ahead of its matcher. Check the order in the generated configuration when a test uses `member()`. A delivery class that tests option 60 itself has no such dependency.

!!! note "Collapsing same-value lines within a subnet"

    If several vendor classes share the *same* value in the same subnet, OR-chain their `member()` calls into a single delivery class rather than creating one per vendor. For example, if Vendor A, Vendor C and Vendor D APs all use controller X in subnet 71, a single delivery class with test `member('VendorA-AP') or member('VendorC-AP') or member('VendorD-AP')` suffices.

---

## Vendor suboptions through option 43

Option 43 (vendor-encapsulated options) usually does not carry a bare value. It carries a list of **suboptions**, each with its own code and length, and the device reads the ones it knows. In the plugin that is a `VendorOptionSpace` holding the suboption definitions, and option data whose delivery is **Option 43**.

### What the ISC `dhcpd` idiom sends

If you're migrating from ISC `dhcpd`, you'll commonly see this shape:

```text
option space VendorA;
option VendorA.foo code 43 = string;

option space VendorB;
option VendorB.foo code 43 = string;

class "VendorA-Device" {
    match if option vendor-class-identifier = "VendorA";
    vendor-option-space VendorA;
}
class "VendorB-Device" {
    match if option vendor-class-identifier = "VendorB";
    vendor-option-space VendorB;
}

subnet 10.0.71.0/25 {
    option VendorA.foo "value-X";
    option VendorB.foo "value-Y";
    ...
}
```

`vendor-option-space` tells `dhcpd` to build option 43 from the options of that space, so each `option <Vendor>.foo "value"` line reaches the client as **one suboption inside option 43**. For `option VendorA.foo "value-X"` a packet capture of the reply shows:

```text
2b 09 2b 07 76 61 6c 75 65 2d 58
│  │  │  │  └─ "value-X"
│  │  │  └──── suboption length 7
│  │  └─────── suboption code 43
│  └────────── option length 9
└───────────── option code 43
```

The suboption code is the `code 43` of the `option VendorA.foo code 43 = string` line; it only happens to equal the code of the option around it. A plain option 43 holding just the string puts different bytes on the wire, so translate the idiom as a suboption.

!!! tip "Capture before you migrate"
    Capture a reply from the old server for one device of each kind. The suboption code and length sit in front of the value, and they are what the new definition has to reproduce.

### What to carry over

- **The suboption** — one `OptionDefinition` with the suboption's code and type, in a `VendorOptionSpace`.
- **Not one space per vendor, when the suboptions are identical** — `dhcpd` needs a space per class because `vendor-option-space` is how a class picks its options. When several vendors use the same suboption code and type, one shared space and one definition serve all of them.
- **Separate spaces when the layouts differ** — each client class carries its own option 43 definition (`option-def` inside the class), so classes for different vendors can sit on one server, each encapsulating its own space. A client class can deliver one vendor option space through option 43.
- **The option data goes on a client class** — not on the subnet, where `dhcpd` has it. The plugin writes the option 43 container only for a class.

### Uniform value

When every matched device gets the same value, attach the option data to the vendor matcher class, as in [Pattern A](#pattern-a-uniform-value-attach-to-the-class).

### Per-subnet value

`dhcpd` sets the value in the subnet block. Here the value sits on a **delivery class**, one per distinct value, and each subnet lists the class that carries its value.

- **1 `VendorOptionSpace`** — e.g. `wlan-ap`.
- **1 `OptionDefinition`** in that space — e.g. `controller-host`, code 43, type `string`.
- **K `OptionData` rows** with Option 43 delivery, one per distinct value.
- **K delivery classes**, one per value:
    - `test`: matches the devices by option 60
    - `option_data` M2M: the `OptionData` for that value
    - `only_in_additional_list = True`
    - `servers` M2M: the server of the subnets that list it, since a subnet can only use its server's classes
- For each subnet: list the class for its value in `evaluate_additional_classes`.

The number of classes follows the number of values, not the number of subnets: a hundred subnets sharing six controllers need six classes.

!!! tip "Step by step"
    [Wireless controller per subnet](wireless-controller-per-subnet.md) walks through this setup in the NetBox UI, with a `dhcpd.conf` translation.

### Rendered Kea (illustrative)

```json
{
  "option-def": [
    { "name": "controller-host", "code": 43, "type": "string", "space": "wlan-ap" }
  ],
  "client-classes": [
    {
      "name": "controller-a",
      "test": "substring(option[60].hex,0,13) == 'Access Point '",
      "only-in-additional-list": true,
      "option-def": [
        { "name": "vendor-encapsulated-options", "code": 43, "type": "empty", "encapsulate": "wlan-ap" }
      ],
      "option-data": [
        { "name": "vendor-encapsulated-options", "code": 43 },
        { "name": "controller-host", "space": "wlan-ap", "code": 43, "data": "controller-a.example.com" }
      ]
    },
    {
      "name": "controller-b",
      "test": "substring(option[60].hex,0,13) == 'Access Point '",
      "only-in-additional-list": true,
      "option-def": [
        { "name": "vendor-encapsulated-options", "code": 43, "type": "empty", "encapsulate": "wlan-ap" }
      ],
      "option-data": [
        { "name": "vendor-encapsulated-options", "code": 43 },
        { "name": "controller-host", "space": "wlan-ap", "code": 43, "data": "controller-b.example.com" }
      ]
    }
  ],
  "subnet4": [
    { "subnet": "10.0.71.0/25", "evaluate-additional-classes": ["controller-a"] },
    { "subnet": "10.0.72.0/25", "evaluate-additional-classes": ["controller-b"] }
  ]
}
```

Both classes have the same test. They do not collide, because Kea evaluates an `only-in-additional-list` class only where a subnet or pool lists it.

!!! note "Different values for different vendors in one subnet"
    Give each delivery class a narrower test and list both in the subnet, as in [Pattern C](#pattern-c-per-subnet-and-per-class-delivery-classes). With separate vendor spaces, each class encapsulates its own.

!!! note "Kea's built-in space"
    A class whose option data use Kea's built-in `vendor-encapsulated-options-space` gets no option 43 definition of its own; Kea's covers it.

---

## Decision matrix (quick reference)

The matrix is for options with Standard delivery. Option data with Option 43 delivery always sits on a client class: the matcher class when the value is uniform, a delivery class per value otherwise — see [Vendor suboptions through option 43](#vendor-suboptions-through-option-43).

```text
                  ┌─────────────────────────────────────────────┐
                  │ Does the option value vary across subnets?  │
                  └────────────────────┬────────────────────────┘
                                       │
                ┌──────────────────────┴───────────────────────┐
                │ no                                           │ yes
                ▼                                              ▼
   ╔══════════════════════════╗     ┌──────────────────────────────────────────┐
   ║ Pattern A                ║     │ Within a subnet, do all matched classes  │
   ║ Attach OptionData to     ║     │ share the same value?                    │
   ║ the ClientClass.         ║     └────────────────┬─────────────────────────┘
   ╚══════════════════════════╝                      │
                                  ┌──────────────────┴──────────────────┐
                                  │ yes                                 │ no
                                  ▼                                     ▼
                  ╔══════════════════════════╗     ╔══════════════════════════╗
                  ║ Pattern B                ║     ║ Pattern C                ║
                  ║ Attach OptionData to     ║     ║ Use delivery classes     ║
                  ║ the Subnet. PRL          ║     ║ (one per (subnet, value) ║
                  ║ filtering or umbrella    ║     ║ pair). Reference from    ║
                  ║ class for gating.        ║     ║ evaluate_additional_-    ║
                  ║                          ║     ║ classes on the subnet.   ║
                  ╚══════════════════════════╝     ╚══════════════════════════╝
```

---

## Future direction

The Pattern C "delivery classes" exist only because the current data model can't carry a *per-attachment* class qualifier on the `Subnet.option_data` (or `ClientClass.option_data`) M2M.

A future enhancement under consideration is a through-model:

```python
class SubnetOptionData(NetBoxModel):
    subnet         = ForeignKey(Subnet, on_delete=CASCADE)
    option_data    = ForeignKey(OptionData, on_delete=PROTECT)
    only_for_class = ForeignKey(ClientClass, null=True, blank=True)
```

At render time, `only_for_class` would translate directly into a `client-classes` qualifier on the corresponding option-data entry in the subnet's `option-data` array — the Kea-native expression of Pattern C. The bookkeeping delivery classes would disappear; the data model would carry the gating semantics directly.

Until then, Pattern C is the recommended approach. There is a trade-off worth flagging both ways:

- **Pattern C as it stands** keeps the data model lean: only the existing `ClientClass`, `OptionData`, and `Subnet` tables are involved. No new table to maintain, no migration to land, no extra serializer / form / view scaffolding to keep in sync. The cost is paid in *content* — some extra `ClientClass` rows whose only purpose is to carry a `(member()-test, option-data)` pair.
- **The `SubnetOptionData` through-model** would push the cost the other way: cleaner content (no bookkeeping classes, the gating qualifier lives on the M2M edge), but a new persistent table to model, migrate, version, and expose through forms / serializers / filters. That overhead is worth it once class-scoped option attachment becomes a routine pattern across many domains; it is hard to justify for a single niche use case.

In short, Pattern C avoids a schema change by accepting a bit of content noise — the right trade-off while class-scoped option attachment is rare. The output is functionally identical to what the through-model would emit, so a future migration that introduces `SubnetOptionData` can rewrite the existing delivery-class rows into through-model edges without affecting the rendered Kea config.
