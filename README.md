# meeting-corpus-format (`mcf`)

An open-sourceable, local-first, agent-readable format, CLI, and evaluation harness for private meeting archives.

Inspired by [`gh-axi`](https://github.com/2xgrowthagency/gh-axi) (compact, token-cheap agent CLI defaults) and [`runneth-tools/corpus-search`](https://github.com/runneth-tools/corpus-search) (single-file SQLite + hybrid BM25/vector retrieval with zero external infrastructure).

## Why

Raw meeting exports (such as Fathom JSON archives) are designed for backup, not agent consumption:
- A single 60-minute call produces ~250 KB of repetitive JSON (~65,000 tokens).
- Summary bullets repeat 90-character share URLs dozens of times per meeting.
- Finding "which meeting decided X", "what client Y committed to", or "when Z was last discussed" forces agents to burn thousands of tokens grepping raw JSON files.

`mcf` generates a **deterministic, rebuildable `agent/` layer** beside your immutable `corpus/` directory:

```text
<corpus-root>/
  corpus/                      # IMMUTABLE raw exports (never modified)
  agent/
    INDEX.md                   # Single-call compact index (<44 KB for ~500 meetings)
    cards/YYYY/<date>-<id>.md  # Compact markdown card (decisions, actions, commitments, quotes)
    chunks/YYYY/<date>-<id>.jsonl  # Merged speaker-turn chunks with stable citation IDs (<id>#cNNN)
    index.sqlite               # Local SQLite FTS5 BM25 + optional local vector index
    manifest.json              # Build hash, counts, and metadata
```

## Privacy & Local-Only Invariants

- **Raw exports stay untouched.** Everything in `agent/` can be deleted and rebuilt in seconds via `mcf build`.
- **Zero hosted APIs.** No OpenAI, Cohere, or cloud search calls. Core search uses Python 3.10+ stdlib SQLite FTS5 BM25 plus an optional zero-dependency local TF-IDF/subword vector layer (`--hybrid`).
- **Loopback-only neural option.** Optional local Ollama embeddings (`--embed ollama`) strictly enforce loopback URLs (`127.0.0.1` / `localhost` / `::1`) and refuse remote endpoints.
- **Synthetic-only repository.** This repository contains 100% synthetic fixture meetings (`*.test` domains) and includes `mcf/privacy.py` to scan repos against private blocklists before open-sourcing.

## Quickstart

Requires **Python 3.10+** (zero third-party packages required).

```bash
# 1. Build the agent layer from synthetic fixtures (or your own corpus/)
./bin/mcf --root fixtures build --source corpus --out agent

# 2. Read the single-call index or filter via CLI
./bin/mcf --root fixtures index --client northwind-roasters

# 3. Search across cards and speaker-turn chunks (compact TOON output)
./bin/mcf --root fixtures search "Stripe Checkout" --limit 5
./bin/mcf --root fixtures search "warehouse gripper python" --hybrid --limit 5

# 4. Inspect a compact meeting card
./bin/mcf --root fixtures show 900001
./bin/mcf --root fixtures show 900001 --section decisions --full

# 5. Verify any citation ID (<id>#cNNN or <id>@MM:SS) against verbatim transcript turns
./bin/mcf --root fixtures cite 900001#c003 --context 2
```

### Example CLI Output

```text
mode: bm25 | hits: 4 of 9 (1.26ms)
results[4]{cid,date,client,speaker,ts,score,snippet}:
  900001,2026-01-08,northwind-roasters,card,--:--,1.89,"**Checkout Decision:** Decided to migrate the storefront checkout from LegacyCart to Stripe Checkout..."
  900004,2026-02-04,northwind-roasters,card,--:--,1.85,"**Launch Slippage Decision:** Agreed to push the Stripe Checkout go-live from February 14 to February 20..."
  900008#c003,2026-03-02,northwind-roasters,Owen Mercer,04:45,1.56,"Ten days into live Stripe Checkout and mobile conversion jumped from two point eight percent..."
help[2]:
  mcf show 900001                 # inspect compact card (decisions/actions/quotes)
  mcf cite 900008#c003 --context 2   # verify verbatim transcript turn
```

## Evaluation Harness

Run the built-in 24-question synthetic evaluation comparing `raw-json`, `md-cards`, `mcf-bm25`, and `mcf-hybrid`:

```bash
python3 evals/run_eval.py \
  --root fixtures \
  --questions evals/synthetic_questions.json \
  --title "Synthetic Fixture Evaluation (12 meetings, 24 questions)"
```

See [`evals/results_synthetic.md`](evals/results_synthetic.md) for the recorded synthetic benchmark, [`SPEC.md`](SPEC.md) for the full format contract, and [`STRATEGY.md`](STRATEGY.md) for the vision and roadmap.

## Tests

```bash
python3 -m unittest discover -s tests -v
```
