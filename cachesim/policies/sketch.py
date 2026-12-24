"""A Count-Min sketch with a doorkeeper, for TinyLFU's frequency estimates.

Count-Min sketch: Graham Cormode and S. Muthukrishnan, "An improved data
stream summary: the count-min sketch and its applications", Journal of
Algorithms 55(1), 2005. Doorkeeper and the "reset" ageing step: Einziger,
Friedman and Manes, "TinyLFU: A Highly Efficient Cache Admission Policy",
ACM Transactions on Storage 13(4), 2017 (https://arxiv.org/abs/1512.00727),
sections 3.3 and 3.4.2.

Everything here is deterministic: integer keys are hashed with fixed
multipliers and other keys go through CRC-32 first, so two runs over the
same trace give the same answer whatever PYTHONHASHSEED is.
"""

from __future__ import annotations

import zlib
from collections.abc import Hashable

_MASK64 = (1 << 64) - 1
# Odd 64-bit constants for multiply-shift hashing (digits of well-known hash mixers).
_ROW_SEEDS = (
    0x9E3779B97F4A7C15,
    0xC2B2AE3D27D4EB4F,
    0x165667B19E3779F9,
    0xD6E8FEB86659FD93,
)
_DOOR_SEEDS = (0xFF51AFD7ED558CCD, 0xC4CEB9FE1A85EC53)
_HALVE = bytes(i >> 1 for i in range(256))
_COUNTER_MAX = 15  # the value a 4-bit counter can hold


def stable_hash(key: Hashable) -> int:
    """A 64-bit hash that does not change between interpreter runs."""
    if type(key) is int:
        return key & _MASK64
    if isinstance(key, str):
        data = key.encode("utf-8", "surrogatepass")
    elif isinstance(key, bytes | bytearray):
        data = bytes(key)
    else:
        data = repr(key).encode("utf-8", "backslashreplace")
    return zlib.crc32(data) | (zlib.adler32(data) << 32)


class FrequencySketch:
    """Approximate "how often was this key requested lately?" in fixed memory.

    * 4 rows of counters; a key touches one counter per row and its estimate
      is the smallest of the four. Collisions can only push an estimate up.
    * Counters stop at 15. One byte per counter is used instead of packing
      two 4-bit counters per byte: simpler and faster in Python, twice the
      memory.
    * Doorkeeper: a small Bloom filter in front. The first request for a key
      only sets doorkeeper bits; the counters see a key from its second
      request on. Most keys in real traces are requested once, so this keeps
      them out of the counters.
    * Reset: after ``sample_size`` additions every counter is halved and the
      doorkeeper is cleared, so old popularity fades.
    """

    def __init__(self, capacity: int, sample_factor: int = 10) -> None:
        if capacity < 1:
            raise ValueError("sketch capacity must be >= 1")
        bits = max(4, (capacity - 1).bit_length())
        self._width = 1 << bits
        self._shift = 64 - bits
        self._table = bytearray(4 * self._width)
        door_bits = bits + 2
        self._door_shift = 64 - door_bits
        self._door = bytearray(1 << door_bits)
        self.sample_size = max(16, sample_factor * capacity)
        self._additions = 0
        self.resets = 0

    def increment(self, key: Hashable) -> None:
        h = stable_hash(key)
        door = self._door
        dshift = self._door_shift
        d0 = ((h * 0xFF51AFD7ED558CCD) & _MASK64) >> dshift
        d1 = ((h * 0xC4CEB9FE1A85EC53) & _MASK64) >> dshift
        if door[d0] and door[d1]:
            table = self._table
            shift = self._shift
            width = self._width
            base = 0
            for seed in _ROW_SEEDS:
                i = base + (((h * seed) & _MASK64) >> shift)
                if table[i] < _COUNTER_MAX:
                    table[i] += 1
                base += width
        else:
            door[d0] = 1
            door[d1] = 1
        self._additions += 1
        if self._additions >= self.sample_size:
            self._reset()

    def estimate(self, key: Hashable) -> int:
        h = stable_hash(key)
        table = self._table
        shift = self._shift
        width = self._width
        best = _COUNTER_MAX
        base = 0
        for seed in _ROW_SEEDS:
            v = table[base + (((h * seed) & _MASK64) >> shift)]
            if v < best:
                best = v
            base += width
        dshift = self._door_shift
        door = self._door
        if (
            door[((h * _DOOR_SEEDS[0]) & _MASK64) >> dshift]
            and door[((h * _DOOR_SEEDS[1]) & _MASK64) >> dshift]
        ):
            best += 1
        return best

    def _reset(self) -> None:
        self._table = self._table.translate(_HALVE)
        self._door = bytearray(len(self._door))
        self._additions //= 2
        self.resets += 1
