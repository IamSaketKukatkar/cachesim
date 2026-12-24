"""Measure simulation speed: requests replayed per second, per policy.

    python scripts/bench.py traces/OLTP.lis --size 1000 --out docs/results/bench_oltp.json

The trace is loaded into a list first, so only the policies are timed, not
file parsing. Each policy runs ``--repeat`` times and the fastest run counts
(the usual way to reduce noise from other programs).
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
        best = float("inf")
        misses = 0
        for _ in range(args.repeat):
            kwargs = {"next_use": next_use} if name == "opt" else {}
            policy = make_policy(name, args.size, **kwargs)
            t0 = time.perf_counter()
            misses, _ = _replay(policy, keys, None)
            best = min(best, time.perf_counter() - t0)
        rows.append(
            {
                "policy": name,
                "miss_ratio": round(misses / n, 6),
                "seconds": round(best, 4),
                "requests_per_second": round(n / best),
            }
        )
        print(f"{name:9s} miss {100 * misses / n:6.2f}%  {n / best:>12,.0f} req/s", flush=True)
    t0 = time.perf_counter()
    StackDistanceCounter().feed(keys)
    mattson = time.perf_counter() - t0
    print(f"{'mattson':9s} (all LRU sizes)  {n / mattson:>10,.0f} req/s")
    print(f"{'parsing':9s} (file to keys)   {n / parse_seconds:>10,.0f} req/s")
    payload = {
        "date": time.strftime("%Y-%m-%d"),
        "python": platform.python_version(),
        "machine": f"{platform.system()} {platform.machine()}",
        "trace": os.path.basename(args.trace),
        "requests": n,
        "cache_size": args.size,
        "repeat": args.repeat,
        "policies": rows,
        "mattson_requests_per_second": round(n / mattson),
        "parse_requests_per_second": round(n / parse_seconds),
    }
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2)
            fh.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
