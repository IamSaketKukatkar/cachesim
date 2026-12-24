"""S3-FIFO."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Hashable, Iterator
from itertools import chain

from cachesim.policies.base import Policy


class S3FIFO(Policy):
    """S3-FIFO: three FIFO queues, no LRU list anywhere.

    Juncheng Yang, Yazhuo Zhang, Ziyue Qiu, Yao Yue and K. V. Rashmi, "FIFO
    queues are all you need for cache eviction", SOSP 2023
    (https://jasony.me/publication/sosp23-s3fifo.pdf), Algorithm 1.

    * ``S``: small FIFO, 10% of the cache. Every new key starts here.
    * ``M``: main FIFO, 90% of the cache, with reinsertion.
    * ``G``: ghost FIFO, as many keys as M holds, no data.

    Each key has a 2-bit counter (0..3) that a hit increments. When a key
    reaches the tail of S it moves to M if it was hit more than once,
    otherwise it is evicted and remembered in G. A miss on a key that is in G
    goes straight into M. At the tail of M a key with a non-zero counter is
    put back at the head with the counter minus one. The point of S is to
    throw away "one-hit wonders" quickly.

    Two places where the pseudo-code leaves room, and what is done here:
    the counter is cleared when a key moves from S to M (section 4.1 says the
    access bits are cleared during the move), and ``evict`` returns as soon as
    one key has left the cache, so exactly one slot is freed per miss.
    """

    name = "s3fifo"
    citation = "S3-FIFO: Yang, Zhang, Qiu, Yue and Rashmi, SOSP 2023"

    def __init__(self, capacity: int, small_ratio: float = 0.1) -> None:
        super().__init__(capacity)
        self._s_cap = max(1, int(capacity * small_ratio))
        self._m_cap = max(1, capacity - self._s_cap)
        self._s: OrderedDict[Hashable, int] = OrderedDict()
        self._m: OrderedDict[Hashable, int] = OrderedDict()
        self._g: OrderedDict[Hashable, None] = OrderedDict()

    def _evict_m(self) -> None:
        m = self._m
        while m:
            key, freq = m.popitem(last=False)
            if freq > 0:
                m[key] = freq - 1  # reinsert at the head with one life less
            else:
                self._evicted(key)
                return

    def _evict_s(self) -> None:
        s = self._s
        m = self._m
        while s:
            key, freq = s.popitem(last=False)
            if freq > 1:
                m[key] = 0
                if len(m) > self._m_cap:
                    self._evict_m()
                    return
            else:
                g = self._g
                g[key] = None
                if len(g) > self._m_cap:
                    g.popitem(last=False)
                self._evicted(key)
                return
        # Everything in S was promoted and M still had room: free a slot from M.
        self._evict_m()

    def access(self, key: Hashable) -> bool:
        s = self._s
        freq = s.get(key)
        if freq is not None:
            if freq < 3:
                s[key] = freq + 1
            return True
        m = self._m
        freq = m.get(key)
        if freq is not None:
            if freq < 3:
                m[key] = freq + 1
            return True
        if len(s) + len(m) >= self.capacity:
            if len(s) >= self._s_cap or not m:
                self._evict_s()
            else:
                self._evict_m()
        if key in self._g:
            del self._g[key]
            m[key] = 0
        else:
            s[key] = 0
        return False

    def remove(self, key: Hashable) -> bool:
        if self._s.pop(key, None) is not None:
            return True
        return self._m.pop(key, None) is not None

    def keys(self) -> Iterator[Hashable]:
        return chain(self._s, self._m)

    def __len__(self) -> int:
        return len(self._s) + len(self._m)

    def __contains__(self, key: Hashable) -> bool:
        return key in self._s or key in self._m
