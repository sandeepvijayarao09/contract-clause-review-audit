# Risk memo: cited contract Q&A

**For:** legal, compliance and contract-operations reviewers deciding whether this tool can support their work.
**From:** the builder. **Basis:** the measured runs in [RESULTS.md](../RESULTS.md) (40 held-out public contracts,
Claude Haiku answering, Claude Sonnet checking). **Status:** portfolio prototype on public SEC filings. It does not
give legal advice and has not been used on live matters.

## What the tool does

You ask a question about one contract ("Can we walk away early?"). The tool finds the passages most likely to
answer it, has the model answer **only from those passages**, and shows each answer with highlighted quotes from
the contract. Every quote is checked word for word against the contract before you see it. If nothing in the
contract supports an answer, it says "not supported" instead of guessing. Every question, the passages it looked
at, the answer and the quotes go into a tamper-evident log.

## Bottom line

Use it to **find** the right clause faster, not to **decide** what a clause means. Read the highlighted text before
you rely on any answer.

| what we measured on 40 contracts the tool was not tuned on | result |
|---|---|
| Lawyer-style questions answered correctly, with a quote from the right clause | 33 of 37 (89%; likely range 78-97%) |
| The same questions asked in everyday business language | 29 of 37 (78%; 65-92%) |
| Answers whose quote came from the right clause, when it did answer | 33 of 34 and 29 of 29 |
| Quotes that were not really in the contract | 0 (the check would have removed them) |
| Off-topic questions (salary, stock price) refused | 10 of 10 (7 of them by a filter, before the model is asked) |
| Answers fully backed by the surrounding contract paragraph (independent model check) | 82% (lawyer-style), 72% (plain) |
| Answers with a claim that contradicts or is absent from the contract paragraph | 0 found; the rest were "mostly backed, one detail not" |

"Likely range" is a 95% interval: with only 37 questions, the true rate could sit anywhere in that band.

## The 8 failure modes we found, and what each means for you

1. **Everyday wording used to defeat the search.** Asked in plain English, the original keyword search found the
   right clause for only 9 of 37 questions. Fix in place: the tool first rewrites the question into contract
   wording. Now 29 of 37. *Residual risk:* unusual phrasing can still miss.
2. **Answers can say more than the highlighted quote.** Judged against the quotes alone, only 33-46% of answers
   were fully backed; against the full paragraph, 72-82%. The extra detail (a notice period, which party) is usually
   in the paragraph but not highlighted. *What to do:* open the paragraph, not just the quote.
3. **Wrong section numbers.** The tool numbers passages internally, and the model sometimes calls passage 113
   "Paragraph 113". 4 of 39 answers in one run used such a number; at least 2 were confirmed wrong. *What to do:*
   never cite a section number from an answer; take it from the contract. (Fix planned: hide internal numbers.)
4. **Small over-readings.** Checked against the full paragraph, 19 of 82 answers were "mostly backed, one detail
   not". Besides wrong section numbers, typical cases added a condition or scope the text does not quite say, for
   example "the client may assign freely *without the developer's consent*" when the clause just says "freely".
5. **"No cap found" read as "unlimited".** In 4 cases the tool said a liability was uncapped because the passages
   it read showed no cap. It only reads the 6 best-matching passages, so absence there is not proof of absence.
   *What to do:* treat any "uncapped" or "not addressed" answer as a prompt to search the whole contract.
6. **It sometimes says "not supported" when the answer is there.** 3 of 37 lawyer-style and 8 of 37 plain
   questions were wrongly refused (1 and 2 of those by the off-topic filter). A refusal means "I could not find
   it", not "it is not there".
7. **The answer key itself has gaps.** In 4 contracts (6 answers across the two phrasings) the tool found a clause
   that the published lawyer labels mark as absent (an explicit "exclusive partner" clause, an indemnity "not
   limited by any other limitation of liability"). Our refusal scores are therefore somewhat pessimistic, but this also shows that human labels miss
   things; a second human review would be needed before trusting either side.
8. **The "smarter" search option did not help.** A hybrid keyword-plus-meaning search, a common recommendation,
   was not better than keyword search plus question rewriting on the tuning set, so it is off by default.

## Controls already in place

- Quotes are verified against the contract text; an answer with no verified quote becomes a refusal.
- Off-topic questions are refused (10 of 10 in testing; 7 by the pre-model filter, 3 by the model).
- Every question and answer is in a hash-chained log; editing or deleting an entry is detectable, and the log
  exports to CSV / JSONL for audit.
- All measured results can be re-run from saved model responses, so the numbers above can be independently checked.

## Not covered / not tested

Contracts other than the 80 public SEC exhibits used here; non-English contracts; scanned PDFs; amendments read
together with the original agreement; confidential data handling (no client data was used); how much reviewer
time it saves (no user study). Everything above was checked by one builder; no second reviewer.
