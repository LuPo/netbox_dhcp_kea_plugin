"""What makes Kea refuse a server's configuration, or run it otherwise than set.

Found while the configuration renders, and by the checks the server's page shows.
"""

import dataclasses
import re

import netaddr

# Kea refuses the configuration
ERROR = "error"
# Kea runs it, but something does not work as set
WARNING = "warning"


@dataclasses.dataclass(frozen=True)
class ConfigProblem:
    severity: str
    message: str
    obj: object = None

    def as_dict(self):
        """The problem as the REST API gives it."""
        obj = None
        if self.obj is not None:
            meta = self.obj._meta
            obj = {"object_type": f"{meta.app_label}.{meta.model_name}", "id": self.obj.pk, "display": str(self.obj)}
        return {"severity": self.severity, "message": self.message, "object": obj}


def mac_key(hw_address):
    """A MAC address as Kea compares them: its hex digits, whatever the case and separators."""
    return re.sub(r"[^0-9a-f]", "", hw_address.lower())


def describe(entry):
    """A reservation as a problem names it: its host and address."""
    kea, metadata = entry
    name = metadata.get("host_id") or kea.get("hostname") or "A reservation"
    return f"{name} ({kea['ip-address']})"


def one_per_mac(entries):
    """One reservation for each MAC address: Kea refuses a MAC address twice in a list of reservations.

    ``entries`` are ``(kea_reservation, metadata)`` pairs, each with an ``ip-address``
    and a ``hw-address``. A static reservation wins over a device's, and otherwise the
    lowest address. Returns the kept entries in their order, and ``(entry, kept entry)``
    for each left out.
    """

    def rank(entry):
        return (entry[1].get("static_reservation") is None, int(netaddr.IPAddress(entry[0]["ip-address"])))

    best = {}
    for entry in entries:
        key = mac_key(entry[0]["hw-address"])
        if key not in best or rank(entry) < rank(best[key]):
            best[key] = entry
    kept = []
    left_out = []
    for entry in entries:
        winner = best[mac_key(entry[0]["hw-address"])]
        if entry is winner:
            kept.append(entry)
        else:
            left_out.append((entry, winner))
    return kept, left_out


def duplicate_mac_problem(entry, winner, where, obj):
    return ConfigProblem(
        WARNING,
        f"{describe(entry)} has the MAC address {entry[0]['hw-address']} of {describe(winner)}, and Kea refuses "
        f"one MAC address twice in {where}. It is left out, so it gets no reservation.",
        obj,
    )
