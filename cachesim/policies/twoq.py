"""2Q (the full version with A1in, A1out and Am)."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Hashable, Iterator
from itertools import chain

from cachesim.policies.base import Policy


class TwoQ(Policy):
    """2Q: a FIFO for new keys, a ghost list, and an LRU for proven keys.

    Theodore Johnson and Dennis Shasha, "2Q: A Low Overhead High Performance
    Buffer Management Replacement Algorithm", VLDB 1994
    (https://www.vldb.org/conf/1994/P439.PDF), the "full version" in section
    2.3 of the paper.

    * ``A1in``: FIFO of keys seen once recently. A hit here does nothing
      (the paper treats quick repeats as "correlated references").
    * ``A1out``: ghost FIFO. It remembers keys that fell out of A1in, with no
      data. A request for a ghost proves the key is worth keeping.
    * ``Am``: LRU of keys that were requested again after leaving A1in.

    The paper's suggested sizes are used: Kin = 25% of the cache and
    Kout = 50% of the cache (in keys).
    """

    name = "2q"
    citation = "2Q: Johnson and Shasha, VLDB 1994"

    def __init__(self, capacity: int, kin: float = 0.25, kout: float = 0.5) -> None:
        super().__init__(capacity)
        self._kin = max(1, int(capacity * kin))
        self._kout = max(1, int(capacity * kout))
        self._a1in: OrderedDict[Hashable, None] = OrderedDict()
        self._a1out: OrderedDict[Hashable, None] = OrderedDict()
        self._am: OrderedDict[Hashable, None] = OrderedDict()

    def _reclaim(self) -> None:
        """The paper's ``reclaimfor``: free one slot if the cache is full."""
        a1in = self._a1in
        am = self._am
        if len(a1in) + len(am) < self.capacity:
            return
        if len(a1in) > self._kin or not am:
            victim, _ = a1in.popitem(last=False)
            a1out = self._a1out
            a1out[victim] = None
            if len(a1out) > self._kout:
                a1out.popitem(last=False)
        else:
            # Not remembered in A1out: it has not been used for a while.
            victim, _ = am.popitem(last=False)
        self._evicted(victim)

    def access(self, key: Hashable) -> bool:
        am = self._am
        if key in am:
            am.move_to_end(key)
            return True
        if key in self._a1in:
            return True
        if key in self._a1out:
            del self._a1out[key]
            self._reclaim()
            am[key] = None
            return False
        self._reclaim()
        self._a1in[key] = None
        return False

    def remove(self, key: Hashable) -> bool:
        if self._am.pop(key, 0) is None:
            return True
        return self._a1in.pop(key, 0) is None

    def keys(self) -> Iterator[Hashable]:
        return chain(self._a1in, self._am)

    def __len__(self) -> int:
        return len(self._a1in) + len(self._am)

    def __contains__(self, key: Hashable) -> bool:
        return key in self._am or key in self._a1in
