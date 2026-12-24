"""Turn a simulation :class:`~cachesim.simulate.Report` into text, JSON, CSV or HTML."""

from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import math
from html import escape

from cachesim.simulate import Report

#: display names
LABELS = {
    "fifo": "FIFO",
    "lru": "LRU",
    "clock": "CLOCK",
    "lfu": "LFU",
    "2q": "2Q",
    "arc": "ARC",
    "lirs": "LIRS",
    "sieve": "SIEVE",
    "s3fifo": "S3-FIFO",
    "wtinylfu": "W-TinyLFU",
    "opt": "OPT (Belady)",
}


def _pct(value: float | None) -> str:
    return "-" if value is None else f"{100 * value:.2f}%"


def _rate(report: Report, policy: str) -> float | None:
    """Requests simulated per second for a policy, over all its cache sizes."""
    rows = [r for r in report.results if r.policy == policy]
    seconds = sum(r.seconds for r in rows)
    return sum(r.requests for r in rows) / seconds if seconds > 0 else None


def _best_online(report: Report, capacity: int, attr: str) -> float | None:
    values = [
        getattr(r, attr)
        for r in report.results
        if r.capacity == capacity and r.policy != "opt" and getattr(r, attr) is not None
    ]
    return min(values) if values else None


# ---------------------------------------------------------------- text


def _grid(header: list[str], rows: list[list[str]]) -> list[str]:
    widths = [max(len(header[i]), *(len(r[i]) for r in rows)) for i in range(len(header))]
    out = [
        "  ".join(
            h.ljust(w) if i == 0 else h.rjust(w)
            for i, (h, w) in enumerate(zip(header, widths, strict=True))
        )
    ]
    out.append("  ".join("-" * w for w in widths))
    for r in rows:
        out.append(
            "  ".join(
                c.ljust(w) if i == 0 else c.rjust(w)
                for i, (c, w) in enumerate(zip(r, widths, strict=True))
            )
        )
    return out


def render_text(report: Report) -> str:
    t = report.trace
    lines = [f"trace: {t.path}  ({t.format})"]
    facts = [f"requests: {t.requests:,}"]
    if t.unique_keys is not None:
        facts.append(f"distinct keys: {t.unique_keys:,}")
    if t.total_bytes is not None:
        facts.append(f"bytes requested: {t.total_bytes:,}")
    if t.malformed:
        facts.append(f"malformed lines skipped: {t.malformed:,}")
    lines.append("  ".join(facts))
    for example in t.malformed_examples:
        lines.append(f"  skipped {example}")

    def table(title: str, attr: str) -> None:
        lines.append("")
        lines.append(title)
        header = ["policy"] + [f"c={c:,}" for c in report.capacities] + ["req/s"]
        rows = []
        for p in report.policies:
            cells = []
            for c in report.capacities:
                value = getattr(report.get(p, c), attr)
                mark = "*" if p != "opt" and value == _best_online(report, c, attr) else " "
                cells.append(_pct(value) + mark)
            rate = _rate(report, p)
            rows.append([LABELS[p], *cells, f"{rate:,.0f}" if rate else "-"])
        lines.extend(_grid(header, rows))

    table(
        "miss ratio (lower is better; * = best policy that does not know the future)", "miss_ratio"
    )
    if t.total_bytes:
        table("byte miss ratio (share of requested bytes that missed)", "byte_miss_ratio")
    lines.append("")
    lines.append(
        "c = cache size in objects. req/s = requests simulated per second on this machine."
    )
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- JSON / CSV


def render_json(report: Report, version: str) -> str:
    payload = {"tool": "cachesim", "version": version, **report.to_dict()}
    return json.dumps(payload, indent=2) + "\n"


def render_csv(report: Report) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(
        [
            "policy",
            "capacity",
            "requests",
            "misses",
            "miss_ratio",
            "bytes_total",
            "bytes_missed",
            "byte_miss_ratio",
            "requests_per_second",
        ]
    )
    for r in report.results:
        bmr = r.byte_miss_ratio
        rps = r.requests_per_second
        writer.writerow(
            [
                r.policy,
                r.capacity,
                r.requests,
                r.misses,
                f"{r.miss_ratio:.6f}",
                "" if r.bytes_total is None else r.bytes_total,
                "" if r.bytes_missed is None else r.bytes_missed,
                "" if bmr is None else f"{bmr:.6f}",
                "" if rps is None else f"{rps:.0f}",
            ]
        )
    return buf.getvalue()


# ---------------------------------------------------------------- HTML

# One fixed colour slot per policy, so a policy keeps its colour whichever
# subset is plotted. FIFO and CLOCK are the grey baselines, OPT is the ink
# reference line; the eight others take the eight categorical hues.
_SLOT = {
    "lru": "c1",
    "arc": "c2",
    "s3fifo": "c3",
    "sieve": "c4",
    "wtinylfu": "c5",
    "2q": "c6",
    "lirs": "c7",
    "lfu": "c8",
    "fifo": "g1",
    "clock": "g2",
    "opt": "ink",
}

_CSS = """
:root{--bg:#f9f9f9;--surface:#fff;--ink:#191919;--ink2:#666;--grid:#e7e7e7;--axis:#c2c2c2;
--c1:#257de0;--c2:#f47230;--c3:#00b894;--c4:#f2a600;--c5:#ee7fac;--c6:#008a17;--c7:#6a4ce2;
--c8:#ec4647;--g:#8a8a8a}
@media (prefers-color-scheme:dark){:root{--bg:#0b0b0b;--surface:#191919;--ink:#efefef;
--ink2:#9c9c9c;--grid:#303030;--axis:#474747;
--c1:#338ced;--c2:#e76624;--c3:#00a888;--c4:#d28e05;--c5:#e24d8b;--c6:#0aac23;--c7:#9887ef;
--c8:#eb6263;--g:#8a8a8a}}
*{box-sizing:border-box}
body{margin:0;padding:24px 16px;background:var(--bg);color:var(--ink);
font:15px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
main{max-width:960px;margin:0 auto}
h1{font-size:22px;margin:0 0 4px}
h2{font-size:17px;margin:28px 0 8px}
p{margin:6px 0}
.sub,.note{color:var(--ink2);overflow-wrap:anywhere}
.note{font-size:13px}
.card{background:var(--surface);border:1px solid var(--grid);border-radius:8px;padding:16px}
.tiles{display:flex;flex-wrap:wrap;gap:12px;margin:16px 0}
.tile{flex:1 1 150px;background:var(--surface);border:1px solid var(--grid);border-radius:8px;
padding:10px 14px}
.tile b{display:block;font-size:20px;font-weight:600}
.tile span{color:var(--ink2);font-size:13px}
svg{display:block;width:100%;height:auto}
svg text{fill:var(--ink2);font-size:12px;font-family:inherit}
.gl{stroke:var(--grid);stroke-width:1}
.ax{stroke:var(--axis);stroke-width:1}
.ln{fill:none;stroke-width:2;stroke-linejoin:round;stroke-linecap:round}
.thin{stroke-width:1.25;opacity:.6}
.pt{stroke:var(--surface);stroke-width:2}
.hit{fill:transparent;stroke:none}
.c1{stroke:var(--c1)}.c2{stroke:var(--c2)}.c3{stroke:var(--c3)}.c4{stroke:var(--c4)}
.c5{stroke:var(--c5)}.c6{stroke:var(--c6)}.c7{stroke:var(--c7)}.c8{stroke:var(--c8)}
.g1{stroke:var(--g)}.g2{stroke:var(--g);stroke-dasharray:6 4}.ink{stroke:var(--ink);
stroke-dasharray:2 4}
.f-c1{fill:var(--c1)}.f-c2{fill:var(--c2)}.f-c3{fill:var(--c3)}.f-c4{fill:var(--c4)}
.f-c5{fill:var(--c5)}.f-c6{fill:var(--c6)}.f-c7{fill:var(--c7)}.f-c8{fill:var(--c8)}
.f-g1,.f-g2{fill:var(--g)}.f-ink{fill:var(--ink)}
.legend{display:flex;flex-wrap:wrap;gap:6px 18px;list-style:none;margin:12px 0 0;padding:0;
font-size:13px}
.legend li{display:flex;align-items:center;gap:6px}
.legend svg{width:28px;height:10px;flex:none}
.tw{overflow-x:auto}
table{border-collapse:collapse;width:100%;font-size:14px;font-variant-numeric:tabular-nums}
td,th{overflow-wrap:anywhere;padding:6px 10px;border-bottom:1px solid var(--grid);
text-align:right}
td+td,th+th{white-space:nowrap}
th:first-child,td:first-child{text-align:left}
th{color:var(--ink2);font-weight:600}
td.best{font-weight:700}
ul.plain{margin:6px 0;padding-left:20px}
""".strip()


def _chart(report: Report, attr: str, title: str) -> str:
    """An inline SVG line chart: miss ratio (y) against cache size (x, log scale)."""
    width, height = 900, 420
    left, right, top, bottom = 56, 36, 16, 48
    pw, ph = width - left - right, height - top - bottom
    caps = report.capacities
    # The Mattson curve covers every size; show the part between the simulated sizes.
    curve = [(c, m) for c, m in report.lru_curve if caps[0] <= c <= caps[-1]]
    use_curve = attr == "miss_ratio" and len(curve) > 1 and "lru" in report.policies
    lo, hi = math.log10(caps[0]), math.log10(caps[-1])
    values = [getattr(r, attr) for r in report.results if getattr(r, attr) is not None]
    if use_curve:
        values += [m for _, m in curve]
    # Lines, not bars, so the axis may start above zero; the tick labels say where.
    ytop = min(1.0, math.ceil(max(values, default=1.0) * 10 - 1e-9) / 10)
    ybase = max(0.0, math.floor(min(values, default=0.0) * 10 + 1e-9) / 10)
    if ytop - ybase < 0.1:
        ybase = max(0.0, ytop - 0.1)
        ytop = ybase + 0.1

    def x(c: float) -> float:
        if hi == lo:
            return left + pw / 2
        return left + pw * (math.log10(c) - lo) / (hi - lo)

    def y(v: float) -> float:
        return top + ph * (1 - (v - ybase) / (ytop - ybase))

    out = [
        f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="{escape(title, quote=True)}">'
    ]
    first, last = round(ybase * 10), round(ytop * 10)
    stride = 2 if last - first > 6 else 1
    for i in range(first, last + 1, stride):
        v = i / 10
        cls = "ax" if i == first else "gl"
        out.append(
            f'<line class="{cls}" x1="{left}" x2="{width - right}" '
            f'y1="{y(v):.1f}" y2="{y(v):.1f}"/>'
        )
        out.append(f'<text x="{left - 8}" y="{y(v) + 4:.1f}" text-anchor="end">{i * 10}%</text>')
    shown = caps if len(caps) <= 8 else caps[:: math.ceil(len(caps) / 8)]
    for c in shown:
        out.append(
            f'<line class="ax" x1="{x(c):.1f}" x2="{x(c):.1f}" '
            f'y1="{top + ph}" y2="{top + ph + 5}"/>'
        )
        out.append(f'<text x="{x(c):.1f}" y="{top + ph + 20}" text-anchor="middle">{c:,}</text>')
    out.append(
        f'<text x="{left + pw / 2:.1f}" y="{height - 6}" text-anchor="middle">'
        "cache size in objects (log scale)</text>"
    )
    for p in report.policies:
        slot = _SLOT[p]
        pts = [(c, getattr(report.get(p, c), attr)) for c in caps]
        pts = [(c, v) for c, v in pts if v is not None]
        if p == "lru" and use_curve:
            path = " ".join(f"{x(c):.1f},{y(m):.1f}" for c, m in curve)
            out.append(f'<polyline class="ln thin {slot}" points="{path}"/>')
        elif len(pts) > 1:
            path = " ".join(f"{x(c):.1f},{y(v):.1f}" for c, v in pts)
            out.append(f'<polyline class="ln {slot}" points="{path}"/>')
    # Markers go on top of every line; each carries a native tooltip.
    for p in report.policies:
        slot = _SLOT[p]
        for c in caps:
            v = getattr(report.get(p, c), attr)
            if v is None:
                continue
            tip = escape(f"{LABELS[p]}, cache {c:,}: {100 * v:.2f}%")
            out.append(
                f"<g><title>{tip}</title>"
                f'<circle class="hit" cx="{x(c):.1f}" cy="{y(v):.1f}" r="10"/>'
                f'<circle class="pt f-{slot}" cx="{x(c):.1f}" cy="{y(v):.1f}" r="4"/></g>'
            )
    out.append("</svg>")
    legend = ['<ul class="legend">']
    for p in report.policies:
        slot = _SLOT[p]
        legend.append(
            '<li><svg viewBox="0 0 28 10" aria-hidden="true">'
            f'<line class="ln {slot}" x1="1" x2="27" y1="5" y2="5"/>'
            f'<circle class="f-{slot}" cx="14" cy="5" r="3.5"/></svg>{escape(LABELS[p])}</li>'
        )
    legend.append("</ul>")
    return "".join(out) + "".join(legend)


def _table(report: Report, attr: str) -> str:
    head = "".join(f"<th>c = {c:,}</th>" for c in report.capacities)
    rows = []
    for p in report.policies:
        cells = []
        for c in report.capacities:
            value = getattr(report.get(p, c), attr)
            best = p != "opt" and value is not None and value == _best_online(report, c, attr)
            cells.append(f"<td{' class=best' if best else ''}>{escape(_pct(value))}</td>")
        rate = _rate(report, p)
        rate_cell = f"{rate:,.0f}" if rate else "-"
        rows.append(f"<tr><td>{escape(LABELS[p])}</td>{''.join(cells)}<td>{rate_cell}</td></tr>")
    return (
        "<div class=tw><table><thead><tr><th>policy</th>"
        f"{head}<th>requests / s</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div>"
    )


def render_html(report: Report, version: str, generated: str = "") -> str:
    """A single self-contained page: no scripts, no external files, strict CSP."""
    t = report.trace
    digest = base64.b64encode(hashlib.sha256(_CSS.encode("utf-8")).digest()).decode("ascii")
    csp = f"default-src 'none'; style-src 'sha256-{digest}'; base-uri 'none'; form-action 'none'"
    tiles = [("requests", f"{t.requests:,}")]
    if t.unique_keys is not None:
        tiles.append(("distinct keys", f"{t.unique_keys:,}"))
    if t.total_bytes is not None:
        tiles.append(("bytes requested", f"{t.total_bytes:,}"))
    tiles.append(("policies x cache sizes", f"{len(report.policies)} x {len(report.capacities)}"))
    if t.malformed:
        tiles.append(("malformed lines skipped", f"{t.malformed:,}"))
    parts = [
        "<!doctype html>",
        '<html lang="en"><head><meta charset="utf-8">',
        # csp is built from constants and base64 only, so it needs no escaping
        f'<meta http-equiv="Content-Security-Policy" content="{csp}">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        '<meta name="referrer" content="no-referrer">',
        f"<title>cachesim report: {escape(t.path)}</title>",
        f"<style>{_CSS}</style></head><body><main>",
        "<h1>Cache eviction policy comparison</h1>",
        f'<p class="sub">Trace: {escape(t.path)} ({escape(t.format)} format)</p>',
        '<div class="tiles">',
        *(f'<div class="tile"><b>{escape(v)}</b><span>{escape(k)}</span></div>' for k, v in tiles),
        "</div>",
        "<h2>Miss ratio by cache size</h2>",
        '<div class="card">',
        _chart(report, "miss_ratio", "Miss ratio by cache size, one line per policy"),
        "</div>",
        '<p class="note">Lower is better. Hover a point for its exact value. '
        "OPT (Belady) knows the future and is the bound no real policy can beat."
        + (
            " The thin LRU line is the exact curve between the points, from one pass of"
            " Mattson's stack algorithm."
            if report.lru_curve and "lru" in report.policies
            else ""
        )
        + "</p>",
        _table(report, "miss_ratio"),
        '<p class="note">Bold = best policy in that column that does not know the future. '
        "requests / s = simulation speed on the machine that made this report.</p>",
    ]
    if t.total_bytes:
        parts += [
            "<h2>Byte miss ratio by cache size</h2>",
            '<div class="card">',
            _chart(report, "byte_miss_ratio", "Byte miss ratio by cache size, one line per policy"),
            "</div>",
            '<p class="note">Share of the requested bytes that were not in the cache. '
            "Cache size is still counted in objects.</p>",
            _table(report, "byte_miss_ratio"),
        ]
    if t.malformed_examples:
        parts.append("<h2>Skipped input</h2><ul class=plain>")
        parts += [f"<li>{escape(e)}</li>" for e in t.malformed_examples]
        parts.append("</ul>")
    footer = f"Made by cachesim {escape(version)}"
    if generated:
        footer += f" on {escape(generated)}"
    parts.append(f'<p class="note">{footer}.</p>')
    parts.append("</main></body></html>")
    return "\n".join(parts) + "\n"
