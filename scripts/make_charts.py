#!/usr/bin/env python3
"""Regenerate the README benchmark chart from evals/results_synthetic.md.

Reads the "Overall" and "By Meeting Length Condition" tables written by
evals/run_eval.py and renders a horizontal bar chart of average tokens read per
question (raw-json vs md-cards vs mcl-bm25) as a self-contained SVG that adapts
to light and dark color schemes. Standard library only.

Usage:
    python3 scripts/make_charts.py
    python3 scripts/make_charts.py --results evals/results_synthetic.md \
        --out docs/images/benchmark-tokens.svg
"""

from __future__ import annotations

import argparse
import math
import re
from pathlib import Path
from xml.sax.saxutils import escape

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_RESULTS = REPO_ROOT / "evals" / "results_synthetic.md"
DEFAULT_OUT = REPO_ROOT / "docs" / "images" / "benchmark-tokens.svg"

# Plotted formats, top to bottom within each group, with their CSS class.
SERIES = (
    ("raw-json", "raw JSON (grep + read files)", "s-raw"),
    ("md-cards", "md cards (grep, no CLI)", "s-cards"),
    ("mcl-bm25", "mcl-bm25", "s-mcl"),
)
HIGHLIGHT = "mcl-bm25"
BASELINE = "raw-json"

STYLE = """
svg { --bg:#ffffff; --border:#d0d7de; --text:#1f2328; --muted:#59636e;
  --grid:#eaeef2; --axis:#8c959f; --raw:#8c959f; --cards:#f47230; --mcl:#257de0;
  --pill:#ddf4ff; --pill-text:#0550ae; }
@media (prefers-color-scheme: dark) {
  svg { --bg:#0d1117; --border:#30363d; --text:#e6edf3; --muted:#9198a1;
    --grid:#21262d; --axis:#6e7681; --raw:#6e7681; --cards:#e76624; --mcl:#338ced;
    --pill:#0c2d6b; --pill-text:#cae8ff; }
}
text { font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","Noto Sans",Helvetica,Arial,sans-serif; fill:var(--text); }
.bg { fill:var(--bg); stroke:var(--border); }
.title { font-size:18px; font-weight:600; }
.sub { font-size:12.5px; fill:var(--muted); }
.group { font-size:13px; font-weight:600; }
.acc { font-size:11.5px; fill:var(--muted); }
.val { font-size:12px; fill:var(--muted); font-variant-numeric:tabular-nums; }
.val-hi { font-size:12px; font-weight:600; font-variant-numeric:tabular-nums; }
.tick { font-size:11px; fill:var(--muted); font-variant-numeric:tabular-nums; }
.legend { font-size:12px; }
.grid { stroke:var(--grid); stroke-width:1; }
.axis { stroke:var(--axis); stroke-width:1; }
.sep { stroke:var(--border); stroke-width:1; stroke-dasharray:3 3; }
.s-raw { fill:var(--raw); } .s-cards { fill:var(--cards); } .s-mcl { fill:var(--mcl); }
.pill { fill:var(--pill); } .pill-text { font-size:11.5px; font-weight:600; fill:var(--pill-text); }
"""


def _cells(line: str) -> list[str]:
    return [c.strip().strip("*`").strip() for c in line.strip().strip("|").split("|")]


def _tables(md: str) -> dict[str, list[dict[str, str]]]:
    """Map each '## Heading' to the rows of the first pipe table under it."""
    tables: dict[str, list[dict[str, str]]] = {}
    heading = None
    header: list[str] | None = None
    for line in md.splitlines():
        if line.startswith("## "):
            heading, header = line[3:].strip(), None
            continue
        if heading is None or not line.lstrip().startswith("|"):
            if header is not None and line.strip() == "":
                heading, header = None, None
            continue
        cells = _cells(line)
        if header is None:
            header = cells
            tables[heading] = []
        elif all(set(c) <= set("-:") for c in cells):
            continue
        else:
            tables[heading].append(dict(zip(header, cells)))
    return tables


def _num(text: str) -> float:
    m = re.search(r"[-\d,.]+", text)
    if not m:
        raise ValueError(f"no number in {text!r}")
    return float(m.group(0).replace(",", ""))


def _accuracy(text: str) -> tuple[int, int]:
    m = re.match(r"(\d+)/(\d+)", text)
    if not m:
        raise ValueError(f"unexpected accuracy cell {text!r}")
    return int(m.group(1)), int(m.group(2))


def load_groups(results_path: Path) -> tuple[str, list[dict]]:
    """Return (benchmark description, chart groups: per-length conditions, then Overall)."""
    md = results_path.read_text(encoding="utf-8")
    m = re.search(r"^# .*?\((.+)\)\s*$", md, re.M)
    about = m.group(1) if m else "synthetic questions"
    tables = _tables(md)
    overall = tables.get("Overall")
    by_len = tables.get("By Meeting Length Condition")
    if not overall or not by_len:
        raise SystemExit(f"{results_path}: missing 'Overall' or 'By Meeting Length Condition' table")

    groups: dict[str, dict] = {}
    for row in by_len:
        groups.setdefault(row["Length"], {"label": row["Length"].replace(" min", "-min calls"), "rows": {}})
        groups[row["Length"]]["rows"][row["Format"]] = row
    ordered = [groups[k] for k in sorted(groups, key=_num)]
    ordered.append({"label": "Overall", "rows": {row["Format"]: row for row in overall}})

    out = []
    for g in ordered:
        rows = g["rows"]
        missing = [s for s, _, _ in SERIES if s not in rows]
        if missing:
            raise SystemExit(f"{results_path}: group {g['label']!r} lacks {missing}")
        out.append({
            "label": g["label"],
            "tokens": {s: _num(rows[s]["Avg Tokens Read"]) for s, _, _ in SERIES},
            "reduction": rows[HIGHLIGHT]["Token Reduction"],
            "accuracy": {s: _accuracy(rows[s]["Accuracy"]) for s, _, _ in SERIES},
        })
    return about, out


def _fmt(n: float) -> str:
    return f"{n:,.0f}"


def render_svg(about: str, groups: list[dict]) -> str:
    width = 760
    left = 150          # group label column
    plot_w = 430
    right_pad = width - left - plot_w
    bar_h, bar_gap, group_gap = 14, 3, 20
    top = 150

    max_tok = max(v for g in groups for v in g["tokens"].values())
    step = 2500
    axis_max = step * math.ceil(max_tok / step)

    def x(v: float) -> float:
        return left + plot_w * v / axis_max

    group_h = len(SERIES) * bar_h + (len(SERIES) - 1) * bar_gap
    plot_h = len(groups) * group_h + (len(groups) - 1) * group_gap
    height = top + plot_h + 64

    all_correct = all(c == t for g in groups for c, t in g["accuracy"].values())
    overall = groups[-1]
    hi_c, hi_t = overall["accuracy"][HIGHLIGHT]
    acc_note = (
        f"Every format answered {hi_c}/{hi_t} questions correctly (100%)."
        if all_correct else
        f"{HIGHLIGHT} answered {hi_c}/{hi_t} questions correctly."
    )

    p: list[str] = []
    a = p.append
    a(f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
      f'viewBox="0 0 {width} {height}" role="img" aria-labelledby="t d">')
    a(f'<title id="t">Tokens read per question: raw JSON vs MCL</title>')
    desc = "; ".join(
        f"{g['label']}: " + ", ".join(f"{s} {_fmt(g['tokens'][s])}" for s, _, _ in SERIES)
        + f" ({g['reduction']} fewer with {HIGHLIGHT})" for g in groups
    )
    a(f'<desc id="d">{escape(desc)}. {escape(acc_note)}</desc>')
    a(f"<style>{STYLE}</style>")
    a(f'<rect class="bg" x="0.5" y="0.5" width="{width - 1}" height="{height - 1}" rx="12"/>')
    a('<text class="title" x="28" y="40">Tokens read per question (lower is better)</text>')
    a(f'<text class="sub" x="28" y="62">Synthetic benchmark ({escape(about)})</text>')
    a(f'<text class="sub" x="28" y="82">{escape(acc_note)}</text>')

    # Legend
    lx = 28
    for _, label, cls in SERIES:
        a(f'<rect class="{cls}" x="{lx}" y="102" width="12" height="12" rx="3"/>')
        a(f'<text class="legend" x="{lx + 18}" y="112.5">{escape(label)}</text>')
        lx += 18 + int(len(label) * 6.2) + 22

    # Grid and ticks
    for i in range(0, int(axis_max) + 1, step):
        gx = x(i)
        a(f'<line class="{"axis" if i == 0 else "grid"}" x1="{gx:.1f}" y1="{top - 6}" '
          f'x2="{gx:.1f}" y2="{top + plot_h + 6}"/>')
        a(f'<text class="tick" x="{gx:.1f}" y="{top + plot_h + 22}" text-anchor="middle">{_fmt(i)}</text>')
    a(f'<text class="tick" x="{left + plot_w / 2:.1f}" y="{top + plot_h + 42}" '
      'text-anchor="middle">average tokens read per question</text>')

    y = top
    for gi, g in enumerate(groups):
        if gi == len(groups) - 1:
            sy = y - group_gap / 2
            a(f'<line class="sep" x1="28" y1="{sy:.1f}" x2="{width - 28}" y2="{sy:.1f}"/>')
        a(f'<text class="group" x="28" y="{y + 18}">{escape(g["label"])}</text>')
        c, t = g["accuracy"][HIGHLIGHT]
        a(f'<text class="acc" x="28" y="{y + 35}">{c}/{t} correct</text>')
        by = y
        for s, _, cls in SERIES:
            v = g["tokens"][s]
            w = max(x(v) - left, 2)
            # 4px rounded data end, square at the baseline.
            a(f'<path class="{cls}" d="M{left},{by} h{w - 4:.1f} a4,4 0 0 1 4,4 v{bar_h - 8} '
              f'a4,4 0 0 1 -4,4 h{-(w - 4):.1f} z"/>')
            tx = left + w + 6
            if s == HIGHLIGHT:
                a(f'<text class="val-hi" x="{tx:.1f}" y="{by + 11}">{_fmt(v)}</text>')
                px = tx + len(_fmt(v)) * 7.4 + 8
                pill = f"{g['reduction']} fewer than {BASELINE}"
                pw = len(pill) * 6.2 + 14
                a(f'<rect class="pill" x="{px:.1f}" y="{by - 2}" width="{pw:.1f}" height="18" rx="9"/>')
                a(f'<text class="pill-text" x="{px + 7:.1f}" y="{by + 11}">{escape(pill)}</text>')
            else:
                a(f'<text class="val" x="{tx:.1f}" y="{by + 11}">{_fmt(v)}</text>')
            by += bar_h + bar_gap
        y += group_h + group_gap
    a("</svg>")
    assert right_pad > 0
    return "\n".join(p) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--results", type=Path, default=DEFAULT_RESULTS)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = ap.parse_args(argv)
    svg = render_svg(*load_groups(args.results))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(svg, encoding="utf-8")
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
