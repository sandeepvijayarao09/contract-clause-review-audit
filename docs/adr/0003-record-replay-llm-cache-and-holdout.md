# ADR 0003: Record/replay LLM cache in the repo, and a holdout split for prompt changes

Status: accepted

## Context
LLM evals are expensive to re-run, drift when providers update models, and are easy to overfit: reading the
errors on a set and then rewording the prompt until that set improves says little about new contracts.

## Decision
- Every provider call goes through `llm.Cache`, keyed by `sha256(model, system prompt, user prompt)`, stored as
  small JSON files in `data/llm_cache/` and committed. `--provider replay` serves only from the cache and fails on
  a miss. CI runs the headline evals in replay mode, with no API key.
- The dataset has two splits built by a fixed rule (`data.build`): **dev**, 40 contracts from CUAD's test split,
  used for error analysis; **holdout**, 40 contracts from the rest of CUAD, used only to score prompt versions
  designed on dev. Prompt v2 was written from the dev errors and is reported on both.

## Consequences
- Anyone can reproduce every number in RESULTS.md offline in seconds (`clausereview eval --provider replay ...`).
- Changing the prompt, model or retrieval changes the key, so stale results cannot be mistaken for new ones.
- The cache contains only public CUAD text and model outputs, no secrets.
- 40 holdout contracts give wide error bars (e.g. 5 Change Of Control positives), so per-category differences
  between prompt versions are reported as observations, not conclusions.
