"""Synthetic request generators. These are *not* real workloads.

They exist for two reasons: to stress the policies with patterns that are
known to break particular algorithms (used by ``cachesim selfcheck`` and the
tests), and to let you try the tool without downloading a trace
(``cachesim synth``). No headline number in the README comes from here.
"""

from __future__ import annotations

import bisect
import random
from collections.abc import Callable, Iterator
from itertools import accumulate, islice


def zipf(n: int, unique: int, alpha: float, rng: random.Random) -> Iterator[int]:
    """``n`` requests over ``unique`` keys; key k is requested with weight 1/k**alpha."""
    cumulative = list(accumulate(1.0 / (k**alpha) for k in range(1, unique + 1)))
    total = cumulative[-1]
    for _ in range(n):
        yield bisect.bisect_left(cumulative, rng.random() * total) + 1


def uniform(n: int, unique: int, rng: random.Random) -> Iterator[int]:
    for _ in range(n):
        yield rng.randrange(unique)


def loop(n: int, unique: int, rng: random.Random) -> Iterator[int]:
    """0, 1, ..., unique-1, 0, 1, ... : the pattern that defeats LRU when unique = cache + 1."""
    start = rng.randrange(unique)
    for i in range(n):
        yield (start + i) % unique


def scan_with_hot_set(n: int, unique: int, rng: random.Random) -> Iterator[int]:
    """A few hot keys, interrupted by long runs of keys that are never seen again."""
    hot = max(1, unique // 8)
    fresh = unique
    i = 0
    while i < n:
        for _ in range(rng.randrange(1, 3 * hot + 2)):
            if i >= n:
                return
            yield rng.randrange(hot)
            i += 1
        for _ in range(rng.randrange(1, unique + 2)):
            if i >= n:
                return
            yield fresh
            fresh += 1
            i += 1


def phase_change(n: int, unique: int, rng: random.Random) -> Iterator[int]:
    """The popular keys change completely every so often."""
    phase = 0
    i = 0
    while i < n:
        for _ in range(rng.randrange(unique, 6 * unique + 1)):
            if i >= n:
                return
            yield phase * unique + int(unique * rng.random() ** 3)
            i += 1
        phase += 1


def repeated_pairs(n: int, unique: int, rng: random.Random) -> Iterator[int]:
    """Each key is requested twice in a row and then much later: correlated references."""
    i = 0
    while i < n:
        key = rng.randrange(unique)
        for _ in range(rng.randrange(1, 4)):
            if i >= n:
                return
            yield key
            i += 1


def ghost_bounce(n: int, unique: int, rng: random.Random) -> Iterator[int]:
    """Walk a window back and forth so evicted keys return while still in ghost lists."""
    pos = 0
    step = 1
    for _ in range(n):
        yield pos + rng.randrange(3)
        pos += step
        if pos >= 2 * unique or pos <= 0:
            step = -step


GENERATORS: dict[str, Callable[[int, int, random.Random], Iterator[int]]] = {
    "uniform": uniform,
    "zipf": lambda n, u, rng: zipf(n, u, rng.choice((0.6, 0.9, 1.2)), rng),
    "loop": loop,
    "scan": scan_with_hot_set,
    "phase": phase_change,
    "pairs": repeated_pairs,
    "bounce": ghost_bounce,
}


def make_trace(kind: str, n: int, unique: int, rng: random.Random) -> list[int]:
    """A list of ``n`` keys of the named pattern."""
    return list(islice(GENERATORS[kind](n, max(1, unique), rng), n))
