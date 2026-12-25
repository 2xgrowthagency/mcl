# MCL (Meeting Corpus Lookup) Output Contract Specification — `mcl-v1`

- **Schema version:** `mcl-v1`
- **Machine-readable contract:** [`specs/mcl-v1.schema.json`](mcl-v1.schema.json)
- **CLI:** `mcl`
- **Status:** Standardised v1

---

## 1. Overview & Invariants

MCL (Meeting Corpus Lookup) is the companion CLI and format for a `meeting-corpus` archive. It defines a deterministic, strictly local, rebuildable `agent/` layer generated beside an immutable raw `corpus/` archive:

```text
<corpus-root>/
  corpus/                               # IMMUTABLE raw exports (read-only)
    YYYY/
      <meeting_id>/
        meeting.json
        summary.json
        transcript.json
  agent/                                # GENERATED layer (100% rebuildable via `mcl build`)
    INDEX.md                            # Single-call compact top-level index
    cards/
      YYYY/
        <YYYY-MM-DD>-<meeting_id>.md    # Compact per-meeting card
    chunks/
      YYYY/
        <YYYY-MM-DD>-<meeting_id>.jsonl # Merged speaker-turn chunks
    index.sqlite                        # SQLite FTS5 BM25 + optional local vector store
    manifest.json                       # Deterministic build metadata & checksums
```

### Mandatory Invariants

1. **Immutability of `corpus/`**: `mcl build` only reads from `corpus/`. Raw files are never created, modified, moved, or deleted.
2. **Byte-for-byte determinism**: Running `mcl build` repeatedly on the same `corpus/` with the same flags MUST produce byte-for-byte identical `INDEX.md`, `cards/**/*.md`, `chunks/**/*.jsonl`, `index.sqlite`, and `manifest.json`. Stale generated files in `cards/` and `chunks/` from removed meetings MUST be cleaned on rebuild while preserving non-generated files (e.g. `agent/README.md`, `agent/clients.json`). `mcl build --update` MUST end with the same `INDEX.md`, cards, chunks and `build_hash`, and with the same rows, row ids and full-text entries in every table a full build writes; the file layout of `index.sqlite`, and so `sqlite_bytes`, may differ.
3. **Strictly local execution**: No raw or derived meeting content may be sent to any hosted API or remote endpoint. Core build and search (`--embed none` and `--embed tfidf`) make zero network calls. Optional local Ollama embeddings (`--embed ollama`) MUST enforce `http`/`https` loopback URLs (`127.0.0.1`, `localhost`, `::1`), disable HTTP proxies, resolve `localhost` once and connect directly to the validated loopback IP literal (preventing DNS-rebinding TOCTOU while setting the `Host` header), refuse any other DNS hostname or non-loopback IP, and apply the same validate-and-pin rule to every HTTP redirect hop.
4. **Stable citation IDs**: Every transcript chunk receives a deterministic ID `<meeting_id>#c<NNN>` (zero-padded to at least 3 digits, 1-indexed) derived strictly from speaker-turn merging rules over `transcript.json`.

---

## 2. Raw Input Contract (Fathom v1 Adapter)

Each meeting lives in `corpus/<YYYY>/<meeting_id>/` with up to three JSON files:

- `meeting.json` (required): metadata (`recording_id`, `title`, `meeting_title`, `meeting_type`, `created_at`, `recording_start_time`, `recording_end_time`, `scheduled_start_time`, `calendar_invitees`, `calendar_invitees_domains_type`, `recorded_by`, `url`, `share_url`).
- `summary.json` (optional): `{"summary": {"template_name": "...", "markdown_formatted": "..."}}`.
- `transcript.json` (optional): `{"transcript": [{"speaker": {"display_name": "...", "matched_calendar_invitee_email": "..."}, "text": "...", "timestamp": "HH:MM:SS"}, ...]}`.

---

## 3. Output Artifact 1: `agent/INDEX.md`

Designed to be read by an agent in **one file read** (target < 44 KB and < 750 lines for ~500 meetings).

```markdown
# Meeting Corpus Lookup Index (mcl-v1)
meetings: 12 | span: 2026-01-08..2026-03-27 | clients: 4 | chunks: 89
layout: agent/cards/YYYY/<date>-<id>.md | agent/chunks/YYYY/<date>-<id>.jsonl
cli: mcl search "<query>" | mcl show <id> | mcl cite <cid>

## Clients
cedarline-health(3), harborlight-logistics(3), northwind-roasters(3), kestrel-robotics(2), internal(1)

## Meetings[12]{id|date|client|ext|min|title}
900001|2026-01-08|northwind-roasters|1|30|Northwind Roasters / Q1 Checkout & Subscripti…
```

Contract rules:
- Line 1 MUST be `# Meeting Corpus Lookup Index (mcl-v1)`.
- Line 2 MUST report exact counts matching `manifest.json`: `meetings: <N> | span: <first>..<last> | clients: <C> | chunks: <K>`.
- `## Clients` lists external clients sorted by `(-count, slug)`, followed by `internal(<count>)` if present.
- `## Meetings[<N>]{id|date|client|ext|min|title}` is followed by exactly `<N>` pipe-delimited rows sorted ascending by `(date, id)`:
  - `id`: opaque meeting/recording ID (no `|`)
  - `date`: `YYYY-MM-DD` (UTC from `recording_start_time` -> `scheduled_start_time` -> `created_at`)
  - `client`: resolved client slug or `internal`
  - `ext`: `1` if external attendees were present, `0` otherwise
  - `min`: non-negative integer duration in whole minutes
  - `title`: single-line sanitized title (capped dynamically by corpus size to keep `INDEX.md` single-call readable)

---

## 4. Output Artifact 2: Per-Meeting Cards (`agent/cards/YYYY/<YYYY-MM-DD>-<id>.md`)

YAML frontmatter followed by compact structured Markdown sections. Redundant share URLs are stripped and replaced with compact inline citations `[<id>#c<NNN> @MM:SS]`.

### Required Frontmatter Fields

```yaml
---
id: "900001"
date: "2026-01-08"
start: "17:00Z"
duration_min: 30
title: "Northwind Roasters / Q1 Checkout & Subscription Kickoff"
type: "Client Calls"            # optional; present when meeting_type is non-empty
client: "northwind-roasters"
external: true
attendees:
  - "Maya Lin (external: northwind-roasters.test)"
  - "Devon Brooks (internal)"
speakers: ["Devon Brooks", "Maya Lin"]
source: "corpus/2026/900001"
chunks: "agent/chunks/2026/2026-01-08-900001.jsonl"
chunk_count: 9
---
```

### Body Structure (Canonical Section Order)

1. `# <YYYY-MM-DD> | <title>`
2. `## Purpose` — 1–2 sentence purpose (or transcript opening fallback when summary is missing).
3. `## Decisions` — concrete decisions extracted from takeaways/topics with `[<cid> @MM:SS]`, or `- (none detected)`.
4. `## Actions` — owner-attributed action items (`- **Owner**: action [<cid> @MM:SS]`), or `- (none)`.
5. `## Commitments` — external promises and commitment-signaled deliverables with `[<cid> @MM:SS]`, or `- (none detected)`.
6. `## Key Takeaways` — compact takeaways with `[<cid> @MM:SS]`, or `- (none)`.
7. `## Key Quotes` — up to 5 verbatim transcript excerpts anchored to high-signal timestamps:
   `- [900001#c003 @05:15] **Maya Lin**: "..."` (or `- (no transcript turns)`).
8. `## Topics` (optional, present when topics exist) — concise `### <Topic>` headings and condensed bullets (placed last so default truncation preserves decisions, actions, commitments, takeaways, and quotes).

---

## 5. Output Artifact 3: Speaker-Turn Chunks (`agent/chunks/YYYY/<YYYY-MM-DD>-<id>.jsonl`)

Consecutive transcript turns by the same speaker are deterministically merged into one chunk until any of:
- speaker changes, OR
- timestamp gap exceeds `30` seconds, OR
- accumulated text exceeds `700` characters (split on turn boundary).

Each line is one compact UTF-8 JSON object (`separators=(",", ":")`) with exactly 11 fields:

```json
{"cid":"900001#c003","mid":"900001","seq":3,"speaker":"Maya Lin","external":true,"ts":"00:05:15","ts_end":"00:05:20","sec":315,"sec_end":320,"turns":[4,5],"text":"..."}
```

Contract rules:
- Line number (1-indexed) MUST equal `seq`.
- `cid` MUST equal `f"{mid}#c{seq:03d}"`.
- `sec_end >= sec >= 0`.
- `turns` MUST be `[start_idx, end_idx]` with `0 <= start_idx <= end_idx`.
- `text` MUST be non-empty.

### Citation Resolution
- `<id>#c<NNN>` resolves directly to chunk `seq == NNN`.
- `<id>@MM:SS` or `<id>@HH:MM:SS` resolves to the nearest chunk by timestamp `sec`.

---

## 6. Output Artifact 4: Local Search Index (`agent/index.sqlite`)

Self-contained SQLite 3 database (`PRAGMA journal_mode = DELETE`, no `-wal`/`-shm` sidecars) with deterministic sorted inserts.

Required tables:
- `meta(key, value)` — MUST include `schema_version` (`mcl-v1`), `build_hash`, `embed_backend`, `embed_model`, `embed_url`, `meetings`, `chunks`, `raw_turns`.
- `meetings(mid, year, date, start_utc, duration_min, title, meeting_type, client, external, attendees_text, speakers_text, purpose, decisions_text, actions_text, commitments_text, takeaways_text, topics_text, quotes_text, card_md, card_rel, chunks_rel, source_rel, chunk_count)`
- `chunks(id, cid, mid, seq, speaker, external, ts, ts_end, sec, sec_end, turns_json, text)`
- `cards_fts` — FTS5 virtual table (`tokenize = 'porter unicode61'`) over card fields.
- `chunks_fts` — external-content FTS5 virtual table (`content='chunks', content_rowid='id', tokenize='porter unicode61'`).
- `term_idf(term, idf)` and `doc_term_weights(term, mid, weight)` — local zero-dependency TF-IDF + subword sparse vector tables (populated when `--embed tfidf`).
- `dense_vectors(mid, vec_json)` — optional loopback Ollama dense vectors (populated when `--embed ollama`).

Optional tables, written only by `mcl build --update` and private to it (readers MUST ignore them):
- `update_state(name, value)` — the settings the index was built with, and per meeting the size, times and hash of its raw files and the hashes of its generated files.
- `update_terms(mid, terms)` — per-meeting term counts, from which `term_idf` and `doc_term_weights` are recomputed (`--embed tfidf` only).

Required secondary indexes:
- `idx_meetings_date`, `idx_meetings_client`, `idx_chunks_mid_seq`, `idx_chunks_speaker`, `idx_dtw_term`.

---

## 7. Output Artifact 5: Deterministic Build Manifest (`agent/manifest.json`)

Strictly deterministic JSON object (no volatile wall-clock timestamps or runtime durations):

```json
{
  "schema_version": "mcl-v1",
  "spec": "specs/mcl-v1.schema.json",
  "build_hash": "0123456789abcdef",
  "meetings": 12,
  "raw_turns": 124,
  "chunks": 89,
  "chunk_compression_ratio": 1.39,
  "date_span": {
    "first": "2026-01-08",
    "last": "2026-03-27"
  },
  "clients": ["cedarline-health", "harborlight-logistics", "kestrel-robotics", "northwind-roasters"],
  "internal_domains": ["studio-alpha.test"],
  "index_bytes": 1475,
  "index_lines": 21,
  "sqlite_bytes": 438272,
  "embed_backend": "tfidf",
  "artifacts": {
    "index": "INDEX.md",
    "cards_dir": "cards",
    "chunks_dir": "chunks",
    "sqlite": "index.sqlite",
    "manifest": "manifest.json"
  }
}
```

- `build_hash` is the first 16 lowercase hex chars of SHA-256 over `INDEX.md`, every generated card (`card_rel` + UTF-8 bytes), and every generated chunk JSONL (`chunks_rel` + UTF-8 bytes) in sorted `(date, mid)` order.
- `index_bytes`, `index_lines`, and `sqlite_bytes` MUST match the actual files on disk.

---

## 8. Client Resolution (Generic, Two-Pass)

1. Identify internal domains: explicit `--internal-domain` flags, or auto-detected as the dominant non-freemail `recorded_by.email_domain` (ties broken lexicographically).
2. **Pass 1**: Scan `calendar_invitees` with `is_external=true` (or non-internal, non-freemail `email_domain`) and derive clean client slugs from domain roots.
3. **Pass 2**: Meetings with external invitees take their primary external slug (`external: true`). Internal-only meetings whose title matches a discovered client slug (whole-word, length >= 4) inherit that slug (`external: false`); otherwise `client: "internal"`.

---

## 9. CLI Contract (`mcl`)

- Default output is compact TOON-style structured text.
- Long bodies truncate cleanly with a `--full` hint.
- Next-step `help[N]:` hints are appended unless `--quiet` or `--json` is passed.
- `--json` returns machine-readable JSON for pipelines and eval harnesses.
- Root resolution order: `--root`, `MCL_ROOT`, or cwd/ancestors containing `agent/index.sqlite` or `corpus/`.

### Commands
- `mcl build [--source corpus] [--out agent] [--internal-domain DOM] [--embed none|tfidf|ollama] [--update]`
- `mcl validate [--out agent] [--json]`
- `mcl index [--client SLUG] [--since YYYY-MM-DD] [--until YYYY-MM-DD] [--external] [--limit N] [--json]`
- `mcl search <query> [--client SLUG] [--speaker NAME] [--attendee NAME] [--since YYYY-MM-DD] [--until YYYY-MM-DD] [--kind all|card|chunk] [--hybrid] [--sort relevance|date] [--limit N] [--json]`
- `mcl show <meeting_id> [--section all|purpose|decisions|actions|commitments|takeaways|topics|quotes] [--full] [--json]`
- `mcl cite <cite_id> [--context N] [--json]`
- `mcl stats [--json]`
