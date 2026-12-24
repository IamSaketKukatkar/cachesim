"""The real in-process cache: values, TTL, counters, locking."""

import threading

import pytest

from cachesim import Cache, ThreadSafeCache
from cachesim.errors import UsageError
from cachesim.policies import ONLINE_POLICY_NAMES


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.mark.parametrize("policy", ONLINE_POLICY_NAMES)
def test_basic_get_put_and_capacity_for_every_policy(policy):
    cache = Cache(8, policy=policy)
    for i in range(100):
        cache.put(i, str(i))
        assert cache.get(i) == str(i)
        assert len(cache) <= 8
    assert len(cache) == 8
    stats = cache.stats()
    assert stats["hits"] == 100
    assert stats["evictions"] == 92
    assert stats["size"] == 8
    assert stats["policy"] == policy


def test_get_miss_returns_default_and_counts():
    cache = Cache(2)
    assert cache.get("nope") is None
    assert cache.get("nope", 42) == 42
    assert cache.stats()["misses"] == 2
    assert cache.stats()["hit_ratio"] == 0.0


def test_put_overwrites_without_evicting():
    cache = Cache(2)
    cache.put("a", 1)
    cache.put("b", 2)
    cache.put("a", 3)
    assert (cache.get("a"), cache.get("b"), len(cache)) == (3, 2, 2)
    assert cache.evictions == 0


def test_none_is_a_storable_value():
    cache = Cache(2)
    cache.put("k", None)
    assert "k" in cache
    assert cache.get("k", "default") is None
    assert cache.get_or_load("k", lambda: "loaded") is None


def test_lru_eviction_order_and_callback():
    gone = []
    cache = Cache(2, policy="lru", on_evict=lambda k, v: gone.append((k, v)))
    cache.put("a", 1)
    cache.put("b", 2)
    cache.get("a")
    cache.put("c", 3)
    assert gone == [("b", 2)]
    assert "a" in cache and "c" in cache and "b" not in cache


def test_ttl_expires_lazily_and_counts():
    clock = FakeClock()
    cache = Cache(4, ttl=10, timer=clock)
    cache.put("a", 1)
    cache.put("forever", 2, ttl=float("inf"))
    clock.now += 9.9
    assert cache.get("a") == 1
    clock.now += 0.2
    assert "a" not in cache
    assert len(cache) == 2  # still stored until someone looks
    assert cache.get("a") is None
    assert len(cache) == 1
    assert cache.expirations == 1
    clock.now += 10_000
    assert cache.get("forever") == 2


def test_put_refreshes_the_deadline_and_per_key_ttl_wins():
    clock = FakeClock()
    cache = Cache(4, ttl=10, timer=clock)
    cache.put("a", 1)
    clock.now += 8
    cache.put("a", 2)  # new deadline: now + 10
    cache.put("short", 1, ttl=1)
    clock.now += 8
    assert cache.get("a") == 2
    assert cache.get("short") is None


def test_purge_expired_and_delete_and_clear():
    clock = FakeClock()
    cache = Cache(10, policy="arc", timer=clock)
    for i in range(6):
        cache.put(i, i, ttl=5 if i % 2 else None)
    clock.now += 6
    assert cache.purge_expired() == 3
    assert sorted(k for k in range(6) if k in cache) == [0, 2, 4]
    assert cache.delete(0) is True
    assert cache.delete(0) is False
    cache.clear()
    assert len(cache) == 0
    cache.put("again", 1)  # the policy's state was cleared too
    assert cache.get("again") == 1


def test_expired_entry_can_be_overwritten():
    clock = FakeClock()
    cache = Cache(2, policy="s3fifo", ttl=1, timer=clock)
    cache.put("a", 1)
    clock.now += 5
    cache.put("a", 2)
    assert cache.get("a") == 2
    assert cache.expirations == 1


@pytest.mark.parametrize("bad", [0, -1, "5", float("nan"), True])
def test_bad_ttl_is_rejected(bad):
    with pytest.raises(UsageError, match="ttl"):
        Cache(2, ttl=bad)
    with pytest.raises(UsageError, match="ttl"):
        Cache(2).put("k", 1, ttl=bad)


def test_opt_and_unknown_policies_are_rejected():
    with pytest.raises(UsageError, match="future"):
        Cache(2, policy="opt")
    with pytest.raises(UsageError, match="unknown policy"):
        Cache(2, policy="magic")
    with pytest.raises(UsageError, match="capacity"):
        Cache(0)


def test_get_or_load_calls_the_loader_once():
    calls = []
    cache = Cache(2, policy="sieve")

    def loader():
        calls.append(1)
        return "value"

    assert cache.get_or_load("k", loader) == "value"
    assert cache.get_or_load("k", loader) == "value"
    assert len(calls) == 1


@pytest.mark.parametrize("policy", ["lru", "arc", "sieve", "s3fifo", "wtinylfu", "lirs"])
def test_thread_safe_cache_survives_concurrent_use(policy):
    cache = ThreadSafeCache(64, policy=policy)
    errors = []

    def worker(seed):
        try:
            x = seed
            for _ in range(4000):
                x = (x * 1103515245 + 12345) % 2147483648
                key = x % 200
                if x % 3 == 0:
                    cache.put(key, key * 2)
                elif x % 17 == 0:
                    cache.delete(key)
                else:
                    value = cache.get(key)
                    assert value is None or value == key * 2
        except Exception as exc:  # surfaced in the main thread below
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i + 1,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert len(cache) <= 64
    stats = cache.stats()
    assert stats["size"] == len(cache._data) == len(cache._policy)
    assert set(cache._data) == set(cache._policy.keys())


def test_thread_safe_get_or_load_never_loads_a_key_twice():
    cache = ThreadSafeCache(4)
    calls = []
    barrier = threading.Barrier(6)

    def worker():
        barrier.wait()
        cache.get_or_load("k", lambda: calls.append(1) or "v")

    threads = [threading.Thread(target=worker) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(calls) == 1
