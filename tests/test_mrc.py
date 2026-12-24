"""Mattson's stack algorithm against direct LRU simulation."""

import random

import pytest

from cachesim.mrc import StackDistanceCounter, lru_miss_counts
from cachesim.policies import make_policy
from cachesim.trace import open_trace
from tests.conftest import CLOUDPHYSICS, OLTP, TWITTER


def direct_lru_misses(keys, capacity):
    lru = make_policy("lru", capacity)
    return sum(not lru.access(k) for k in keys)


def test_stack_distances_of_a_worked_example():
    counter = StackDistanceCounter()
    counter.feed(["a", "b", "c", "a", "a", "b"])
    # a..a spans {b, c, a} = 3; a,a = 1; b..b spans {c, a, b} = 3
    assert counter.histogram == [0, 1, 0, 2]
    assert counter.cold_misses == 3
    assert counter.misses_at([1, 2, 3, 99]) == {1: 5, 2: 5, 3: 3, 99: 3}


@pytest.mark.parametrize("path", [OLTP, TWITTER, CLOUDPHYSICS])
def test_one_pass_equals_direct_simulation_on_real_samples(path):
    kwargs = {"key_col": "object"} if path == TWITTER else {}
    keys = list(open_trace(path, **kwargs).keys())
    sizes = [1, 2, 3, 10, 57, 100, 500, 1000, 4000, 100000]
    predicted = lru_miss_counts(keys, sizes)
    for c in sizes:
        assert predicted[c] == direct_lru_misses(keys, c), c


def test_renumbering_keeps_distances_exact():
    """A tiny tree forces many compactions; the answers must not change."""
    rng = random.Random(9)
    keys = [int(300 * rng.random() ** 2) for _ in range(20000)]
    small = StackDistanceCounter(initial_slots=4)
    big = StackDistanceCounter(initial_slots=1 << 16)
    for start in range(0, len(keys), 777):  # fed in uneven batches
        small.feed(keys[start : start + 777])
    big.feed(keys)
    assert small.histogram == big.histogram
    assert small.cold_misses == big.cold_misses == len(set(keys))
    assert small._slots < 4096  # memory follows distinct keys (300), not requests (20000)
    for c in (1, 7, 50, 299, 300):
        assert small.misses_at([c])[c] == direct_lru_misses(keys, c)


def test_curve_is_non_increasing_and_ends_at_the_cold_miss_ratio():
    rng = random.Random(2)
    keys = [rng.randrange(500) for _ in range(5000)]
    counter = StackDistanceCounter()
    counter.feed(keys)
    curve = counter.curve()
    assert [c for c, _ in curve] == list(range(1, counter.unique_keys + 1))
    ratios = [m for _, m in curve]
    assert all(a >= b for a, b in zip(ratios, ratios[1:], strict=False))
    assert ratios[-1] == pytest.approx(counter.unique_keys / len(keys))
    thin = counter.curve(max_points=12)
    assert len(thin) <= 13
    assert thin[0][0] == 1
    assert thin[-1][0] == counter.unique_keys
    assert all(dict(curve)[c] == m for c, m in thin)


def test_empty_and_degenerate_inputs():
    counter = StackDistanceCounter()
    counter.feed([])
    assert counter.curve() == []
    assert counter.misses_at([5]) == {5: 0}
    with pytest.raises(ValueError):
        counter.misses_at([0])
    counter.feed(["only"] * 10)
    assert counter.misses_at([1]) == {1: 1}
    with pytest.raises(ValueError):
        counter.curve(max_points=1)
    counter.feed(range(100))
    assert len(counter.curve(max_points=5)) <= 6
