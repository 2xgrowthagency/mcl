#!/usr/bin/env python3
"""Run the MCL (Meeting Corpus Lookup) evaluation suite and print a Markdown table + optional JSON report."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from mcl.eval_harness import render_markdown_report, run_eval_suite


def main() -> int:
    p = argparse.ArgumentParser(description="Run MCL (Meeting Corpus Lookup) retrieval evaluation suite")
    p.add_argument("--root", required=True, help="Corpus root containing corpus/ and agent/")
    p.add_argument("--questions", required=True, help="Path to ground-truth questions JSON")
    p.add_argument("--title", default="MCL (Meeting Corpus Lookup) Evaluation", help="Report heading")
    p.add_argument("--out-md", help="Optional path to write Markdown report")
    p.add_argument("--out-json", help="Optional path to write detailed JSON report")
    args = p.parse_args()

    report = run_eval_suite(Path(args.root), Path(args.questions))
    md = render_markdown_report(report, title=args.title)
    print(md)

    if args.out_md:
        Path(args.out_md).write_text(md, encoding="utf-8")
    if args.out_json:
        Path(args.out_json).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
