"""Differential testing: fast policies against the slow references.

For each generated trace and cache size, every policy is replayed twice,
once with the fast implementation and once with the list-based reference
from :mod:`cachesim.reference`, and the two hit/miss sequences must be
identical request by request. On top of that, these properties are checked:

* a cache never holds more keys than its capacity, and the key that was
  just requested is always resident afterwards;
* Belady's MIN never has more misses than any other policy;
* Belady's MIN equals the true optimum found by exhaustive search (on the
  traces that are small enough to search);
* LRU inclusion: the keys in an LRU cache of size c are a subset of those in
  a cache of size c + 1;
* Mattson's one-pass stack algorithm gives exactly the miss count of a
  direct LRU simulation, at every cache size.
"""

from __future__ import annotations

import random
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from cachesim.mrc import StackDistanceCounter
from cachesim.policies import POLICY_NAMES, compute_next_use, make_policy
from cachesim.reference import REFERENCES, optimal_misses_exhaustive
from cachesim.synth import GENERATORS, make_trace


@dataclass
class SelfCheckResult:
    traces: int = 0
    requests: int = 0
    comparisons: int = 0  # (trace, policy, cache size) replays compared with a reference
    exhaustive_checks: int = 0
    by_kind: dict[str, int] = field(default_factory=dict)
    failures: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.failures

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "traces": self.traces,
            "requests": self.requests,
            "comparisons": self.comparisons,
            "exhaustive_checks": self.exhaustive_checks,
            "by_kind": self.by_kind,
            "failures": self.failures,
        }


def _make(name: str, capacity: int, trace: Sequence):
    if name == "opt":
        return make_policy(name, capacity, next_use=compute_next_use(trace))
    return make_policy(name, capacity)


def _make_ref(name: str, capacity: int, trace: Sequence):
    if name == "opt":
        return REFERENCES[name](capacity, trace)
    return REFERENCES[name](capacity)


def check_trace(
    trace: Sequence, capacity: int, policies: Sequence[str] = POLICY_NAMES
) -> list[str]:
    """Replay one trace at one cache size through every policy. Return problems found."""
    problems: list[str] = []
    misses: dict[str, int] = {}
    for name in policies:
        fast = _make(name, capacity, trace)
        ref = _make_ref(name, capacity, trace)
        count = 0
        ref_count = 0
        for i, key in enumerate(trace):
            hit = fast.access(key)
            expected = ref.access(key)
            if not hit:
                count += 1
            if not expected:
                ref_count += 1
            if name == "opt":
                continue  # ties may be broken differently; only the miss total must agree
            if hit != expected:
                problems.append(
                    f"{name} c={capacity}: request {i} (key {key!r}) was a "
                    f"{'hit' if hit else 'miss'} but the reference says "
                    f"{'hit' if expected else 'miss'}"
                )
                break
            if len(fast) > capacity:
                problems.append(f"{name} c={capacity}: holds {len(fast)} keys after request {i}")
                break
            if key not in fast:
                problems.append(f"{name} c={capacity}: key {key!r} not resident after request {i}")
                break
        else:
            if name == "opt":
                if count != ref_count:
                    problems.append(
                        f"opt c={capacity}: {count} misses, reference look-ahead has {ref_count}"
                    )
            elif set(fast.keys()) != ref.resident():
                problems.append(f"{name} c={capacity}: final cache contents differ from reference")
        misses[name] = count
    if "opt" in misses:
        for name, count in misses.items():
            if count < misses["opt"]:
                problems.append(
                    f"c={capacity}: {name} has {count} misses, fewer than opt ({misses['opt']})"
                )
    return problems


def _count_misses(policy, trace: Sequence) -> int:
    return sum(1 for key in trace if not policy.access(key))


def check_lru_properties(trace: Sequence, max_capacity: int) -> list[str]:
    """Mattson == direct LRU at every size, and the inclusion property."""
    problems: list[str] = []
    counter = StackDistanceCounter(initial_slots=8)  # tiny, so renumbering is exercised too
    counter.feed(trace)
    sizes = list(range(1, max_capacity + 1))
    predicted = counter.misses_at(sizes)
    caches = [make_policy("lru", c) for c in sizes]
    direct = [0] * len(sizes)
    for key in trace:
        for j, lru in enumerate(caches):
            if not lru.access(key):
                direct[j] += 1
        for j in range(len(caches) - 1):
            if not set(caches[j].keys()) <= set(caches[j + 1].keys()):
                problems.append(f"LRU inclusion broken between sizes {sizes[j]} and {sizes[j + 1]}")
                return problems
    for c, d in zip(sizes, direct, strict=True):
        if predicted[c] != d:
            problems.append(f"Mattson says {predicted[c]} LRU misses at c={c}, direct run has {d}")
    return problems


def run_selfcheck(
    traces: int = 1000,
    seed: int = 1,
    max_requests: int = 400,
    progress: Callable[[int], None] | None = None,
) -> SelfCheckResult:
    """Generate ``traces`` random and adversarial traces and check everything on each."""
    rng = random.Random(seed)
    kinds = list(GENERATORS)
    result = SelfCheckResult()
    for t in range(traces):
        kind = kinds[t % len(kinds)]
        capacity = rng.choice((1, 2, 3, 4, 5, 8, 13, 20, 50, 120))
        # Key spaces around the cache size are where eviction decisions matter most.
        unique = max(2, int(capacity * rng.choice((0.5, 1.1, 1.5, 2, 3, 6))) + rng.randrange(3))
        n = rng.randrange(20, max_requests + 1)
        trace = make_trace(kind, n, unique, rng)
        problems = check_trace(trace, capacity)
        result.comparisons += len(POLICY_NAMES)
        if t % 4 == 0:
            problems += check_lru_properties(trace, min(capacity + 3, 24))
        if t % 5 == 0:
            small_cap = rng.choice((1, 2, 3))
            small = make_trace(kind, rng.randrange(8, 19), small_cap + rng.randrange(1, 4), rng)
            best = optimal_misses_exhaustive(small, small_cap)
            got = _count_misses(_make("opt", small_cap, small), small)
            result.exhaustive_checks += 1
            if got != best:
                problems.append(f"opt c={small_cap}: {got} misses, exhaustive optimum is {best}")
        result.traces += 1
        result.requests += len(trace)
        result.by_kind[kind] = result.by_kind.get(kind, 0) + 1
        for p in problems:
            if len(result.failures) < 20:
                result.failures.append(f"trace {t} ({kind}, seed {seed}): {p}")
        if progress is not None and (t + 1) % 200 == 0:
            progress(t + 1)
    return result
