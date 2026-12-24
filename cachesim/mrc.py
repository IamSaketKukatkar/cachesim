"""Mattson's stack algorithm: the whole LRU miss-ratio curve from one pass.

R. L. Mattson, J. Gecsei, D. R. Slutz and I. L. Traiger, "Evaluation
techniques for storage hierarchies", IBM Systems Journal 9(2), 1970.

The idea: LRU has the *inclusion property*. At any moment, the keys in an
LRU cache of size c are exactly the c most recently used keys, so a cache of
size c+1 holds everything the smaller one holds. That means a request is a
hit in *every* LRU cache whose size is at least the request's **stack
distance**: the number of distinct keys requested since the last request for
the same key, counting the key itself. So one pass that records a histogram
of stack distances answers "what would the miss ratio be?" for every cache
size at once.

Finding a stack distance by walking a real stack costs O(cache size) per
request. Here it costs O(log n) using a Fenwick tree (binary indexed tree)
with one bit per "time of last request" (the approach of Bennett and
Kruskal, 1975). Positions in the tree are renumbered when they run out, so
memory is proportional to the number of distinct keys, not to the trace
length.
"""

from __future__ import annotations

from array import array
from collections.abc import Hashable, Iterable


def _zeros(n: int) -> array:
    """``n`` 32-bit zero counters (4 bytes each; a list of ints would cost 8 or more)."""
    tree = array("i")
    tree.frombytes(bytes(tree.itemsize * n))
    return tree


class StackDistanceCounter:
    """Feed keys in order; read the stack-distance histogram at any time."""

    def __init__(self, initial_slots: int = 1 << 16) -> None:
        self._slots = max(4, initial_slots)
        self._tree = _zeros(self._slots + 1)
        self._last: dict[Hashable, int] = {}
        self._clock = 0
        #: histogram[d] = number of requests with stack distance d (index 0 unused)
        self.histogram: list[int] = [0]
        #: first-time requests: a miss at every cache size
        self.cold_misses = 0
        self.requests = 0

    def _compact(self) -> None:
        """Renumber the live positions as 1..u, growing the tree if it is over half full."""
        last = self._last
        live = len(last)
        slots = self._slots
        while live * 2 > slots:
            slots *= 2
        for rank, key in enumerate(sorted(last, key=last.__getitem__), 1):
            last[key] = rank
        # Build a Fenwick tree whose first `live` positions are all 1, directly:
        # node i covers the (i & -i) positions that end at i.
        tree = _zeros(slots + 1)
        for i in range(1, live + 1):
            tree[i] = i & -i
        # Nodes above `live` that still overlap the live prefix are exactly the
        # ones on the update path of position `live`.
        i = live + (live & -live) if live else slots + 1
        while i <= slots:
            tree[i] = live - (i - (i & -i))
            i += i & -i
        self._tree = tree
        self._slots = slots
        self._clock = live

    def feed(self, keys: Iterable[Hashable]) -> None:
        """Process a batch of keys."""
        last = self._last
        hist = self.histogram
        tree = self._tree
        slots = self._slots
        clock = self._clock
        cold = 0
        count = 0
        for key in keys:
            count += 1
            if clock == slots:
                self._clock = clock
                self._compact()
                tree = self._tree
                slots = self._slots
                clock = self._clock
            clock += 1
            prev = last.get(key)
            if prev is None:
                cold += 1
            else:
                # distance = live keys with a last-request time >= prev
                #          = live - prefix_sum(prev - 1)
                i = prev - 1
                below = 0
                while i > 0:
                    below += tree[i]
                    i &= i - 1
                d = len(last) - below
                if d >= len(hist):
                    hist.extend([0] * (d - len(hist) + 1))
                hist[d] += 1
                i = prev
                while i <= slots:
                    tree[i] -= 1
                    i += i & -i
            last[key] = clock
            i = clock
            while i <= slots:
                tree[i] += 1
                i += i & -i
        self._clock = clock
        self.cold_misses += cold
        self.requests += count

    @property
    def unique_keys(self) -> int:
        return len(self._last)

    def misses_at(self, capacities: Iterable[int]) -> dict[int, int]:
        """LRU miss count for each requested cache size (any order, any sizes >= 1)."""
        wanted = sorted({int(c) for c in capacities})
        if wanted and wanted[0] < 1:
            raise ValueError("cache sizes must be >= 1")
        hist = self.histogram
        out: dict[int, int] = {}
        hits = 0
        d = 1
        for c in wanted:
            top = min(c, len(hist) - 1)
            while d <= top:
                hits += hist[d]
                d += 1
            out[c] = self.requests - hits
        return out

    def curve(self, max_points: int | None = None) -> list[tuple[int, float]]:
        """(cache size, miss ratio) from size 1 up to the number of distinct keys.

        With ``max_points`` the sizes are thinned to about that many, evenly
        spaced on a log scale (every value is still exact, there are just fewer).
        """
        if max_points is not None and max_points < 2:
            raise ValueError("max_points must be >= 2")
        n = self.requests
        if n == 0:
            return []
        top = max(self.unique_keys, 1)
        if max_points is None or max_points >= top:
            sizes = list(range(1, top + 1))
        else:
            ratio = top ** (1.0 / (max_points - 1))
            sizes = sorted({min(top, max(1, round(ratio**i))) for i in range(max_points)} | {top})
        counts = self.misses_at(sizes)
        return [(c, counts[c] / n) for c in sizes]


def lru_miss_counts(keys: Iterable[Hashable], capacities: Iterable[int]) -> dict[int, int]:
    """Convenience: LRU misses for several cache sizes in one pass over ``keys``."""
    counter = StackDistanceCounter()
    counter.feed(keys)
    return counter.misses_at(capacities)
