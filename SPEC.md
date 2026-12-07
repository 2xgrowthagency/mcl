# Meeting Corpus Format Specification (v1)

Status: Draft v1  
CLI: `mcf`

## 1. Overview

The Meeting Corpus Format (`mcf` v1) defines a deterministic, rebuildable, agent-readable layer generated beside an immutable raw meeting archive.

```text
<repo-root>/
  corpus/                          # IMMUTABLE raw exports (never modified by mcf)
    YYYY/
      <meeting_id>/
        meeting.json
        summary.json
        transcript.json
  agent/                           # GENERATED layer (100% rebuildable via `mcf build`)
    INDEX.md                       # Single-call compact top-level index
    cards/
      YYYY/
        <YYYY-MM-DD>-<meeting_id>.md
    chunks/
      YYYY/
        <YYYY-MM-DD>-<meeting_id>.jsonl
    index.sqlite                   # SQLite FTS5 BM25 + optional local vector store
    manifest.json                  # Build metadata, counts, schema version, checksums
```

### Invariants

1. **Immutability of `corpus/`**: `mcf` only reads from `corpus/`. Deleting `agent/` and re-running `mcf build` MUST reproduce identical cards, chunks, citation IDs, and `INDEX.md`.
2. **Local-only execution**: No raw or derived meeting content is ever transmitted to a remote network endpoint. Optional neural embedding backends MUST reject non-loopback URLs.
3. **Stable citation IDs**: Every transcript chunk receives a deterministic ID `<meeting_id>#c<NNN>` (zero-padded to at least 3 digits, 1-indexed) derived strictly from speaker-turn merging rules over `transcript.json`.

---

## 2. Raw Input Contract (Fathom v1 Adapter)

Each meeting lives in `corpus/<YYYY>/<meeting_id>/` with three JSON files:

- `meeting.json`: metadata (`recording_id`, `title`, `meeting_title`, `meeting_type`, `created_at`, `recording_start_time`, `recording_end_time`, `scheduled_start_time`, `calendar_invitees`, `calendar_invitees_domains_type`, `recorded_by`, `url`, `share_url`).
- `summary.json`: `{"summary": {"template_name": "...", "markdown_formatted": "..."}}` (may be empty/null).
- `transcript.json`: `{"transcript": [{"speaker": {"display_name": "...", "matched_calendar_invitee_email": "..."}, "text": "...", "timestamp": "HH:MM:SS"}, ...]}` (may be empty).

---

## 3. Top-Level Index (`agent/INDEX.md`)

Designed to be read by an agent in **one file read** (target < 44 KB and < 750 lines for a ~500-meeting year).

```markdown
# Meeting Corpus Index (mcf v1)
meetings: 12 | span: 2026-01-08..2026-03-27 | clients: 4 | chunks: 214
layout: agent/cards/YYYY/<date>-<id>.md | agent/chunks/YYYY/<date>-<id>.jsonl
cli: mcf search "<query>" | mcf show <id> | mcf cite <cid>

## Clients
northwind(3), cedarline(3), harborlight(3), kestrel(2), internal(1)

## Meetings[12]{id|date|client|ext|min|title}
900001|2026-01-08|northwind|1|42|Q1 Launch & Checkout Architecture Review
...
```

Fields per row (pipe-delimited, newest-last chronological order):
- `id`: opaque recording/meeting ID
- `date`: `YYYY-MM-DD` (UTC from `recording_start_time` -> `scheduled_start_time` -> `created_at`)
- `client`: resolved client slug or `internal`
- `ext`: `1` if external attendees were present, `0` if internal-only
- `min`: recording duration in whole minutes
- `title`: single-line sanitized title (truncated at 48 chars to preserve single-call budget)

---

## 4. Per-Meeting Card (`agent/cards/YYYY/<YYYY-MM-DD>-<id>.md`)

YAML frontmatter followed by compact structured markdown sections. All redundant Fathom share URLs are stripped and replaced with compact inline citations `[<id>#c<NNN> @MM:SS]`.

### Frontmatter
```yaml
---
id: "900001"
date: "2026-01-08"
start: "17:00Z"
duration_min: 42
title: "Q1 Launch & Checkout Architecture Review"
type: "Client Calls"
client: "northwind"
external: true
attendees:
  - "Maya Lin (external: northwind.test)"
  - "Devon Brooks (internal)"
speakers: ["Maya Lin", "Devon Brooks"]
source: "corpus/2026/900001"
chunks: "agent/chunks/2026/2026-01-08-900001.jsonl"
chunk_count: 18
---
```

### Body Sections
1. `## Purpose` — 1–2 sentences from summary purpose (or transcript opening fallback when summary is missing).
2. `## Decisions` — concrete decisions extracted from summary takeaways/topics, each with `[<cid> @MM:SS]`. Explicitly `(none detected)` when absent.
3. `## Actions` — owner-attributed action items from `## Next Steps` (`- **Owner**: action [<cid> @MM:SS]`).
4. `## Commitments` — commitments, deliverables with deadlines, and external client promises (external attendee next steps + commitment-signaled items), with `[<cid> @MM:SS]`.
5. `## Key Takeaways` — compact takeaways with `[<cid> @MM:SS]`.
6. `## Key Quotes` — 3–5 verbatim speaker excerpts pulled directly from `transcript.json` chunks at the timestamps cited by Decisions, Commitments, and Key Takeaways (placed above Topics so default truncation preserves verified quotes):
   `- [900001#c007 @14:22] **Maya Lin**: "We will lock the Stripe checkout switch by February 10..."`
7. `## Topics` — concise topic headings and condensed bullets (capped to keep cards token-cheap; placed last so default truncation only trims topic drill-down).

---

## 5. Speaker-Turn Chunks (`agent/chunks/YYYY/<YYYY-MM-DD>-<id>.jsonl`)

Consecutive transcript entries by the same normalized speaker are merged into a single chunk until:
- the speaker changes, OR
- the silence/gap between consecutive turns exceeds `30` seconds, OR
- the accumulated chunk text exceeds `700` characters (split on turn boundary).

Each line is one compact JSON object (1-indexed line number == chunk sequence number `seq`):

```json
{"cid":"900001#c007","mid":"900001","seq":7,"speaker":"Maya Lin","external":true,"ts":"00:14:20","ts_end":"00:14:48","sec":860,"turns":[41,45],"text":"We will lock the Stripe checkout switch by February 10..."}
```

### Citation Resolution
- `<id>#c<NNN>` resolves directly to line `NNN` in the meeting's chunk JSONL file.
- `<id>@MM:SS` or `<id>@HH:MM:SS` resolves to the chunk whose `[sec, sec_end]` span covers (or is closest to) that timestamp.

---

## 6. Client Resolution (Generic, Two-Pass)

1. Identify internal domains: explicit `--internal-domain` flags, or auto-detected as the dominant non-freemail `recorded_by.email_domain`.
2. **Pass 1**: For each meeting, inspect `calendar_invitees` with `is_external=true` (or non-internal, non-freemail `email_domain`). Derive a clean slug from the domain root (e.g. `northwind-roasters.com` -> `northwind-roasters`). Collect the corpus-wide set of discovered client slugs.
3. **Pass 2**: Meetings with external invitees take their primary external slug (`external: true`). Internal-only meetings whose title matches a discovered client slug (whole-word, length >= 4) inherit that client slug with `external: false`; otherwise `client: "internal"`.

---

## 7. CLI Contract (`mcf`)

Inspired by `gh-axi`:
- Default output is compact TOON-style structured text (not verbose pretty JSON).
- Long bodies truncate cleanly with a `--full` hint.
- Every command appends compact `help[N]:` next-step hints unless `--quiet` or `--json` is passed.
- `--json` returns machine-readable JSON for pipelines and eval harnesses.
- Default corpus root resolves from `--root`, `MCF_ROOT` env var, or current working directory.

### Commands
- `mcf build [--source corpus] [--out agent] [--internal-domain DOM] [--embed none|tfidf|ollama|fastembed]`
- `mcf index [--client SLUG] [--since YYYY-MM-DD] [--until YYYY-MM-DD] [--external] [--limit N] [--json]`
- `mcf search <query> [--client SLUG] [--speaker NAME] [--attendee NAME] [--since YYYY-MM-DD] [--until YYYY-MM-DD] [--kind all|card|chunk] [--hybrid] [--limit N] [--json]`
- `mcf show <meeting_id> [--section all|decisions|actions|commitments|takeaways|topics|quotes] [--full] [--json]`
- `mcf cite <cite_id> [--context N] [--json]`
- `mcf stats [--json]`
