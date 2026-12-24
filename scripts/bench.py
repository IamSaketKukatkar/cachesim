"""Measure simulation speed: requests replayed per second, per policy.

    python scripts/bench.py traces/OLTP.lis --size 1000 --out docs/results/bench_oltp.json

The trace is loaded into a list first, so only the policies are timed, not
file parsing. Each policy runs ``--repeat`` times and the fastest run counts
(the usual way to reduce noise from other programs).

Two clocks are recorded for every run. ``requests_per_second`` uses wall-clock
time. ``requests_per_cpu_second`` uses the CPU time this process actually got
(``time.process_time``); when other programs are competing for the cores the
wall-clock figure drops but the CPU-time figure mostly does not, so compare
the two (and the recorded load average) before trusting either.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from cachesim.mrc import StackDistanceCounter  # noqa: E402
from cachesim.policies import POLICY_NAMES, compute_next_use, make_policy  # noqa: E402
from cachesim.simulate import _replay  # noqa: E402
from cachesim.trace import open_trace  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("trace")
    parser.add_argument("--format", default="auto")
    parser.add_argument("--key-col")
    parser.add_argument("--size", type=int, required=True, help="cache size in objects")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--out", help="also write JSON here")
    args = parser.parse_args()
    if args.size < 1 or args.repeat < 1:
        print("bench: error: --size and --repeat must be >= 1", file=sys.stderr)
        return 2
    t0 = time.perf_counter()
    reader = open_trace(args.trace, args.format, key_col=args.key_col, limit=args.limit)
    keys = list(reader.keys())
    parse_seconds = time.perf_counter() - t0
    n = len(keys)
    next_use = compute_next_use(keys)
    rows = []
    for name in POLICY_NAMES:
        best = best_cpu = float("inf")
        misses = 0
        for _ in range(args.repeat):
            kwargs = {"next_use": next_use} if name == "opt" else {}
            policy = make_policy(name, args.size, **kwargs)
            c0 = time.process_time()
            t0 = time.perf_counter()
            misses, _ = _replay(policy, keys, None)
            best = min(best, time.perf_counter() - t0)
            best_cpu = min(best_cpu, time.process_time() - c0)
        rows.append(
            {
                "policy": name,
                "miss_ratio": round(misses / n, 6),
                "seconds": round(best, 4),
                "requests_per_second": round(n / best),
                "cpu_seconds": round(best_cpu, 4),
                "requests_per_cpu_second": round(n / best_cpu),
            }
        )
        print(
            f"{name:9s} miss {100 * misses / n:6.2f}%  {n / best:>12,.0f} req/s wall"
            f"  {n / best_cpu:>12,.0f} req/s cpu",
            flush=True,
        )
    mattson = mattson_cpu = float("inf")
    for _ in range(args.repeat):
        c0 = time.process_time()
        t0 = time.perf_counter()
        StackDistanceCounter().feed(keys)
        mattson = min(mattson, time.perf_counter() - t0)
        mattson_cpu = min(mattson_cpu, time.process_time() - c0)
    print(
        f"{'mattson':9s} (all LRU sizes) {n / mattson:>10,.0f} wall {n / mattson_cpu:>10,.0f} cpu"
    )
    print(f"{'parsing':9s} (file to keys)  {n / parse_seconds:>10,.0f} req/s wall")
    load = os.getloadavg()[0] if hasattr(os, "getloadavg") else None
    payload = {
        "date": time.strftime("%Y-%m-%d"),
        "python": platform.python_version(),
        "machine": f"{platform.system()} {platform.machine()}",
        "trace": os.path.basename(args.trace),
        "requests": n,
        "cache_size": args.size,
        "repeat": args.repeat,
        "policies": rows,
        "load_average_1min": None if load is None else round(load, 1),
        "cpu_count": os.cpu_count(),
        "mattson_requests_per_second": round(n / mattson),
        "mattson_requests_per_cpu_second": round(n / mattson_cpu),
        "parse_requests_per_second": round(n / parse_seconds),
    }
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2)
            fh.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
