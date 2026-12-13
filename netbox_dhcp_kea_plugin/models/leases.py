"""Lease lifetimes, the address allocator and adaptive lease times, shared by servers and subnets."""

from decimal import Decimal

from django.core.validators import MaxValueValidator, MinValueValidator

ALLOCATOR_CHOICES = (
    ("iterative", "Iterative"),
    ("random", "Random"),
    ("flq", "Free lease queue (flq)"),
)
# Kea's allocator when the configuration names none
KEA_DEFAULT_ALLOCATOR = "iterative"
# Adaptive lease times need the free lease queue allocator
ADAPTIVE_ALLOCATOR = "flq"
# The first Kea that takes adaptive-lease-time-threshold
ADAPTIVE_LEASE_KEA_VERSION = (3, 1, 1)

# Kea takes a value above 0 up to 1
THRESHOLD_VALIDATORS = [
    MinValueValidator(Decimal("0.01"), "Enter a value above 0, such as 0.8."),
    MaxValueValidator(Decimal("1"), "Enter a value up to 1."),
]


def lifetime_problems(min_lifetime, valid, max_lifetime, where=""):
    """Kea refuses a configuration unless min-valid-lifetime ≤ valid-lifetime ≤ max-valid-lifetime.

    min_lifetime is the one in effect, which a subnet inherits from its server.
    where names the scope it came from, e.g. " (the server's)".
    """
    errors = {}
    if valid is not None and max_lifetime is not None and valid > max_lifetime:
        errors["valid_lifetime"] = f"Valid lifetime ({valid}) cannot be greater than max lifetime ({max_lifetime})."
    if min_lifetime is not None and valid is not None and min_lifetime > valid:
        errors["min_valid_lifetime"] = (
            f"Min valid lifetime{where} ({min_lifetime}) cannot be greater than the valid lifetime ({valid})."
        )
    return errors


def threshold_problem(threshold, allocator, kea_version):
    """Why Kea would refuse or ignore an adaptive lease time threshold, or None.

    Returns (cause, message), the cause being "kea_version" or "allocator".
    allocator is the one in effect, blank for Kea's default. Kea before 3.1.1
    refuses the threshold; later Kea takes it with any allocator but acts on it
    only with flq, without a warning.
    """
    if threshold is None:
        return None
    if not adaptive_lease_supported(kea_version):
        return "kea_version", f"Adaptive lease times need Kea 3.1.1 or later; Kea {kea_version} refuses the threshold."
    allocator = allocator or KEA_DEFAULT_ALLOCATOR
    if allocator != ADAPTIVE_ALLOCATOR:
        return "allocator", (
            f"Adaptive lease times work only with the free lease queue allocator (flq); the allocator in "
            f"effect is {allocator}, with which Kea ignores the threshold."
        )
    return None


def adaptive_lease_supported(kea_version):
    """Whether this Kea version takes adaptive-lease-time-threshold."""
    from .servers import kea_version_tuple

    return kea_version_tuple(kea_version) >= ADAPTIVE_LEASE_KEA_VERSION


def render_lease_keys(result, min_lifetime, allocator, threshold, kea_version):
    """Add the keys that are set: Kea's defaults apply where they are blank.

    The threshold is left out for a Kea before 3.1.1, which refuses it and does
    not start. Saving refuses that combination; this covers a version that changed
    under a saved threshold, such as the default_kea_version setting lowered.
    """
    if min_lifetime is not None:
        result["min-valid-lifetime"] = min_lifetime
    if allocator:
        result["allocator"] = allocator
    if threshold is not None and adaptive_lease_supported(kea_version):
        result["adaptive-lease-time-threshold"] = float(threshold)
