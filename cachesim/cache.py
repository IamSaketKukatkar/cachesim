"""A real in-process cache built on any of the eviction policies.

The policies in :mod:`cachesim.policies` only decide *which key leaves*.
This module adds what a program needs around that: values, an optional
time-to-live, counters, and a lock.

    >>> from cachesim import Cache
    >>> cache = Cache(2, policy="sieve")
    >>> cache.put("a", 1); cache.put("b", 2); cache.put("c", 3)
    >>> len(cache)
    2
"""

from __future__ import annotations

import math
import threading
import time
from collections.abc import Callable, Hashable
from typing import Any

from cachesim.errors import UsageError
from cachesim.policies import canonical_name, make_policy

_MISSING = object()


class Cache:
    """A bounded key-value cache. Not thread-safe; see :class:`ThreadSafeCache`.

    ``capacity`` is a number of entries. ``policy`` is any online policy name
    (``lru``, ``arc``, ``sieve``, ``s3fifo``, ``wtinylfu``, ...). ``ttl`` is
    an optional default lifetime in seconds; expired entries are removed
    lazily, when they are next looked up, or all at once by
    :meth:`purge_expired`. ``timer`` can be replaced in tests.
    """

    def __init__(
        self,
        capacity: int,
        policy: str = "lru",
        ttl: float | None = None,
        timer: Callable[[], float] = time.monotonic,
        on_evict: Callable[[Hashable, Any], None] | None = None,
    ) -> None:
        name = canonical_name(policy)
        if name == "opt":
            raise UsageError("the opt policy needs the future, so it cannot back a real cache")
        self._default_ttl = self._check_ttl(ttl)
        self._policy = make_policy(name, capacity)
        self._policy.on_evict = self._policy_evicted
        self._data: dict[Hashable, Any] = {}
        self._expires: dict[Hashable, float] = {}
        self._timer = timer
        self._on_evict = on_evict
        self.policy_name = name
        self.capacity = capacity
        self.hits = 0
        self.misses = 0
        self.evictions = 0
        self.expirations = 0

    @staticmethod
    def _check_ttl(ttl: float | None) -> float | None:
        if ttl is None:
            return None
        if isinstance(ttl, bool) or not isinstance(ttl, int | float) or not ttl > 0:
            raise UsageError(f"ttl must be a positive number of seconds, got {ttl!r}")
        if math.isinf(ttl):
            return None
        return float(ttl)

    def _policy_evicted(self, key: Hashable) -> None:
        value = self._data.pop(key, _MISSING)
        self._expires.pop(key, None)
        self.evictions += 1
        if self._on_evict is not None and value is not _MISSING:
            self._on_evict(key, value)

    def _expired(self, key: Hashable) -> bool:
        deadline = self._expires.get(key)
        return deadline is not None and self._timer() >= deadline

    def _drop(self, key: Hashable) -> None:
        self._policy.remove(key)
        del self._data[key]
        self._expires.pop(key, None)

    def get(self, key: Hashable, default: Any = None) -> Any:
        """Return the cached value, or ``default`` on a miss or an expired entry."""
        if key not in self._data:
            self.misses += 1
            return default
        if self._expired(key):
            self._drop(key)
            self.expirations += 1
            self.misses += 1
            return default
        self._policy.access(key)
        self.hits += 1
        return self._data[key]

    def put(self, key: Hashable, value: Any, ttl: float | None = None) -> None:
        """Insert or overwrite. May evict one other entry if the cache is full."""
        ttl = self._default_ttl if ttl is None else self._check_ttl(ttl)
        if key in self._data and self._expired(key):
            self._drop(key)
            self.expirations += 1
        self._policy.access(key)  # hit = touch, miss = admit (and maybe evict)
        self._data[key] = value
        if ttl is None:
            self._expires.pop(key, None)
        else:
            self._expires[key] = self._timer() + ttl

    def get_or_load(self, key: Hashable, loader: Callable[[], Any], ttl: float | None = None):
        """Return the cached value, or call ``loader()``, cache its result and return it."""
        value = self.get(key, _MISSING)
        if value is _MISSING:
            value = loader()
            self.put(key, value, ttl)
        return value

    def delete(self, key: Hashable) -> bool:
        """Remove a key. Return True if it was present (even if already expired)."""
        if key not in self._data:
            return False
        self._drop(key)
        return True

    def purge_expired(self) -> int:
        """Remove every expired entry now. Return how many were removed."""
        now = self._timer()
        dead = [k for k, deadline in self._expires.items() if now >= deadline]
        for key in dead:
            self._drop(key)
        self.expirations += len(dead)
        return len(dead)

    def clear(self) -> None:
        """Remove everything (counters are kept)."""
        for key in list(self._data):
            self._drop(key)

    def stats(self) -> dict[str, float | int | str]:
        """Counters since creation, plus the current size."""
        lookups = self.hits + self.misses
        return {
            "policy": self.policy_name,
            "capacity": self.capacity,
            "size": len(self._data),
            "hits": self.hits,
            "misses": self.misses,
            "hit_ratio": self.hits / lookups if lookups else 0.0,
            "evictions": self.evictions,
            "expirations": self.expirations,
        }

    def __contains__(self, key: Hashable) -> bool:
        """True if present and not expired. Does not count as a request."""
        return key in self._data and not self._expired(key)

    def __len__(self) -> int:
        """Number of stored entries (may include expired ones not yet purged)."""
        return len(self._data)


def _locked(name: str):
    method = getattr(Cache, name)

    def wrapper(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)

    wrapper.__name__ = name
    wrapper.__doc__ = method.__doc__
    return wrapper


class ThreadSafeCache(Cache):
    """The same cache with one re-entrant lock around every operation.

    One lock is the simple, obviously-correct choice: every policy here
    changes shared lists on a hit as well as on a miss. ``get_or_load`` holds
    the lock while the loader runs, so two threads never load the same key
    twice, at the price of blocking other keys during the load.
    """

    def __init__(self, *args, **kwargs) -> None:
        self._lock = threading.RLock()
        super().__init__(*args, **kwargs)

    get = _locked("get")
    put = _locked("put")
    get_or_load = _locked("get_or_load")
    delete = _locked("delete")
    purge_expired = _locked("purge_expired")
    clear = _locked("clear")
    stats = _locked("stats")
    __contains__ = _locked("__contains__")
    __len__ = _locked("__len__")
