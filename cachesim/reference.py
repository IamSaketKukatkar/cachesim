"""Slow, obviously-correct reference implementations, used only for checking.

Every class here re-implements one policy with plain Python lists, straight
from the paper's pseudo-code, with no attention paid to speed: ``key in
list``, ``list.remove`` and ``list.pop(0)`` are all O(n). They share no data
structure code with the fast versions in :mod:`cachesim.policies` (ordered
dicts, a linked list, a heap), so a bug in the fast bookkeeping shows up as a
different hit/miss sequence. ``cachesim selfcheck`` and the test suite replay
thousands of traces through both and compare request by request.

The one shared piece is the frequency sketch used by W-TinyLFU: both versions
must see the same frequency estimates to make the same admission decisions,
so the sketch has its own tests against exact counts.
"""

from __future__ import annotations

from collections.abc import Hashable, Sequence
from functools import cache

from cachesim.policies.sketch import FrequencySketch


class RefFIFO:
    def __init__(self, capacity: int) -> None:
        self.capacity = capacity
        self.queue: list = []  # oldest first

    def access(self, key: Hashable) -> bool:
        if key in self.queue:
            return True
        if len(self.queue) == self.capacity:
            self.queue.pop(0)
        self.queue.append(key)
        return False

    def resident(self) -> set:
        return set(self.queue)


class RefLRU:
    def __init__(self, capacity: int) -> None:
        self.capacity = capacity
        self.stack: list = []  # least recent first

    def access(self, key: Hashable) -> bool:
        if key in self.stack:
            self.stack.remove(key)
            self.stack.append(key)
            return True
        if len(self.stack) == self.capacity:
            self.stack.pop(0)
        self.stack.append(key)
        return False

    def resident(self) -> set:
        return set(self.stack)


class RefClock:
    """The textbook picture: a fixed ring of frames and a hand that sweeps it."""

    def __init__(self, capacity: int) -> None:
        self.capacity = capacity
        self.frames: list = []
        self.referenced: list[bool] = []
        self.hand = 0

    def access(self, key: Hashable) -> bool:
        if key in self.frames:
            self.referenced[self.frames.index(key)] = True
            return True
        if len(self.frames) < self.capacity:
            self.frames.append(key)
            self.referenced.append(False)
            return False
        while self.referenced[self.hand]:
            self.referenced[self.hand] = False
            self.hand = (self.hand + 1) % self.capacity
        self.frames[self.hand] = key
        self.referenced[self.hand] = False
        self.hand = (self.hand + 1) % self.capacity
        return False

    def resident(self) -> set:
        return set(self.frames)


class RefLFU:
    """Evict the smallest (hit count, time of last request)."""

    def __init__(self, capacity: int) -> None:
        self.capacity = capacity
        self.count: dict = {}
        self.last: dict = {}
        self.time = 0

    def access(self, key: Hashable) -> bool:
        self.time += 1
        if key in self.count:
            self.count[key] += 1
            self.last[key] = self.time
            return True
        if len(self.count) == self.capacity:
            victim = min(self.count, key=lambda k: (self.count[k], self.last[k]))
            del self.count[victim]
            del self.last[victim]
        self.count[key] = 1
        self.last[key] = self.time
        return False

    def resident(self) -> set:
        return set(self.count)


class RefTwoQ:
    """Johnson and Shasha's pseudo-code; every list is head (newest) first."""

    def __init__(self, capacity: int) -> None:
        self.capacity = capacity
        self.kin = max(1, int(capacity * 0.25))
        self.kout = max(1, int(capacity * 0.5))
        self.a1in: list = []
        self.a1out: list = []
        self.am: list = []

    def reclaimfor(self) -> None:
        if len(self.a1in) + len(self.am) < self.capacity:
            return
        if len(self.a1in) > self.kin or not self.am:
            y = self.a1in.pop()
            self.a1out.insert(0, y)
            if len(self.a1out) > self.kout:
                self.a1out.pop()
        else:
            self.am.pop()

    def access(self, key: Hashable) -> bool:
        if key in self.am:
            self.am.remove(key)
            self.am.insert(0, key)
            return True
        if key in self.a1out:
            self.a1out.remove(key)
            self.reclaimfor()
            self.am.insert(0, key)
            return False
        if key in self.a1in:
            return True
        self.reclaimfor()
        self.a1in.insert(0, key)
        return False

    def resident(self) -> set:
        return set(self.a1in) | set(self.am)


class RefARC:
    """Figure 4 of Megiddo and Modha; every list is MRU first, LRU last."""

    def __init__(self, capacity: int) -> None:
        self.c = capacity
        self.p = 0.0
        self.t1: list = []
        self.t2: list = []
        self.b1: list = []
        self.b2: list = []

    def replace(self, key: Hashable) -> None:
        if self.t1 and ((key in self.b2 and len(self.t1) == self.p) or len(self.t1) > self.p):
            self.b1.insert(0, self.t1.pop())
        else:
            self.b2.insert(0, self.t2.pop())

    def access(self, key: Hashable) -> bool:
        c = self.c
        if key in self.t1:
            self.t1.remove(key)
            self.t2.insert(0, key)
            return True
        if key in self.t2:
            self.t2.remove(key)
            self.t2.insert(0, key)
            return True
        if key in self.b1:
            delta = 1.0 if len(self.b1) >= len(self.b2) else len(self.b2) / len(self.b1)
            self.p = min(self.p + delta, float(c))
            self.replace(key)
            self.b1.remove(key)
            self.t2.insert(0, key)
            return False
        if key in self.b2:
            delta = 1.0 if len(self.b2) >= len(self.b1) else len(self.b1) / len(self.b2)
            self.p = max(self.p - delta, 0.0)
            self.replace(key)
            self.b2.remove(key)
            self.t2.insert(0, key)
            return False
        if len(self.t1) + len(self.b1) == c:
            if len(self.t1) < c:
                self.b1.pop()
                self.replace(key)
            else:
                self.t1.pop()
        elif len(self.t1) + len(self.b1) < c:
            total = len(self.t1) + len(self.t2) + len(self.b1) + len(self.b2)
            if total >= c:
                if total == 2 * c:
                    self.b2.pop()
                self.replace(key)
        self.t1.insert(0, key)
        return False

    def resident(self) -> set:
        return set(self.t1) | set(self.t2)


class RefLIRS:
    """Section 3.3 of Jiang and Zhang, with the same ghost cap as the fast version."""

    def __init__(self, capacity: int, ghost_factor: float | None = 2.0) -> None:
        self.capacity = capacity
        self.lhirs = max(1, int(capacity * 0.01))
        self.llirs = capacity - self.lhirs
        if self.llirs == 0:
            self.ghost_cap: int | None = 0
        elif ghost_factor is None:
            self.ghost_cap = None
        else:
            self.ghost_cap = max(1, int(capacity * ghost_factor))
        self.stack: list = []  # top first
        self.queue: list = []  # front first
        self.lir: set = set()
        self.ghost_order: list = []  # oldest ghost first

    def prune(self) -> None:
        while self.stack and self.stack[-1] not in self.lir:
            gone = self.stack.pop()
            if gone in self.ghost_order:
                self.ghost_order.remove(gone)

    def to_top(self, key: Hashable) -> None:
        if key in self.stack:
            self.stack.remove(key)
        self.stack.insert(0, key)

    def shrink_lir(self) -> None:
        while len(self.lir) > self.llirs:
            self.prune()
            bottom = self.stack.pop()
            self.lir.remove(bottom)
            self.queue.append(bottom)
            self.prune()

    def access(self, key: Hashable) -> bool:
        if key in self.lir:
            self.to_top(key)
            self.prune()
            return True
        if key in self.queue:
            if key in self.stack and self.llirs:
                self.queue.remove(key)
                self.lir.add(key)
                self.to_top(key)
                self.shrink_lir()
                self.prune()
            else:
                self.to_top(key)
                self.queue.remove(key)
                self.queue.append(key)
            return True
        if len(self.lir) < self.llirs:
            if key in self.ghost_order:
                self.ghost_order.remove(key)
            self.lir.add(key)
            self.to_top(key)
            return False
        if len(self.lir) + len(self.queue) >= self.capacity:
            victim = self.queue.pop(0)
            if victim in self.stack:
                self.ghost_order.append(victim)
                if self.ghost_cap is not None:
                    while len(self.ghost_order) > self.ghost_cap:
                        self.stack.remove(self.ghost_order.pop(0))
        if key in self.ghost_order and self.llirs:
            self.ghost_order.remove(key)
            self.lir.add(key)
            self.to_top(key)
            self.shrink_lir()
            self.prune()
        else:
            if key in self.ghost_order:
                self.ghost_order.remove(key)
            self.to_top(key)
            self.queue.append(key)
        return False

    def resident(self) -> set:
        return set(self.lir) | set(self.queue)


class RefSieve:
    """Algorithm 1 of the SIEVE paper on a plain list: index 0 is the tail (oldest)."""

    def __init__(self, capacity: int) -> None:
        self.capacity = capacity
        self.queue: list = []
        self.visited: dict = {}
        self.hand: int | None = None  # index into queue, None = start from the tail

    def access(self, key: Hashable) -> bool:
        if key in self.visited:
            self.visited[key] = True
            return True
        if len(self.queue) == self.capacity:
            i = 0 if self.hand is None else self.hand
            while self.visited[self.queue[i]]:
                self.visited[self.queue[i]] = False
                i += 1  # towards the head
                if i == len(self.queue):
                    i = 0
            victim = self.queue.pop(i)
            del self.visited[victim]
            # The hand moves to the victim's newer neighbour, which now sits at index i.
            self.hand = i if i < len(self.queue) else None
        self.queue.append(key)
        self.visited[key] = False
        return False

    def resident(self) -> set:
        return set(self.queue)


class RefS3FIFO:
    """Algorithm 1 of the S3-FIFO paper; every list is tail (oldest) first."""

    def __init__(self, capacity: int) -> None:
        self.capacity = capacity
        self.s_cap = max(1, int(capacity * 0.1))
        self.m_cap = max(1, capacity - self.s_cap)
        self.small: list = []
        self.main: list = []
        self.ghost: list = []
        self.freq: dict = {}

    def evict_m(self) -> None:
        while self.main:
            t = self.main.pop(0)
            if self.freq[t] > 0:
                self.freq[t] -= 1
                self.main.append(t)
            else:
                del self.freq[t]
                return

    def evict_s(self) -> None:
        while self.small:
            t = self.small.pop(0)
            if self.freq[t] > 1:
                self.freq[t] = 0
                self.main.append(t)
                if len(self.main) > self.m_cap:
                    self.evict_m()
                    return
            else:
                del self.freq[t]
                self.ghost.append(t)
                if len(self.ghost) > self.m_cap:
                    self.ghost.pop(0)
                return
        self.evict_m()

    def access(self, key: Hashable) -> bool:
        if key in self.small or key in self.main:
            self.freq[key] = min(self.freq[key] + 1, 3)
            return True
        if len(self.small) + len(self.main) >= self.capacity:
            if len(self.small) >= self.s_cap or not self.main:
                self.evict_s()
            else:
                self.evict_m()
        if key in self.ghost:
            self.ghost.remove(key)
            self.main.append(key)
        else:
            self.small.append(key)
        self.freq[key] = 0
        return False

    def resident(self) -> set:
        return set(self.small) | set(self.main)


class RefWTinyLFU:
    """Section 4 of the TinyLFU paper; every list is LRU first, MRU last."""

    def __init__(self, capacity: int) -> None:
        self.capacity = capacity
        self.window_cap = max(1, int(capacity * 0.01))
        self.main_cap = capacity - self.window_cap
        self.protected_cap = int(self.main_cap * 0.8)
        self.window: list = []
        self.probation: list = []
        self.protected: list = []
        self.sketch = FrequencySketch(capacity)

    def access(self, key: Hashable) -> bool:
        self.sketch.increment(key)
        if key in self.window:
            self.window.remove(key)
            self.window.append(key)
            return True
        if key in self.protected:
            self.protected.remove(key)
            self.protected.append(key)
            return True
        if key in self.probation:
            self.probation.remove(key)
            self.protected.append(key)
            if len(self.protected) > self.protected_cap:
                self.probation.append(self.protected.pop(0))
            return True
        self.window.append(key)
        if len(self.window) <= self.window_cap:
            return False
        candidate = self.window.pop(0)
        if len(self.probation) + len(self.protected) < self.main_cap:
            self.probation.append(candidate)
            return False
        segment = self.probation or self.protected
        if not segment:
            return False
        victim = segment[0]
        if self.sketch.estimate(candidate) > self.sketch.estimate(victim):
            segment.pop(0)
            self.probation.append(candidate)
        return False

    def resident(self) -> set:
        return set(self.window) | set(self.probation) | set(self.protected)


class RefBelady:
    """Look ahead in the trace itself to find the key used furthest in the future."""

    def __init__(self, capacity: int, trace: Sequence) -> None:
        self.capacity = capacity
        self.trace = trace
        self.i = 0
        self.cache: list = []

    def access(self, key: Hashable) -> bool:
        future = self.trace[self.i + 1 :]
        self.i += 1
        if key in self.cache:
            return True
        if len(self.cache) == self.capacity:

            def next_use(k: Hashable) -> int:
                return future.index(k) if k in future else len(future) + 1

            victim = max(self.cache, key=next_use)
            self.cache.remove(victim)
        self.cache.append(key)
        return False

    def resident(self) -> set:
        return set(self.cache)


REFERENCES = {
    "fifo": RefFIFO,
    "lru": RefLRU,
    "clock": RefClock,
    "lfu": RefLFU,
    "2q": RefTwoQ,
    "arc": RefARC,
    "lirs": RefLIRS,
    "sieve": RefSieve,
    "s3fifo": RefS3FIFO,
    "wtinylfu": RefWTinyLFU,
    "opt": RefBelady,
}


def optimal_misses_exhaustive(trace: Sequence, capacity: int) -> int:
    """The true minimum number of misses, by trying *every* eviction choice.

    Exponential, so only for tiny traces. It does not know Belady's rule; it
    is the ground truth that Belady's rule is checked against.
    """
    keys = tuple(trace)

    @cache
    def best(i: int, held: frozenset) -> int:
        if i == len(keys):
            return 0
        key = keys[i]
        if key in held:
            return best(i + 1, held)
        if len(held) < capacity:
            return 1 + best(i + 1, held | {key})
        return 1 + min(best(i + 1, (held - {v}) | {key}) for v in held)

    return best(0, frozenset())
