"""Compact gh-axi-style TOON output formatters for QML (Quick Meeting Lookup) CLI."""

from __future__ import annotations

import re
from typing import Any


def _csv_cell(val: Any, max_len: int | None = None) -> str:
    s = re.sub(r"\s+", " ", str(val if val is not None else "")).strip()
    if max_len is not None and len(s) > max_len:
        s = s[: max_len - 1].rstrip() + "…"
    if any(ch in s for ch in (",", '"', "\n")):
        s = '"' + s.replace('"', '""') + '"'
    return s


def format_index(rows: list[dict[str, Any]], total: int, quiet: bool = False) -> str:
    lines = [f"count: {len(rows)} of {total} total"]
    lines.append(f"meetings[{len(rows)}]{{id,date,client,ext,min,title}}:")
    for r in rows:
        lines.append(
            "  "
            + ",".join(
                [
                    _csv_cell(r["mid"]),
                    _csv_cell(r["date"]),
                    _csv_cell(r["client"]),
                    "1" if r["external"] else "0",
                    str(r["duration_min"]),
                    _csv_cell(r["title"], max_len=52),
                ]
            )
        )
    if not quiet:
        lines.append("help[2]:")
        lines.append("  qml show <id>                  # inspect compact meeting card")
        lines.append('  qml search "<query>" --limit 8 # search across cards and speaker turns')
    return "\n".join(lines)


def format_search(result: dict[str, Any], quiet: bool = False) -> str:
    hits = result["hits"]
    lines = [
        f"mode: {result['mode']} | hits: {len(hits)} of {result['total']} ({result['elapsed_ms']}ms)"
    ]
    if not hits:
        lines.append("results[0]: (no matches)")
        if not quiet:
            lines.append("help[2]:")
            lines.append('  qml search "<broader query>" --hybrid   # retry with local vector hybrid')
            lines.append("  qml index --limit 30                    # browse meetings by date/client")
        return "\n".join(lines)

    lines.append(f"results[{len(hits)}]{{cid,date,client,speaker,ts,score,snippet}}:")
    for h in hits:
        lines.append(
            "  "
            + ",".join(
                [
                    _csv_cell(h["cid"]),
                    _csv_cell(h["date"]),
                    _csv_cell(h["client"]),
                    _csv_cell(h["speaker"], max_len=18),
                    _csv_cell(h["ts"]),
                    f"{h['score']:.2f}",
                    _csv_cell(h["snippet"], max_len=115),
                ]
            )
        )
    if not quiet:
        first_mid = hits[0]["mid"]
        first_chunk = next((h["cid"] for h in hits if "#" in h["cid"]), f"{first_mid}#c001")
        lines.append("help[2]:")
        lines.append(f"  qml show {first_mid}                 # inspect compact card (decisions/actions/quotes)")
        lines.append(f"  qml cite {first_chunk} --context 2   # verify verbatim transcript turn")
    return "\n".join(lines)


def format_show(
    meeting: dict[str, Any],
    section: str = "all",
    full: bool = False,
    quiet: bool = False,
) -> str:
    card_md = meeting["card_md"]
    if section != "all":
        section_map = {
            "purpose": "## Purpose",
            "decisions": "## Decisions",
            "actions": "## Actions",
            "commitments": "## Commitments",
            "takeaways": "## Key Takeaways",
            "topics": "## Topics",
            "quotes": "## Key Quotes",
        }
        target_h = section_map.get(section.lower())
        if target_h:
            body_lines = card_md.splitlines()
            out = [
                f"meeting: {meeting['mid']} | {meeting['date']} | {meeting['client']} | {meeting['title']}",
                "",
            ]
            capturing = False
            for line in body_lines:
                if line.startswith("## "):
                    if capturing:
                        break
                    if line.strip() == target_h:
                        capturing = True
                        out.append(line)
                elif capturing:
                    out.append(line)
            card_md = "\n".join(out).strip()

    max_chars = 2400
    if not full and len(card_md) > max_chars:
        truncated = card_md[:max_chars].rsplit("\n", 1)[0]
        card_md = (
            f"{truncated}\n"
            f"... (truncated, {len(meeting['card_md'])} chars total — use --full or --section <name>)"
        )

    if not quiet:
        card_md += (
            "\nhelp[2]:\n"
            f"  qml cite {meeting['mid']}#c001 --context 2   # inspect verbatim transcript turns\n"
            f"  qml show {meeting['mid']} --section decisions --full"
        )
    return card_md


def format_cite(res: dict[str, Any], quiet: bool = False) -> str:
    lines = [
        f"cite: {res['citation']} | {res['date']} | {res['client']} | {res['title']}"
    ]
    lines.append(f"turns[{len(res['turns'])}]{{mark,cid,ts,speaker,text}}:")
    for t in res["turns"]:
        mark = ">>>" if t["is_target"] else "   "
        role = f"{t['speaker']}*" if t["external"] else t["speaker"]
        lines.append(f"  {mark} [{t['cid']} @{t['ts']}] {role}: {t['text']}")
    if not quiet:
        lines.append("help[2]:")
        lines.append(f"  qml show {res['mid']}                      # view full meeting card")
        lines.append(f"  qml cite {res['citation']} --context 4     # expand surrounding turns")
    return "\n".join(lines)


def format_stats(manifest: dict[str, Any], elapsed_s: float | None = None) -> str:
    idx_kb = manifest.get("index_bytes", 0) / 1024.0
    db_mb = manifest.get("sqlite_bytes", 0) / (1024.0 * 1024.0)
    clients = manifest.get("clients") or []
    timing = f" ({elapsed_s:.2f}s)" if elapsed_s is not None else ""
    lines = [
        f"schema: {manifest.get('schema_version')}",
        f"build_hash: {manifest.get('build_hash')}{timing}",
        f"meetings: {manifest.get('meetings')} | chunks: {manifest.get('chunks')} (from {manifest.get('raw_turns')} turns, {manifest.get('chunk_compression_ratio')}x merge)",
        f"clients: {len(clients)} | index: {idx_kb:.1f} KB ({manifest.get('index_lines')} lines) | sqlite: {db_mb:.2f} MB",
        f"embed_backend: {manifest.get('embed_backend')}",
    ]
    return "\n".join(lines)


def format_validation(result: dict[str, Any]) -> str:
    status = "PASS" if result.get("valid") else "FAIL"
    lines = [
        f"status: {status} | schema: {result.get('schema_version')} | build_hash: {result.get('build_hash')}",
        f"checked: {result.get('meetings_checked', 0)} meetings | {result.get('chunks_checked', 0)} chunks | sqlite: {'yes' if result.get('sqlite_checked') else 'no'}",
    ]
    errors = result.get("errors") or []
    if errors:
        lines.append(f"errors[{len(errors)}]:")
        for err in errors[:20]:
            lines.append(f"  - {err}")
        if len(errors) > 20:
            lines.append(f"  ... ({len(errors) - 20} more)")
    return "\n".join(lines)
