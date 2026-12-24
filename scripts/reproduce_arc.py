"""Re-run the hit-ratio tables of the ARC paper on the paper's own traces.

    python scripts/reproduce_arc.py --traces-dir traces/ --out docs/results/arc_reproduction.json

Paper: Megiddo and Modha, "ARC: A Self-Tuning, Low Overhead Replacement
Cache", FAST 2003, Tables IV, V and VIII. The numbers in PAPER below were
typed in from those tables (hit ratio, in percent). The traces are the ones
the authors released; ``scripts/fetch_traces.py`` downloads them.

For every trace the whole file is streamed once. LRU for all cache sizes
comes from one Mattson stack-distance pass; the other policies are simulated
directly at each size.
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
from cachesim.policies import compute_next_use, make_policy  # noqa: E402
from cachesim.trace import open_trace  # noqa: E402

# trace -> {"table": ..., "requests": Table III, "unique": Table III,
#           "rows": {cache size: {policy: hit % in the paper}}}
PAPER = {
    "OLTP": {
        "table": "IV",
        "requests": 914145,
        "unique": 186880,
        "rows": {
            1000: {
                "lru": 32.83,
                "arc": 38.93,
                "lfu": 27.98,
                "lirs": 34.80,
                "2q": 40.48,
                "opt": 53.61,
            },
            2000: {
                "lru": 42.47,
                "arc": 46.08,
                "lfu": 35.21,
                "lirs": 42.51,
                "2q": 46.53,
                "opt": 60.40,
            },
            5000: {
                "lru": 53.65,
                "arc": 55.25,
                "lfu": 44.76,
                "lirs": 47.14,
                "2q": 55.70,
                "opt": 68.27,
            },
            10000: {
                "lru": 60.70,
                "arc": 61.87,
                "lfu": 52.15,
                "lirs": 60.35,
                "2q": 62.58,
                "opt": 73.02,
            },
            15000: {
                "lru": 64.63,
                "arc": 65.40,
                "lfu": 56.22,
                "lirs": 63.99,
                "2q": 65.82,
                "opt": 75.13,
            },
        },
    },
    "P8": {
        "table": "V",
        "requests": 42243785,
        "unique": 977545,
        "rows": {
            1024: {"lru": 0.35, "arc": 1.22},
            2048: {"lru": 0.45, "arc": 2.43},
            4096: {"lru": 0.73, "arc": 5.28},
            8192: {"lru": 2.30, "arc": 9.19},
            16384: {"lru": 7.37, "arc": 16.48},
            32768: {"lru": 17.18, "arc": 27.51},
            65536: {"lru": 36.10, "arc": 43.42},
            131072: {"lru": 62.10, "arc": 66.35},
            262144: {"lru": 89.26, "arc": 89.28},
            524288: {"lru": 96.77, "arc": 97.30},
        },
    },
    "P12": {
        "table": "V",
        "requests": 13208930,
        "unique": 3153310,
        "rows": {
            1024: {"lru": 4.09, "arc": 4.16},
            2048: {"lru": 4.84, "arc": 4.89},
            4096: {"lru": 5.61, "arc": 5.76},
            8192: {"lru": 6.22, "arc": 7.14},
            16384: {"lru": 7.09, "arc": 10.12},
            32768: {"lru": 8.93, "arc": 15.94},
            65536: {"lru": 14.43, "arc": 26.09},
            131072: {"lru": 29.21, "arc": 38.68},
            262144: {"lru": 49.11, "arc": 53.47},
            524288: {"lru": 60.91, "arc": 63.56},
        },
    },
    "P3": {
        "table": "VIII",
        "requests": 3912296,
        "unique": 762543,
        "rows": {32768: {"lru": 3.57, "arc": 17.12}},
    },
    "P6": {
        "table": "VIII",
        "requests": 12672123,
        "unique": 773770,
        "rows": {32768: {"lru": 4.24, "arc": 23.84}},
    },
    "S1": {
        "table": "VIII",
        "requests": 3995316,
        "unique": 1309698,
        "rows": {524288: {"lru": 23.71, "arc": 33.43}},
    },
    "DS1": {
        "table": "VIII",
        "requests": 43704979,
        "unique": 10516352,
        "rows": {2097152: {"lru": 11.65, "arc": 22.52}},
    },
}
# LIRS is run the way its paper describes it (no cap on ghost entries).
POLICY_KWARGS = {"lirs": {"ghost_factor": None}}


def run_trace(name: str, path: str) -> dict:
    spec = PAPER[name]
    sizes = sorted(spec["rows"])
    direct = sorted({p for row in spec["rows"].values() for p in row} - {"lru"})
    reader = open_trace(path, "arc")
    started = time.perf_counter()
    next_use = compute_next_use(reader.keys()) if "opt" in direct else None
    caches = {}
    for policy in direct:
        for c in sizes:
            kwargs = dict(POLICY_KWARGS.get(policy, {}))
            if policy == "opt":
                kwargs["next_use"] = next_use
            caches[(policy, c)] = make_policy(policy, c, **kwargs)
    hits = dict.fromkeys(caches, 0)
    stack = StackDistanceCounter()
    requests = 0
    for keys, _ in reader.batches():
        requests += len(keys)
        stack.feed(keys)
        for cell, cache in caches.items():
            access = cache.access
            hits[cell] += sum(1 for k in keys if access(k))
    lru_misses = stack.misses_at(sizes)
    rows = []
    for c in sizes:
        for policy, paper in spec["rows"][c].items():
            if policy == "lru":
                measured = 100.0 * (requests - lru_misses[c]) / requests
            else:
                measured = 100.0 * hits[(policy, c)] / requests
            rows.append(
                {
                    "cache_size": c,
                    "policy": policy,
                    "paper_hit_pct": paper,
                    "measured_hit_pct": round(measured, 4),
                    "difference": round(measured - paper, 4),
                }
            )
    return {
        "trace": name,
        "paper_table": spec["table"],
        "requests": requests,
        "paper_requests": spec["requests"],
        "unique_keys": stack.unique_keys,
        "paper_unique_keys": spec["unique"],
        "malformed_lines": reader.stats.malformed,
        "seconds": round(time.perf_counter() - started, 1),
        "rows": rows,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--traces-dir", required=True, help="folder with OLTP.lis, P3.lis, ...")
    parser.add_argument("--out", required=True, help="JSON file to write")
    parser.add_argument("--only", help="comma-separated trace names (default: all found)")
    args = parser.parse_args()
    wanted = args.only.split(",") if args.only else list(PAPER)
    results = []
    for name in wanted:
        if name not in PAPER:
            print(f"reproduce_arc: unknown trace {name}", file=sys.stderr)
            return 2
        path = os.path.join(args.traces_dir, f"{name}.lis")
        if not os.path.exists(path) and os.path.exists(path + ".gz"):
            path += ".gz"
        if not os.path.exists(path):
            print(f"skip {name}: {path} not found", file=sys.stderr)
            continue
        print(f"running {name} ...", file=sys.stderr, flush=True)
        result = run_trace(name, path)
        results.append(result)
        for row in result["rows"]:
            print(
                f"{name:5s} c={row['cache_size']:<8d} {row['policy']:5s} "
                f"paper {row['paper_hit_pct']:6.2f}  measured {row['measured_hit_pct']:6.2f}  "
                f"diff {row['difference']:+.2f}",
                flush=True,
            )
        payload = {
            "date": time.strftime("%Y-%m-%d"),
            "python": platform.python_version(),
            "machine": f"{platform.system()} {platform.machine()}",
            "paper": "Megiddo and Modha, ARC, FAST 2003, Tables IV, V and VIII",
            "results": results,
        }
        tmp = args.out + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2)
            fh.write("\n")
        os.replace(tmp, args.out)
    return 0 if results else 1


if __name__ == "__main__":
    sys.exit(main())
