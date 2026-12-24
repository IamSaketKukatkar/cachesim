"""Text, JSON, CSV and HTML output."""

import base64
import csv
import hashlib
import io
import json
import re

from cachesim.report import render_csv, render_html, render_json, render_text
from cachesim.simulate import Report, Result, TraceSummary, simulate
from cachesim.trace import open_trace
from tests.conftest import OLTP, TWITTER


def small_report(**kwargs):
    reader = open_trace(TWITTER, key_col="object", size_col="size")
    return simulate(reader, ["lru", "arc", "sieve", "opt"], [20, 200], **kwargs)


def hostile_report():
    """A report whose every free-text field tries to break out of the page."""
    evil = '"><script>alert(1)</script><img src=x onerror=alert(2)>&'
    trace = TraceSummary(
        path=evil,
        format=evil,
        requests=10,
        unique_keys=5,
        total_bytes=100,
        malformed=1,
        malformed_examples=[f"line 3: {evil}"],
    )
    results = [Result("lru", 4, 10, 6, 100, 70, 0.001), Result("opt", 4, 10, 5, 100, 60, 0.001)]
    return Report(trace, ["lru", "opt"], [4], results), evil


def test_text_table_has_every_policy_and_marks_the_best_online_one():
    text = render_text(small_report())
    assert "requests: 5,000" in text
    for label in ("LRU", "ARC", "SIEVE", "OPT (Belady)"):
        assert label in text
    assert "c=20" in text and "c=200" in text
    assert "byte miss ratio" in text
    opt_line = next(line for line in text.splitlines() if line.startswith("OPT"))
    assert "*" not in opt_line  # the offline bound is never "the best policy"
    assert text.count("*") >= 4  # one star per size per table, plus the legend


def test_text_reports_skipped_lines():
    report, _ = hostile_report()
    assert "malformed lines skipped: 1" in render_text(report)


def test_json_round_trips():
    report = small_report(lru_curve=True)
    data = json.loads(render_json(report, "9.9.9"))
    assert data["tool"] == "cachesim" and data["version"] == "9.9.9"
    assert len(data["results"]) == 8
    assert data["lru_curve"][0][0] == 1
    lru = next(r for r in data["results"] if r["policy"] == "lru" and r["capacity"] == 20)
    assert lru["misses"] == report.get("lru", 20).misses


def test_csv_has_one_row_per_cell_and_parses():
    rows = list(csv.DictReader(io.StringIO(render_csv(small_report()))))
    assert len(rows) == 8
    assert rows[0]["policy"] == "lru" and rows[0]["capacity"] == "20"
    assert 0 < float(rows[0]["miss_ratio"]) < 1
    assert 0 < float(rows[0]["byte_miss_ratio"]) < 1


def test_csv_leaves_byte_columns_empty_without_sizes():
    report = simulate(open_trace(OLTP, "plain", limit=50), ["lru"], [5])
    row = next(csv.DictReader(io.StringIO(render_csv(report))))
    assert row["bytes_total"] == "" and row["byte_miss_ratio"] == ""


def test_html_is_self_contained_with_a_strict_csp():
    html = render_html(small_report(lru_curve=True), "0.1.0", "2026-12-24")
    assert html.startswith("<!doctype html>")
    csp = re.search(r'Content-Security-Policy" content="([^"]+)"', html).group(1)
    assert "default-src 'none'" in csp
    assert "unsafe" not in csp
    style = re.search(r"<style>(.*?)</style>", html, re.S).group(1)
    digest = base64.b64encode(hashlib.sha256(style.encode()).digest()).decode()
    assert f"style-src 'sha256-{digest}'" in csp  # the hash really is of the shipped CSS
    lowered = html.lower()
    for banned in ("<script", "javascript:", "http://", "https://", " style=", "onerror=", "<link"):
        assert banned not in lowered.replace("&lt;script", ""), banned
    assert html.count("<svg") >= 2 and "<polyline" in html
    assert "<div class=tw><table>" in html
    assert ".tw{overflow-x:auto}" in html and "overflow-wrap:anywhere" in html
    assert "OPT (Belady)" in html and "2026-12-24" in html


def test_html_escapes_everything_that_comes_from_the_input():
    report, evil = hostile_report()
    html = render_html(report, "0.1.0")
    assert "<script>" not in html
    assert "<img" not in html
    assert evil not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert html.count("<title>") == 1 + 2 * 2  # page title + one tooltip per chart point


def test_html_handles_a_single_cache_size_and_identical_values():
    trace = TraceSummary("t", "plain", 10, 5, None, 0)
    results = [
        Result("lru", 4, 10, 10, None, None, 0.0),
        Result("fifo", 4, 10, 10, None, None, 0.0),
    ]
    html = render_html(Report(trace, ["lru", "fifo"], [4], results), "0.1.0")
    assert "nan" not in html.lower() and "inf" not in html.lower().replace("info", "")
    assert "Byte miss ratio" not in html
    assert render_text(Report(trace, ["lru", "fifo"], [4], results)).count("-") > 0
