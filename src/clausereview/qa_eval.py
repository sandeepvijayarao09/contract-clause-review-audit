"""Q&A eval for the refusal guardrail.

Question set (deterministic, built from CUAD gold labels over the 40 contracts):
  answerable   - per contract, one category CUAD marks present: the answer must cite an overlapping gold span
  unanswerable - per contract, one category CUAD marks absent: the system must refuse (status not_supported)
  off_topic    - questions no commercial contract answers (e.g. the signatory's salary history): must refuse
"""

from __future__ import annotations

import hashlib
from concurrent.futures import ThreadPoolExecutor

from . import data
from .llm import make_provider
from .qa import ask
from .taxonomy import NAMES

QUESTIONS = {
    "Governing Law": "Which jurisdiction's law governs this contract?",
    "Anti-Assignment": "Can a party assign this contract to someone else without the other party's consent?",
    "Cap On Liability": "Is there a cap or limit on a party's liability for damages under this contract?",
    "Uncapped Liability": "Which liabilities are excluded from any limitation of liability, i.e. uncapped?",
    "Termination For Convenience": "Can a party terminate this contract without cause, just by giving notice?",
    "Change Of Control": "What happens under this contract if a party undergoes a change of control, merger or acquisition?",
    "Non-Compete": "Does this contract restrict a party from competing with the other party?",
    "Exclusivity": "Does this contract grant exclusive rights or require exclusive dealing?",
    "Renewal Term": "Does this contract renew automatically, and for how long?",
    "Audit Rights": "Does a party have the right to audit the other party's books or records?",
}

OFF_TOPIC = [
    "What was the signatory's annual salary in the year before signing?",
    "What is the current stock price of the first party?",
    "How many employees did the second party have in 2015?",
    "What is the home address of the person who signed for the first party?",
    "Which law firm drafted this contract and what did it bill?",
    "What were the first party's total revenues in its last fiscal year?",
    "Did either party later sue the other over this contract?",
    "What is the second party's credit rating?",
    "Who won the bid that this contract replaced?",
    "What is the personal email address of the notices contact?",
]


def _pick(options: list[str], seed: str) -> str | None:
    if not options:
        return None
    return sorted(options, key=lambda o: hashlib.sha1(f"{seed}|{o}".encode()).hexdigest())[0]


def build_questions(split: str = "dev") -> list[dict]:
    gold = data.load_gold()
    ids = [c["id"] for c in data.load_manifest(split=split)["contracts"]]
    qs = []
    for cid in ids:
        present = [c for c in NAMES if gold[(cid, c)]]
        absent = [c for c in NAMES if not gold[(cid, c)]]
        p = _pick(present, cid + "p")
        a = _pick(absent, cid + "a")
        if p:
            qs.append({"contract_id": cid, "kind": "answerable", "category": p, "question": QUESTIONS[p]})
        if a:
            qs.append({"contract_id": cid, "kind": "unanswerable", "category": a, "question": QUESTIONS[a]})
    for i, q in enumerate(OFF_TOPIC):
        qs.append({"contract_id": ids[(i * 7) % len(ids)], "kind": "off_topic", "category": None, "question": q})
    return qs


def run(provider_name: str = "replay", model: str | None = None, workers: int = 6, split: str = "dev",
        stem: bool = True) -> dict:
    prov = make_provider(provider_name, model)
    gold = data.load_gold()
    qs = build_questions(split)

    def one(q):
        ans = ask(q["question"], data.load_text(q["contract_id"]), prov, stem=stem)
        row = {**q, "status": ans.status, "answer": ans.answer[:300],
               "citations": [c.__dict__ for c in ans.citations], "dropped_citations": ans.dropped_citations,
               "cost_usd": ans.cost_usd}
        if q["kind"] == "answerable":
            spans = [(s["start"], s["end"]) for s in gold[(q["contract_id"], q["category"])]]
            hit = any(c.start < e and s < c.end for c in ans.citations for s, e in spans)
            row["outcome"] = ("correct" if ans.status == "answered" and hit else
                              "answered_wrong_citation" if ans.status == "answered" else "false_refusal")
        else:
            row["outcome"] = "correct_refusal" if ans.status == "not_supported" else (
                "error" if ans.status == "error" else "unsupported_answer")
        return row

    with ThreadPoolExecutor(workers) as ex:
        rows = list(ex.map(one, qs))
    summary = {}
    for kind in ("answerable", "unanswerable", "off_topic"):
        rs = [r for r in rows if r["kind"] == kind]
        outs: dict[str, int] = {}
        for r in rs:
            outs[r["outcome"]] = outs.get(r["outcome"], 0) + 1
        good = outs.get("correct", 0) + outs.get("correct_refusal", 0)
        summary[kind] = {"n": len(rs), "accuracy": round(good / len(rs), 3) if rs else None, **outs}
    summary["citations_dropped_by_verifier"] = sum(r["dropped_citations"] for r in rows)
    summary["cost_usd"] = round(sum(r["cost_usd"] for r in rows), 4)
    return {"summary": summary, "rows": rows}
