"""SIEVE."""

from __future__ import annotations

from collections.abc import Hashable, Iterator

from cachesim.policies.base import Policy

# A queue node is a small list: [prev, next, key, visited].
# "prev" points towards the head (newer keys), "next" towards the tail (older).
_PREV, _NEXT, _KEY, _VISITED = 0, 1, 2, 3


class Sieve(Policy):
    """SIEVE: one FIFO queue, one bit per key, and a hand that does not reset.

    Yazhuo Zhang, Juncheng Yang, Yao Yue, Ymir Vigfusson and K. V. Rashmi,
    "SIEVE is Simpler than LRU: an Efficient Turn-Key Eviction Algorithm for
    Web Caches", NSDI 2024
    (https://www.usenix.org/system/files/nsdi24-zhang-yazhuo.pdf), Algorithm 1.

    A hit only sets the key's ``visited`` bit; nothing moves. To evict, the
    hand walks from the tail towards the head: a visited key has its bit
    cleared and stays *where it is*, the first unvisited key is evicted, and
    the hand stays there for next time. New keys go in at the head. The
    difference from CLOCK is that survivors are not moved to the head, so new
    keys and old survivors stay separated.
    """

    name = "sieve"
    citation = "SIEVE: Zhang, Yang, Yue, Vigfusson and Rashmi, NSDI 2024"

    def __init__(self, capacity: int) -> None:
        super().__init__(capacity)
        self._nodes: dict[Hashable, list] = {}
        self._head: list | None = None
        self._tail: list | None = None
        self._hand: list | None = None

    def _unlink(self, node: list) -> None:
        prev, nxt = node[_PREV], node[_NEXT]
        if prev is None:
            self._head = nxt
        else:
            prev[_NEXT] = nxt
        if nxt is None:
            self._tail = prev
        else:
            nxt[_PREV] = prev

    def access(self, key: Hashable) -> bool:
        nodes = self._nodes
        node = nodes.get(key)
        if node is not None:
            node[_VISITED] = True
            return True
        if len(nodes) >= self.capacity:
            obj = self._hand
            if obj is None:
                obj = self._tail
            while obj[_VISITED]:
                obj[_VISITED] = False
                obj = obj[_PREV]
                if obj is None:
                    obj = self._tail
            self._hand = obj[_PREV]
            self._unlink(obj)
            del nodes[obj[_KEY]]
            self._evicted(obj[_KEY])
        head = self._head
        node = [None, head, key, False]
        if head is None:
            self._tail = node
        else:
            head[_PREV] = node
        self._head = node
        nodes[key] = node
        return False

    def remove(self, key: Hashable) -> bool:
        node = self._nodes.pop(key, None)
        if node is None:
            return False
        if self._hand is node:
            self._hand = node[_PREV]
        self._unlink(node)
        return True

    def keys(self) -> Iterator[Hashable]:
        return iter(self._nodes)

    def __len__(self) -> int:
        return len(self._nodes)

    def __contains__(self, key: Hashable) -> bool:
        return key in self._nodes
