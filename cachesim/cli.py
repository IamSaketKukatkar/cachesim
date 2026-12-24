"""Command line for cachesim.

Exit codes: 0 ok, 1 a check failed (``selfcheck`` or ``mrc --verify``),
2 bad usage or bad input, 130 interrupted with Ctrl-C.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import random
import sys
import tempfile
import time

from cachesim import __version__
from cachesim.errors import CachesimError, UsageError
from cachesim.mrc import StackDistanceCounter
from cachesim.policies import POLICIES, POLICY_NAMES, canonical_name, make_policy
from cachesim.report import LABELS, render_csv, render_html, render_json, render_text
from cachesim.selfcheck import run_selfcheck
from cachesim.simulate import simulate
from cachesim.synth import zipf
from cachesim.trace import FORMATS, open_trace

EXIT_OK, EXIT_FAILED, EXIT_USAGE, EXIT_INTERRUPTED = 0, 1, 2, 130
DEFAULT_FRACTIONS = "0.001,0.01,0.1"
MAX_CELLS = 400  # policies x cache sizes; each cell is a whole cache held in memory


def _int_list(text: str, what: str) -> list[int]:
    out = []
    for part in text.split(","):
        part = part.strip().replace("_", "")
        if not part.isdigit() or int(part) < 1:
            raise UsageError(f"{what} must be whole numbers >= 1 separated by commas, got {part!r}")
        out.append(int(part))
    return out


def _fraction_list(text: str) -> list[float]:
    out = []
    for part in text.split(","):
        try:
            value = float(part)
        except ValueError:
            value = float("nan")
        if not 0 < value <= 1:  # also rejects nan
            raise UsageError(f"--fractions must be numbers in (0, 1], got {part.strip()!r}")
        out.append(value)
    return out


def _policy_list(text: str) -> list[str]:
    if text.strip().lower() == "all":
        return list(POLICY_NAMES)
    if text.strip().lower() == "online":
        return [p for p in POLICY_NAMES if p != "opt"]
    names = []
    for part in text.split(","):
        name = canonical_name(part)
        if name not in names:
            names.append(name)
    return names


def _positive(value: int | None, flag: str) -> None:
    if value is not None and value < 1:
        raise UsageError(f"{flag} must be >= 1, got {value}")


def _emit(text: str, path: str | None) -> None:
    """Write to stdout (``-`` or no path) or atomically to a file."""
    if path is None or path == "-":
        sys.stdout.write(text)
        return
    folder = os.path.dirname(os.path.abspath(path))
    if os.path.isdir(path):
        raise UsageError(f"{path}: is a folder, cannot write the output there")
    if not os.path.isdir(folder):
        raise UsageError(f"{folder}: no such folder for the output file")
    try:
        fd, tmp = tempfile.mkstemp(prefix=".cachesim-", dir=folder)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(text)
            if os.name == "posix":  # mkstemp makes the file private; use the normal mode
                umask = os.umask(0)
                os.umask(umask)
                os.chmod(tmp, 0o666 & ~umask)
            os.replace(tmp, path)
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise
    except OSError as exc:
        raise UsageError(f"{path}: cannot write ({exc.strerror or exc})") from None


def _reader(args: argparse.Namespace):
    _positive(args.limit, "--limit")
    return open_trace(
        args.trace,
        args.format,
        key_col=args.key_col,
        size_col=args.size_col,
        delimiter=args.delimiter,
        limit=args.limit,
        strict=args.strict,
    )


def _add_trace_options(p: argparse.ArgumentParser) -> None:
    p.add_argument("trace", help="trace file (plain or .gz)")
    p.add_argument(
        "--format",
        default="auto",
        choices=("auto", *FORMATS),
        help="trace format (default: guess from the file name)",
    )
    p.add_argument("--key-col", help="csv: key column, 1-based number or header name (default 1)")
    p.add_argument("--size-col", help="csv: object size column, number or header name")
    p.add_argument("--delimiter", default=",", help="csv: field separator (default ','; use '\\t')")
    p.add_argument("--limit", type=int, help="use only the first N requests")
    p.add_argument("--strict", action="store_true", help="stop at the first malformed line")


def cmd_run(args: argparse.Namespace) -> int:
    policies = _policy_list(args.policies)
    if args.sizes is not None and args.fractions is not None:
        raise UsageError("use --sizes or --fractions, not both")
    sizes = _int_list(args.sizes, "--sizes") if args.sizes is not None else None
    if sizes is None:
        fractions = _fraction_list(DEFAULT_FRACTIONS if args.fractions is None else args.fractions)
    else:
        fractions = None
    if len(policies) * len(sizes or fractions) > MAX_CELLS:
        raise UsageError(f"too many policy x size combinations (limit {MAX_CELLS})")
    if args.json and args.csv:
        raise UsageError("use --json or --csv, not both")
    if args.html == "-" and args.out in (None, "-"):
        raise UsageError("--html - and the main output cannot both go to stdout; use --out FILE")
    reader = _reader(args)
    progress = (lambda msg: print(f"cachesim: {msg}", file=sys.stderr)) if args.verbose else None
    report = simulate(
        reader, policies, sizes, fractions, lru_curve=args.lru_curve, progress=progress
    )
    if args.json:
        text = render_json(report, __version__)
    elif args.csv:
        text = render_csv(report)
    else:
        text = render_text(report)
    _emit(text, args.out)
    if args.html:
        _emit(render_html(report, __version__, time.strftime("%Y-%m-%d")), args.html)
    return EXIT_OK


def cmd_mrc(args: argparse.Namespace) -> int:
    if args.points is not None and args.points < 2:
        raise UsageError(f"--points must be >= 2, got {args.points}")
    sizes = _int_list(args.sizes, "--sizes") if args.sizes is not None else None
    reader = _reader(args)
    counter = StackDistanceCounter()
    started = time.perf_counter()
    for keys, _ in reader.batches():
        counter.feed(keys)
    elapsed = time.perf_counter() - started
    if counter.requests == 0:
        raise CachesimError(f"{args.trace}: the trace has no requests")
    n = counter.requests
    if sizes:
        misses = counter.misses_at(sizes)
        curve = [(c, misses[c] / n) for c in sorted(misses)]
    else:
        curve = counter.curve(max_points=args.points or 20)
    mismatches = []
    if args.verify:
        check = [c for c, _ in curve][:MAX_CELLS]
        predicted = counter.misses_at(check)
        caches = [make_policy("lru", c) for c in check]
        direct = [0] * len(check)
        for keys, _ in reader.batches():
            for i, lru in enumerate(caches):
                access = lru.access
                direct[i] += sum(1 for k in keys if not access(k))
        mismatches = [
            {"capacity": c, "mattson_misses": predicted[c], "direct_misses": d}
            for c, d in zip(check, direct, strict=True)
            if predicted[c] != d
        ]
    if args.json:
        payload = {
            "tool": "cachesim",
            "version": __version__,
            "trace": args.trace,
            "requests": n,
            "unique_keys": counter.unique_keys,
            "seconds": elapsed,
            "lru_curve": [{"capacity": c, "miss_ratio": m} for c, m in curve],
        }
        if args.verify:
            payload["verified_sizes"] = len(curve)
            payload["mismatches"] = mismatches
        _emit(json.dumps(payload, indent=2) + "\n", args.out)
    else:
        lines = [
            f"trace: {args.trace}",
            f"requests: {n:,}  distinct keys: {counter.unique_keys:,}  "
            f"one pass took {elapsed:.2f} s ({n / elapsed:,.0f} req/s)"
            if elapsed > 0
            else f"requests: {n:,}  distinct keys: {counter.unique_keys:,}",
            "",
            f"{'cache size':>12}  {'LRU miss ratio':>14}",
        ]
        lines += [f"{c:>12,}  {100 * m:>13.2f}%" for c, m in curve]
        if args.verify:
            lines.append("")
            if mismatches:
                lines.append(f"VERIFY FAILED at {len(mismatches)} cache size(s):")
                lines += [
                    f"  c={m['capacity']}: Mattson {m['mattson_misses']} misses, "
                    f"direct LRU {m['direct_misses']}"
                    for m in mismatches
                ]
            else:
                lines.append(
                    f"verified: direct LRU simulation gives exactly the same miss count "
                    f"at all {len(curve)} cache sizes"
                )
        _emit("\n".join(lines) + "\n", args.out)
    return EXIT_FAILED if mismatches else EXIT_OK


def cmd_selfcheck(args: argparse.Namespace) -> int:
    _positive(args.traces, "--traces")
    if not 20 <= args.max_requests <= 100_000:
        raise UsageError(f"--max-requests must be between 20 and 100000, got {args.max_requests}")
    progress = None
    if args.verbose:

        def progress(done: int) -> None:
            print(f"cachesim: {done} traces checked", file=sys.stderr)

    started = time.perf_counter()
    result = run_selfcheck(args.traces, args.seed, args.max_requests, progress)
    elapsed = time.perf_counter() - started
    if args.json:
        sys.stdout.write(json.dumps({**result.to_dict(), "seconds": elapsed}, indent=2) + "\n")
    else:
        kinds = ", ".join(f"{k} {v}" for k, v in result.by_kind.items())
        print(f"traces checked: {result.traces:,} ({kinds})")
        print(f"requests replayed per policy: {result.requests:,}")
        print(
            f"fast-vs-reference replays compared: {result.comparisons:,} "
            f"({len(POLICY_NAMES)} policies per trace)"
        )
        print(f"exhaustive-search checks of OPT: {result.exhaustive_checks:,}")
        for failure in result.failures:
            print(f"FAIL {failure}")
        verdict = "OK: no differences" if result.ok else "FAILED"
        print(f"{verdict} in {elapsed:.1f} s (seed {args.seed})")
    return EXIT_OK if result.ok else EXIT_FAILED


def cmd_policies(args: argparse.Namespace) -> int:
    if args.json:
        rows = [
            {"name": n, "label": LABELS[n], "citation": cls.citation, "online": n != "opt"}
            for n, cls in POLICIES.items()
        ]
        sys.stdout.write(json.dumps(rows, indent=2) + "\n")
    else:
        for name, cls in POLICIES.items():
            print(f"{name:9s} {cls.citation}")
    return EXIT_OK


def cmd_synth(args: argparse.Namespace) -> int:
    _positive(args.requests, "--requests")
    _positive(args.unique, "--unique")
    if args.requests > 100_000_000:
        raise UsageError("--requests is capped at 100000000")
    if not 0 <= args.alpha <= 10:
        raise UsageError(f"--alpha must be between 0 and 10, got {args.alpha}")
    rng = random.Random(args.seed)
    header = (
        f"# SYNTHETIC trace, not a real workload: zipf alpha={args.alpha} "
        f"requests={args.requests} unique={args.unique} seed={args.seed}\n"
    )
    body = "".join(f"{k}\n" for k in zipf(args.requests, args.unique, args.alpha, rng))
    _emit(header + body, args.out)
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cachesim",
        description="Compare cache eviction policies on a trace of requests.",
    )
    parser.add_argument("--version", action="version", version=f"cachesim {__version__}")
    sub = parser.add_subparsers(dest="command", required=True, metavar="command")

    p = sub.add_parser("run", help="replay a trace against policies at several cache sizes")
    _add_trace_options(p)
    p.add_argument(
        "--policies",
        default="all",
        help=f"comma-separated list, 'all' or 'online' (default all): {', '.join(POLICY_NAMES)}",
    )
    p.add_argument("--sizes", help="cache sizes in objects, e.g. 1000,5000,20000")
    p.add_argument(
        "--fractions",
        help=f"cache sizes as fractions of the distinct keys (default {DEFAULT_FRACTIONS})",
    )
    p.add_argument(
        "--lru-curve", action="store_true", help="also compute the full LRU curve (Mattson)"
    )
    p.add_argument("--json", action="store_true", help="print JSON instead of the table")
    p.add_argument("--csv", action="store_true", help="print CSV instead of the table")
    p.add_argument("--out", help="write the table/JSON/CSV to this file ('-' = stdout)")
    p.add_argument("--html", help="also write a self-contained HTML report ('-' = stdout)")
    p.add_argument("-v", "--verbose", action="store_true", help="progress messages on stderr")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("mrc", help="whole LRU miss-ratio curve in one pass (Mattson's algorithm)")
    _add_trace_options(p)
    p.add_argument("--sizes", help="report these cache sizes (default: log-spaced points)")
    p.add_argument("--points", type=int, help="number of log-spaced points (default 20)")
    p.add_argument("--verify", action="store_true", help="also simulate LRU directly and compare")
    p.add_argument("--json", action="store_true", help="print JSON")
    p.add_argument("--out", help="write the output to this file ('-' = stdout)")
    p.set_defaults(func=cmd_mrc)

    p = sub.add_parser(
        "selfcheck", help="check every policy against a slow reference implementation"
    )
    p.add_argument("--traces", type=int, default=1000, help="generated traces (default 1000)")
    p.add_argument("--seed", type=int, default=1, help="random seed (default 1)")
    p.add_argument("--max-requests", type=int, default=400, help="longest trace (default 400)")
    p.add_argument("--json", action="store_true", help="print JSON")
    p.add_argument("-v", "--verbose", action="store_true", help="progress messages on stderr")
    p.set_defaults(func=cmd_selfcheck)

    p = sub.add_parser("policies", help="list the policies and the papers they come from")
    p.add_argument("--json", action="store_true", help="print JSON")
    p.set_defaults(func=cmd_policies)

    p = sub.add_parser("synth", help="write a SYNTHETIC Zipf trace (for trying the tool only)")
    p.add_argument("--requests", type=int, default=100_000, help="number of requests")
    p.add_argument("--unique", type=int, default=10_000, help="number of distinct keys")
    p.add_argument("--alpha", type=float, default=1.0, help="Zipf skew (default 1.0)")
    p.add_argument("--seed", type=int, default=1, help="random seed")
    p.add_argument("--out", help="output file ('-' = stdout, the default)")
    p.set_defaults(func=cmd_synth)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)  # argparse itself exits with 2 on bad usage
    try:
        return args.func(args)
    except CachesimError as exc:
        print(f"cachesim: error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except KeyboardInterrupt:
        print("cachesim: interrupted", file=sys.stderr)
        return EXIT_INTERRUPTED
    except BrokenPipeError:
        # The reader of our stdout went away (e.g. `| head`). Not an error.
        with contextlib.suppress(OSError):
            sys.stdout = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
        return EXIT_OK
    except MemoryError:
        print("cachesim: error: out of memory; try --limit or fewer cache sizes", file=sys.stderr)
        return EXIT_USAGE


if __name__ == "__main__":
    sys.exit(main())
