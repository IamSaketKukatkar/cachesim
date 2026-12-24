"""The four textbook policies: FIFO, LRU, CLOCK and LFU."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Hashable, Iterator

from cachesim.policies.base import Policy


class FIFO(Policy):
    """First in, first out: evict the key that was inserted longest ago.

    Hits change nothing. This is the baseline that Belady's 1966 study and
    every later paper compare against.
    """

    name = "fifo"
    citation = "FIFO: textbook baseline (see Belady, IBM Systems Journal 5(2), 1966)"

    def __init__(self, capacity: int) -> None:
        super().__init__(capacity)
        self._q: OrderedDict[Hashable, None] = OrderedDict()

    def access(self, key: Hashable) -> bool:
        q = self._q
        if key in q:
            return True
        if len(q) >= self.capacity:
            victim, _ = q.popitem(last=False)
            self._evicted(victim)
        q[key] = None
        return False

    def remove(self, key: Hashable) -> bool:
        return self._q.pop(key, 0) is None

    def keys(self) -> Iterator[Hashable]:
        return iter(self._q)

    def __len__(self) -> int:
        return len(self._q)

    def __contains__(self, key: Hashable) -> bool:
        return key in self._q


class LRU(Policy):
    """Least recently used: evict the key whose last request is oldest.

    Described as a "stack algorithm" in Mattson, Gecsei, Slutz and Traiger,
    "Evaluation techniques for storage hierarchies", IBM Systems Journal 9(2),
    1970. One ordered dict: a hit moves the key to the young end, a miss on a
    full cache pops the old end. Both are O(1).
    """

    name = "lru"
    citation = "LRU: Mattson et al., IBM Systems Journal 9(2), 1970"

    def __init__(self, capacity: int) -> None:
        super().__init__(capacity)
        self._q: OrderedDict[Hashable, None] = OrderedDict()

    def access(self, key: Hashable) -> bool:
        q = self._q
        if key in q:
            q.move_to_end(key)
            return True
        if len(q) >= self.capacity:
            victim, _ = q.popitem(last=False)
            self._evicted(victim)
        q[key] = None
        return False

    def remove(self, key: Hashable) -> bool:
        return self._q.pop(key, 0) is None

    def keys(self) -> Iterator[Hashable]:
        return iter(self._q)

    def __len__(self) -> int:
        return len(self._q)

    def __contains__(self, key: Hashable) -> bool:
        return key in self._q


class Clock(Policy):
    """CLOCK, also called Second Chance or FIFO-Reinsertion.

    F. J. Corbato, "A paging experiment with the Multics system", MIT Project
    MAC report MAC-M-384, 1968. Every key has one reference bit, set on a hit.
    The clock hand sweeps over the keys in insertion order: a key with the bit
    set gets the bit cleared and is skipped, a key with the bit clear is
    evicted.

    Implementation note: a circular buffer with a hand is the same thing as a
    FIFO queue where a referenced key is put back at the young end with its
    bit cleared (the SIEVE paper's footnote 5 says the same). The queue form is
    used here because it supports O(1) deletes.
    """

    name = "clock"
    citation = "CLOCK / Second Chance: Corbato, MIT Project MAC report MAC-M-384, 1968"

    def __init__(self, capacity: int) -> None:
        super().__init__(capacity)
        self._q: OrderedDict[Hashable, bool] = OrderedDict()

    def access(self, key: Hashable) -> bool:
        q = self._q
        if key in q:
            q[key] = True
            return True
        if len(q) >= self.capacity:
            while True:
                victim, referenced = q.popitem(last=False)
                if not referenced:
                    break
                q[victim] = False  # second chance: back to the young end
            self._evicted(victim)
        q[key] = False
        return False

    def remove(self, key: Hashable) -> bool:
        return self._q.pop(key, None) is not None

    def keys(self) -> Iterator[Hashable]:
        return iter(self._q)

    def __len__(self) -> int:
        return len(self._q)

    def __contains__(self, key: Hashable) -> bool:
        return key in self._q


class LFU(Policy):
    """Least frequently used, with every operation in O(1).

    Ketan Shah, Anirban Mitra and Dhruv Matani, "An O(1) algorithm for
    implementing the LFU cache eviction scheme", 2010
    (https://arxiv.org/abs/2110.11602). Keys with the same hit count share a
    bucket, and the smallest non-empty count is remembered, so the victim is
    found without a heap.

    Ties inside the lowest bucket are broken by evicting the least recently
    used key. Counts are kept only while a key is resident ("in-cache LFU")
    and never decay, so a key that was hot long ago can stay for a long time.
    """

    name = "lfu"
    citation = "LFU in O(1): Shah, Mitra and Matani, 2010 (arXiv:2110.11602)"

    def __init__(self, capacity: int) -> None:
        super().__init__(capacity)
        self._freq: dict[Hashable, int] = {}
        self._buckets: dict[int, OrderedDict[Hashable, None]] = {}
        self._min = 0

    def access(self, key: Hashable) -> bool:
        freq = self._freq
        buckets = self._buckets
        f = freq.get(key)
        if f is not None:
            bucket = buckets[f]
            del bucket[key]
            if not bucket:
                del buckets[f]
                if self._min == f:
                    self._min = f + 1
            f += 1
            freq[key] = f
            nxt = buckets.get(f)
            if nxt is None:
                buckets[f] = nxt = OrderedDict()
            nxt[key] = None
            return True
        if len(freq) >= self.capacity:
            bucket = buckets[self._min]
            victim, _ = bucket.popitem(last=False)
            if not bucket:
                del buckets[self._min]
            del freq[victim]
            self._evicted(victim)
        freq[key] = 1
        first = buckets.get(1)
        if first is None:
            buckets[1] = first = OrderedDict()
        first[key] = None
        self._min = 1
        return False

    def remove(self, key: Hashable) -> bool:
        f = self._freq.pop(key, None)
        if f is None:
            return False
        bucket = self._buckets[f]
        del bucket[key]
        if not bucket:
            del self._buckets[f]
            if self._min == f:
                self._min = min(self._buckets) if self._buckets else 0
        return True

    def keys(self) -> Iterator[Hashable]:
        return iter(self._freq)

    def __len__(self) -> int:
        return len(self._freq)

    def __contains__(self, key: Hashable) -> bool:
        return key in self._freq
