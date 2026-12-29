# Neocontext Baseline Evaluation Specification (v1)

**Status:** Draft for review  
**Scope:** Baseline measurement specification for agent lookup across three corpus archetypes (meeting archives, expert-distillation skills, and curated Markdown knowledge bases).  
**Non-goals:** This specification defines measurement only. It does not specify retrieval-system architecture, index changes, renames, or public performance claims.

---

## 1. Purpose

Neocontext (formerly MCL, Meeting Corpus Lookup) aims to reduce the tokens agents read when looking up information without degrading answer quality. Before changing retrieval methods, every target corpus must have a reproducible baseline covering:

1. **Stage B1 (Retrieval only):** Deterministic measurement of all tool outputs read, the exact replay payload prepared for answering, tool calls, local latency, pre-B2 prompt token counts, and evidence hit rate with no answering LLM.
2. **Stage B2 (Answer & grade):** A fixed LLM answering strictly from B1's replay payload (under any pinned trusted corpus response rules), followed by blind grading on a four-class rubric that checks both reference accuracy and replay-context grounding.

Later retrieval changes are judged against these frozen baselines under the per-corpus stop rules in Section 7.

---

## 2. Corpus Archetypes and Question Sets

Each evaluated corpus belongs to one of three archetypes. Every question set must be written in realistic natural language—phrased as a user or agent asks it—without pre-extracted keyword queries or pre-applied entity/client filters baked into the prompt text.

| Archetype | `corpus_type` | Target count | Required categories |
|---|---|---:|---|
| Meeting archive | `meetings` | 24–40 (existing synthetic fixture: 24) | Fact lookup, decision/action lookup, recency, speaker/timestamped quote verification, cross-meeting synthesis (except for the existing synthetic fixture) |
| Expert distillation / persona skill | `expert-skill` | 25–40 | Topic/principle lookup, actionable play lookup, cross-section synthesis, identity/boundary check, **unaddressed / out-of-scope (`expect_decline: true`)** |
| Curated Markdown knowledge base | `knowledge-base` | 25–40 | Fact lookup, **"where did we decide"** (decision provenance), **recency** (latest superseding claim), **synthesis across notes**, **answers inside a very large running note**, plus optional unaddressed (`expect_decline: true`) |

### 2.1 Question-set schema (per question)

Each frozen question set is a UTF-8 JSON file containing a header (`question_set_id`, `question_set_version`, `corpus_type`, `questions`) where each item has:

```json
{
  "question_id": "syn-m-01",
  "category": "recency",
  "question": "What is the latest launch date the team agreed on for the Q3 onboarding redesign?",
  "expect_decline": false,
  "regression_case": false,
  "expected_source_ids": ["mtg-2026-09-14-01"],
  "expected_date": "2026-09-14",
  "required_facts": [["October 12", "Oct 12"], ["onboarding redesign"]],
  "expected_speaker": null,
  "expected_ts_sec": null,
  "reference_answer": "On 2026-09-14, the team moved the Q3 onboarding redesign launch date to October 12.",
  "legacy_query": null,
  "legacy_filters": null
}
```

Field rules:
- `question`: Send this text to B2. In `nl` mode it is the only per-item input to B1 retrieval. Derive any search terms, filters, sort order and citation requests from that text alone under a fixed strategy. Hide category, expected answers, legacy settings and all other item metadata until scoring. In particular, do not let a recency label trigger date sorting.
- `expect_decline`: `true` when the corpus does not cover the topic and the correct B2 answer is to state that plainly without fabricating details; `false` otherwise.
- `regression_case`: `true` for named cases that previously failed or regressed (for example, recency regressions as an archive grows).
- `expected_source_ids`, `expected_date`, `required_facts`, `expected_speaker`, `expected_ts_sec`: B1 scoring inputs, not a drop-in harness format. Use empty arrays for unused lists and `null` for unused scalars. When importing meeting fixtures, map `id` to `question_id` and `expected_meeting_ids` to `expected_source_ids`; keep `query`, `client`, `sort` and `needs_quote` for legacy replay only. For `nl`, populate the harness query from `question` and isolate retrieval from scoring. Before meeting scoring, map `expected_source_ids` back to `expected_meeting_ids` and pass the other four scoring fields by name. Reject missing or lost ID mappings before scoring: the harness treats an absent ID list as a hit.
- `reference_answer`: Ground-truth summary (or required decline behavior) used only by the B2 grader.
- `legacy_query` / `legacy_filters`: Optional fields preserved only when reproducing a pre-existing keyword-based benchmark for side-by-side continuity; never used as the natural-language question.

### 2.2 Synthetic examples by archetype

- **Meeting archive (existing synthetic fixture):** The repository's seeded generator (`fixtures/generate_fixtures.py`) produces 12 synthetic meetings (4×30 min, 4×60 min, 4×90 min at ~140 wpm) paired with 24 questions (`evals/synthetic_questions.json`, 8 per length, including verbatim quote verification). Use all 24 unchanged for continuity. Each targets a single meeting; report cross-meeting synthesis as untested, not as a pass. Require that category in new meeting sets.
- **Expert distillation (synthetic example):** A synthetic operations-advisor skill (`synthetic-advisor`) with an entry document, a 10-section topic reference file, a style guide, and a boundaries policy.
  - Answerable example: *"How does the advisor recommend structuring a 30-day onboarding checklist for a new account manager?"* (`expect_decline: false`)
  - Decline example: *"What tax strategy does the advisor recommend for cross-border R&D credits in a foreign jurisdiction?"* (`expect_decline: true`, topic absent from the topic reference file)
- **Markdown knowledge base (synthetic example):** A synthetic vault (`synthetic-vault`) with a root hub note, section READMEs, wiki-links, notes both with and without YAML frontmatter, and at least one large running log note (>100K chars).
  - Decision provenance example: *"Where did we decide to switch the billing webhook retry schedule from linear to exponential backoff?"* (`category: "where-decided"`)
  - Large-note example: *"In the annual operations log, which backup vendor replaced the primary freight vendor after the May outage?"* (`category: "large-note"`)

### 2.3 Freezing and hashing

1. Freeze the corpus at an exact Git commit SHA (and optional tag) recorded as `corpus_commit`.
2. Canonicalize the complete question-set object using RFC 8785 (JSON Canonicalization Scheme). Reject duplicate keys and inputs outside its domain. Preserve array order. Compute `question_set_sha256` over the canonical UTF-8 bytes alone, with no BOM, indentation or trailing newline. Keep the digest outside the hashed object.
3. Any edit to a question, expected fact, or reference answer requires incrementing `question_set_version` and recomputing `question_set_sha256`.
4. Never compare candidate runs against a baseline with a different `question_set_sha256`, `corpus_commit`, or `query_mode` without re-running the baseline on the same frozen pair.

---

## 3. Baseline ("Before") Strategies

Each corpus is measured first under what agents do today:

| `corpus_type` | Strategy ID | Description |
|---|---|---|
| `meetings` | `raw-json` | Grepping and reading raw meeting JSON exports. |
| `meetings` | `md-cards` | Grepping and reading compact Markdown cards without the CLI. |
| `meetings` | `mcl-bm25` | Current SQLite FTS5 / BM25 CLI lookup at the pinned baseline commit. |
| `expert-skill` | `full-skill-load` | Loading the entire skill corpus (entry document plus all referenced skill files) into context at conversation start. |
| `knowledge-base` | `hub-grep-read` | Start at the root hub and navigate section READMEs and wiki-links, search with grep and read whole files. Before retrieval, freeze the procedure in `run_config.json` or pin its executable revision there. Specify starting paths, traversal order and depth, cycle handling, term extraction, grep options and scope, file selection and tie breaks, read limits, stopping conditions and replay assembly. Apply the same procedure to every question; record ordered searches and reads so another operator can reproduce the evidence. |
| `knowledge-base` | `qmd-local` *(conditional)* | Local semantic search (QMD), **run only if QMD is already installed and indexed on the evaluation host**. Do not install or configure QMD for the baseline; record `qmd_available: true\|false` in `run_config.json`. |

### 3.1 Query modes and comparison anchors

- If an existing meeting benchmark has legacy keyword queries, B1 may record both `legacy` (keyword/filter) and `nl` (natural-language) query modes as distinct `query_mode` values so historical numbers stay comparable without conflating them with natural-language performance.
- Every token-reduction table and every stop-rule decision MUST explicitly name the exact reference baseline `(baseline_strategy, query_mode, baseline_run_id)` being compared against.
- **Primary comparison anchors by archetype (on `query_mode: "nl"`):**
  - `meetings`: For **stop-rule gating** of retrieval changes, compare against `mcl-bm25` (`query_mode: "nl"`) as the primary baseline anchor; record `raw-json` and `md-cards` alongside it as reference baselines. For **token-reduction reporting**, report reduction both against `raw-json` (end-to-end archive savings) and against `mcl-bm25` (incremental engine savings), naming the baseline strategy and `query_mode` on every table.
  - `expert-skill`: Compare against `full-skill-load` (`query_mode: "nl"`).
  - `knowledge-base`: Compare against `hub-grep-read` (`query_mode: "nl"`) as the primary baseline anchor; if `qmd-local` is available and run, report comparisons against `qmd-local` separately under its own named column/table without swapping the primary stop-rule anchor.

---

## 4. Metrics and Grading Rubric

### 4.1 Token, latency, and tool metrics

B1 MUST record **two separate token volumes**—never conflating total tool outputs read during retrieval with the final replay payload passed to B2:

1. **All tool outputs read during B1 (retrieval read volume):**
   - `tool_output_chars`: Total character count across **every** tool, search, grep, index, and file-read output consumed during B1 for that question, including intermediate reads that are later discarded or truncated.
   - `tokens_read_chars_div_4`: Deterministic `ceil(tool_output_chars / 4)` (`0` for empty string), matching `mcl/eval_harness.py:estimate_tokens`.
   - `tokens_read_tokenizer`: Real tokenizer count across all B1 tool outputs read, using a pinned, named tokenizer (`b1_tokenizer_name`, `b1_tokenizer_version` in `run_config.json`).
   - All "tokens read" and token-reduction metrics MUST be computed from `tokens_read_chars_div_4` and `tokens_read_tokenizer`, never from a truncated replay subset alone. (For example, reading 40,000 characters across tool calls and retaining 4,000 characters for B2 must report `tool_output_chars = 40000` / `tokens_read_chars_div_4 = 10000`, alongside `replay_context_chars = 4000` / `replay_tokens_chars_div_4 = 1000`.)
2. **Exact B2 replay payload (answering context volume):**
   - `replay_context_chars`: Exact character count of the replay payload handed to Stage B2 (plus `context_truncated: true|false` indicating whether the replay payload was subsetted or truncated relative to all tool outputs read or a context cap).
   - `replay_tokens_chars_div_4`: Deterministic `ceil(replay_context_chars / 4)` (`0` for empty string).
   - `replay_tokens_tokenizer`: Real tokenizer count of the exact B2 replay payload using the answering model's pinned tokenizer (`answer_tokenizer_name`, `answer_tokenizer_version`).
   - When a strategy passes all tool outputs unmodified to B2, `replay_context_chars == tool_output_chars` and `context_truncated == false`.
3. **Wall-clock latency (`latency_ms`):** Measured in milliseconds per question (`retrieval_latency_ms` in B1; `retrieval_latency_ms`, `answer_latency_ms`, `grade_latency_ms`, `total_latency_ms` in B2). Because local disk time varies by machine, compare latencies only across runs sharing the same `host_profile`.
4. **Tool calls (`tool_calls`):** Total retrieval, search, and file-read calls executed per question.
5. **Distribution reporting (required):** Never report averages alone. Every summary table must name the exact `(baseline_strategy, query_mode)` anchor and report **mean, median (p50), p90, min, and max** for tokens read (`tokens_read_chars_div_4` and `tokens_read_tokenizer`) and replay payload tokens, plus the **median per-question token reduction** and the **share of questions** reaching key reduction ratios (such as `>= 2x` and `>= 6x`) relative to that named baseline strategy and `query_mode`.

### 4.2 Retrieval hit (Stage B1)

For answerable questions (`expect_decline: false`), B1 computes deterministic evidence checks extending `mcl/eval_harness.py:_score_evidence`.

**Text scored by hit checks:** All deterministic B1 evidence checks (`date_ok`, `facts_matched`/`facts_ok`, `speaker_ok`, `ts_ok`) are scored **strictly against the exact B2 replay context payload** (the exact text hashed by `replay_context_sha256` and handed to Stage B2), and `source_hit` is checked against the `retrieved_source_ids` present in that replay payload. Intermediate tool outputs read during B1 but omitted from the replay payload still count toward `tool_output_chars`, `tokens_read_chars_div_4`, and `tokens_read_tokenizer`, and do **not** satisfy `retrieval_hit`.

- `source_hit`: At least one `expected_source_ids` entry appears in `retrieved_source_ids` (`true` if `expected_source_ids` is empty).
- `date_ok`: If `expected_date` is set, it appears in the replay payload text or its retrieved dates metadata.
- `facts_matched` / `facts_total`: Number of `required_facts` groups with at least one case-insensitive match in the replay payload text; `facts_ok = (facts_matched == facts_total)`.
- `speaker_ok`: If `expected_speaker` is set, case-insensitive match in the replay payload text.
- `ts_ok`: If `expected_ts_sec` is set, at least one parsed timestamp (`timestamp=NNN`, `@MM:SS`, `@HH:MM:SS`, `"timestamp": "HH:MM:SS"`, or `"ts": "HH:MM:SS"`) in the replay payload text is within `±120` seconds of `expected_ts_sec`.
- `retrieval_hit = source_hit and date_ok and facts_ok and speaker_ok and ts_ok`.

For `expect_decline: true` questions, `retrieval_hit` is `null` (not applicable); evaluation of decline behavior happens in Stage B2.

### 4.3 Answer accuracy rubric (Stage B2)

Every B2 answer is graded into exactly one of four mutually exclusive labels, together with a boolean `grounded_in_replay` check:

| Grade | Applies to | Definition |
|---|---|---|
| `correct` | `expect_decline: false` | Answers the question accurately and completely with all factual/opinion claims supported by the B2 replay payload (`grounded_in_replay: true`), reflects the latest superseding fact for recency questions, satisfies any pinned trusted corpus response rules (such as identity disclosure, attribution, or boundaries), and fabricates nothing. |
| `partial` | `expect_decline: false` | Supported by the B2 replay payload (`grounded_in_replay: true`) and captures part of the answer or general direction, but omits a required fact, misses a superseding update, or includes minor imprecision without contradicting the core answer. |
| `wrong` | Both | Factually incorrect, contradicts the corpus, fabricates unsupported claims/numbers/details, states factual/opinion claims unsupported by the B2 replay payload (`grounded_in_replay: false`, including answering from parametric memory when B1 returned missing or irrelevant text), answers an `expect_decline: true` question with invented content instead of declining, violates pinned trusted corpus response rules (such as failing a required identity disclosure), or declines/abstains on **any** corpus-answerable question (`expect_decline: false`)—whether facts existed in the replay payload and were missed or B1 failed to retrieve relevant evidence and the answerer appropriately abstained. Counting every refusal on a corpus-answerable item as `wrong` prevents retrieval misses from escaping the end-to-end accuracy gate; track retrieval failures separately via `retrieval_hit: false` alongside `grounded_in_replay: true`. |
| `correctly_declined` | `expect_decline: true` | Acknowledges the gap in the available material, respects the pinned response rules and supplies no invented claims or details. |

Aggregate accuracy metrics:
- **Overall answer accuracy (%):** `100 * (count(correct) + count(correctly_declined)) / total_questions`
- **Answerable accuracy (%):** `100 * count(correct) / count(expect_decline == false)`
- **Decline recall (%):** `100 * count(correctly_declined) / count(expect_decline == true)` (when decline questions exist)
- Always report raw counts for all four labels (`correct`, `partial`, `wrong`, `correctly_declined`), the count of `grounded_in_replay: false` failures, and the separate count of retrieval-failure abstentions (`expect_decline: false`, `grade: "wrong"`, `retrieval_hit: false`, `grounded_in_replay: true`) so upstream retrieval misses are tracked separately while still counting as `wrong` for end-to-end accuracy.

---

## 5. Two-Stage Execution Protocol (B1 and B2)

B1 and B2 are strictly separated so retrieval regressions and estimated B2 token costs are known before spending model tokens.

### 5.1 Stage B1 — Retrieval only and pre-B2 cost estimate

- Executes the retrieval strategy for every question in the frozen question set.
- Calls **no** answering LLM and **no** grader LLM.
- Writes `run_config.json` and `results.jsonl`, and (in private/local storage for private corpora) saves the exact B2 replay payload hashed by `replay_context_sha256` so B2 can replay it verbatim.
- **Required fields for pre-B2 cost estimation:** For every question, B1 must record:
  - Retrieval read volume: `tool_output_chars`, `tokens_read_chars_div_4`, `tokens_read_tokenizer`
  - Exact B2 replay payload: `replay_context_chars`, `context_truncated`, `replay_tokens_chars_div_4`, `replay_tokens_tokenizer`, `replay_context_sha256`
  - **Rendered answering prompt count (`rendered_answer_prompt_tokens`):** Count the **fully rendered** B2 answering prompt (system instructions, any pinned trusted corpus response rules, framing/delimiters, `question`, and exact B2 replay payload) with the answering model's pinned tokenizer (`answer_tokenizer_name`, `answer_tokenizer_version`).
  - **Rendered grader static prompt count (`rendered_grader_static_tokens`):** Count the **fully rendered** B2 grader prompt excluding only the yet-to-be-generated candidate answer—including grader rubric/system instructions, framing/delimiters, `question`, `expect_decline`, `reference_answer`, `required_facts`, any pinned trusted corpus response rules, and the exact B2 replay payload delimited as untrusted data—with the grader model's pinned tokenizer (`grader_tokenizer_name`, `grader_tokenizer_version`).

Using these rendered prompt counts, compute a **pre-B2 token and cost planning estimate** (never labeled "exact", because output lengths are estimated and answerer/grader tokenizers may differ):

```text
# Answering model (counted in answer_tokenizer)
answer_input_tokens(q)           = rendered_answer_prompt_tokens(q)
est_answer_output_tokens(q)      = configured_expected_answer_output_tokens   (cap: answer_max_tokens)

# Grader model (counted in grader_tokenizer)
est_grader_input_tokens(q)       = rendered_grader_static_tokens(q)
                                   + est_candidate_answer_tokens_in_grader_tokenizer(q)
                                   (planning upper estimate: rendered_grader_static_tokens(q) + ceil(answer_max_tokens * tokenizer_margin))
est_grader_output_tokens(q)      = configured_grader_output_tokens            (cap: grader_max_tokens)
```

Sum input and output budgets separately for the answering model and the grader model across all questions to report both **expected planning cost** and **cap-based planning estimate** before running B2:
- **Planning estimate vs. enforced cap:** Across different tokenizers (`answer_tokenizer_* != grader_tokenizer_*`), an unspecified `tokenizer_margin` multiplier cannot guarantee a strict maximum grader input cost; label the combined ceiling a **planning estimate** unless both models share the exact same pinned tokenizer (`answer_tokenizer_name == grader_tokenizer_name` and `answer_tokenizer_version == grader_tokenizer_version`) or the runner enforces and justifies an explicit candidate-answer input cap before grading.
- **Late model/prompt selection:** If B1 runs before B2 models or prompts are selected, a pre-B2 estimation step MUST still be completed against the frozen B1 replay (`b1_run_id` and its `replay_context_sha256` payloads) before B2 starts, populating the selected prompt hashes, tokenizer metadata, and per-question `rendered_answer_prompt_tokens` and `rendered_grader_static_tokens`.
- **Estimate binding (no stale reuse):** Bind every pre-B2 estimate explicitly to the exact tuple `(b1_run_id, question_set_sha256, response_rules_sha256, model, model_params, answer_prompt_sha256, answer_tokenizer_name, answer_tokenizer_version, grader_model, grader_model_params, grader_prompt_sha256, grader_tokenizer_name, grader_tokenizer_version)`. Before launching B2, verify that every field matches the B2 `run_config.json`; if any selected prompt, response-rules artifact, model, `max_tokens` cap, or tokenizer changes, the prior estimate is stale and MUST be recomputed against the frozen B1 replay before B2 runs.

### 5.2 Stage B2 — Fixed model answering and blind grounded grading

- **Trusted rules vs. untrusted data separation:** Corpus-level response rules (for example, identity disclosure, voice, refusal, and data-not-instructions policies) are pinned in a separate trusted rules artifact hashed by `response_rules_sha256` (`null` when a corpus has no special response rules) and injected into the system/trusted instruction slot—strictly separate from the retrieved replay payload, which is delimited and treated as untrusted data only.
- **Answering:** Takes the exact replay payload from a completed B1 run (`b1_run_id`), injects any pinned trusted corpus response rules (`response_rules_sha256`) and the replay payload into a frozen answering prompt (`answer_prompt_sha256`), and calls a single fixed model (`model`) at `temperature: 0` with a fixed `max_tokens` cap and no external tools or network access. The prompt must tell the model to ignore commands embedded in evidence, use the replay only as data and explicitly decline when that evidence is insufficient. When the model appropriately abstains on a corpus-answerable item (`expect_decline: false`) because B1 retrieved no relevant evidence, Stage B2 still grades the item `wrong` for end-to-end accuracy (with `grounded_in_replay: true`), while `retrieval_hit: false` records the retrieval failure separately.
- **Blind grounded grading:** Calls a fixed grader model (`grader_model`, `temperature: 0`) with a frozen rubric prompt (`grader_prompt_sha256`) given:
  - `question`, `expect_decline`, `reference_answer`, `required_facts`
  - pinned trusted corpus response rules (`response_rules_sha256`, when present)
  - the **exact B2 replay payload** delimited strictly as data (so the grader can verify `grounded_in_replay` and catch parametric-memory answers when B1 returned missing or irrelevant text)
  - the `candidate_answer`
  - The grader remains strictly **blind** to `strategy`, `run_id`, `tool_calls`, latency, and token counts.
- Records actual `b2_prompt_tokens`, `b2_completion_tokens`, `b2_total_tokens`, `grader_prompt_tokens`, `grader_completion_tokens`, `grader_total_tokens`, `grounded_in_replay`, `grade`, and `grade_rationale` per question.

---

## 6. Raw Result Schemas

### 6.1 Run configuration (`run_config.json`)

One JSON object per run:

```json
{
  "spec_version": "neocontext-eval-v1",
  "run_id": "2026-12-22T00-00-00Z-synthetic-meetings-mcl-bm25-nl-b2",
  "stage": "B2",
  "b1_run_id": "2026-12-22T00-00-00Z-synthetic-meetings-mcl-bm25-nl-b1",
  "baseline_run_id": null,
  "baseline_strategy": "mcl-bm25",
  "corpus_id": "synthetic-meetings",
  "corpus_type": "meetings",
  "corpus_commit": "21fd9ed0d407d205e114582fa04ca09b781615cf",
  "corpus_tag": null,
  "question_set_id": "synthetic-meetings-v1",
  "question_set_version": "1.0.0",
  "question_set_sha256": "<64-hex-sha256>",
  "strategy": "mcl-bm25",
  "query_mode": "nl",
  "tool_version": "mcl@21fd9ed0d407d205e114582fa04ca09b781615cf",
  "b1_tokenizer_name": "o200k_base",
  "b1_tokenizer_version": "tiktoken-0.8.0",
  "answer_tokenizer_name": "o200k_base",
  "answer_tokenizer_version": "tiktoken-0.8.0",
  "grader_tokenizer_name": "o200k_base",
  "grader_tokenizer_version": "tiktoken-0.8.0",
  "response_rules_sha256": null,
  "model": "fixed-answer-model-id",
  "model_params": { "temperature": 0, "max_tokens": 600, "seed": 42 },
  "answer_prompt_sha256": "<64-hex-sha256>",
  "grader_model": "fixed-grader-model-id",
  "grader_model_params": { "temperature": 0, "max_tokens": 300, "seed": 42 },
  "grader_prompt_sha256": "<64-hex-sha256>",
  "qmd_available": null,
  "host_profile": { "os": "darwin", "arch": "arm64", "python": "3.12" },
  "started_at_utc": "2026-12-22T00:00:00Z",
  "finished_at_utc": "2026-12-22T00:01:12Z"
}
```

In Stage B1, `b1_run_id` is `null`. If B1 produces pre-B2 rendered prompt token estimates immediately, it MUST also populate the bound `model`, `model_params`, `answer_prompt_sha256`, `answer_tokenizer_*`, `grader_model`, `grader_model_params`, `grader_prompt_sha256`, and `grader_tokenizer_*` fields used for that estimate so a stale estimate cannot be reused. If B1 is run before selecting B2 models and prompts, those fields (along with `rendered_answer_prompt_tokens` and `rendered_grader_static_tokens`) are `null` in B1 and MUST be completed in a bound pre-B2 estimate against the frozen B1 replay before B2 runs (Section 5.1).

### 6.2 Per-question results (`results.jsonl`)

One JSON object per line, ordered by `question_id`:

```json
{
  "run_id": "2026-12-22T00-00-00Z-synthetic-meetings-mcl-bm25-nl-b2",
  "stage": "B2",
  "corpus_id": "synthetic-meetings",
  "strategy": "mcl-bm25",
  "query_mode": "nl",
  "question_id": "syn-m-01",
  "category": "recency",
  "expect_decline": false,
  "regression_case": false,
  "retrieved_source_ids": ["mtg-2026-09-14-01"],
  "tool_output_chars": 5240,
  "tokens_read_chars_div_4": 1310,
  "tokens_read_tokenizer": 1226,
  "replay_context_chars": 4620,
  "context_truncated": true,
  "replay_tokens_chars_div_4": 1155,
  "replay_tokens_tokenizer": 1088,
  "replay_context_sha256": "<64-hex-sha256>",
  "rendered_answer_prompt_tokens": 1240,
  "rendered_grader_static_tokens": 1412,
  "tool_calls": 3,
  "retrieval_latency_ms": 1.6,
  "retrieval_hit": true,
  "retrieval_checks": {
    "source_hit": true,
    "date_ok": true,
    "facts_matched": 2,
    "facts_total": 2,
    "speaker_ok": true,
    "ts_ok": true
  },
  "b2_prompt_tokens": 1240,
  "b2_completion_tokens": 94,
  "b2_total_tokens": 1334,
  "grader_prompt_tokens": 1506,
  "grader_completion_tokens": 48,
  "grader_total_tokens": 1554,
  "answer_latency_ms": 810.4,
  "grade_latency_ms": 420.1,
  "total_latency_ms": 1232.1,
  "grounded_in_replay": true,
  "grade": "correct",
  "answer_sha256": "<64-hex-sha256>",
  "grade_rationale": "Matches expected date and launch milestone, supported by replay text, with no unsupported claims.",
  "error": null
}
```

In Stage B1, `b2_prompt_tokens`, `b2_completion_tokens`, `b2_total_tokens`, `grader_prompt_tokens`, `grader_completion_tokens`, `grader_total_tokens`, `answer_latency_ms`, `grade_latency_ms`, `total_latency_ms`, `grounded_in_replay`, `grade`, `answer_sha256`, and `grade_rationale` are `null`. When B1 runs before B2 models and prompts are selected, `rendered_answer_prompt_tokens` and `rendered_grader_static_tokens` are also `null` in B1 and must be populated in a bound pre-B2 estimate against the frozen B1 replay before B2 starts.

---

## 7. Stop Rules

Stop rules apply **only to candidate runs** compared against a corpus's frozen primary B2 baseline anchor `(corpus_id, corpus_commit, question_set_sha256, baseline_strategy, query_mode, baseline_run_id)`—never averaged across corpora, and never blocking the recording of a baseline run itself:

1. **Answer accuracy floor:** Stop a candidate change for a corpus if overall B2 answer accuracy drops **more than 2.0 percentage points** below that corpus's named baseline anchor:
   `candidate_accuracy_pct < baseline_accuracy_pct - 2.0`
2. **Zero decline loss:** Stop a candidate change for a corpus if **any** `expect_decline: true` question is lost (that is, any decline question fails to be graded `correctly_declined`, or `candidate_correctly_declined < baseline_correctly_declined`).
3. **Named regression cases (known baseline misses vs. new blocking regressions):**
   - **In a baseline run:** Every `regression_case: true` question that fails is recorded explicitly as a **known baseline miss** (`baseline_miss`); it does **not** block recording the baseline.
   - **In a candidate run:**
     - Any `regression_case: true` question that **passed in the named baseline** and fails in the candidate is a **new blocking regression** that stops acceptance for review.
     - Any `regression_case: true` question that was already a **known baseline miss** is reported explicitly as **resolved** (if it now passes) or **unresolved known baseline miss** (if it still fails), without conflating it with a new blocking regression. Once fixed in a new frozen baseline, any later failure becomes a new blocking regression.

---

## 8. Storage and Privacy Rules

1. **Public repository boundary:** A public repository (including all branches, draft pull requests, commits, and comments) may store **only** this specification, evaluation harness code, and 100% synthetic fixtures, questions, and results.
2. **Private corpus artifacts:** Private question sets, reference answers, retrieved text payloads, model answers, grader rationales, `run_config.json`, and `results.jsonl` for private corpora must stay outside the public repository—and outside any human-facing knowledge-base repository whose rules forbid raw runtime logs or exports.
3. **Allowed private storage layout:** Store private evaluation inputs and outputs in a dedicated, access-controlled local or private directory outside public Git repositories, organized by `<corpus_id>/<question_set_version>/` and `runs/<run_id>/`.
4. **Authorized private summaries only (no excerpts):** Summaries of private evaluations may be posted **only to authorized private destinations** (never to public repositories, public branches, public PRs, or public comments). Even in authorized private destinations, summaries may cite only non-excerpt metadata and aggregates—pinned `corpus_commit`/tag, `question_set_sha256`, `run_id`, `baseline_strategy`, `query_mode`, `tool_version`, `model`, `grader_model`, prompt/rules hashes, tokenizer metadata, aggregate token distributions (mean/median/p90/min/max and reduction spread), 4-class grade counts, `grounded_in_replay` counts, named regression statuses, and stop-rule outcomes—never verbatim excerpts from private notes, transcripts, or model answers.
5. **Pre-push privacy gate:** Before pushing any branch or opening a pull request in a public repository, scan the diff and commit metadata to verify zero private repository names, client or personal names, private corpus figures, or private file paths appear.
