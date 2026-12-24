"""ARC, the Adaptive Replacement Cache."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Hashable, Iterator
from itertools import chain

from cachesim.policies.base import Policy


class ARC(Policy):
    """ARC: two LRU lists plus two ghost lists, with a self-tuning split.

    Nimrod Megiddo and Dharmendra S. Modha, "ARC: A Self-Tuning, Low Overhead
    Replacement Cache", FAST 2003
    (https://www.usenix.org/legacy/events/fast03/tech/full_papers/megiddo/megiddo.pdf),
    following the pseudo-code in Figure 4 of the paper case by case.

    * ``T1``: keys seen once recently (recency).
    * ``T2``: keys seen at least twice recently (frequency).
    * ``B1`` / ``B2``: ghosts, keys recently evicted from T1 / T2, no data.
    * ``p``: the target size of T1. A hit in B1 means "T1 was too small", so p
      grows. A hit in B2 means "T2 was too small", so p shrinks. Nothing has
      to be tuned by the user.

    ``p`` is a real number, as in the paper (the step is |B2|/|B1| or
    |B1|/|B2| when that is larger than 1).
    """

    name = "arc"
    citation = "ARC: Megiddo and Modha, FAST 2003"

    def __init__(self, capacity: int) -> None:
        super().__init__(capacity)
        self._t1: OrderedDict[Hashable, None] = OrderedDict()
        self._t2: OrderedDict[Hashable, None] = OrderedDict()
        self._b1: OrderedDict[Hashable, None] = OrderedDict()
        self._b2: OrderedDict[Hashable, None] = OrderedDict()
        self._p = 0.0

    @property
    def p(self) -> float:
        """Current target size of T1 (exposed for tests and curiosity)."""
        return self._p

    def _replace(self, hit_in_b2: bool) -> None:
        """The paper's REPLACE: move one resident key to its ghost list."""
        t1 = self._t1
        t2 = self._t2
        if len(t1) + len(t2) < self.capacity:
            return  # only possible after an explicit remove(); nothing to free
        n1 = len(t1)
        if n1 and ((hit_in_b2 and n1 == self._p) or n1 > self._p or not t2):
            victim, _ = t1.popitem(last=False)
            self._b1[victim] = None
        else:
            victim, _ = t2.popitem(last=False)
            self._b2[victim] = None
        self._evicted(victim)

    def access(self, key: Hashable) -> bool:
        t1 = self._t1
        t2 = self._t2
        # Case I: hit. The key has now been seen twice, so it lives in T2.
        if key in t2:
            t2.move_to_end(key)
            return True
        if key in t1:
            del t1[key]
            t2[key] = None
            return True
        b1 = self._b1
        b2 = self._b2
        c = self.capacity
        # Case II: ghost hit in B1, so favour recency.
        if key in b1:
            self._p = min(float(c), self._p + max(len(b2) / len(b1), 1.0))
            self._replace(False)
            del b1[key]
            t2[key] = None
            return False
        # Case III: ghost hit in B2, so favour frequency.
        if key in b2:
            self._p = max(0.0, self._p - max(len(b1) / len(b2), 1.0))
            self._replace(True)
            del b2[key]
            t2[key] = None
            return False
        # Case IV: a key that is in none of the four lists.
        l1 = len(t1) + len(b1)
        if l1 >= c:
            if len(t1) < c:
                b1.popitem(last=False)
                self._replace(False)
            else:
                victim, _ = t1.popitem(last=False)  # B1 is empty; drop for good
                self._evicted(victim)
        else:
            total = l1 + len(t2) + len(b2)
            if total >= c:
                if total >= 2 * c:
                    b2.popitem(last=False)
                self._replace(False)
        t1[key] = None
        return False

    def remove(self, key: Hashable) -> bool:
        if self._t1.pop(key, 0) is None:
            return True
        return self._t2.pop(key, 0) is None

    def keys(self) -> Iterator[Hashable]:
        return chain(self._t1, self._t2)

    def __len__(self) -> int:
        return len(self._t1) + len(self._t2)

    def __contains__(self, key: Hashable) -> bool:
        return key in self._t1 or key in self._t2
