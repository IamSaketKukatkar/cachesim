"""The headline correctness check: fast policies against the slow references."""

import random

import pytest

from cachesim.policies import POLICY_NAMES, compute_next_use, make_policy
from cachesim.policies.arc import ARC
from cachesim.policies.s3fifo import S3FIFO
from cachesim.reference import REFERENCES, optimal_misses_exhaustive
from cachesim.selfcheck import check_lru_properties, check_trace, run_selfcheck
from cachesim.synth import GENERATORS, make_trace
from cachesim.trace import open_trace
from tests.conftest import CLOUDPHYSICS, OLTP, TWITTER


def test_every_policy_has_a_reference():
    assert set(REFERENCES) == set(POLICY_NAMES)


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_fast_policies_match_references_on_generated_traces(seed):
    """3 x 420 traces x 11 policies, all 7 trace patterns, cache sizes 1 to 120."""
    result = run_selfcheck(traces=420, seed=seed, max_requests=300)
    assert result.failures == []
    assert result.traces == 420
    assert result.comparisons == 420 * len(POLICY_NAMES)
    assert set(result.by_kind) == set(GENERATORS)
    assert result.exhaustive_checks == 84


@pytest.mark.parametrize("path", [OLTP, TWITTER, CLOUDPHYSICS])
@pytest.mark.parametrize("capacity", [5, 64])
def test_fast_policies_match_references_on_real_trace_samples(path, capacity):
    kwargs = {"key_col": "object"} if path == TWITTER else {}
    keys = list(open_trace(path, limit=2500, **kwargs).keys())
    assert len(keys) == 2500
    assert check_trace(keys, capacity) == []


@pytest.mark.parametrize("path", [OLTP, TWITTER, CLOUDPHYSICS])
def test_opt_is_never_beaten_on_real_trace_samples(path):
    kwargs = {"key_col": "object"} if path == TWITTER else {}
    keys = list(open_trace(path, **kwargs).keys())
    for capacity in (10, 300):
        opt = make_policy("opt", capacity, next_use=compute_next_use(keys))
        best = sum(not opt.access(k) for k in keys)
        for name in POLICY_NAMES[:-1]:
            policy = make_policy(name, capacity)
            assert sum(not policy.access(k) for k in keys) >= best, name


def test_belady_equals_exhaustive_search_on_many_tiny_traces():
    rng = random.Random(11)
    for _ in range(300):
        capacity = rng.choice((1, 2, 3))
        keys = [rng.randrange(capacity + 3) for _ in range(rng.randrange(1, 16))]
        opt = make_policy("opt", capacity, next_use=compute_next_use(keys))
        assert sum(not opt.access(k) for k in keys) == optimal_misses_exhaustive(keys, capacity)


def test_lru_inclusion_and_mattson_on_adversarial_traces():
    rng = random.Random(5)
    for kind in GENERATORS:
        trace = make_trace(kind, 600, 30, rng)
        assert check_lru_properties(trace, 40) == [], kind


# -- does the checker actually catch bugs? Break things on purpose. ----------


def test_checker_catches_a_wrong_arc_adaptation_rule(monkeypatch):
    original = ARC._replace

    def buggy(self, hit_in_b2):
        return original(self, not hit_in_b2)  # tie-break flipped

    monkeypatch.setattr(ARC, "_replace", buggy)
    result = run_selfcheck(traces=200, seed=1, max_requests=300)
    assert not result.ok
    assert any("arc" in f for f in result.failures)


def test_checker_catches_an_off_by_one_in_s3fifo(monkeypatch):
    original = S3FIFO.access

    def buggy(self, key):
        hit = original(self, key)
        if not hit and key in self._s and len(self._s) > 1:
            self._s[key] = 1  # new keys wrongly start with one recorded hit
        return hit

    monkeypatch.setattr(S3FIFO, "access", buggy)
    result = run_selfcheck(traces=200, seed=1, max_requests=300)
    assert any("s3fifo" in f for f in result.failures)


def test_checker_catches_a_policy_that_beats_opt():
    trace = [1, 2, 3, 1, 2, 3]
    assert check_trace(trace, 2) == []
    # Hand the checker a miss table where LRU claims fewer misses than OPT can have.
    from cachesim import selfcheck

    real = selfcheck._make

    def fake(name, capacity, tr):
        if name == "lru":
            return make_policy("lru", 3)  # a bigger cache in disguise
        return real(name, capacity, tr)

    selfcheck._make = fake
    try:
        problems = check_trace(trace, 2, policies=("lru", "opt"))
    finally:
        selfcheck._make = real
    assert problems  # caught either as a reference mismatch or as "fewer than opt"
