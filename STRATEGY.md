# Strategy: QML (Quick Meeting Lookup)

## Vision

Make private meeting archives effortlessly readable, searchable, and verifiable by AI agents—without sending private transcripts to third-party APIs or burning a context window on raw JSON exports.

Raw meeting exports from tools like Fathom, Zoom, or Gong are archival formats, not agent formats. A single one-hour call produces 250 KB of repetitive JSON (~65,000 tokens), bloated with repeated speaker metadata and 90-character timestamp URLs on every bullet. An archive of 500 calls exceeds 100 MB. Agents trying to answer simple operational questions ("Which meeting decided X?", "What did client Y commit to?", "When was Z last discussed?") waste tens of thousands of tokens grepping raw JSON and still miss ground truth.

**QML (Quick Meeting Lookup)** (originally prototyped as `mcf` / `meeting-corpus-format`) defines an open, local-first, rebuildable agent layer that sits cleanly beside immutable raw exports:

1. **One-call corpus overview (`INDEX.md`)** — a compact, tabular top-level index small enough for an agent to read in a single file call.
2. **Compact per-meeting cards (`cards/`)** — deterministic markdown summaries separating decisions, actions, commitments, takeaways, topics, and timestamped verbatim quotes, cutting per-meeting token cost by ~100x.
3. **Speaker-turn chunks with stable citation IDs (`chunks/`)** — consecutive same-speaker utterances merged into line-addressable JSONL chunks (`<meeting_id>#c<NNN>`) with exact start/end timestamps and raw turn ranges.
4. **Token-cheap CLI (`qml`, alias `mcf`) in the spirit of `gh-axi`** — `build`, `validate`, `index`, `search`, `show`, `cite`, and `stats` commands that emit compact structured text by default, surface next-step hints, and run sub-second queries over SQLite FTS5 BM25 plus optional local-only hybrid vector search.
5. **First-class evals** — every format change is benchmarked on real and synthetic question sets measuring accuracy, tokens read, tool calls, and latency against the frozen raw JSON baseline.

## Design Principles

- **Raw exports are sacred.** The generated layer lives in a sibling directory (`agent/`) and is 100% byte-for-byte deterministically rebuildable from `corpus/`. Raw files are never mutated or deleted.
- **Privacy by architecture.** Zero hosted embedding APIs, zero third-party search services, zero LLM preprocessing calls required. All indexing, vectorization, and retrieval run strictly locally.
- **Zero-dependency core.** Python 3.10+ standard library + SQLite FTS5 is all that is needed for full build, validation, BM25 search, and local TF-IDF subword hybrid search. Local neural embedding backends (such as local Ollama) are strictly optional and enforce loopback-only checks.
- **Agent-first ergonomics.** Inspired by `gh-axi`, CLI output is compact, predictable, truncated sensibly by default, and includes actionable follow-up commands so agents do not have to guess flags.
- **Cite or it didn't happen.** Every extracted decision, action, commitment, and quote carries a stable `<meeting_id>#c<NNN>` citation ID that resolves in milliseconds to the verbatim speaker transcript with surrounding context.

## Target Adoption Path

1. **Private validation** — validate the `qml-v1` contract, CLI, and eval benchmarks on a real 500+ meeting Fathom archive in a private repository against a tagged raw baseline while keeping all real data strictly isolated.
2. **Synthetic-only open-source release** — publish the versioned spec, CLI, synthetic fixtures, schema validator, and eval harness as an open-source repository usable standalone or inside Second Brain / agent OS workflows.
3. **Adapter expansion** — extend raw export parsers beyond Fathom to Fireflies, Granola, Gong, Zoom VTT, and Whisper transcripts while preserving the exact same `qml-v1` `agent/` output contract.

## Non-Goals

- Replacing the raw source-of-truth archive or deleting source exports.
- Hosting a cloud search server, SaaS sync layer, or remote vector database.
- Automatically publishing private meeting excerpts into shared wikis or public knowledge bases.
