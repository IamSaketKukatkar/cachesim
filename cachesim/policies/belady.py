"""Belady's MIN, the offline optimum."""

from __future__ import annotations

from array import array
from collections.abc import Hashable, Iterable, Iterator
from heapq import heapify, heappop, heappush

from cachesim.errors import UsageError
from cachesim.policies.base import Policy


def compute_next_use(keys: Iterable[Hashable]) -> array:
    """For request i, the index of the next request for the same key.

    A key that is never requested again gets ``n + i`` (n = number of
    requests): larger than every real index, and different for every request,
    so there are never ties to break. Memory: 8 bytes per request plus one
    dict entry per distinct key.
    """
    nxt = array("q")
    last: dict[Hashable, int] = {}
    i = 0
    for key in keys:
        prev = last.get(key)
        if prev is not None:
            nxt[prev] = i
        last[key] = i
        nxt.append(-1)
        i += 1
    for j in last.values():
        nxt[j] = i + j
    return nxt


class Belady(Policy):
    """MIN / OPT: evict the key whose next request is furthest in the future.

    L. A. Belady, "A study of replacement algorithms for a virtual-storage
    computer", IBM Systems Journal 5(2), 1966. No online policy can have
    fewer misses with the same number of slots (for equal-sized objects),
    so this is the upper bound that the other policies are measured against.
    It needs to know the future, so it only works in the simulator: it is
    given the ``next_use`` array from :func:`compute_next_use` and must then
    be fed exactly the same sequence of keys.

    The victim is found with a max-heap keyed by next use. Old heap entries
    are not removed when a key is requested again; they are skipped when
    popped and the heap is rebuilt when it gets too large ("lazy deletion").
    """

    name = "opt"
    citation = "Belady's MIN (offline optimum): Belady, IBM Systems Journal 5(2), 1966"

    def __init__(self, capacity: int, next_use: array | list | None = None) -> None:
        super().__init__(capacity)
        if next_use is None:
            raise UsageError("the opt policy needs the whole trace up front (next_use)")
        self._next_use = next_use
        self._i = 0
        self._cache: dict[Hashable, int] = {}
        self._heap: list[tuple[int, Hashable]] = []
        self._heap_limit = 4 * capacity + 64

    def access(self, key: Hashable) -> bool:
        i = self._i
        try:
            nxt = self._next_use[i]
        except IndexError:
            raise UsageError("opt policy was fed more requests than it was prepared for") from None
        self._i = i + 1
        cache = self._cache
        heap = self._heap
        if key in cache:
            cache[key] = nxt
            heappush(heap, (-nxt, key))
            if len(heap) > self._heap_limit:
                self._heap = heap = [(-n, k) for k, n in cache.items()]
                heapify(heap)
            return True
        if len(cache) >= self.capacity:
            while True:
                neg, victim = heappop(heap)
                if cache.get(victim) == -neg:
                    break
            del cache[victim]
            self._evicted(victim)
        cache[key] = nxt
        heappush(heap, (-nxt, key))
        return False

    def remove(self, key: Hashable) -> bool:
        return self._cache.pop(key, None) is not None

    def keys(self) -> Iterator[Hashable]:
        return iter(self._cache)

    def __len__(self) -> int:
        return len(self._cache)

    def __contains__(self, key: Hashable) -> bool:
        return key in self._cache
