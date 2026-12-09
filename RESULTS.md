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
| audit log | sha256 hash chain; demo run: 206 events verified; tamper + delete detected in tests (SQLite and PostgreSQL) |
| exports | findings CSV, audit JSONL (each export is itself an audit event) |
| tests | 22 passed (20 core + 2 on PostgreSQL 16 in Docker, incl. 40 concurrent reviewer decisions -> 1 valid chain) |
| end-to-end demo | `scripts/demo.py` OK in 0.8 s (replay eval -> load DB -> live API -> decisions -> Q&A -> exports -> verify) |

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

## Total spend for every measured run

$2.07 of Claude usage in total: extraction $1.89 (of which Sonnet $1.46), Q&A $0.18.

## Not measured

- OpenAI provider: implemented (`llm.OpenAIProvider`), not run; no key on this machine. TBD.
- Inter-annotator agreement / a second human label pass: not done. TBD.
- Reviewer time saved: no user study. TBD.

See [docs/error-analysis.md](docs/error-analysis.md) for the failure modes and cost-of-error discussion.
