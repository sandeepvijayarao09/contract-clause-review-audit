# Error analysis and cost of error

All numbers come from `results/*.json` (re-runnable offline: `clausereview eval --provider replay ...`).
Gold labels are CUAD v1's span annotations; "I read it" below means the case was read by the builder of this repo
while writing this document, which is a judgement, not a second gold label.

## Cost model

A missed clause (FN) and a false alarm (FP) are weighted separately per category (`taxonomy.py`):

| category | FN cost | why |
|---|---:|---|
| Uncapped Liability, Non-Compete | 5 | unbounded financial exposure / restraint on the business |
| Cap On Liability, Termination For Convenience, Change Of Control, Exclusivity | 4 | changes who bears loss or whether the deal survives |
| Anti-Assignment, Renewal Term | 3 | operational surprises (M&A diligence, auto-renewed spend) |
| Governing Law, Audit Rights | 2 | usually found anyway, lower stakes |
| any FP | 1 | reviewer reads one extra clause |

`weighted cost = sum(FN_cost x FN + FP)` per (contract, category) decision. Lower is better.

| system | dev (40) | holdout (40) |
|---|---:|---:|
| keyword baseline | 145 | 181 |
| Haiku, prompt v1 | 40 | 55 |
| Haiku, prompt v2 | 35 | 50 |
| Sonnet, prompt v1 | 46 | - |

## Dev split, Haiku prompt v1: every error read and bucketed

29 false alarms + 3 misses over 400 (contract, category) decisions.

| bucket | count | examples |
|---|---:|---|
| Over-broad reading of a category | 16 | "notify by Oct 31 of intent to terminate" and product end-of-life notices flagged as Termination For Convenience (c009, c016); a non-circumvention pledge flagged as Non-Compete (c039); a sales-report-on-request flagged as Audit Rights (c026) |
| Arguably a real clause CUAD did not label | 7 | c007 "the Consultant shall not engage in any activity in the field described on Schedule A" (Non-Compete); c013 "Developer shall be fully liable, without limitation" (Uncapped Liability); c018 agreement "in full force until revoked by any party" (Termination For Convenience) |
| Refers to or amends a clause in another agreement | 6 | c001 "Subject to SONY's compliance with the covenant not to compete in Section 8.3 of Asset Purchase Agreement" (Non-Compete); c005 "Section 2 of the Non-Competition Agreement shall be deleted" |
| Missed: liability cap written as a damages-type exclusion | 2 | c011, c012 "neither party shall be liable ... for consequential damages" (CUAD counts these as Cap On Liability) |
| Missed: unusual assignment wording | 1 | c020 a power of attorney "shall have no power ... to appoint a successor or substitute attorney" |

Highest-cost errors on dev: the two missed Cap On Liability clauses (cost 4 each) and the Termination For
Convenience false alarms (8 of the 29 FPs).

## Prompt v2: written from the dev errors, scored on the holdout

v2 changes three things (`extract.py` `V2_DESCRIPTIONS`, `V2_RULE`): Cap On Liability explicitly includes
damages-type exclusions; Termination For Convenience excludes breach, end-of-life and non-renewal; and a rule
not to flag clauses that only refer to or amend another agreement.

| | dev v1 | dev v2 | holdout v1 | holdout v2 |
|---|---:|---:|---:|---:|
| detection precision | 0.79 | 0.82 | 0.81 | 0.85 |
| detection recall | 0.97 | 0.96 | 0.96 | 0.95 |
| false alarms | 29 | 23 | 34 | 25 |
| misses | 3 | 4 | 6 | 7 |
| weighted cost | 40 | 35 | 55 | 50 |

What moved, per category, on the holdout (small counts; read as observations):
- Termination For Convenience FPs 5 -> 2 and Exclusivity FPs 8 -> 4: the narrower definition and the
  cross-reference rule did what they were written for.
- Cap On Liability FPs 1 -> 4: the broader definition now also catches "no liability for X" statements
  (h031 "TKCI shall have no liability resulting from TKCI's failure to obtain any financing"). The dev gain
  (2 misses -> 0) did not carry over: the holdout still has 2 missed caps (h011, h023), and h023's gold span is a
  termination payment formula that CUAD labels as a cap.
- Renewal Term misses 2 -> 3, Change Of Control misses 0 -> 1 (h021: a 1% fee on a "Liquidity Event"). v2
  traded a little recall for precision. In this domain that is the wrong direction for FN-weight-4 categories,
  so v2 is only a net win because of the larger FP reduction.

## Highest-cost failure modes that remain

1. **Liability caps not phrased as caps** (FN x4). Exclusions of damage types, claim windows and payment formulas
   are labelled as caps by CUAD and missed or mis-cited by the model. Holdout span recall for Cap On Liability is 0.47-0.53 (only Change Of Control is
   lower). Mitigation: a dedicated second pass for liability language.
2. **Change Of Control confused with assignment-to-successor clauses** (holdout finding precision 0.27-0.31).
   "may assign ... to a successor by merger" is an assignment exception, not a change-of-control trigger. Cheap per
   case (FP), but it is the category where reviewers will learn to ignore the tool.
3. **Right detection, wrong citation**. Holdout v1 detection precision is 0.81 but grounded precision is 0.79:
   in those cases the category really is present but the reviewer is pointed at the wrong sentence, which costs
   more trust than a plain FP.
4. **Label noise sets a ceiling**. 7 of 29 dev FPs, and several holdout Q&A "errors" (h024 "Tickets shall be
   MP3.com's exclusive partner", h001 and h021 explicit carve-outs from the liability limit), read as real clauses
   CUAD did not mark. Measured precision is therefore a lower bound; a second human labeller is needed before
   tuning further against these labels.

## Confidence labels: does "high" mean anything?

| run | high | medium | low |
|---|---:|---:|---:|
| dev v1 | 0.93 (107) | 0.44 (36) | 0.31 (16) |
| holdout v1 | 0.86 (154) | 0.48 (33) | 0.32 (28) |
| holdout v2 | 0.88 (151) | 0.45 (29) | 0.27 (22) |

(finding precision per label, number of findings in brackets). The label separates findings cleanly, so the UI
sorts reviewer attention by it, but even `high` is wrong about 1 time in 8 on the holdout, so nothing is
auto-accepted.

## Q&A refusal

| | dev, BM25 | dev, BM25+stem | holdout, BM25 | holdout, BM25+stem |
|---|---:|---:|---:|---:|
| answerable: answered with a correct citation | 26/34 (0.76) | 29/34 (0.85) | 28/37 (0.76) | 29/37 (0.78) |
| absent clause: refused | 35/40 (0.88) | 34/40 (0.85) | 34/40 (0.85) | 34/40 (0.85) |
| off-topic: refused | 10/10 | 10/10 | 10/10 | 10/10 |

- 5 of the 7 dev false refusals were Governing Law questions: the retriever never surfaced "governed by the laws
  of" for "Which jurisdiction's law governs" because plain BM25 does not match governs/governed or law/laws. A
  suffix stemmer fixed those (dev 0.76 -> 0.85). On the holdout the same fix gained only 1 question
  (0.76 -> 0.78): its remaining false refusals are Renewal Term and Anti-Assignment questions where the clause
  uses words the question does not (e.g. "extension by amendment").
- "Answered" on a CUAD-negative counts as an error, but some of those answers are correct negatives with a
  supporting citation (dev c001: "No exclusive rights are granted ... expressly non-exclusive"), and some point at
  clauses CUAD did not label (holdout h024). The refusal metric is strict, not exact.
- A false refusal is the safe failure: the reviewer is told "not supported" and reads the contract. An unsupported
  answer is the dangerous one, and every answer shown carries at least one verified citation to check.

## Q&A extension (cited answers, plain-language questions)

The RAG extension added a plain-language phrasing of every question, hybrid retrieval, query rewriting, a
support gate and a faithfulness judge. Its measured failure modes (8, with counts and case ids) are written up for
non-technical readers in [risk-memo.md](risk-memo.md); the raw numbers are in RESULTS.md, section "Cited Q&A".
The two that most change how a reviewer should use the tool: answers often state details from the paragraph that
are outside the highlighted quote (quote-level faithfulness 0.33-0.46 vs paragraph-level 0.72-0.82), and the model
sometimes presents an internal chunk label (`[P113]`) as a contract section number (4/39 answers in the final
legal-phrasing run).
