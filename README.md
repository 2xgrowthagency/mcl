# QML — Quick Meeting Lookup

An open-sourceable, local-first, deterministic format, CLI (`qml`), and evaluation harness for private meeting archives.

Inspired by [`gh-axi`](https://github.com/2xgrowthagency/gh-axi) (compact, token-cheap agent CLI defaults) and [`runneth-tools/corpus-search`](https://github.com/runneth-tools/corpus-search) (single-file SQLite + hybrid BM25/vector retrieval with zero external infrastructure).

> **Backward compatibility:** QML was originally prototyped as `mcf` (`meeting-corpus-format`). `bin/mcf`, `python3 -m mcf`, and the `MCF_ROOT` environment variable remain working aliases for `bin/qml`, `python3 -m qml`, and `QML_ROOT`.

## Why

Raw meeting exports (such as Fathom JSON archives) are designed for backup, not agent consumption:
- A single 60-minute call produces ~250 KB of repetitive JSON (~65,000 tokens).
- Summary bullets repeat 90-character share URLs dozens of times per meeting.
- Finding "which meeting decided X", "what client Y committed to", or "when Z was last discussed" forces agents to burn thousands of tokens grepping raw JSON files.

`qml` generates a **deterministic, rebuildable `agent/` layer** beside your immutable `corpus/` directory:

```text
<corpus-root>/
  corpus/                          # IMMUTABLE raw exports (never modified)
  agent/
    INDEX.md                       # Single-call compact index (<44 KB for ~500 meetings)
    cards/YYYY/<date>-<id>.md      # Compact markdown card (decisions, actions, commitments, quotes)
    chunks/YYYY/<date>-<id>.jsonl  # Merged speaker-turn chunks with stable citation IDs (<id>#cNNN)
    index.sqlite                   # Local SQLite FTS5 BM25 + optional local vector index
    manifest.json                  # Deterministic build hash, counts, and contract metadata
```

The versioned output contract is defined in [`specs/qml-v1.md`](specs/qml-v1.md) and [`specs/qml-v1.schema.json`](specs/qml-v1.schema.json).

## Privacy & Local-Only Invariants

- **Raw exports stay untouched.** Everything in `agent/` can be deleted and rebuilt byte-for-byte deterministically in seconds via `qml build`.
- **Zero hosted APIs.** No OpenAI, Cohere, or cloud search calls. Core build and search (`--embed tfidf` and `--embed none`) make zero network calls and use only Python 3.10+ stdlib + SQLite FTS5.
- **Loopback-only neural option.** Optional local Ollama embeddings (`--embed ollama`) strictly enforce `http`/`https` loopback URLs (`127.0.0.1` / `localhost` / `::1`) and refuse remote endpoints.
- **Synthetic-only repository.** This repository contains 100% synthetic fixture meetings (`*.test` domains) and includes `mcf/privacy.py` to scan repos against private blocklists before open-sourcing.

## Quickstart

Requires **Python 3.10+** (zero third-party packages required).

```bash
# 1. Build the agent layer deterministically from synthetic fixtures (or your own corpus/)
./bin/qml --root fixtures build --source corpus --out agent

# 2. Validate all 5 outputs (INDEX.md, cards, chunks, index.sqlite, manifest.json) against qml-v1
./bin/qml --root fixtures validate --out agent

# 3. Read the single-call index or filter via CLI
./bin/qml --root fixtures index --client northwind-roasters

# 4. Search across cards and speaker-turn chunks (compact TOON output)
./bin/qml --root fixtures search "Stripe Checkout" --limit 5
./bin/qml --root fixtures search "warehouse gripper python" --hybrid --limit 5

# 5. Inspect a compact meeting card
./bin/qml --root fixtures show 900001
./bin/qml --root fixtures show 900001 --section decisions --full

# 6. Verify any citation ID (<id>#cNNN or <id>@MM:SS) against verbatim transcript turns
./bin/qml --root fixtures cite 900001#c003 --context 2

# Legacy alias still works identically
./bin/mcf --root fixtures search "Stripe Checkout" --limit 5
```

### Example CLI Output

```text
mode: bm25 | hits: 4 of 9 (1.26ms)
results[4]{cid,date,client,speaker,ts,score,snippet}:
  900001,2026-01-08,northwind-roasters,card,--:--,1.89,"**Checkout Decision:** Decided to migrate the storefront checkout from LegacyCart to Stripe Checkout..."
  900004,2026-02-04,northwind-roasters,card,--:--,1.85,"**Launch Slippage Decision:** Agreed to push the Stripe Checkout go-live from February 14 to February 20..."
  900008#c003,2026-03-02,northwind-roasters,Owen Mercer,04:45,1.56,"Ten days into live Stripe Checkout and mobile conversion jumped from two point eight percent..."
help[2]:
  qml show 900001                 # inspect compact card (decisions/actions/quotes)
  qml cite 900008#c003 --context 2   # verify verbatim transcript turn
```

## Evaluation Harness

Run the built-in 24-question synthetic evaluation comparing `raw-json`, `md-cards`, `qml-bm25`, and `qml-hybrid`:

```bash
python3 evals/run_eval.py \
  --root fixtures \
  --questions evals/synthetic_questions.json \
  --title "QML Synthetic Fixture Evaluation (12 meetings, 24 questions)"
```

See [`evals/results_synthetic.md`](evals/results_synthetic.md) for the recorded synthetic benchmark, [`specs/qml-v1.md`](specs/qml-v1.md) and [`specs/qml-v1.schema.json`](specs/qml-v1.schema.json) for the versioned output contract, [`SPEC.md`](SPEC.md) for the spec index, and [`STRATEGY.md`](STRATEGY.md) for the vision and roadmap.

## Tests

```bash
python3 -m unittest discover -s tests -v
```
