"""The one interface every eviction policy implements.

A policy only tracks *keys*. It answers one question per request: was this key
in the cache (hit) or not (miss)? On a miss the key is admitted, and if the
cache is full some other key is evicted first. Values, TTLs and locking live
one level up in :mod:`cachesim.cache`, so the same policy object can be used
by the simulator and by a real in-process cache.
"""

from __future__ import annotations

from collections.abc import Callable, Hashable, Iterator

from cachesim.errors import UsageError


class Policy:
    """Base class. Subclasses implement ``access``, ``remove``, ``keys``, ``__len__``."""

    #: short name used on the command line
    name = ""
    #: one-line citation shown by ``cachesim policies``
    citation = ""

    def __init__(self, capacity: int) -> None:
        if isinstance(capacity, bool) or not isinstance(capacity, int) or capacity < 1:
            raise UsageError(f"cache capacity must be a whole number >= 1, got {capacity!r}")
        self.capacity = capacity
        #: called with the key each time a *resident* key is evicted
        self.on_evict: Callable[[Hashable], None] | None = None

    def access(self, key: Hashable) -> bool:
        """Record one request. Return True on a hit, False on a miss.

        After this call the key is resident (every policy here admits on miss).
        """
        raise NotImplementedError

    def remove(self, key: Hashable) -> bool:
        """Drop a resident key (explicit delete or TTL expiry). True if it was there."""
        raise NotImplementedError

    def keys(self) -> Iterator[Hashable]:
        """Iterate over the resident keys (ghost entries are not included)."""
        raise NotImplementedError

    def __len__(self) -> int:
        raise NotImplementedError

    def __contains__(self, key: Hashable) -> bool:
        raise NotImplementedError

    def _evicted(self, key: Hashable) -> None:
        cb = self.on_evict
        if cb is not None:
            cb(key)
