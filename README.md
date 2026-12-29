# MCL — Meeting Corpus Lookup

An open-sourceable, local-first, deterministic format, CLI (`mcl`), and evaluation harness — the companion lookup tool for a `meeting-corpus` archive.

![Flow: a meeting export is archived unchanged, MCL indexes it into cards, chunks and BM25 search, and an agent reads only the small cited slices it needs instead of the raw JSON](docs/images/mcl-flow.svg)

## Why

Raw meeting exports are designed for backup, not agent consumption:
- A single 60-minute call produces ~250 KB of repetitive JSON (~65,000 tokens).
- Summary bullets repeat 90-character share URLs dozens of times per meeting.
- Finding "which meeting decided X", "what client Y committed to", or "when Z was last discussed" forces agents to burn thousands of tokens grepping raw JSON files.

`mcl` generates a **deterministic, rebuildable `agent/` layer** beside your immutable `corpus/` directory:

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

The versioned output contract is defined in [`specs/mcl-v1.md`](specs/mcl-v1.md) and [`specs/mcl-v1.schema.json`](specs/mcl-v1.schema.json).

## Privacy and local execution

- **Raw exports stay untouched.** Everything in `agent/` can be deleted and rebuilt byte-for-byte deterministically in seconds via `mcl build`.
- **Zero hosted APIs.** No hosted embedding, LLM, or cloud search calls. Core build and search (`--embed tfidf` and `--embed none`) make zero network calls and use only Python 3.10+ stdlib + SQLite FTS5.
- **Loopback-only neural option.** Optional local Ollama embeddings (`--embed ollama`) strictly enforce `http`/`https` loopback URLs (`127.0.0.1` / `localhost` / `::1`), pin validated loopback IPs across redirects, disable proxies, and refuse remote endpoints.
- **Optional private lookup, off by default.** [Setup, verification, revocation and recovery](docs/private-lookup.md). Only explicitly paired computers of the same owner may send a query and bounded results directly over mutual TLS. The archive must be reachable. No discovery, proxy, hosted model, result cache, sync or fallback. A paired agent can read across clients and keep what it receives. Agent owners must keep clients separate and outputs private.
- **Synthetic-only repository.** This repository contains 100% synthetic fixture meetings (`*.test` domains) and includes a local privacy scanner to check repositories against private blocklists before publishing.

## Quickstart

Requires **Python 3.10+** (zero third-party packages required).

```bash
# 1. Build the agent layer deterministically from synthetic fixtures (or your own corpus/)
./bin/mcl --root fixtures build --source corpus --out agent

# 2. Validate all 5 outputs (INDEX.md, cards, chunks, index.sqlite, manifest.json) against mcl-v1
./bin/mcl --root fixtures validate --out agent

# 3. Read the single-call index or filter via CLI
./bin/mcl --root fixtures index --client northwind-roasters

# 4. Search across cards and speaker-turn chunks (compact TOON output)
./bin/mcl --root fixtures search "Stripe Checkout" --limit 5
./bin/mcl --root fixtures search "warehouse gripper python" --hybrid --limit 5

# 5. Inspect a compact meeting card
./bin/mcl --root fixtures show 900001
./bin/mcl --root fixtures show 900001 --section decisions --full

# 6. Verify any citation ID (<id>#cNNN or <id>@MM:SS) against verbatim transcript turns
./bin/mcl --root fixtures cite 900001#c003 --context 2
```

Set `MCL_ROOT` to avoid passing `--root` on every command.

### Keeping a growing archive up to date

```bash
./bin/mcl --root fixtures build --update
```

`--update` redoes only the meetings that were added, changed or removed, and ends with the same files and the same searchable content as a full build. Only the internal layout of `index.sqlite` and its size, which `manifest.json` records, can differ. Without `--json`, it prints what it did, such as `update: 1 added, 0 changed, 0 removed`.

- The first `--update` is a full build that also saves what later updates need, inside `index.sqlite`. A plain `mcl build` saves nothing, so use `--update` every time.
- It falls back to a full build when the settings, the MCL version or the Python version changed, or when the detected internal domain did. With `--embed ollama` it always does a full build.
- The old index keeps answering searches until the new one is complete. If a run stops halfway, run `--update` again.
- Do not run two builds of the same archive at once.

### Example CLI Output

```text
mode: bm25 | hits: 4 of 9 (1.26ms)
results[4]{cid,date,client,speaker,ts,score,snippet}:
  900001,2026-01-08,northwind-roasters,card,--:--,1.89,"**Checkout Decision:** Decided to migrate the storefront checkout from LegacyCart to Stripe Checkout..."
  900004,2026-02-04,northwind-roasters,card,--:--,1.85,"**Launch Slippage Decision:** Agreed to push the Stripe Checkout go-live from February 14 to February 20..."
  900008#c003,2026-03-02,northwind-roasters,Owen Mercer,04:45,1.56,"Ten days into live Stripe Checkout and mobile conversion jumped from two point eight percent..."
help[2]:
  mcl show 900001                 # inspect compact card (decisions/actions/quotes)
  mcl cite 900008#c003 --context 2   # verify verbatim transcript turn
```

## Supported Export Formats

- **Currently supported:** Fathom JSON exports (`corpus/YYYY/<meeting_id>/{meeting,summary,transcript}.json`), as specified in [`specs/mcl-v1.md`](specs/mcl-v1.md).
- **Planned:** Other meeting tools and export formats can be added through the input format/adapter layer while targeting the same `mcl-v1` `agent/` output contract.

## Benchmark & Evaluation Harness

The built-in seeded generator ([`fixtures/generate_fixtures.py`](fixtures/generate_fixtures.py)) creates 12 fully synthetic meetings evenly split across three realistic call lengths at ~140 spoken words per minute:
- **30 min (4 calls):** ~4,200 words each
- **60 min (4 calls):** ~8,400 words each
- **90 min (4 calls):** ~12,600 words each

The 24-question evaluation (`8` questions per length condition) compares `raw-json` (grepping and reading raw exports), `md-cards` (grepping compact cards without the CLI), `mcl-bm25`, and `mcl-hybrid`. Tokens are measured deterministically as `ceil(chars / 4)` across all tool outputs; latency is wall-clock retrieval time on local disk.

![Bar chart: average tokens read per question. mcl-bm25 reads 7.0x, 5.7x and 7.8x fewer tokens than raw JSON on 30-, 60- and 90-minute calls (6.8x overall), with 24/24 answers correct](docs/images/benchmark-tokens.svg)

### Overall (12 meetings, 24 questions)

| Format | Accuracy | Avg Tokens Read | Token Reduction | Avg Tool Calls | Avg Latency | Speedup |
|---|---:|---:|---:|---:|---:|---:|
| `raw-json` | 24/24 (100.0%) | 7,967 | 1.0x | 6.83 | 2.9 ms | 1.0x |
| `md-cards` | 24/24 (100.0%) | 3,711 | 2.1x | 3.79 | 1.1 ms | 2.7x |
| **`mcl-bm25`** | **24/24 (100.0%)** | **1,177** | **6.8x** | **2.71** | **1.6 ms** | **1.8x** |
| `mcl-hybrid` | 24/24 (100.0%) | 1,371 | 5.8x | 3.00 | 1.2 ms | 2.3x |

### By Meeting Length Condition (`mcl-bm25` vs `raw-json`)

| Length | `raw-json` Tokens | `mcl-bm25` Tokens | Token Reduction | `raw-json` Latency | `mcl-bm25` Latency | Accuracy |
|---|---:|---:|---:|---:|---:|---:|
| 30 min (8 q) | 7,526 | 1,079 | **7.0x** | 3.6 ms | 0.8 ms | 8/8 (100.0%) |
| 60 min (8 q) | 7,332 | 1,291 | **5.7x** | 2.9 ms | 2.6 ms | 8/8 (100.0%) |
| 90 min (8 q) | 9,044 | 1,162 | **7.8x** | 2.1 ms | 1.6 ms | 8/8 (100.0%) |

Note: the 30- and 90-minute sets each include a verbatim quote verification question (which forces `raw-json` to read a raw transcript slice while `mcl-bm25` resolves one compact chunk via `mcl cite`). Latency gains increase further on larger archives because raw file scans scale linearly while SQLite FTS5 stays indexed.

Reproduce locally:

```bash
python3 fixtures/generate_fixtures.py
./bin/mcl --root fixtures build --source corpus --out agent
python3 evals/run_eval.py \
  --root fixtures \
  --questions evals/synthetic_questions.json \
  --title "MCL Synthetic Benchmark (12 meetings: 4x30m, 4x60m, 4x90m; 24 questions)"
python3 scripts/make_charts.py   # redraw docs/images/benchmark-tokens.svg from evals/results_synthetic.md
```

See [`evals/results_synthetic.md`](evals/results_synthetic.md) for the full breakdown across all four formats, [`specs/mcl-v1.md`](specs/mcl-v1.md) and [`specs/mcl-v1.schema.json`](specs/mcl-v1.schema.json) for the versioned output contract, [`SPEC.md`](SPEC.md) for the spec index, and [`STRATEGY.md`](STRATEGY.md) for the vision: what this project is for, what belongs in it and what stays out.

See [`CHANGELOG.md`](CHANGELOG.md) for major improvements in plain language.

## Tests

The private lookup tests also require an `openssl` command supporting `req -addext` and a POSIX environment with Python TLS 1.3. They use disposable identities and loopback, not a live archive.

```bash
python3 -m unittest discover -s tests -v
```
On pull requests to `agent-format`, the **Neocontext tests** check runs the full suite, or just the private-data scan when changes are limited to `README.md`, `CHANGELOG.md`, `STRATEGY.md`, `SPEC.md` and `docs/`.
