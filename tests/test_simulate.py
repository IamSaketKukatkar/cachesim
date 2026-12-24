"""The simulator: numbers on real samples, sizes, and error cases."""

import pytest

from cachesim.errors import InputError, UsageError
from cachesim.policies import POLICY_NAMES
from cachesim.simulate import capacities_from_fractions, simulate
from cachesim.trace import open_trace
from tests.conftest import CLOUDPHYSICS, OLTP, TWITTER

# Miss counts on the first 20,000 OLTP requests at 100 and 1,000 slots, recorded from
# this code on 2026-12-24 after it matched the ARC paper's table on the full trace.
OLTP_MISSES = {
    "fifo": (18613, 14832),
    "lru": (18615, 14095),
    "clock": (18612, 14422),
    "lfu": (19113, 13767),
    "2q": (18568, 13131),
    "arc": (18419, 12800),
    "lirs": (18694, 13651),
    "sieve": (19113, 13767),
    "s3fifo": (18299, 12774),
    "wtinylfu": (17984, 13803),
    "opt": (15106, 10180),
}


def test_known_miss_counts_on_the_real_oltp_sample():
    report = simulate(open_trace(OLTP), POLICY_NAMES, [100, 1000])
    assert report.trace.requests == 20000
    assert report.capacities == [100, 1000]
    for name, expected in OLTP_MISSES.items():
        got = (report.get(name, 100).misses, report.get(name, 1000).misses)
        assert got == expected, name
    assert report.get("lru", 100).bytes_total == 20000 * 512
    assert report.get("lru", 100).byte_miss_ratio == pytest.approx(18615 / 20000)


def test_byte_miss_ratio_uses_object_sizes():
    report = simulate(open_trace(TWITTER, key_col="object", size_col="size"), ["lru", "opt"], [50])
    lru = report.get("lru", 50)
    assert (lru.misses, lru.bytes_total, lru.bytes_missed) == (3068, 1005017, 669016)
    assert lru.byte_miss_ratio == pytest.approx(0.665676, abs=1e-6)
    assert report.get("opt", 50).misses == 2266
    assert report.trace.total_bytes == 1005017


def test_trace_without_sizes_has_no_byte_numbers():
    report = simulate(open_trace(TWITTER, key_col="object"), ["lru"], [50])
    result = report.get("lru", 50)
    assert result.bytes_total is None and result.byte_miss_ratio is None
    assert report.trace.total_bytes is None
    assert report.trace.unique_keys is None  # no pre-scan was needed


def test_fractions_are_turned_into_sizes_from_the_distinct_key_count():
    report = simulate(open_trace(CLOUDPHYSICS), ["lru", "arc"], fractions=[0.01, 0.1, 1.0])
    unique = report.trace.unique_keys
    assert unique == len(set(open_trace(CLOUDPHYSICS).keys()))
    assert report.capacities == [unique // 100, unique // 10, unique]
    full = report.get("lru", unique)
    assert full.misses == unique  # a cache as big as the key space only has cold misses


def test_capacities_from_fractions_edge_cases():
    assert capacities_from_fractions([0.001, 0.002, 0.5], 100) == [1, 50]
    with pytest.raises(UsageError):
        capacities_from_fractions([0], 100)
    with pytest.raises(UsageError):
        capacities_from_fractions([1.5], 100)


def test_lru_curve_matches_the_simulated_lru_points():
    report = simulate(open_trace(OLTP), ["lru"], [10, 100, 1000], lru_curve=True)
    assert report.lru_curve[0][0] == 1
    assert report.lru_curve[-1][0] == report.trace.unique_keys
    from cachesim.mrc import lru_miss_counts

    exact = lru_miss_counts(open_trace(OLTP).keys(), [10, 100, 1000])
    for c in (10, 100, 1000):
        assert report.get("lru", c).misses == exact[c]


def test_results_do_not_depend_on_batch_size():
    a = simulate(open_trace(CLOUDPHYSICS), POLICY_NAMES, [64], batch_size=7)
    b = simulate(open_trace(CLOUDPHYSICS), POLICY_NAMES, [64], batch_size=65536)
    assert [r.misses for r in a.results] == [r.misses for r in b.results]


def test_duplicate_policies_and_sizes_are_merged():
    report = simulate(open_trace(OLTP, limit=500), ["lru", "LRU", "arc"], [10, 10, 5])
    assert report.policies == ["lru", "arc"]
    assert report.capacities == [5, 10]
    assert len(report.results) == 4
    with pytest.raises(KeyError):
        report.get("fifo", 5)


def test_usage_errors():
    reader = open_trace(OLTP, limit=100)
    with pytest.raises(UsageError, match="no policies"):
        simulate(reader, [], [10])
    with pytest.raises(UsageError, match="not both"):
        simulate(reader, ["lru"], [10], [0.1])
    with pytest.raises(UsageError, match="not both"):
        simulate(reader, ["lru"])
    with pytest.raises(UsageError, match=">= 1"):
        simulate(reader, ["lru"], [0])
    with pytest.raises(UsageError, match="unknown policy"):
        simulate(reader, ["lru", "nope"], [10])


def test_empty_trace_is_an_input_error(write):
    path = write("empty.txt", "# only a comment\n\n")
    with pytest.raises(InputError, match="no requests"):
        simulate(open_trace(path), ["lru"], [10])
    with pytest.raises(InputError, match="no requests"):
        simulate(open_trace(path), ["lru", "opt"], fractions=[0.1])


def test_report_serialises_to_plain_data():
    report = simulate(open_trace(OLTP, limit=2000), ["lru", "opt"], [50])
    data = report.to_dict()
    assert data["trace"]["requests"] == 2000
    assert {r["policy"] for r in data["results"]} == {"lru", "opt"}
    assert all(0 <= r["miss_ratio"] <= 1 for r in data["results"])
    assert all(r["requests_per_second"] > 0 for r in data["results"])
