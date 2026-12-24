"""The command line: outputs, exit codes, and every kind of bad argument."""

import csv
import io
import json
import os
import subprocess
import sys

import pytest

from cachesim import __version__, cli
from cachesim.cli import main
from tests.conftest import CLOUDPHYSICS, OLTP, TWITTER


def run(capsys, *argv):
    code = main(list(argv))
    out, err = capsys.readouterr()
    return code, out, err


def test_version(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert capsys.readouterr().out.strip() == f"cachesim {__version__}"


def test_module_entry_point_runs():
    done = subprocess.run(
        [sys.executable, "-m", "cachesim", "policies"], capture_output=True, text=True, check=True
    )
    assert "arc" in done.stdout and "FAST 2003" in done.stdout


def test_no_command_is_a_usage_error(capsys):
    with pytest.raises(SystemExit) as exc:
        main([])
    assert exc.value.code == 2


def test_run_prints_a_table(capsys):
    code, out, err = run(capsys, "run", OLTP, "--sizes", "100,1000", "--policies", "lru,arc,opt")
    assert code == 0 and err == ""
    assert "requests: 20,000" in out
    assert "c=100" in out and "c=1,000" in out
    assert "93.08%" in out  # LRU at 100 slots: 18,615 misses of 20,000


def test_run_default_sizes_are_fractions_of_distinct_keys(capsys):
    code, out, _ = run(capsys, "run", CLOUDPHYSICS, "--policies", "online", "--json")
    data = json.loads(out)
    assert code == 0
    unique = data["trace"]["unique_keys"]
    assert data["capacities"] == sorted({max(1, int(unique * f)) for f in (0.001, 0.01, 0.1)})
    assert "opt" not in data["policies"] and len(data["policies"]) == 10


def test_run_csv_with_named_columns(capsys):
    code, out, _ = run(
        capsys, "run", TWITTER, "--key-col", "object", "--size-col", "size",
        "--sizes", "50", "--policies", "lru", "--csv",
    )  # fmt: skip
    rows = list(csv.DictReader(io.StringIO(out)))
    assert code == 0
    assert rows[0]["misses"] == "3068" and rows[0]["bytes_missed"] == "669016"


def test_run_writes_files_atomically_and_html(tmp_path, capsys):
    out_file = tmp_path / "result.json"
    html_file = tmp_path / "report.html"
    code, out, _ = run(
        capsys, "run", OLTP, "--sizes", "50,500", "--policies", "lru,sieve", "--json",
        "--lru-curve", "--out", str(out_file), "--html", str(html_file),
    )  # fmt: skip
    assert code == 0 and out == ""
    assert json.loads(out_file.read_text(encoding="utf-8"))["trace"]["requests"] == 20000
    html = html_file.read_text(encoding="utf-8")
    assert "<svg" in html and "<script" not in html
    assert sorted(p.name for p in tmp_path.iterdir()) == ["report.html", "result.json"]


def test_dash_means_stdout(tmp_path, capsys):
    code, out, _ = run(capsys, "run", OLTP, "--limit", "500", "--sizes", "10", "--out", "-")
    assert code == 0 and "miss ratio" in out
    code, out, _ = run(
        capsys, "run", OLTP, "--limit", "500", "--sizes", "10", "--html", "-",
        "--out", str(tmp_path / "table.txt"),
    )  # fmt: skip
    assert code == 0 and out.startswith("<!doctype html>")


def test_malformed_lines_are_reported_and_strict_fails(write, capsys):
    path = write("t.lis", "1 1 0 0\ngarbage\n1 1 0 1\n2 1 0 2\n")
    code, out, _ = run(capsys, "run", path, "--sizes", "1", "--policies", "lru")
    assert code == 0
    assert "malformed lines skipped: 1" in out and "line 2" in out
    code, out, err = run(capsys, "run", path, "--sizes", "1", "--strict")
    assert code == 2 and out == ""
    assert err.startswith("cachesim: error:") and "line 2" in err and err.count("\n") == 1


def test_windows_line_endings_and_unicode_keys(write, capsys):
    path = write("keys.txt", "ключ\r\n🚀\r\nключ\r\n日本\r\n🚀\r\n")
    code, out, _ = run(capsys, "run", path, "--sizes", "2", "--policies", "lru,opt", "--json")
    data = json.loads(out)
    assert code == 0 and data["trace"]["requests"] == 5 and data["trace"]["unique_keys"] == 3
    assert [r["misses"] for r in data["results"]] == [4, 3]


def test_large_input_streams_quickly(tmp_path, capsys):
    path = tmp_path / "big.txt"
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        for i in range(300_000):
            fh.write(f"{(i * 7919) % 5003}\n")
    code, out, _ = run(capsys, "run", str(path), "--sizes", "100,1000", "--policies", "lru,sieve")
    assert code == 0 and "requests: 300,000" in out


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["run", OLTP, "--sizes", "0"], "--sizes"),
        (["run", OLTP, "--sizes", "10,-5"], "--sizes"),
        (["run", OLTP, "--sizes", "1e3"], "--sizes"),
        (["run", OLTP, "--sizes", ""], "--sizes"),
        (["run", OLTP, "--fractions", "0"], "--fractions"),
        (["run", OLTP, "--fractions", "1.5"], "--fractions"),
        (["run", OLTP, "--fractions", "nan"], "--fractions"),
        (["run", OLTP, "--fractions", "abc"], "--fractions"),
        (["run", OLTP, "--sizes", "10", "--fractions", "0.1"], "not both"),
        (["run", OLTP, "--sizes", "10", "--json", "--csv"], "not both"),
        (["run", OLTP, "--sizes", "10", "--html", "-"], "stdout"),
        (["run", OLTP, "--policies", "lru,bogus"], "unknown policy"),
        (["run", OLTP, "--limit", "0"], "--limit"),
        (["run", OLTP, "--limit", "-3"], "--limit"),
        (["run", OLTP, "--sizes", ",".join(str(i) for i in range(1, 60))], "too many"),
        (["run", OLTP, "--format", "csv", "--key-col", "0"], "column"),
        (["run", OLTP, "--delimiter", "ab"], "single character"),
        (["run", "does-not-exist.txt"], "no such file"),
        (["mrc", OLTP, "--points", "1"], "--points"),
        (["mrc", OLTP, "--sizes", "0"], "--sizes"),
        (["selfcheck", "--traces", "0"], "--traces"),
        (["selfcheck", "--max-requests", "5"], "--max-requests"),
        (["synth", "--requests", "0"], "--requests"),
        (["synth", "--unique", "-1"], "--unique"),
        (["synth", "--alpha", "-0.5"], "--alpha"),
        (["synth", "--requests", "999999999999"], "capped"),
    ],
)
def test_bad_values_are_one_line_errors_with_exit_code_2(capsys, argv, message):
    code, out, err = run(capsys, *argv)
    assert code == 2
    assert out == ""
    assert err.startswith("cachesim: error:") and message in err
    assert err.count("\n") == 1 and "Traceback" not in err


@pytest.mark.parametrize(
    "argv",
    [["run", OLTP, "--limit", "ten"], ["run", OLTP, "--format", "xml"], ["frobnicate"], ["run"]],
)
def test_argparse_level_errors_also_exit_2(capsys, argv):
    with pytest.raises(SystemExit) as exc:
        main(argv)
    assert exc.value.code == 2


def test_output_path_problems(tmp_path, capsys):
    code, _, err = run(
        capsys, "run", OLTP, "--limit", "100", "--sizes", "5", "--out", str(tmp_path)
    )
    assert code == 2 and "is a folder" in err
    missing = os.path.join(str(tmp_path), "nope", "out.txt")
    code, _, err = run(capsys, "run", OLTP, "--limit", "100", "--sizes", "5", "--out", missing)
    assert code == 2 and "no such folder" in err


def test_empty_trace(write, capsys):
    code, _, err = run(capsys, "run", write("empty.txt", ""), "--sizes", "5")
    assert code == 2 and "no requests" in err
    code, _, err = run(capsys, "mrc", write("empty2.txt", "\n\n"))
    assert code == 2 and "no requests" in err


def test_mrc_table_and_verify(capsys):
    code, out, _ = run(capsys, "mrc", OLTP, "--sizes", "100,1000", "--verify")
    assert code == 0
    assert "93.08%" in out and "70.47%" in out  # same numbers as `run` gives for LRU
    assert "exactly the same miss count at all 2 cache sizes" in out
    code, out, _ = run(capsys, "mrc", CLOUDPHYSICS, "--points", "6", "--verify", "--json")
    data = json.loads(out)
    assert code == 0 and data["mismatches"] == [] and 2 <= len(data["lru_curve"]) <= 7
    assert data["lru_curve"][0]["capacity"] == 1


def test_mrc_verify_failure_exits_1(capsys, monkeypatch):
    real = cli.StackDistanceCounter.misses_at
    monkeypatch.setattr(
        cli.StackDistanceCounter,
        "misses_at",
        lambda self, sizes: {c: m + 1 for c, m in real(self, sizes).items()},
    )
    code, out, _ = run(capsys, "mrc", OLTP, "--limit", "2000", "--sizes", "10", "--verify")
    assert code == 1 and "VERIFY FAILED" in out


def test_selfcheck_passes_and_reports_counts(capsys):
    code, out, _ = run(capsys, "selfcheck", "--traces", "70", "--seed", "9")
    assert code == 0
    assert "traces checked: 70" in out and "OK: no differences" in out
    code, out, _ = run(capsys, "selfcheck", "--traces", "14", "--json")
    data = json.loads(out)
    assert data["ok"] is True and data["comparisons"] == 14 * 11


def test_selfcheck_failure_exits_1(capsys, monkeypatch):
    from cachesim.policies.classic import LRU

    monkeypatch.setattr(LRU, "access", lambda self, key: False)  # an "LRU" that never hits
    code, out, _ = run(capsys, "selfcheck", "--traces", "20")
    assert code == 1 and "FAIL" in out and "lru" in out


def test_policies_json(capsys):
    code, out, _ = run(capsys, "policies", "--json")
    rows = json.loads(out)
    assert code == 0 and len(rows) == 11
    assert [r["name"] for r in rows if not r["online"]] == ["opt"]


def test_synth_is_labelled_synthetic_and_reproducible(tmp_path, capsys):
    path = tmp_path / "zipf.txt"
    args = ["synth", "--requests", "2000", "--unique", "100", "--seed", "5", "--out", str(path)]
    assert main(args) == 0
    first = path.read_text(encoding="utf-8")
    assert first.startswith("# SYNTHETIC trace, not a real workload")
    assert main(args) == 0
    assert path.read_text(encoding="utf-8") == first
    code, out, _ = run(capsys, "run", str(path), "--sizes", "10", "--policies", "lru")
    assert code == 0 and "requests: 2,000" in out


def test_ctrl_c_exits_130(capsys, monkeypatch):
    def interrupted(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "simulate", interrupted)
    code, _, err = run(capsys, "run", OLTP, "--sizes", "10")
    assert code == 130 and "interrupted" in err


def test_broken_pipe_is_quiet(capsys, monkeypatch):
    def gone(*args, **kwargs):
        raise BrokenPipeError

    monkeypatch.setattr(cli, "render_text", gone)
    stdout = sys.stdout
    try:
        assert main(["run", OLTP, "--limit", "100", "--sizes", "10"]) == 0
    finally:
        if sys.stdout is not stdout:
            sys.stdout.close()
        sys.stdout = stdout
