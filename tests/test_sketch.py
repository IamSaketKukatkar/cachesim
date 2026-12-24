"""The Count-Min sketch and doorkeeper behind W-TinyLFU."""

import random
import subprocess
import sys
from collections import Counter

from cachesim.policies import make_policy
from cachesim.policies.sketch import FrequencySketch, stable_hash


def test_estimate_never_undercounts_before_a_reset():
    rng = random.Random(4)
    sketch = FrequencySketch(4096)  # sample size 40960, so no reset below
    truth = Counter()
    for _ in range(20000):
        key = int(2000 * rng.random() ** 2)
        sketch.increment(key)
        truth[key] += 1
    assert sketch.resets == 0
    for key, count in truth.items():
        # The doorkeeper absorbs the first request and counters stop at 15.
        assert sketch.estimate(key) >= min(count, 16)


def test_estimates_are_close_for_a_lightly_loaded_sketch():
    sketch = FrequencySketch(1024)
    for key in range(100):
        for _ in range(key % 5 + 1):
            sketch.increment(key)
    exact = sum(sketch.estimate(k) == k % 5 + 1 for k in range(100))
    assert exact >= 95
    assert sketch.estimate("never seen") == 0


def test_counters_saturate_and_reset_halves_them():
    sketch = FrequencySketch(16)  # sample size 160
    for _ in range(100):
        sketch.increment("hot")
    assert sketch.estimate("hot") == 16  # 15 in the counters + 1 for the doorkeeper
    for i in range(60):
        sketch.increment(f"filler-{i}")
    assert sketch.resets == 1
    assert sketch.estimate("hot") == 7  # 15 // 2, and the doorkeeper was cleared
    assert sketch.estimate("filler-0") == 0


def test_stable_hash_is_deterministic_for_every_key_type():
    assert stable_hash(5) == 5
    assert stable_hash(-1) == (1 << 64) - 1
    assert stable_hash("abc") == stable_hash("abc") != stable_hash("abd")
    assert stable_hash("é🚀") == stable_hash("é🚀")
    assert stable_hash(b"abc") == stable_hash("abc")
    assert stable_hash(("a", 1)) == stable_hash(("a", 1))
    assert stable_hash("\ud800") >= 0  # a lone surrogate must not raise


def test_wtinylfu_gives_the_same_answer_whatever_the_hash_seed():
    """str hashes change per process; the sketch must not depend on them."""
    code = (
        "from cachesim.policies import make_policy\n"
        "p = make_policy('wtinylfu', 50)\n"
        "print(sum(p.access('key-%d' % ((i * i * 7919) % 211)) for i in range(5000)))\n"
    )
    outputs = set()
    for seed in ("0", "1", "12345"):
        env = {"PYTHONHASHSEED": seed, "PYTHONPATH": ".", "SYSTEMROOT": "C:\\Windows"}
        done = subprocess.run(
            [sys.executable, "-c", code], capture_output=True, text=True, env=env, check=True
        )
        outputs.add(done.stdout.strip())
    assert len(outputs) == 1


def test_admission_filter_protects_hot_keys_from_a_scan():
    """LRU loses its hot keys to a long scan of new keys; W-TinyLFU does not."""
    hot = list(range(20))
    scan = list(range(1000, 1400))
    trace = hot * 50 + scan + hot

    def tail_hits(name):
        policy = make_policy(name, 40)
        return sum([policy.access(k) for k in trace][-20:])

    assert tail_hits("lru") == 0
    assert tail_hits("wtinylfu") >= 18  # the key sitting in the 1-slot window may lose
