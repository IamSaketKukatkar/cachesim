"""Hand-worked examples and structural invariants for each policy."""

import random

import pytest

from cachesim.errors import UsageError
from cachesim.policies import (
    ARC,
    LIRS,
    ONLINE_POLICY_NAMES,
    POLICY_NAMES,
    S3FIFO,
    Belady,
    Sieve,
    TwoQ,
    canonical_name,
    compute_next_use,
    make_policy,
)


def hits(policy, keys):
    return "".join("H" if policy.access(k) else "." for k in keys)


def test_registry_has_all_eleven_policies_in_a_stable_order():
    assert POLICY_NAMES == (
        "fifo",
        "lru",
        "clock",
        "lfu",
        "2q",
        "arc",
        "lirs",
        "sieve",
        "s3fifo",
        "wtinylfu",
        "opt",
    )
    assert "opt" not in ONLINE_POLICY_NAMES


@pytest.mark.parametrize(
    ("typed", "name"),
    [("LRU", "lru"), (" S3-FIFO ", "s3fifo"), ("Belady", "opt"), ("W-TinyLFU", "wtinylfu")],
)
def test_names_are_case_insensitive_and_have_aliases(typed, name):
    assert canonical_name(typed) == name


def test_unknown_policy_is_a_usage_error():
    with pytest.raises(UsageError, match="unknown policy"):
        make_policy("mru", 10)


@pytest.mark.parametrize("bad", [0, -1, 2.5, "10", None, True])
@pytest.mark.parametrize("name", ONLINE_POLICY_NAMES)
def test_capacity_must_be_a_positive_whole_number(name, bad):
    with pytest.raises(UsageError, match="capacity"):
        make_policy(name, bad)


def test_fifo_ignores_hits_when_choosing_a_victim():
    # 1 is hit, but it is still the oldest insert, so 4 evicts it.
    assert hits(make_policy("fifo", 3), [1, 2, 3, 1, 4, 1]) == "...H.."


def test_lru_keeps_the_recently_used_key():
    # Same requests: the hit on 1 saves it, 2 is evicted instead.
    assert hits(make_policy("lru", 3), [1, 2, 3, 1, 4, 1, 2]) == "...H.H."


def test_clock_gives_a_referenced_key_a_second_chance():
    clock = make_policy("clock", 3)
    assert hits(clock, [1, 2, 3, 1, 4]) == "...H."
    assert set(clock.keys()) == {1, 3, 4}  # 1 was referenced, so 2 went instead
    assert hits(clock, [5]) == "."
    assert set(clock.keys()) == {1, 4, 5}  # 1 used up its second chance but 3 was older


def test_lfu_evicts_the_least_often_used_and_breaks_ties_by_age():
    lfu = make_policy("lfu", 3)
    assert hits(lfu, [1, 1, 2, 3, 4]) == ".H..."
    assert set(lfu.keys()) == {1, 3, 4}  # 2 and 3 both had count 1; 2 was older
    assert hits(lfu, [3, 5]) == "H."
    assert set(lfu.keys()) == {1, 3, 5}


def test_sieve_example_keeps_visited_keys_in_place():
    sieve = Sieve(3)
    assert hits(sieve, ["a", "b", "c", "a", "d"]) == "...H."
    # hand started at the tail (a): a was visited so it survives, b is evicted
    assert set(sieve.keys()) == {"a", "c", "d"}
    assert hits(sieve, ["e"]) == "."
    # the hand did not go back to the tail: it continued from c
    assert set(sieve.keys()) == {"a", "d", "e"}


def test_s3fifo_sends_one_hit_wonders_to_the_ghost_and_readmits_them_to_main():
    s3 = S3FIFO(10)  # small queue holds 1 key
    for key in range(10):
        s3.access(key)
    assert len(s3) == 10
    assert not s3.access(100)  # evicts the oldest key of S (never hit) into the ghost
    assert 0 not in s3
    assert not s3.access(0)  # ghost hit: straight into the main queue
    assert 0 in s3._m


def test_arc_ghost_hit_in_b1_grows_the_recency_target():
    arc = ARC(2)
    hits(arc, [1, 2, 1, 3])  # 2 is pushed out of T1 into the ghost list B1
    assert arc.p == 0
    assert not arc.access(2)  # ghost hit
    assert arc.p == 1
    assert 2 in arc
    assert len(arc) == 2


def test_arc_total_history_never_exceeds_twice_the_cache():
    rng = random.Random(7)
    arc = ARC(16)
    for _ in range(20000):
        arc.access(rng.randrange(200))
        assert len(arc._t1) + len(arc._b1) <= 16
        assert len(arc._t1) + len(arc._t2) + len(arc._b1) + len(arc._b2) <= 32
        assert 0 <= arc.p <= 16


def test_2q_promotes_only_after_a_ghost_hit():
    q = TwoQ(4)  # Kin = 1, Kout = 2
    hits(q, [1, 2, 3, 4, 5])
    assert 1 not in q  # fell out of A1in, remembered in A1out
    assert not q.access(1)  # the ghost hit is still a miss...
    assert 1 in q._am  # ...but the key now lives in the main LRU


def test_lirs_ghost_count_is_capped_by_default_and_unbounded_on_request():
    capped = LIRS(10)
    paper = LIRS(10, ghost_factor=None)
    for key in range(5000):
        capped.access(key)
        paper.access(key)
    assert len(capped._ghosts) <= 20
    assert len(paper._ghosts) > 1000  # the paper's stack keeps every ghost above the oldest LIR


def test_lirs_loop_larger_than_the_cache_is_where_it_beats_lru():
    keys = [i % 12 for i in range(1200)]  # loop over 12 keys with 10 slots
    lru = hits(make_policy("lru", 10), keys).count("H")
    lirs = hits(make_policy("lirs", 10), keys).count("H")
    assert lru == 0  # LRU always evicts exactly the key that is needed next
    assert lirs > 800


def test_compute_next_use_points_at_the_next_request_for_the_same_key():
    nxt = compute_next_use(["a", "b", "a", "c", "b", "a"])
    assert list(nxt[:3]) == [2, 4, 5]
    assert all(v >= 6 for v in nxt[3:])  # never requested again
    assert len(set(nxt)) == 6  # no ties


def test_belady_textbook_example():
    keys = [7, 0, 1, 2, 0, 3, 0, 4, 2, 3, 0, 3, 2, 1, 2, 0, 1, 7, 0, 1]
    opt = Belady(3, compute_next_use(keys))
    assert sum(not opt.access(k) for k in keys) == 9  # the classic operating-systems answer


def test_belady_needs_the_future_and_refuses_extra_requests():
    with pytest.raises(UsageError, match="whole trace"):
        make_policy("opt", 3)
    opt = Belady(1, compute_next_use([1]))
    opt.access(1)
    with pytest.raises(UsageError, match="more requests"):
        opt.access(1)


def test_belady_heap_stays_bounded_on_a_hit_heavy_trace():
    keys = [i % 4 for i in range(50000)]
    opt = Belady(8, compute_next_use(keys))
    for k in keys:
        opt.access(k)
    assert len(opt._heap) <= opt._heap_limit + 1


@pytest.mark.parametrize("name", ONLINE_POLICY_NAMES)
@pytest.mark.parametrize("capacity", [1, 2, 7, 64])
def test_invariants_with_random_requests_and_removals(name, capacity):
    """Never over capacity; contains/len/keys agree; evictions are reported exactly."""
    rng = random.Random(capacity * 31 + len(name))
    policy = make_policy(name, capacity)
    evicted = []
    policy.on_evict = evicted.append
    shadow = set()
    for _ in range(6000):
        key = rng.randrange(capacity * 4 + 2)
        if rng.random() < 0.1:
            assert policy.remove(key) == (key in shadow)
            shadow.discard(key)
        else:
            hit = policy.access(key)
            assert hit == (key in shadow)
            shadow.add(key)
            for gone in evicted:
                shadow.remove(gone)
            evicted.clear()
        assert key in policy or key not in shadow
        assert len(policy) == len(shadow) <= capacity
    assert set(policy.keys()) == shadow
    assert all((k in policy) == (k in shadow) for k in range(capacity * 4 + 2))


@pytest.mark.parametrize("name", ONLINE_POLICY_NAMES)
def test_keys_can_be_any_hashable_including_unicode_and_tuples(name):
    policy = make_policy(name, 3)
    keys = ["héllo", "日本語", "🚀", ("user", 42), b"raw", 3.5, None, -7, "héllo", "🚀"]
    for key in keys:
        policy.access(key)
        assert key in policy
    assert len(policy) <= 3


@pytest.mark.parametrize("name", ONLINE_POLICY_NAMES)
def test_a_single_repeated_key_is_one_miss_then_all_hits(name):
    policy = make_policy(name, 5)
    assert hits(policy, ["k"] * 50) == "." + "H" * 49


@pytest.mark.parametrize("name", ONLINE_POLICY_NAMES)
def test_cache_at_least_as_large_as_the_key_space_only_misses_once_per_key(name):
    rng = random.Random(3)
    keys = [rng.randrange(40) for _ in range(4000)]
    policy = make_policy(name, 40)
    misses = sum(not policy.access(k) for k in keys)
    assert misses == len(set(keys))
