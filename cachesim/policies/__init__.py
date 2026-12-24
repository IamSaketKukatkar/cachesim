"""Registry of the eviction policies."""

from __future__ import annotations

from cachesim.errors import UsageError
from cachesim.policies.arc import ARC
from cachesim.policies.base import Policy
from cachesim.policies.belady import Belady, compute_next_use
from cachesim.policies.classic import FIFO, LFU, LRU, Clock
from cachesim.policies.lirs import LIRS
from cachesim.policies.s3fifo import S3FIFO
from cachesim.policies.sieve import Sieve
from cachesim.policies.tinylfu import WTinyLFU
from cachesim.policies.twoq import TwoQ

#: name -> class, in the order used for tables and chart colours
POLICIES: dict[str, type[Policy]] = {
    cls.name: cls
    for cls in (FIFO, LRU, Clock, LFU, TwoQ, ARC, LIRS, Sieve, S3FIFO, WTinyLFU, Belady)
}
POLICY_NAMES: tuple[str, ...] = tuple(POLICIES)
#: policies that work without knowing the future (usable in a real cache)
ONLINE_POLICY_NAMES: tuple[str, ...] = tuple(n for n in POLICIES if n != "opt")

_ALIASES = {
    "belady": "opt",
    "min": "opt",
    "s3-fifo": "s3fifo",
    "w-tinylfu": "wtinylfu",
    "tinylfu": "wtinylfu",
    "twoq": "2q",
    "second-chance": "clock",
}


def canonical_name(name: str) -> str:
    """Map a user-typed policy name (any case, common aliases) to its registry name."""
    key = name.strip().lower()
    key = _ALIASES.get(key, key)
    if key not in POLICIES:
        raise UsageError(f"unknown policy {name!r}; choose from: {', '.join(POLICY_NAMES)}")
    return key


def make_policy(name: str, capacity: int, **kwargs) -> Policy:
    """Create a policy by name. ``opt`` also needs ``next_use=...``."""
    return POLICIES[canonical_name(name)](capacity, **kwargs)


__all__ = [
    "ARC",
    "FIFO",
    "LFU",
    "LIRS",
    "LRU",
    "ONLINE_POLICY_NAMES",
    "POLICIES",
    "POLICY_NAMES",
    "S3FIFO",
    "Belady",
    "Clock",
    "Policy",
    "Sieve",
    "TwoQ",
    "WTinyLFU",
    "canonical_name",
    "compute_next_use",
    "make_policy",
]
