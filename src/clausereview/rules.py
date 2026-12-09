"""Keyword baseline: flags every paragraph containing a category keyword. No model, no judgement.

It exists to show what the LLM adds: the baseline has high recall on some categories but floods the
reviewer with false positives.
"""

from __future__ import annotations

from .extract import ExtractionResult, Finding
from .taxonomy import CATEGORIES
from .textutil import chunk


def extract_rules(contract_id: str, text: str) -> ExtractionResult:
    res = ExtractionResult(contract_id, model="keyword-baseline")
    for c in chunk(text):
        low = c.text.lower()
        for cat in CATEGORIES:
            if any(k in low for k in cat.keywords):
                res.findings.append(Finding(cat.name, c.start, c.end, c.text, c.idx, "low", "low",
                                            "keyword match", "cited_paragraph"))
    return res
