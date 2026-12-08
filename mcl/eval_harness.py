"""First-class evaluation harness comparing raw JSON baseline vs MCL (Meeting Corpus Lookup).

Measures:
  1. Strict accuracy (meeting hit + all required facts + citation/recency check)
  2. Tokens read (exact character-based estimate ceil(chars / 4) across all tool outputs)
  3. Tool calls per question
  4. Wall-clock latency (ms)

Strategies benchmarked on identical questions and queries:
  - raw-json   : Baseline — grep raw corpus/ JSON + read matching raw meeting/summary/transcript JSON
  - md-cards   : Format only (no CLI) — grep agent/cards/ + read matching compact cards (+ chunk line)
  - mcl-bm25   : CLI BM25 — mcl search + mcl show (+ mcl cite when quote needed)
  - mcl-hybrid : CLI Hybrid — mcl search --hybrid (BM25 + local vector RRF) + mcl show (+ mcl cite)
"""

from __future__ import annotations

import json
import math
import re
import statistics
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mcl.formatters import format_cite, format_search, format_show
from mcl.parser import parse_hms
from mcl.search import STOPWORDS, WORD_RE, CorpusIndex


def estimate_tokens(text: str) -> int:
    """Deterministic token estimate (~4 chars/token, standard GPT/Claude approximation)."""
    if not text:
        return 0
    return math.ceil(len(text) / 4)


def _query_terms(query: str) -> list[str]:
    terms = [w.lower() for w in WORD_RE.findall(query or "") if w.lower() not in STOPWORDS]
    if not terms:
        terms = [w.lower() for w in WORD_RE.findall(query or "")]
    return list(dict.fromkeys(terms))


def _score_evidence(
    q: dict[str, Any],
    retrieved_mids: list[str],
    evidence_text: str,
    retrieved_dates: list[str] | None = None,
) -> dict[str, Any]:
    expected_mids = [str(x) for x in q.get("expected_meeting_ids", [])]
    low = evidence_text.lower()

    meeting_hit = any(m in retrieved_mids for m in expected_mids) if expected_mids else True

    # For recency questions, verify the expected latest date appears alongside the latest meeting
    expected_date = q.get("expected_date")
    date_ok = True
    if expected_date:
        date_ok = (expected_date in evidence_text) or (
            bool(retrieved_dates) and expected_date in retrieved_dates
        )

    fact_groups = q.get("required_facts", [])
    matched_groups = 0
    for grp in fact_groups:
        if isinstance(grp, str):
            grp = [grp]
        if any(opt.lower() in low for opt in grp):
            matched_groups += 1
    facts_ok = matched_groups == len(fact_groups)

    speaker_ok = True
    if q.get("expected_speaker"):
        speaker_ok = q["expected_speaker"].lower() in low

    ts_ok = True
    if q.get("expected_ts_sec") is not None:
        target_sec = int(q["expected_ts_sec"])
        # Look for @MM:SS, @HH:MM:SS, timestamp=NNN, or "timestamp": "HH:MM:SS"
        found_secs: list[int] = []
        for m in re.finditer(r"timestamp=(\d+(?:\.\d+)?)", evidence_text):
            found_secs.append(int(float(m.group(1))))
        for m in re.finditer(r"@(\d{1,2}:\d{2}(?::\d{2})?)", evidence_text):
            found_secs.append(parse_hms(m.group(1)))
        for m in re.finditer(r'"timestamp"\s*:\s*"(\d{2}:\d{2}:\d{2})"', evidence_text):
            found_secs.append(parse_hms(m.group(1)))
        for m in re.finditer(r'"ts"\s*:\s*"(\d{2}:\d{2}:\d{2})"', evidence_text):
            found_secs.append(parse_hms(m.group(1)))
        ts_ok = any(abs(s - target_sec) <= 120 for s in found_secs)

    passed = meeting_hit and date_ok and facts_ok and speaker_ok and ts_ok
    return {
        "passed": passed,
        "meeting_hit": meeting_hit,
        "date_ok": date_ok,
        "facts_matched": matched_groups,
        "facts_total": len(fact_groups),
        "speaker_ok": speaker_ok,
        "ts_ok": ts_ok,
    }


def _eval_raw_json(root: Path, q: dict[str, Any], top_k: int = 3) -> dict[str, Any]:
    """Baseline agent working directly on raw corpus/YYYY/<id>/{meeting,summary,transcript}.json."""
    t0 = time.perf_counter()
    corpus_dir = root / "corpus"
    terms = _query_terms(q["query"])
    client_hint = (q.get("client") or "").lower().strip()
    is_recency = q.get("sort") == "date" or q.get("category") == "recency"
    needs_quote = bool(q.get("needs_quote"))

    tool_calls = 0
    total_chars = 0

    # Tool call 1: grep across raw summary.json + meeting.json files
    tool_calls += 1
    candidates: list[tuple[float, str, Path, str]] = []
    grep_output_lines: list[str] = []

    for mfile in sorted(corpus_dir.rglob("meeting.json")):
        mdir = mfile.parent
        mid = mdir.name
        m_txt = mfile.read_text(encoding="utf-8")
        sfile = mdir / "summary.json"
        s_txt = sfile.read_text(encoding="utf-8") if sfile.exists() else ""
        combined = (m_txt + "\n" + s_txt).lower()

        if client_hint and client_hint not in combined:
            continue

        term_hits = sum(1 for t in terms if t in combined)
        if term_hits == 0:
            continue
        # Score by distinct term coverage + raw frequency
        freq = sum(combined.count(t) for t in terms)
        # Extract date from meeting.json quickly
        m_dt = re.search(r'"recording_start_time"\s*:\s*"(\d{4}-\d{2}-\d{2})', m_txt)
        if not m_dt:
            m_dt = re.search(r'"created_at"\s*:\s*"(\d{4}-\d{2}-\d{2})', m_txt)
        date_str = m_dt.group(1) if m_dt else "0000-00-00"
        score = term_hits * 10.0 + min(freq, 20) * 0.2
        candidates.append((score, date_str, mdir, mid))
        grep_output_lines.append(f"{mdir.relative_to(root)}/summary.json: matches={term_hits}")

    # Simulate realistic grep tool output size (capped at 80 lines)
    grep_out = "\n".join(grep_output_lines[:80])
    total_chars += len(grep_out)

    if is_recency:
        # Must cover most query terms, then sort newest-first
        max_cov = max((c[0] // 10 for c in candidates), default=0)
        strong = [c for c in candidates if (c[0] // 10) >= max(1, max_cov - 1)]
        strong.sort(key=lambda c: (c[1], c[0]), reverse=True)
        chosen = strong[:top_k]
    else:
        candidates.sort(key=lambda c: (c[0], c[1]), reverse=True)
        chosen = candidates[:top_k]

    # Fallback: if summary grep found nothing, grep raw transcript.json (expensive!)
    if not chosen:
        tool_calls += 1
        for tfile in sorted(corpus_dir.rglob("transcript.json")):
            mdir = tfile.parent
            t_txt = tfile.read_text(encoding="utf-8").lower()
            hits = sum(1 for t in terms if t in t_txt)
            if hits > 0:
                candidates.append((hits * 10.0, "0000-00-00", mdir, mdir.name))
        candidates.sort(key=lambda c: c[0], reverse=True)
        chosen = candidates[:top_k]
        total_chars += len(candidates) * 70

    evidence_parts: list[str] = [grep_out]
    retrieved_mids: list[str] = []
    retrieved_dates: list[str] = []

    for _, date_str, mdir, mid in chosen:
        retrieved_mids.append(mid)
        retrieved_dates.append(date_str)
        # Agent reads meeting.json + summary.json (2 tool calls per meeting)
        m_txt = (mdir / "meeting.json").read_text(encoding="utf-8")
        tool_calls += 1
        total_chars += len(m_txt)
        evidence_parts.append(m_txt)

        sfile = mdir / "summary.json"
        if sfile.exists():
            s_txt = sfile.read_text(encoding="utf-8")
            tool_calls += 1
            total_chars += len(s_txt)
            evidence_parts.append(s_txt)

        if needs_quote:
            # Agent must also read/search raw transcript.json to get verbatim speaker quote
            tfile = mdir / "transcript.json"
            if tfile.exists():
                t_txt = tfile.read_text(encoding="utf-8")
                tool_calls += 1
                # Even if truncated to a 46KB read_file chunk, raw transcript is huge
                window = t_txt[:46080]
                # Try to find a window around the first matching query term
                low_t = t_txt.lower()
                for t in terms:
                    pos = low_t.find(t)
                    if pos != -1:
                        start = max(0, pos - 4000)
                        window = t_txt[start : start + 24000]
                        break
                total_chars += len(window)
                evidence_parts.append(window)

    elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
    scoring = _score_evidence(q, retrieved_mids, "\n".join(evidence_parts), retrieved_dates)
    return {
        "strategy": "raw-json",
        "qid": q["id"],
        "category": q.get("category", "general"),
        "tool_calls": tool_calls,
        "chars_read": total_chars,
        "tokens_read": estimate_tokens("x" * total_chars),
        "latency_ms": elapsed_ms,
        "retrieved_mids": retrieved_mids,
        **scoring,
    }


def _eval_md_cards(root: Path, q: dict[str, Any], top_k: int = 3) -> dict[str, Any]:
    """Agent reading agent/cards/ (+ agent/INDEX.md) directly with file/grep tools (no CLI)."""
    t0 = time.perf_counter()
    cards_dir = root / "agent" / "cards"
    terms = _query_terms(q["query"])
    client_hint = (q.get("client") or "").lower().strip()
    is_recency = q.get("sort") == "date" or q.get("category") == "recency"

    tool_calls = 0
    total_chars = 0

    # Tool call 1: grep across compact agent/cards/**/*.md
    tool_calls += 1
    candidates: list[tuple[float, str, Path, str]] = []
    grep_lines: list[str] = []

    for cfile in sorted(cards_dir.rglob("*.md")):
        txt = cfile.read_text(encoding="utf-8")
        low = txt.lower()
        if client_hint and f'client: "{client_hint}"' not in low and client_hint not in low:
            continue
        term_hits = sum(1 for t in terms if t in low)
        if term_hits == 0:
            continue
        freq = sum(low.count(t) for t in terms)
        stem = cfile.stem  # YYYY-MM-DD-MID
        parts = stem.split("-")
        date_str = "-".join(parts[:3]) if len(parts) >= 4 else "0000-00-00"
        mid = parts[-1]
        score = term_hits * 10.0 + min(freq, 15) * 0.2
        candidates.append((score, date_str, cfile, mid))
        grep_lines.append(f"{cfile.relative_to(root)}: hits={term_hits}")

    grep_out = "\n".join(grep_lines[:60])
    total_chars += len(grep_out)

    if is_recency:
        max_cov = max((c[0] // 10 for c in candidates), default=0)
        strong = [c for c in candidates if (c[0] // 10) >= max(1, max_cov - 1)]
        strong.sort(key=lambda c: (c[1], c[0]), reverse=True)
        chosen = strong[:top_k]
    else:
        candidates.sort(key=lambda c: (c[0], c[1]), reverse=True)
        chosen = candidates[:top_k]

    evidence_parts = [grep_out]
    retrieved_mids: list[str] = []
    retrieved_dates: list[str] = []

    for _, date_str, cfile, mid in chosen:
        retrieved_mids.append(mid)
        retrieved_dates.append(date_str)
        card_txt = cfile.read_text(encoding="utf-8")
        tool_calls += 1
        total_chars += len(card_txt)
        evidence_parts.append(card_txt)

    elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
    scoring = _score_evidence(q, retrieved_mids, "\n".join(evidence_parts), retrieved_dates)
    return {
        "strategy": "md-cards",
        "qid": q["id"],
        "category": q.get("category", "general"),
        "tool_calls": tool_calls,
        "chars_read": total_chars,
        "tokens_read": estimate_tokens("x" * total_chars),
        "latency_ms": elapsed_ms,
        "retrieved_mids": retrieved_mids,
        **scoring,
    }


def _eval_cli(
    idx: CorpusIndex,
    q: dict[str, Any],
    hybrid: bool = False,
    top_cards: int = 2,
    strategy_name: str | None = None,
) -> dict[str, Any]:
    """Agent using `mcl search` + `mcl show` (+ `mcl cite` when quote/chunk verification needed)."""
    t0 = time.perf_counter()
    strategy = strategy_name or ("mcl-hybrid" if hybrid else "mcl-bm25")
    client = q.get("client") or None
    speaker = q.get("speaker") or None
    sort = "date" if (q.get("sort") == "date" or q.get("category") == "recency") else "relevance"
    needs_quote = bool(q.get("needs_quote"))

    tool_calls = 0
    total_chars = 0
    evidence_parts: list[str] = []

    # Tool call 1: `mcl search`
    tool_calls += 1
    res = idx.search(
        query=q["query"],
        client=client,
        speaker=speaker,
        kind="all",
        hybrid=hybrid,
        sort=sort,
        limit=6,
    )
    search_out = format_search(res, quiet=True)
    total_chars += len(search_out)
    evidence_parts.append(search_out)

    # Collect top distinct meeting IDs and chunk citations from hits
    seen_mids: list[str] = []
    seen_dates: list[str] = []
    chunk_cids: list[str] = []
    for h in res["hits"]:
        if h["mid"] not in seen_mids:
            seen_mids.append(h["mid"])
            seen_dates.append(h["date"])
        if h["kind"] == "chunk" and h["cid"] not in chunk_cids:
            chunk_cids.append(h["cid"])

    # Tool call 2..: `mcl show` for top meetings (usually 1-2 compact cards)
    for mid in seen_mids[:top_cards]:
        m = idx.get_meeting(mid)
        if not m:
            continue
        tool_calls += 1
        show_out = format_show(m, section="all", full=False, quiet=True)
        total_chars += len(show_out)
        evidence_parts.append(show_out)

    # If quote verification needed and we have a chunk citation, prefer top chunk of top meeting
    if needs_quote and chunk_cids:
        target_cid = next((c for c in chunk_cids if seen_mids and c.startswith(seen_mids[0] + "#")), chunk_cids[0])
        cite_res = idx.resolve_citation(target_cid, context=1)
        if cite_res:
            tool_calls += 1
            cite_out = format_cite(cite_res, quiet=True)
            total_chars += len(cite_out)
            evidence_parts.append(cite_out)

    elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
    scoring = _score_evidence(q, seen_mids[:top_cards], "\n".join(evidence_parts), seen_dates[:top_cards])
    return {
        "strategy": strategy,
        "qid": q["id"],
        "category": q.get("category", "general"),
        "tool_calls": tool_calls,
        "chars_read": total_chars,
        "tokens_read": estimate_tokens("x" * total_chars),
        "latency_ms": elapsed_ms,
        "retrieved_mids": seen_mids[:top_cards],
        **scoring,
    }


def summarize_strategy(rows: list[dict[str, Any]]) -> dict[str, Any]:
    n = max(1, len(rows))
    passed = sum(1 for r in rows if r["passed"])
    meeting_hits = sum(1 for r in rows if r["meeting_hit"])
    tokens = [r["tokens_read"] for r in rows]
    calls = [r["tool_calls"] for r in rows]
    lat = [r["latency_ms"] for r in rows]
    return {
        "strategy": rows[0]["strategy"],
        "questions": len(rows),
        "passed": passed,
        "accuracy_pct": round(100.0 * passed / n, 1),
        "meeting_recall_pct": round(100.0 * meeting_hits / n, 1),
        "avg_tokens": round(sum(tokens) / n, 1),
        "median_tokens": round(statistics.median(tokens), 1),
        "total_tokens": sum(tokens),
        "avg_tool_calls": round(sum(calls) / n, 2),
        "avg_latency_ms": round(sum(lat) / n, 2),
        "median_latency_ms": round(statistics.median(lat), 2),
        "p95_latency_ms": round(sorted(lat)[min(len(lat) - 1, int(0.95 * len(lat)))], 2),
    }


def _attach_relative_metrics(summaries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    base = next((s for s in summaries if s["strategy"] == "raw-json"), None)
    if base:
        for s in summaries:
            s["token_reduction_x"] = round(base["avg_tokens"] / max(1.0, s["avg_tokens"]), 1)
            s["speedup_x"] = round(base["avg_latency_ms"] / max(0.01, s["avg_latency_ms"]), 1)
    return summaries


def run_eval_suite(
    root: Path,
    questions_path: Path,
    strategies: tuple[str, ...] = ("raw-json", "md-cards", "mcl-bm25", "mcl-hybrid"),
) -> dict[str, Any]:
    """Run all strategies across the question set and compute overall + per-length results."""
    root = root.resolve()
    questions = json.loads(questions_path.read_text(encoding="utf-8"))
    if isinstance(questions, dict) and "questions" in questions:
        questions = questions["questions"]

    db_path = root / "agent" / "index.sqlite"
    results_by_strategy: dict[str, list[dict[str, Any]]] = {s: [] for s in strategies}

    with CorpusIndex(db_path) as idx:
        # Warm SQLite page cache once so first CLI strategy isn't penalized by cold open
        if questions:
            idx.search(questions[0]["query"], limit=1)
        for q in questions:
            dur = q.get("duration_min")
            if dur is None and q.get("expected_meeting_ids"):
                m_row = idx.get_meeting(str(q["expected_meeting_ids"][0]))
                if m_row:
                    dur = int(m_row["duration_min"])
            for strat in strategies:
                if strat == "raw-json":
                    row = _eval_raw_json(root, q)
                elif strat == "md-cards":
                    row = _eval_md_cards(root, q)
                elif strat == "mcl-bm25":
                    row = _eval_cli(idx, q, hybrid=False, strategy_name=strat)
                elif strat == "mcl-hybrid":
                    row = _eval_cli(idx, q, hybrid=True, strategy_name=strat)
                else:
                    raise ValueError(f"Unsupported eval strategy: {strat}")
                if dur is not None:
                    row["duration_min"] = int(dur)
                results_by_strategy[strat].append(row)

    summaries = _attach_relative_metrics(
        [summarize_strategy(results_by_strategy[s]) for s in strategies]
    )

    # Pick winner: highest accuracy first, then lowest avg_tokens on tie
    winner = sorted(summaries, key=lambda s: (-s["accuracy_pct"], s["avg_tokens"], s["avg_latency_ms"]))[0]

    # Per-length-condition breakdown when questions span multiple standard length conditions
    duration_buckets = sorted(
        {
            r["duration_min"]
            for s in strategies
            for r in results_by_strategy[s]
            if r.get("duration_min") is not None
        }
    )
    by_duration: dict[str, list[dict[str, Any]]] = {}
    if len(duration_buckets) >= 2 and all(d in (30, 60, 90) for d in duration_buckets):
        for d in duration_buckets:
            d_summaries = []
            for s in strategies:
                sub = [r for r in results_by_strategy[s] if r.get("duration_min") == d]
                if sub:
                    d_summaries.append(summarize_strategy(sub))
            if d_summaries:
                by_duration[str(d)] = _attach_relative_metrics(d_summaries)

    return {
        "question_count": len(questions),
        "winner": winner["strategy"],
        "summary": summaries,
        "by_duration": by_duration,
        "details": results_by_strategy,
    }


def render_markdown_report(report: dict[str, Any], title: str = "Evaluation Results") -> str:
    lines = [
        f"# {title}",
        "",
        f"- **Questions evaluated:** {report['question_count']}",
        f"- **Winning format:** `{report['winner']}`",
        "",
        "## Overall",
        "",
        "| Format | Accuracy | Meeting Recall | Avg Tokens Read | Token Reduction | Avg Tool Calls | Avg Latency | Speedup |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for s in report["summary"]:
        tr = f"{s.get('token_reduction_x', 1.0):.1f}x"
        sp = f"{s.get('speedup_x', 1.0):.1f}x"
        lines.append(
            f"| `{s['strategy']}` | {s['passed']}/{s['questions']} ({s['accuracy_pct']}%) | "
            f"{s['meeting_recall_pct']}% | {s['avg_tokens']:,.0f} | {tr} | "
            f"{s['avg_tool_calls']:.2f} | {s['avg_latency_ms']:.1f} ms | {sp} |"
        )

    by_duration = report.get("by_duration") or {}
    if by_duration:
        lines.extend(
            [
                "",
                "## By Meeting Length Condition",
                "",
                "| Length | Format | Accuracy | Avg Tokens Read | Token Reduction | Avg Tool Calls | Avg Latency | Speedup |",
                "|---|---|---:|---:|---:|---:|---:|---:|",
            ]
        )
        for dur_key in sorted(by_duration.keys(), key=lambda x: int(x)):
            for s in by_duration[dur_key]:
                tr = f"{s.get('token_reduction_x', 1.0):.1f}x"
                sp = f"{s.get('speedup_x', 1.0):.1f}x"
                lines.append(
                    f"| {dur_key} min | `{s['strategy']}` | {s['passed']}/{s['questions']} ({s['accuracy_pct']}%) | "
                    f"{s['avg_tokens']:,.0f} | {tr} | {s['avg_tool_calls']:.2f} | "
                    f"{s['avg_latency_ms']:.1f} ms | {sp} |"
                )

    lines.append("")
    return "\n".join(lines)
