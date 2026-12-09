# ADR 0004: Q&A retrieval: keyword search + query rewrite + support gate (hybrid built, not default)

## Status
Accepted (2026-12-08). Chosen on the dev split only; the holdout was run once per configuration afterwards.

## Context
The first Q&A version retrieved paragraphs with BM25. It scored 29/37 on held-out lawyer-style questions, but a
paired set of the same questions in plain business language ("Can we walk away early?") dropped to 9/37: the
words a non-lawyer uses rarely appear in the clause. The spec asked for hybrid retrieval and a refusal rule for
weak support.

## Options measured (dev, 34 answerable + 40 absent-clause + 10 off-topic questions per phrasing)

| retrieval | legal answer acc. | plain answer acc. | notes |
|---|---:|---:|---|
| BM25 | 29/34 | 6/34 | baseline |
| dense (all-MiniLM-L6-v2, Chroma ONNX) | 24/34 | 18/34 | semantic match helps plain, hurts legal |
| hybrid (RRF of BM25 + dense) | 28/34 | 13/34 | BM25 noise drags plain questions down |
| BM25 + query rewrite | 29/34 | 29/34 | model writes a hypothetical clause, used only for search |
| hybrid + query rewrite | 29/34 | 26/34 | |

A sweep of the dense weight in RRF (1-5) moved dev recall@6 by at most 0.06 and was not adopted.

## Decision
- Default: **BM25 over the rewritten query** (question + a one-sentence model-written clause in contract
  vocabulary). The answer step still sees the user's original question and only the real contract text, and the
  quote verifier is unchanged, so the rewrite cannot leak invented text into an answer.
- **Support gate**: before any answer call, refuse if the best dense similarity < 0.378 AND the best BM25 score
  < 21.6. Thresholds were the strictest pair that refused no answerable dev question (`clausereview tune-gate`).
- Hybrid and dense retrieval stay available (`--retriever hybrid|dense`) and are measured in every report.

## Consequences
- One extra Haiku call per question (~$0.0004); the gate skips the answer call for ~15% of questions.
- On the holdout the gate refused 22 of 100 off-topic / absent-clause questions without a model call, and
  wrongly refused 3 of 74 answerable ones (1 lawyer-style, 2 plain).
- Embeddings are cached as float16 in `data/emb_cache/` (3.7 MB), so CI and the demo replay without the model.
- On the holdout, hybrid alone beat BM25 alone for lawyer-style questions (32/37 vs 29/37, paired diff +0.08,
  95% CI [0.00, 0.19]); with rewriting the two tie (33/37). We keep the dev decision rather than re-pick on holdout.
