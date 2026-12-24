"""Replay a trace against several policies at several cache sizes."""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from cachesim.errors import InputError, UsageError
from cachesim.mrc import StackDistanceCounter
from cachesim.policies import Policy, canonical_name, compute_next_use, make_policy
from cachesim.trace import TraceReader


@dataclass
class TraceSummary:
    """Facts about the trace itself, independent of any policy."""

    path: str
    format: str
    requests: int
    unique_keys: int | None  # None when no pre-scan was needed
    total_bytes: int | None  # None when the trace has no sizes
    malformed: int
    malformed_examples: list[str] = field(default_factory=list)


@dataclass
class Result:
    """One (policy, cache size) cell of the result table."""

    policy: str
    capacity: int
    requests: int
    misses: int
    bytes_total: int | None
    bytes_missed: int | None
    seconds: float

    @property
    def miss_ratio(self) -> float:
        return self.misses / self.requests if self.requests else 0.0

    @property
    def byte_miss_ratio(self) -> float | None:
        if not self.bytes_total:
            return None
        return (self.bytes_missed or 0) / self.bytes_total

    @property
    def requests_per_second(self) -> float | None:
        return self.requests / self.seconds if self.seconds > 0 else None

    def to_dict(self) -> dict:
        return {
            "policy": self.policy,
            "capacity": self.capacity,
            "requests": self.requests,
            "misses": self.misses,
            "miss_ratio": self.miss_ratio,
            "bytes_total": self.bytes_total,
            "bytes_missed": self.bytes_missed,
            "byte_miss_ratio": self.byte_miss_ratio,
            "seconds": self.seconds,
            "requests_per_second": self.requests_per_second,
        }


@dataclass
class Report:
    """Everything one ``cachesim run`` produced."""

    trace: TraceSummary
    policies: list[str]
    capacities: list[int]
    results: list[Result]
    #: full LRU curve from Mattson's algorithm: (cache size, miss ratio); may be empty
    lru_curve: list[tuple[int, float]] = field(default_factory=list)

    def get(self, policy: str, capacity: int) -> Result:
        for r in self.results:
            if r.policy == policy and r.capacity == capacity:
                return r
        raise KeyError((policy, capacity))

    def to_dict(self) -> dict:
        return {
            "trace": {
                "path": self.trace.path,
                "format": self.trace.format,
                "requests": self.trace.requests,
                "unique_keys": self.trace.unique_keys,
                "total_bytes": self.trace.total_bytes,
                "malformed": self.trace.malformed,
                "malformed_examples": self.trace.malformed_examples,
            },
            "policies": self.policies,
            "capacities": self.capacities,
            "results": [r.to_dict() for r in self.results],
            "lru_curve": [[c, m] for c, m in self.lru_curve],
        }


def _replay(policy: Policy, keys: list, sizes: list | None) -> tuple[int, int]:
    """The hot loop: feed one batch to one policy, count misses and missed bytes."""
    access = policy.access
    misses = 0
    if sizes is None:
        for key in keys:
            if not access(key):
                misses += 1
        return misses, 0
    missed_bytes = 0
    for key, size in zip(keys, sizes, strict=True):
        if not access(key):
            misses += 1
            missed_bytes += size
    return misses, missed_bytes


def capacities_from_fractions(fractions: Sequence[float], unique_keys: int) -> list[int]:
    """Turn "fraction of the distinct keys" into cache sizes (at least 1, no repeats)."""
    out: list[int] = []
    for f in fractions:
        if not 0 < f <= 1:
            raise UsageError(f"size fractions must be in (0, 1], got {f}")
        c = max(1, int(unique_keys * f))
        if c not in out:
            out.append(c)
    return sorted(out)


def simulate(
    reader: TraceReader,
    policies: Sequence[str],
    capacities: Sequence[int] | None = None,
    fractions: Sequence[float] | None = None,
    *,
    batch_size: int = 65536,
    lru_curve: bool = False,
    progress: Callable[[str], None] | None = None,
) -> Report:
    """Run every policy at every cache size over the trace in ``reader``.

    Give either absolute ``capacities`` (in objects) or ``fractions`` of the
    number of distinct keys. The trace is streamed in batches: each batch is
    read once and then replayed against every (policy, size) pair, so memory
    is one batch plus the caches themselves.

    A first pass over the trace is made only when something needs it:
    ``fractions`` (needs the number of distinct keys), the ``opt`` policy
    (needs each request's next use: 8 bytes per request), or ``lru_curve``
    (Mattson's one-pass LRU curve).
    """
    names = []
    for p in policies:
        name = canonical_name(p)
        if name not in names:
            names.append(name)
    if not names:
        raise UsageError("no policies selected")
    if (capacities is None) == (fractions is None):
        raise UsageError("give cache sizes either as absolute numbers or as fractions, not both")
    if capacities is not None:
        caps = sorted({int(c) for c in capacities})
        if not caps or caps[0] < 1:
            raise UsageError("cache sizes must be whole numbers >= 1")
    else:
        caps = []

    say = progress or (lambda _msg: None)
    need_opt = "opt" in names
    unique: int | None = None
    next_use = None
    curve: list[tuple[int, float]] = []

    if need_opt or fractions is not None or lru_curve:
        say("pass 1: scanning the trace")
        if need_opt:
            next_use = compute_next_use(reader.keys())
            n = len(next_use)
            unique = sum(1 for i, v in enumerate(next_use) if v >= n)
        if lru_curve:
            counter = StackDistanceCounter()
            for keys, _ in reader.batches(batch_size):
                counter.feed(keys)
            curve = counter.curve(max_points=256)
            unique = counter.unique_keys
        elif unique is None:
            seen: set = set()
            for keys, _ in reader.batches(batch_size):
                seen.update(keys)
            unique = len(seen)
            del seen
        if unique == 0:
            raise InputError(f"{reader.path}: the trace has no requests")
        if fractions is not None:
            caps = capacities_from_fractions(fractions, unique)

    cells: list[tuple[str, int, Policy]] = []
    for name in names:
        for c in caps:
            if name == "opt":
                cells.append((name, c, make_policy(name, c, next_use=next_use)))
            else:
                cells.append((name, c, make_policy(name, c)))
    misses = [0] * len(cells)
    missed_bytes = [0] * len(cells)
    seconds = [0.0] * len(cells)
    total_requests = 0
    total_bytes = 0
    clock = time.perf_counter

    say(f"replaying against {len(cells)} caches")
    for keys, sizes in reader.batches(batch_size):
        total_requests += len(keys)
        if sizes is not None:
            total_bytes += sum(sizes)
        for i, (_, _, policy) in enumerate(cells):
            t0 = clock()
            m, b = _replay(policy, keys, sizes)
            seconds[i] += clock() - t0
            misses[i] += m
            missed_bytes[i] += b
    if total_requests == 0:
        raise InputError(f"{reader.path}: the trace has no requests")
    if next_use is not None and total_requests != len(next_use):
        raise InputError(f"{reader.path}: the trace changed between the two passes")

    has_sizes = reader.has_sizes
    results = [
        Result(
            policy=name,
            capacity=c,
            requests=total_requests,
            misses=misses[i],
            bytes_total=total_bytes if has_sizes else None,
            bytes_missed=missed_bytes[i] if has_sizes else None,
            seconds=seconds[i],
        )
        for i, (name, c, _) in enumerate(cells)
    ]
    summary = TraceSummary(
        path=reader.path,
        format=reader.format,
        requests=total_requests,
        unique_keys=unique,
        total_bytes=total_bytes if has_sizes else None,
        malformed=reader.stats.malformed,
        malformed_examples=list(reader.stats.examples),
    )
    return Report(trace=summary, policies=names, capacities=caps, results=results, lru_curve=curve)
