# Design: contract clause review with an audit trail

## Problem

A reviewer (paralegal, contracts manager, in-house counsel) has to find a small set of high-stakes clauses in
commercial contracts: liability caps, uncapped carve-outs, termination for convenience, change of control,
non-competes, exclusivity, renewal, assignment, audit rights and governing law. Errors are not symmetric. A missed
uncapped-liability carve-out or non-compete is financial or regulatory exposure; a false alarm costs a few minutes
of review time. The tool therefore has to:

1. never show a "finding" that is not literally in the contract,
2. say how much to trust each finding, and be measured on whether that label means anything,
3. refuse to answer questions the contract does not answer,
4. record who decided what, in a log that shows if it was changed later,
5. be scored against labels the builder did not write, on contracts the prompts were not tuned on.

## Architecture

```
            CUAD v1 (EDGAR exhibits + lawyer-reviewed spans)
                         |
                 data.build (dev 40 / holdout 40)
                         |
  contract text --> textutil.chunk --> extract.windows --> LLM (Provider + Cache)
                         |                                     |
                         |                <-- JSON findings (category, ¶, quote, confidence)
                         v
               extract.verify  (guardrails)
                 |  quote must be found verbatim (case/space/quote-style insensitive)
                 |  unknown category -> drop;  wrong ¶ -> re-anchor, cap at medium
                 v
     Finding(start, end, label) ---------------------> evaluate.py (CUAD gold spans)
                 |
           db.Store.load  -- every create/drop is an audit event
                 |
    FastAPI (api.py) <---> React review UI (web/)
       accept / reject + note  -> audit event
       ask a question -> qa.ask: BM25 top-6 paragraphs -> LLM -> citations verified -> answer or refusal
       export findings.csv / audit.jsonl -> audit event
       audit/verify: recompute the sha256 chain
```

## Key decisions

- **Citations are offsets, not model text.** The model returns a quote; the server finds it in the source and
  stores `(start, end)`. Everything shown to a reviewer is `text[start:end]`, so a paraphrase or invented clause
  cannot reach the screen. See [ADR 0001](adr/0001-verbatim-citation-verification.md).
- **Confidence label = model self-report AND verification.** `high` requires the model to say high and the quote
  to verify inside the paragraph it cited. The eval measures precision per label, so the label is a measured
  claim, not decoration. Measured: high-label precision 0.93 (dev) / 0.86-0.88 (holdout) vs 0.44-0.57 medium.
- **Hash-chained audit log in the same database.** Each event stores `sha256(prev_hash || canonical_json(event))`.
  Changing or deleting any row breaks every later hash. See [ADR 0002](adr/0002-hash-chained-audit-log.md).
- **Record/replay LLM cache, committed to the repo.** Every model response is stored by
  `sha256(model, system, prompt)`. The eval, the demo and CI re-run offline from the cache and get the same
  numbers, and a prompt change is a cache miss, so it is obvious which runs are new. See
  [ADR 0003](adr/0003-record-replay-llm-cache-and-holdout.md).
- **Dev / holdout split.** Error analysis and prompt changes happen on dev (40 contracts from CUAD's test split);
  prompt v2 is reported on a holdout of 40 other CUAD contracts it was not written against.
- **Whole-contract prompts with windowing.** Contracts are up to 45k characters (~11k tokens), so one window per
  contract usually fits; longer contracts are split into 48k-character windows on paragraph boundaries.
  Retrieval-before-extraction was not used for extraction because a clause the retriever misses is a silent
  false negative, which is the expensive error here. Q&A does use retrieval (top 6 clause chunks) to keep prompts
  small: BM25 over a model-rewritten query, with dense and hybrid (RRF) retrieval available, and a retrieval-support
  gate that refuses before any model call ([ADR 0004](adr/0004-qa-retrieval-rewrite-and-gate.md)). Embeddings
  (all-MiniLM-L6-v2 via ChromaDB's ONNX function) are cached as float16 by text hash, so evals replay offline.
- **Faithfulness is judged by a different model** (Sonnet judging Haiku's answers), against the quotes and against
  the full cited paragraphs, with contract-clustered bootstrap intervals on every rate. Results and the failure
  modes they exposed: RESULTS.md and the [risk memo](risk-memo.md).

## Failure handling

| failure | behaviour |
|---|---|
| model returns non-JSON / errors / times out | 2 retries with backoff, then the window is recorded in `errors`; other windows still run |
| quote not in source | finding dropped, `finding_dropped_by_guardrail` audit event with the quote and reason |
| quote in a different paragraph | kept, re-anchored to the real paragraph, label capped at `medium` |
| Q&A answer with no verified citation | converted to `not_supported`, dropped citation count returned and logged |
| Q&A question with no close passage | refused by the support gate before any model call; `gated: true` in the audit event |
| query-rewrite call fails | retrieval falls back to the raw question |
| new text with no cached embedding and no `rag` extra installed | HTTP 503 with the install hint, nothing logged as answered |
| concurrent reviewers | appends serialised by a process lock; `seq` is the primary key, so two processes racing would get an integrity error rather than a forked chain |

## Limits

- One app process per database is assumed for the audit lock (a Postgres advisory lock would lift this).
- No authentication: `reviewer` is a free-text name. A real deployment needs SSO and the actor taken from it.
- The audit chain is tamper-evident, not tamper-proof: someone with DB write access can rewrite the whole chain.
  Periodically publishing the head hash somewhere external (or signing it) would close that.
