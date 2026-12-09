"""The clause categories this tool reviews, and what a wrong answer costs for each.

Names match CUAD v1 category names exactly, so CUAD's lawyer annotations can be used as gold labels.
The cost weights are a reviewer's judgement (documented in docs/error-analysis.md), not data: a missed
clause (false negative) is weighted separately from a false alarm (false positive), because in contract
review the two errors have very different consequences.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Category:
    name: str
    description: str
    keywords: tuple[str, ...]  # used by the rule baseline and by retrieval for Q&A
    fn_cost: int  # cost of missing a real clause (1 = annoyance, 5 = financial/regulatory exposure)
    fp_cost: int  # cost of flagging a clause that is not there (reviewer time)


CATEGORIES: tuple[Category, ...] = (
    Category(
        "Governing Law",
        "Which state or country's law governs the interpretation of the contract.",
        ("governed by", "governing law", "laws of the state", "construed in accordance"),
        2, 1,
    ),
    Category(
        "Anti-Assignment",
        "Whether consent or notice is required if the contract is assigned to a third party.",
        ("assign", "assignment", "transfer this agreement"),
        3, 1,
    ),
    Category(
        "Cap On Liability",
        "A cap on liability upon breach, e.g. damages limited to fees paid, or a time limit for claims.",
        ("in no event", "aggregate liability", "shall not exceed", "limitation of liability", "liable for"),
        4, 1,
    ),
    Category(
        "Uncapped Liability",
        "Liability that is explicitly uncapped or excluded from the cap (e.g. for gross negligence, IP infringement).",
        ("shall not apply", "unlimited", "notwithstanding the foregoing", "gross negligence", "willful misconduct"),
        5, 1,
    ),
    Category(
        "Termination For Convenience",
        "A party can terminate the contract without cause, solely by giving notice.",
        ("for convenience", "without cause", "for any reason", "at any time upon"),
        4, 1,
    ),
    Category(
        "Change Of Control",
        "Rights triggered by a merger, acquisition or change of control of a party (termination, consent, notice).",
        ("change of control", "change in control", "merger", "acquisition", "controlling interest"),
        4, 1,
    ),
    Category(
        "Non-Compete",
        "A restriction on a party competing with the counterparty, or operating in a field or geography.",
        ("compete", "competitive", "competing products", "non-competition"),
        5, 1,
    ),
    Category(
        "Exclusivity",
        "An exclusive dealing commitment, or exclusive rights granted to a party.",
        ("exclusive", "exclusively", "sole and exclusive"),
        4, 1,
    ),
    Category(
        "Renewal Term",
        "Automatic renewal and the length of the renewal term.",
        ("renew", "renewal", "successive", "automatically extended"),
        3, 1,
    ),
    Category(
        "Audit Rights",
        "A party's right to audit the books, records or premises of the counterparty.",
        ("audit", "inspect", "books and records", "examine"),
        2, 1,
    ),
)

BY_NAME = {c.name: c for c in CATEGORIES}
NAMES = tuple(c.name for c in CATEGORIES)
