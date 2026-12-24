"""W-TinyLFU."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Hashable, Iterator
from itertools import chain

from cachesim.policies.base import Policy
from cachesim.policies.sketch import FrequencySketch


class WTinyLFU(Policy):
    """W-TinyLFU: a small LRU window in front of a frequency-guarded main cache.

    Gil Einziger, Roy Friedman and Ben Manes, "TinyLFU: A Highly Efficient
    Cache Admission Policy", ACM Transactions on Storage 13(4), 2017
    (https://arxiv.org/abs/1512.00727), section 4. This is the design used by
    the Caffeine cache for Java.

    * Window: an LRU with 1% of the cache. Every new key enters here, so a
      burst of requests for a brand-new key can still hit.
    * Main: a segmented LRU with the other 99%, split into *probation* (20%)
      and *protected* (80%). A hit in probation promotes the key to protected.
    * Admission: when the window overflows, its oldest key (the candidate)
      meets the oldest key of probation (the victim). The candidate is kept
      only if the frequency sketch says it was requested more often than the
      victim; otherwise the candidate itself is evicted.

    The frequency numbers come from :class:`FrequencySketch` (a Count-Min
    sketch with a doorkeeper), not from exact counts.
    """

    name = "wtinylfu"
    citation = "W-TinyLFU: Einziger, Friedman and Manes, ACM ToS 2017"

    def __init__(self, capacity: int, window_ratio: float = 0.01) -> None:
        super().__init__(capacity)
        self._window_cap = max(1, int(capacity * window_ratio))
        self._main_cap = capacity - self._window_cap
        self._protected_cap = int(self._main_cap * 0.8)
        self._window: OrderedDict[Hashable, None] = OrderedDict()
        self._probation: OrderedDict[Hashable, None] = OrderedDict()
        self._protected: OrderedDict[Hashable, None] = OrderedDict()
        self._sketch = FrequencySketch(capacity)

    def access(self, key: Hashable) -> bool:
        sketch = self._sketch
        sketch.increment(key)
        window = self._window
        if key in window:
            window.move_to_end(key)
            return True
        protected = self._protected
        if key in protected:
            protected.move_to_end(key)
            return True
        probation = self._probation
        if key in probation:
            del probation[key]
            protected[key] = None
            if len(protected) > self._protected_cap:
                demoted, _ = protected.popitem(last=False)
                probation[demoted] = None
            return True
        # Miss: the key always enters the window.
        window[key] = None
        if len(window) <= self._window_cap:
            return False
        candidate, _ = window.popitem(last=False)
        if len(probation) + len(protected) < self._main_cap:
            probation[candidate] = None
            return False
        if probation:
            segment = probation
        elif protected:
            segment = protected
        else:  # capacity 1: there is no main cache
            self._evicted(candidate)
            return False
        victim = next(iter(segment))
        if sketch.estimate(candidate) > sketch.estimate(victim):
            del segment[victim]
            probation[candidate] = None
            self._evicted(victim)
        else:
            self._evicted(candidate)
        return False

    def remove(self, key: Hashable) -> bool:
        for segment in (self._window, self._probation, self._protected):
            if segment.pop(key, 0) is None:
                return True
        return False

    def keys(self) -> Iterator[Hashable]:
        return chain(self._window, self._probation, self._protected)

    def __len__(self) -> int:
        return len(self._window) + len(self._probation) + len(self._protected)

    def __contains__(self, key: Hashable) -> bool:
        return key in self._window or key in self._probation or key in self._protected
