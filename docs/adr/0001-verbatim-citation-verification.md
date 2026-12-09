# ADR 0001: Verify every citation against the source; show offsets, never model text

Status: accepted

## Context
LLMs paraphrase, merge sentences and occasionally invent clauses. In contract review a fabricated
"non-compete" or a paraphrased liability cap is worse than no answer: the reviewer may act on wording that is not
in the contract.

## Decision
The model must return a verbatim quote and the paragraph number. `textutil.locate` searches for the quote in the
cited paragraph (then the whole contract), ignoring case, whitespace runs and curly-vs-straight quotes, and
allowing `...` elisions only in order. The stored finding is `(start, end)` into the source; the UI and exports
show `text[start:end]`. Findings whose quote cannot be found are dropped and logged; re-anchored ones are capped
at `medium` confidence. Q&A answers with zero verified citations become refusals.

## Consequences
- A fabricated quote cannot reach a reviewer (unit-tested in `tests/test_core.py`).
- In the measured runs Claude Haiku quoted verbatim every time (0 drops across 80 contracts, 2 re-anchors), so the
  guardrail's value here is insurance rather than a measured accuracy gain. It is still required for any other
  model, prompt or provider.
- Quotes under 12 normalised characters are rejected as too short to be meaningful citations.
