# contract-clause-review-audit

A small full-stack contract review assistant. It reads public commercial contracts (SEC EDGAR exhibits from
[CUAD](https://www.atticusprojectai.org/cuad)) and flags ten high-stakes clause types with an LLM. Every finding
comes with:

- a citation verified against the source text,
- a confidence label whose precision is measured,
- an accept/reject decision by a named reviewer,
- an entry in a tamper-evident audit log you can export.

You can also ask the contract questions, in lawyer wording or plain business language. Answers come with
verified clause citations, the assistant refuses when the contract does not support an answer, and every query,
the passages it retrieved, the answer and its citations go into the same audit log. A one-page
[risk memo](docs/risk-memo.md) explains the measured failure modes to legal and compliance readers, and a
[discovery-call question list](docs/discovery-questions.md) covers picking a first use case with a legal team.

Stack: Python, FastAPI, SQLAlchemy (SQLite or PostgreSQL), ChromaDB (all-MiniLM-L6-v2 ONNX embeddings), React +
TypeScript (Vite), Claude via the Claude Code CLI, with an OpenAI provider also implemented. Docker Compose and
GitHub Actions CI are included.

![review UI](docs/img/review.png)

## Results (details in [RESULTS.md](RESULTS.md))

Gold labels come from CUAD's lawyer-reviewed span annotations: 80 contracts, 10 categories. There is a 40-contract
dev split for error analysis and a 40-contract holdout split that the final prompt was never tuned on.

| system (holdout, 40 contracts) | precision | recall | F1 | false alarms | misses | cost-weighted errors | $ |
|---|---:|---:|---:|---:|---:|---:|---:|
| keyword baseline | 0.57 | 0.86 | 0.68 | 99 | 21 | 181 | 0 |
| Claude Haiku, prompt v1 | 0.81 | 0.96 | 0.88 | 34 | 6 | 55 | 0.12 |
| **Claude Haiku, prompt v2** (designed on dev errors) | **0.85** | **0.95** | **0.90** | 25 | 7 | 50 | 0.12 |

- Confidence labels mean something. Findings labelled `high` were right 0.86-0.94 of the time; `medium`
  0.44-0.57; `low` 0.26-0.32.
- Refusal: all 10 off-topic questions were refused (10/10), and 85% of questions about clauses the contract does
  not contain were refused (34/40). On the holdout, 78% of answerable questions got an answer whose citation
  overlaps the gold clause (29/37).
- Sonnet did no better than Haiku on dev, at 14x the cost.
- Everything re-runs offline from the committed model-response cache in seconds. CI does this on every push.

### Cited Q&A (held-out 40 contracts; 95% contract-clustered bootstrap CIs)

37 answerable, 40 absent-clause and 10 off-topic questions, each asked in lawyer wording and in plain business
language ("Can we walk away from this deal early even if nobody did anything wrong?"). Configurations were chosen
on the dev split; the holdout was run once each.

| retrieval | answer correct + cited, legal | same, plain wording | citation accuracy | faithful to cited ¶ (Sonnet judge) |
|---|---|---|---|---|
| BM25 (baseline) | 29/37 = 0.78 [0.65, 0.92] | 9/37 = 0.24 [0.11, 0.38] | 38/40 | 0.94 / 0.75 |
| hybrid BM25 + dense (RRF) | 32/37 = 0.86 [0.73, 0.97] | 15/37 = 0.41 [0.24, 0.57] | 47/50 | - |
| **BM25 + query rewrite + support gate** | **33/37 = 0.89 [0.78, 0.97]** | **29/37 = 0.78 [0.65, 0.92]** | **62/63** | **0.82 / 0.72** |

- Plain-language questions broke keyword retrieval (recall@6 0.31); asking the model to rewrite the question into
  contract wording, for retrieval only, recovered it: +0.54 answer accuracy, paired 95% CI [0.35, 0.70].
- Hybrid retrieval was built and measured but is not the default: on dev it did not beat BM25 + rewrite
  ([ADR 0004](docs/adr/0004-qa-retrieval-rewrite-and-gate.md)).
- The support gate refused 22 of 100 off-topic / absent-clause questions before calling the model and wrongly
  refused 3 of 74 answerable ones. 0 answers were judged `unsupported`; the gap between quote-level (0.33-0.46) and
  paragraph-level (0.72-0.82) faithfulness is the main documented risk: answers state details outside the
  highlighted quote. Eight failure modes, with counts, are in the [risk memo](docs/risk-memo.md).

## Architecture

```mermaid
flowchart LR
  CUAD[(CUAD v1<br/>EDGAR contracts<br/>+ gold spans)] --> B[data.build<br/>dev 40 / holdout 40]
  B --> CH[chunk into ¶ with offsets]
  CH --> LLM[LLM provider<br/>Claude CLI / OpenAI<br/>+ record/replay cache]
  LLM -->|JSON: category, ¶, quote, confidence| V{guardrails<br/>quote verified in source?<br/>known category?<br/>right ¶?}
  V -->|no| D[dropped + audit event]
  V -->|yes| F[finding = start,end offsets<br/>+ confidence label]
  F --> EV[evaluate.py<br/>P/R, span overlap,<br/>cost-weighted errors,<br/>calibration]
  F --> DB[(SQLite / PostgreSQL<br/>findings + hash-chained audit log)]
  DB <--> API[FastAPI]
  API <--> UI[React + TS review UI<br/>accept / reject / ask / export]
  API --> QA[qa.ask: rewrite question → retrieve top-6 clause chunks<br/>BM25 / dense / hybrid → support gate<br/>→ LLM → citations verified → answer or refusal]
  QA --> DB
```

Design doc: [docs/design.md](docs/design.md). Decisions:
- [ADR 0001](docs/adr/0001-verbatim-citation-verification.md): verify every citation against the source, and show
  character offsets rather than model text.
- [ADR 0002](docs/adr/0002-hash-chained-audit-log.md): keep a hash-chained audit log in the review database.
- [ADR 0003](docs/adr/0003-record-replay-llm-cache-and-holdout.md): commit a record/replay LLM cache, and use a
  holdout split for prompt changes.
- [ADR 0004](docs/adr/0004-qa-retrieval-rewrite-and-gate.md): Q&A retrieval = BM25 over a model-rewritten query
  plus a retrieval-support gate; hybrid kept as an option because it lost on dev.

### Guardrails on a Q&A answer, in order
1. **Support gate**: if no chunk is close to the question (dense cosine < 0.378 and BM25 < 21.6, tuned on dev to
   refuse no answerable question), refuse without calling the model.
2. **Context only**: the model sees the top 6 clause chunks and must answer from them or say `supported: false`.
3. **Verbatim citations**: each quote is located in the contract text (case/whitespace/quote-style insensitive);
   unverifiable quotes are removed, and an answer with no verified quote becomes a refusal.
4. **Audit**: question, retriever, rewrite flag, gate decision, support scores, retrieved source offsets, answer and
   citation offsets go into the hash-chained log.

## Eval method

- **Unit of decision:** each (contract, category) pair, 400 per split. Detection precision and recall measure
  whether the category was flagged at all.
- **Grounding:** a finding counts as correct only if its cited character span overlaps a CUAD gold span. Two
  numbers come from this: finding precision, and span recall (the share of gold spans hit).
- **Cost of error:** misses and false alarms are weighted per category in `taxonomy.py`. Missing an uncapped
  liability carve-out or a non-compete costs 5. A false alarm costs 1.
- **Calibration:** precision is computed separately for each confidence label.
- **Refusal:** one present clause and one absent clause per contract, plus 10 off-topic questions. An answer only
  counts if one of its verified citations overlaps the gold clause.
- **Q&A faithfulness:** a different model (Sonnet) judges each answer against (a) only the highlighted quotes and
  (b) the full cited paragraphs: supported / partially supported / unsupported. It also labels whether answers to
  absent-clause questions affirm or deny the clause, so "No, there is no cap" is not scored like a hallucination.
- **Uncertainty:** every rate has a 95% bootstrap interval that resamples contracts (questions on one contract are
  not independent); configuration comparisons use paired bootstrap differences on the same questions.
- **No tuning on the test set:** prompt v2 and the retrieval stemming fix were written after reading the dev
  errors, then scored on the holdout.

## Error analysis (full version: [docs/error-analysis.md](docs/error-analysis.md))

All 32 dev errors were read and sorted into buckets:

| bucket | count |
|---|---:|
| over-broad reading of a category (e.g. product end-of-life notices flagged as termination for convenience) | 16 |
| arguably a real clause that CUAD did not label | 7 |
| a sentence that only refers to a clause in another agreement | 6 |
| missed: a liability cap written as a damages-type exclusion | 2 |
| missed: unusual wording | 1 |

The costliest failure that remains is liability caps that are not phrased as caps: damage-type exclusions, claim
windows and payment formulas. The new definition catches some of them, but it also adds false alarms on the
holdout. Change Of Control is the least precise category, because the model confuses it with
assignment-to-successor clauses.

Because of these errors, the UI never auto-accepts anything. It sorts the reviewer's attention by confidence
instead.

## What is real and what is simulated

| real | simulated / not done |
|---|---|
| 80 real public contracts and CUAD's real lawyer-reviewed labels | the labels are CUAD's; this repo did not add a second human label pass |
| every precision/recall number, from real Claude Haiku/Sonnet calls ($2.07 extraction + up to $3.27 Q&A) | the OpenAI provider is implemented but was never run (no key) |
| plain-language questions are real test inputs, written for this repo (2 per category) | not collected from real business users |
| faithfulness verdicts come from a Sonnet judge; 20 were spot-checked by one reader | no formal judge-vs-human agreement study |
| public documents only; nothing here is legal advice | no confidential contracts, no live matters |
| verbatim-citation guardrail; it was never needed in these runs (0 unverified quotes) and is unit-tested with fabricated quotes | no real reviewers: the accept/reject decisions in the screenshots and demo are scripted |
| hash-chained audit log, tested for tampering and deletion on SQLite and on PostgreSQL 16 | no authentication: the reviewer is a free-text name |
| React UI, FastAPI and the Docker Compose stack, run locally | not deployed anywhere public |

## Quickstart

```bash
uv sync --extra rag                             # rag = ChromaDB embeddings (only needed for new, uncached text)
uv run pytest                                   # 35 tests (2 need TEST_DATABASE_URL for PostgreSQL)
uv run python scripts/demo.py                   # offline end-to-end demo (replayed model responses)

# eval, offline from the committed caches (model responses + float16 embeddings)
uv run clausereview eval --provider replay --split holdout --prompt extract-v2
uv run clausereview retrieval-eval --split holdout --replay
uv run clausereview qa-eval --provider replay --split holdout --style plain --rewrite --gate results/gate.json
uv run clausereview judge results/qa-replay.json --passages paragraph
uv run python -m clausereview.report results/eval-*.json

# review UI
(cd web && npm ci && npm run build)
uv run clausereview load --db sqlite:///review.db
uv run clausereview serve --db sqlite:///review.db --port 8791 --rewrite --gate results/gate.json
uv run clausereview audit verify --db sqlite:///review.db

# with PostgreSQL
docker compose up --build                        # app on :8791, postgres on :5447

# live model calls (needs a logged-in `claude` CLI, or OPENAI_API_KEY with --provider openai)
uv run clausereview eval --provider claude --split dev --name my-run
```

Rebuilding the dataset from scratch: download CUAD v1 (`data.zip` from the
[CUAD repo](https://github.com/TheAtticusProject/cuad)), unzip it, then run
`uv run clausereview build-data --cuad-dir <dir>`. The selection rule is deterministic.

## Screenshots

| Q&A with verified citations (green) | Audit log with hash chain |
|---|---|
| ![ask](docs/img/ask.png) | ![audit](docs/img/audit.png) |

## Layout

```
src/clausereview/
  taxonomy.py   10 categories, descriptions, keyword lists, cost-of-error weights
  data.py       CUAD -> data/contracts/*.txt, data/gold.jsonl, data/manifest.json (dev/holdout)
  textutil.py   paragraph chunking with offsets; whitespace/quote-insensitive quote location
  llm.py        Claude CLI / OpenAI / scripted providers + record/replay cache
  extract.py    prompt v1/v2, windowing, guardrails, confidence labels
  rules.py      keyword baseline
  evaluate.py   detection + grounded metrics, cost-weighted errors, calibration
  qa.py         cited answers, refusal, query rewrite, retrieval-support gate
  retrieve.py   BM25 / dense (MiniLM via ChromaDB ONNX, float16 cache) / hybrid RRF; Chroma corpus index
  qa_eval.py    answerable / unanswerable / off-topic questions, legal + plain phrasings, gate tuning
  retrieval_eval.py  recall@k per retriever, no model calls
  judge.py      Sonnet faithfulness judge (quotes or paragraphs) + answer polarity
  stats.py      contract-clustered bootstrap, paired differences, Wilson intervals
  db.py         SQLAlchemy models, hash-chained audit log, exports
  api.py        FastAPI routes + static UI
  cli.py        clausereview build-data | eval | qa-eval | retrieval-eval | judge | tune-gate | load | serve | audit
web/            React + TypeScript review UI
docs/           design doc, ADRs, error analysis, risk memo, discovery-call questions
results/        eval outputs behind every number in RESULTS.md
data/           contracts, gold labels, LLM response cache, embedding cache (CUAD, CC BY 4.0)
```

## License and data

The code is MIT licensed. The contract texts and labels come from CUAD v1 by The Atticus Project, under CC BY 4.0.
