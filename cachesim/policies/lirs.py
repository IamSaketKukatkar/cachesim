"""LIRS, the Low Inter-reference Recency Set policy."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Hashable, Iterator

from cachesim.policies.base import Policy

_LIR, _HIR_RESIDENT, _HIR_GHOST = 0, 1, 2


class LIRS(Policy):
    """LIRS: rank keys by the gap between their last two requests.

    Song Jiang and Xiaodong Zhang, "LIRS: An Efficient Low Inter-reference
    Recency Set Replacement Policy to Improve Buffer Cache Performance",
    SIGMETRICS 2002, section 3.3 ("A Detailed Implementation Description").

    Keys are split in two sets. *LIR* keys were re-requested after a short
    gap; they hold about 99% of the cache and are never evicted directly.
    *HIR* keys are everything else; the resident ones wait in a small FIFO
    ``Q`` (1% of the cache) and are the only eviction victims.

    The stack ``S`` is an LRU stack that holds LIR keys, plus HIR keys
    (resident or evicted "ghosts") that are more recent than the oldest LIR
    key. If an HIR key is requested while it is still in ``S``, its gap is
    shorter than that of the oldest LIR key, so the two swap roles. "Stack
    pruning" keeps a LIR key at the bottom of ``S``.

    One deliberate difference from the paper: the paper lets ``S`` hold any
    number of ghosts. Here the number of ghosts is capped at
    ``ghost_factor`` x capacity (default 2) so a long-running cache cannot
    grow without bound; pass ``ghost_factor=None`` for the paper's behaviour.
    """

    name = "lirs"
    citation = "LIRS: Jiang and Zhang, SIGMETRICS 2002"

    def __init__(
        self, capacity: int, hir_ratio: float = 0.01, ghost_factor: float | None = 2.0
    ) -> None:
        super().__init__(capacity)
        self._hir_cap = max(1, int(capacity * hir_ratio))
        self._lir_cap = capacity - self._hir_cap
        if self._lir_cap == 0:
            self._ghost_cap: int | None = 0  # capacity 1: plain FIFO, no history
        elif ghost_factor is None:
            self._ghost_cap = None
        else:
            self._ghost_cap = max(1, int(capacity * ghost_factor))
        self._s: OrderedDict[Hashable, int] = OrderedDict()  # bottom first, top last
        self._q: OrderedDict[Hashable, None] = OrderedDict()  # front first
        self._ghosts: OrderedDict[Hashable, None] = OrderedDict()  # oldest first
        self._lir = 0

    def _prune(self) -> None:
        """Remove HIR entries from the bottom of S until a LIR key is at the bottom."""
        s = self._s
        while s:
            key = next(iter(s))
            state = s[key]
            if state == _LIR:
                return
            del s[key]
            if state == _HIR_GHOST:
                del self._ghosts[key]

    def _demote_bottom(self) -> None:
        """Turn the LIR key at the bottom of S into a resident HIR key at the end of Q."""
        self._prune()
        key, _ = self._s.popitem(last=False)
        self._q[key] = None
        self._lir -= 1
        self._prune()

    def _evict(self) -> None:
        q = self._q
        if not q:  # defensive: cannot happen unless remove() emptied Q
            self._demote_bottom()
        victim, _ = q.popitem(last=False)
        s = self._s
        if victim in s:
            s[victim] = _HIR_GHOST
            ghosts = self._ghosts
            ghosts[victim] = None
            cap = self._ghost_cap
            if cap is not None:
                while len(ghosts) > cap:
                    old, _ = ghosts.popitem(last=False)
                    del s[old]
        self._evicted(victim)

    def access(self, key: Hashable) -> bool:
        s = self._s
        q = self._q
        state = s.get(key)
        if state == _LIR:
            s.move_to_end(key)
            self._prune()
            return True
        if key in q:
            if state is not None and self._lir_cap:
                # Still in S: its gap beats the oldest LIR key. Swap roles.
                s[key] = _LIR
                s.move_to_end(key)
                del q[key]
                self._lir += 1
                while self._lir > self._lir_cap:
                    self._demote_bottom()
                self._prune()
            else:
                s[key] = _HIR_RESIDENT
                s.move_to_end(key)
                q.move_to_end(key)
            return True
        # Miss.
        if self._lir < self._lir_cap:
            # Warm-up: the LIR set is not full yet, so the key becomes LIR.
            if state == _HIR_GHOST:
                del self._ghosts[key]
            s[key] = _LIR
            s.move_to_end(key)
            self._lir += 1
            return False
        if self._lir + len(q) >= self.capacity:
            self._evict()
            state = s.get(key)  # the ghost cap may just have dropped it
        if state == _HIR_GHOST:
            del self._ghosts[key]
        if state == _HIR_GHOST and self._lir_cap:
            s[key] = _LIR
            s.move_to_end(key)
            self._lir += 1
            while self._lir > self._lir_cap:
                self._demote_bottom()
            self._prune()
        else:
            s[key] = _HIR_RESIDENT
            s.move_to_end(key)
            q[key] = None
        return False

    def remove(self, key: Hashable) -> bool:
        s = self._s
        if self._q.pop(key, 0) is None:
            if key in s:
                del s[key]
                self._prune()
            return True
        if s.get(key) == _LIR:
            del s[key]
            self._lir -= 1
            self._prune()
            return True
        return False

    def keys(self) -> Iterator[Hashable]:
        for key, state in self._s.items():
            if state == _LIR:
                yield key
        yield from self._q

    def __len__(self) -> int:
        return self._lir + len(self._q)

    def __contains__(self, key: Hashable) -> bool:
        return key in self._q or self._s.get(key) == _LIR
