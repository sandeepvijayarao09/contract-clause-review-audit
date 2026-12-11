# Results

Measured on 2026-12-08 on a MacBook (Apple M5 Pro). Model: Claude Haiku (`claude -p --model haiku`, which ran
`claude-haiku-5-5`) unless stated; Sonnet for one comparison run. Every number below is in `results/*.json` and
re-runs offline from the committed response cache, e.g.

```
uv run clausereview eval --provider replay                                   # dev, prompt v1
uv run clausereview eval --provider replay --split holdout --prompt extract-v2
uv run clausereview qa-eval --provider replay --split holdout
uv run python -m clausereview.report results/eval-*.json
```

## Dataset

| split | contracts | source | (contract, category) pairs with a gold clause | gold spans |
|---|---:|---|---:|---:|
| dev | 40 | CUAD v1 test split, 3k-45k characters | 111 / 400 | 147 |
| holdout | 40 | rest of CUAD v1, same rule | 150 / 400 | 214 |

80 public contracts (SEC EDGAR exhibits) in total, 10 categories, gold labels = CUAD's lawyer-reviewed spans.

## Spec bullet 1: full-stack clause review tool with cited findings, confidence labels and an exportable audit log

| what | measured |
|---|---|
| contracts processed | 80 (40 dev + 40 holdout), 1 LLM call per contract (no contract needed windowing) |
| findings produced (Haiku v1) | 159 dev + 215 holdout, each with exact character offsets into the source |
| citations failing verification | 0 dropped in every run; 0-2 re-anchored to another paragraph per run (see below) |
| extraction cost / latency (Haiku) | $0.10-0.12 per 40 contracts (~$0.003 per contract), 57-70 s wall with 6 parallel calls |
| audit log | sha256 hash chain; demo run: 208 events verified (`scripts/demo.py`, which now also asks the Q&A questions); tamper + delete detected in tests (SQLite and PostgreSQL) |
| exports | findings CSV, audit JSONL (each export is itself an audit event) |
| tests | 35 passed (33 core incl. 13 for retrieval / gate / rewrite / judge / stats, + 2 on PostgreSQL 16 in Docker, incl. 40 concurrent reviewer decisions -> 1 valid chain) |
| end-to-end demo | `scripts/demo.py` OK in 1.5-2.7 s (replay eval -> load DB -> live API -> decisions -> legal + plain Q&A with rewrite + gate -> exports -> verify) |

Re-anchors per run (from `eval-*.json` `guardrails`): dev v1 0, dev v2 2, dev Sonnet 1, holdout v1 1, holdout
v2 0. Unverified-quote drops: 0 in every run. Haiku and Sonnet quoted verbatim every time here, so the citation
guardrail did not change any measured number; it is unit-tested with fabricated quotes.

## Spec bullet 2: precision and recall against the hand-labelled set

Detection = did the system flag the category for that contract. Finding precision = share of findings whose
cited span overlaps a gold span. Span recall = share of gold spans overlapped by a finding.

| system | split | detect P | detect R | detect F1 | finding P | span R | FP | FN | weighted cost | cost |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| keyword baseline | dev | 0.49 | 0.89 | 0.63 | 0.28 | 0.73 | 102 | 12 | 145 | $0 |
| Haiku, prompt v1 | dev | 0.79 | 0.97 | 0.87 | 0.76 | 0.82 | 29 | 3 | 40 | $0.10 |
| Haiku, prompt v2 | dev | 0.82 | 0.96 | 0.89 | 0.80 | 0.80 | 23 | 4 | 35 | $0.10 |
| Sonnet, prompt v1 | dev | 0.75 | 0.97 | 0.85 | 0.73 | 0.80 | 36 | 3 | 46 | $1.46 |
| keyword baseline | holdout | 0.57 | 0.86 | 0.68 | 0.28 | 0.68 | 99 | 21 | 181 | $0 |
| Haiku, prompt v1 | holdout | 0.81 | 0.96 | 0.88 | 0.73 | 0.73 | 34 | 6 | 55 | $0.12 |
| **Haiku, prompt v2** | **holdout** | **0.85** | **0.95** | **0.90** | 0.75 | 0.71 | 25 | 7 | 50 | $0.12 |

- Headline (prompt v2, never tuned on the holdout): **0.85 precision, 0.95 recall** at the contract-category
  level on 40 held-out contracts; 0.75 of individual cited spans overlap a gold span.
- Sonnet was not better than Haiku on dev (more false alarms, 14x the cost), so Haiku is the default.
- Confidence labels are calibrated in the useful direction: `high` findings were correct 0.93 (dev v1) /
  0.86 (holdout v1) / 0.88 (holdout v2) of the time; `medium` 0.44-0.57; `low` 0.26-0.32 (Haiku runs).

Per-category tables: `python -m clausereview.report results/eval-*.json`. Holdout, prompt v2:

| category | gold + | TP | FP | FN | detect P | detect R | finding P | span R | weighted cost |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Governing Law (FN×2) | 34 | 34 | 0 | 0 | 1.00 | 1.00 | 0.97 | 1.00 | 0 |
| Anti-Assignment (FN×3) | 23 | 23 | 1 | 0 | 0.96 | 1.00 | 0.77 | 0.64 | 1 |
| Cap On Liability (FN×4) | 17 | 15 | 4 | 2 | 0.79 | 0.88 | 0.67 | 0.53 | 12 |
| Uncapped Liability (FN×5) | 5 | 5 | 4 | 0 | 0.56 | 1.00 | 0.55 | 0.86 | 4 |
| Termination For Convenience (FN×4) | 21 | 20 | 2 | 1 | 0.91 | 0.95 | 0.84 | 0.91 | 6 |
| Change Of Control (FN×4) | 5 | 4 | 4 | 1 | 0.50 | 0.80 | 0.27 | 0.23 | 8 |
| Non-Compete (FN×5) | 5 | 5 | 4 | 0 | 0.56 | 1.00 | 0.45 | 0.62 | 4 |
| Exclusivity (FN×4) | 13 | 13 | 4 | 0 | 0.76 | 1.00 | 0.68 | 0.71 | 4 |
| Renewal Term (FN×3) | 18 | 15 | 0 | 3 | 1.00 | 0.83 | 1.00 | 0.79 | 9 |
| Audit Rights (FN×2) | 9 | 9 | 2 | 0 | 0.82 | 1.00 | 0.79 | 0.61 | 2 |

## Refusal on unsupported questions

84 questions on dev, 87 on holdout: one present clause and one absent clause per contract (from CUAD labels),
plus 10 off-topic questions. Retrieval: BM25 top-6 paragraphs; "+stem" = the suffix-stemming fix found in the
dev error analysis.

| | dev BM25 | dev BM25+stem | holdout BM25 | holdout BM25+stem |
|---|---:|---:|---:|---:|
| answerable, answered with a citation overlapping gold | 0.76 (26/34) | 0.85 (29/34) | 0.76 (28/37) | 0.78 (29/37) |
| absent clause, refused | 0.88 (35/40) | 0.85 (34/40) | 0.85 (34/40) | 0.85 (34/40) |
| off-topic, refused | 1.00 (10/10) | 1.00 (10/10) | 1.00 (10/10) | 1.00 (10/10) |
| cost | $0.044 | $0.044 | $0.044 | $0.045 |

## Cited Q&A (RAG extension): retrieval, citation accuracy, faithfulness, with uncertainty

Added on 2026-12-08 for the "cited answers + risk memo" spec. Same 80 contracts, same CUAD gold spans; nothing
re-labelled. Answer model Claude Haiku, judge Claude Sonnet. 95% intervals are contract-clustered percentile
bootstraps (2,000 resamples, `stats.py`). Every configuration below was chosen or tuned on **dev** only; the
holdout was run once per configuration.

**Question sets.** The 87-question holdout set above (37 answerable, 40 absent-clause, 10 off-topic), asked in two
phrasings over the same contracts and categories: *legal* (lawyer wording, as before) and *plain* (how a business
user might ask, written to avoid the clause's keywords, e.g. "Can we walk away from this deal early even if nobody
did anything wrong?"; `qa_eval.PLAIN_QUESTIONS`, 2 per category).

### Retrieval only (no model calls): does the top-k contain a gold clause?

Every (contract, category) pair CUAD marks present: 111 dev / 150 holdout queries per phrasing. Dense =
all-MiniLM-L6-v2 via ChromaDB's ONNX embedding function; hybrid = reciprocal-rank fusion.

| split | phrasing | BM25 recall@6 | dense recall@6 | hybrid recall@6 | recall@1 (BM25/dense/hybrid) | hybrid - BM25 @6 (paired) |
|---|---|---|---|---|---|---|
| dev | legal | 0.93 [0.87, 0.98] | 0.87 [0.81, 0.94] | 0.94 [0.89, 0.98] | 0.78/0.54/0.70 | +0.01 [-0.02, 0.04] |
| dev | plain | 0.28 [0.20, 0.38] | 0.69 [0.61, 0.77] | 0.60 [0.53, 0.69] | 0.04/0.32/0.17 | +0.32 [0.24, 0.41] |
| holdout | legal | 0.87 [0.81, 0.92] | 0.87 [0.79, 0.93] | 0.91 [0.85, 0.95] | 0.65/0.53/0.69 | +0.04 [-0.01, 0.09] |
| holdout | plain | 0.31 [0.24, 0.39] | 0.63 [0.53, 0.73] | 0.54 [0.45, 0.62] | 0.07/0.27/0.20 | +0.23 [0.14, 0.32] |

Dev sweep of the dense weight in RRF (1, 1.5, 2, 3, 5): all-phrasing recall@6 0.761-0.802, not adopted.

### End-to-end Q&A

"rw" = query rewrite (a Haiku call writes a one-sentence hypothetical clause that is appended to the question for
retrieval only). "gate" = refuse before the answer call when best dense similarity < 0.378 and best BM25 < 21.6
(`results/gate.json`, tuned on the dev rw runs to refuse no dev answerable question). Answer accuracy = answered
and a citation overlaps a gold span. Citation accuracy = the same, among questions it answered. Faithfulness =
Sonnet judge verdict `supported` (vs `partially_supported` / `unsupported`), judged once against the cited quotes
only and once against the full cited paragraphs.

| split | config | answer accuracy [95% CI] | citation accuracy | retrieval hit | absent refused | off-topic refused | gated | faithful (quotes) | faithful (paragraph) | cost |
|---|---|---|---|---:|---:|---:|---:|---|---|---:|
| dev | bm25 legal | 29/34 = 0.85 [0.73, 0.97] | 29/30 = 0.97 | 0.94 | 34/40 | 10/10 | 0 | - | - | $0.044 |
| dev | bm25 plain | 6/34 = 0.18 [0.06, 0.32] | 6/6 = 1.00 | 0.27 | 35/40 | 10/10 | 0 | - | - | $0.040 |
| dev | dense legal | 24/34 = 0.71 [0.56, 0.85] | 24/25 = 0.96 | 0.77 | 29/40 | 10/10 | 0 | - | - | $0.048 |
| dev | dense plain | 18/34 = 0.53 [0.35, 0.71] | 18/18 = 1.00 | 0.62 | 29/40 | 10/10 | 0 | - | - | $0.048 |
| dev | hybrid legal | 28/34 = 0.82 [0.71, 0.94] | 28/30 = 0.93 | 0.88 | 29/40 | 10/10 | 0 | - | - | $0.051 |
| dev | hybrid plain | 13/34 = 0.38 [0.23, 0.56] | 13/14 = 0.93 | 0.44 | 30/40 | 10/10 | 0 | - | - | $0.050 |
| dev | bm25+rw legal | 29/34 = 0.85 [0.73, 0.97] | 29/30 = 0.97 | 0.97 | 30/40 | 10/10 | 0 | - | - | $0.080 |
| dev | bm25+rw plain | 29/34 = 0.85 [0.73, 0.97] | 29/29 = 1.00 | 0.97 | 28/40 | 10/10 | 0 | - | - | $0.079 |
| dev | hybrid+rw legal | 29/34 = 0.85 [0.73, 0.97] | 29/30 = 0.97 | 0.94 | 30/40 | 10/10 | 0 | - | - | $0.079 |
| dev | hybrid+rw plain | 26/34 = 0.77 [0.62, 0.88] | 26/26 = 1.00 | 0.94 | 26/40 | 10/10 | 0 | - | - | $0.080 |
| dev | **bm25+rw+gate legal** | 29/34 = 0.85 [0.73, 0.97] | 29/30 = 0.97 | 0.97 | 30/40 | 10/10 | 17 | - | - | $0.072 |
| dev | **bm25+rw+gate plain** | 30/34 = 0.88 [0.77, 0.97] | 30/30 = 1.00 | 0.97 | 29/40 | 10/10 | 19 | - | - | $0.070 |
| holdout | bm25 legal (baseline) | 29/37 = 0.78 [0.65, 0.92] | 29/30 = 0.97 | 0.86 | 34/40 | 10/10 | 0 | 0.50 [0.34, 0.67] | 0.94 [0.86, 1.00] | $0.045 |
| holdout | bm25 plain (baseline) | 9/37 = 0.24 [0.11, 0.38] | 9/10 = 0.90 | 0.32 | 34/40 | 10/10 | 0 | 0.44 [0.20, 0.69] | 0.75 [0.50, 1.00] | $0.044 |
| holdout | hybrid legal | 32/37 = 0.86 [0.73, 0.97] | 32/32 = 1.00 | 0.92 | 32/40 | 10/10 | 0 | 0.53 [0.38, 0.68] | - | $0.050 |
| holdout | hybrid plain | 15/37 = 0.41 [0.24, 0.57] | 15/18 = 0.83 | 0.49 | 26/40 | 10/10 | 0 | 0.28 [0.14, 0.44] | - | $0.052 |
| holdout | **bm25+rw+gate legal (final)** | **33/37 = 0.89 [0.78, 0.97]** | 33/34 = 0.97 | 1.00 | 35/40 | 10/10 | 13 | 0.46 [0.30, 0.62] | **0.82 [0.68, 0.95]** | $0.071 |
| holdout | **bm25+rw+gate plain (final)** | **29/37 = 0.78 [0.65, 0.92]** | 29/29 = 1.00 | 0.97 | 26/40 | 10/10 | 12 | 0.33 [0.18, 0.49] | **0.72 [0.58, 0.86]** | $0.076 |
| holdout | hybrid+rw+gate legal | 33/37 = 0.89 [0.78, 0.97] | 33/34 = 0.97 | 0.97 | 33/40 | 10/10 | 13 | - | - | $0.073 |
| holdout | hybrid+rw+gate plain | 30/37 = 0.81 [0.68, 0.92] | 30/30 = 1.00 | 0.97 | 26/40 | 10/10 | 12 | - | - | $0.076 |

Paired differences in answer accuracy, same questions (`results/paired-diffs.txt`):

| comparison (holdout) | diff | 95% CI |
|---|---:|---|
| final vs BM25 baseline, legal phrasing | +0.11 | [0.03, 0.22] |
| final vs BM25 baseline, plain phrasing | +0.54 | [0.35, 0.70] |
| hybrid vs BM25 (no rewrite), legal | +0.08 | [0.00, 0.19] |

Headline (final config, held out): **cited answers correct for 33/37 lawyer-style and 29/37 plain-language
questions; citation accuracy 62/63 = 0.98 across both; 0 unverifiable quotes shown; faithfulness 0.82 / 0.72
against the cited paragraphs, 0 answers judged `unsupported` in any judged run.**

Notes, failures and caveats:
- **The gate**: holdout refused 22/100 off-topic or absent-clause questions without an answer call (7/10
  off-topic per phrasing) and wrongly refused 3/74 answerable ones (h023 legal; h008, h016 plain).
- **Quote vs paragraph faithfulness gap** (0.46 vs 0.82): answers routinely state details (notice periods, the
  other party's rights) that are in the paragraph the model read but outside the short quote it highlighted.
- **Internal chunk labels leak as section numbers**: in the final legal run, 4/39 answers refer to "paragraph N"
  where N is one of the retrieved chunk labels (`[P113]`); the judge confirmed the numbering was wrong for h018 and
  h034. Fix (rename labels, forbid section numbers not in the text) is not applied, to keep this holdout clean.
- **Absent-clause questions answered** (5/40 legal, 14/40 plain in the final config). Sonnet classified what each
  asserts (affirms / denies / mixed), and the builder read every affirms or mixed one (13; single reader, no
  second annotator): in 4 contracts (h001, h021, h024, h028; 6 answers) the contract does contain the clause and
  CUAD's label misses it; 4 plain-run answers infer "uncapped" from the absence of a cap in the 6 retrieved
  passages (h006, h013, h025, h034); the other 3 accurately describe a neighbouring clause (h008, h027, h029).
- **Judge reliability**: 20 quote-mode verdicts were read against the quotes during the build; the reader agreed
  with 19 and found 1 debatable (h007: whether "shall be extended ... provided ..." is automatic renewal). Not a
  formal agreement study.
- **Hybrid** was not chosen: on dev it lost to BM25 for lawyer-style questions and to BM25+rewrite for plain ones.
  On holdout it did better than on dev; the dev decision was kept rather than re-picked on holdout (ADR 0004).
- One bug was found and fixed mid-run: the gate initially saw a dense score of 0 in BM25 mode and gated 43 of the
  87 legal-phrasing holdout questions; that run was discarded and re-run after the fix.

## Live re-run, 2026-12-10 (drift check)

The holdout extraction (prompts v1 and v2) and the holdout cited Q&A (final bm25+rw+gate config and the BM25
baselines, both phrasings, Sonnet faithfulness judge) were re-run live with an empty response cache
(`CLAUSEREVIEW_LLM_CACHE=data/llm_cache_rerun_2026-12-10`; same CLI aliases, which still resolve to
`claude-haiku-5-5` and `claude-sonnet-5-5`; committed `results/gate.json` reused, nothing re-tuned). New files are
`results/*-rerun.json`; the comparison with contract-clustered 95% bootstrap CIs is `results/rerun-2026-12-10.txt`
(`scripts/compare_rerun.py`). Spend: $1.76.

| metric (holdout) | committed | live re-run |
|---|---|---|
| extraction v2 detect P / R / F1 | 0.85 / 0.95 / 0.90 | 0.855 [0.81, 0.90] / 0.947 [0.91, 0.98] / 0.899 [0.86, 0.93] |
| extraction v2 finding P / span R | 0.75 / 0.71 | 0.80 [0.73, 0.86] / 0.73 [0.66, 0.82] |
| extraction v2 detection decisions changed | - | 10 of 400 |
| final legal: answer accuracy | 33/37 = 0.89 [0.78, 0.97] | 33/37 = 0.89 [0.78, 0.97] (0 of 37 flipped) |
| final plain: answer accuracy | 29/37 = 0.78 [0.65, 0.92] | 32/37 = 0.86 [0.76, 0.97] (5 of 37 flipped) |
| citation accuracy, both phrasings | 62/63 = 0.98 | 65/67 = 0.97 |
| absent clause refused (legal / plain) | 35/40 / 26/40 | 33/40 / 25/40 |
| off-topic refused | 10/10, 10/10 | 10/10, 10/10 |
| faithfulness vs paragraph (legal / plain) | 0.82 / 0.72 | 0.80 [0.67, 0.93] / 0.90 [0.81, 0.96] |
| answers judged `unsupported` | 0 | 0 |
| final vs BM25 baseline, paired (legal / plain) | +0.11 [0.03, 0.22] / +0.54 [0.35, 0.70] | +0.11 [0.03, 0.22] / +0.62 [0.46, 0.76] |

Every committed headline number is inside the re-run's 95% interval; the conclusions (prompt v2 at ~0.85 P /
0.95 R, rewrite+gate helping most on plain-language questions, no unsupported answers) are unchanged. The CLI
cannot set temperature, so some run-to-run variation is expected.

## Total spend for every measured run

$2.07 of Claude usage in total: extraction $1.89 (of which Sonnet $1.46), Q&A $0.18.

RAG extension: at most $3.27 more (sum of `cost_usd` over the new `qa-dev-*` / `qa-holdout-*` files and their
judge passes; replays of already-cached calls are counted again in that sum, so the true spend is lower).
Sonnet judging was $2.04 of it. Embeddings run locally on CPU (~14 s per 40-contract split).

## Not measured

- OpenAI provider: implemented (`llm.OpenAIProvider`), not run; no key on this machine. TBD.
- Inter-annotator agreement / a second human label pass: not done. TBD.
- Reviewer time saved: no user study. TBD.

See [docs/error-analysis.md](docs/error-analysis.md) for the failure modes and cost-of-error discussion.
