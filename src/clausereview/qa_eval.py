"""Q&A eval: answer accuracy, citation accuracy, refusal, and (via judge.py) faithfulness.

Question set (deterministic, built from CUAD gold labels over the 40 contracts of a split):
  answerable   - per contract, one category CUAD marks present: the answer must cite an overlapping gold span
  unanswerable - per contract, one category CUAD marks absent: the system must refuse (status not_supported)
  off_topic    - questions no commercial contract answers (e.g. the signatory's salary history): must refuse

Two phrasings of the same questions (same contracts, same categories, so runs are paired):
  legal - lawyer-style wording (QUESTIONS), close to the contract's own vocabulary
  plain - how a business user who is not a lawyer might ask (PLAIN_QUESTIONS), written to avoid the clause's
          usual keywords; this is where keyword retrieval is expected to struggle

Metrics (answerable): answer accuracy = answered AND a citation overlaps a gold span; citation accuracy = share of
answered questions whose citations overlap a gold span; retrieval hit = a retrieved chunk overlaps a gold span.
Every rate carries a contract-clustered 95% bootstrap CI (stats.py).
"""

from __future__ import annotations

import hashlib
from concurrent.futures import ThreadPoolExecutor

from . import data
from .llm import make_provider
from .qa import Gate, ask
from .stats import cluster_bootstrap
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

PLAIN_QUESTIONS = {
    "Governing Law": ["If there's a dispute, which state's or country's rules apply?",
                      "Whose legal system do we fall under if this deal goes wrong?"],
    "Anti-Assignment": ["Could the other side hand this deal over to a different company without asking us?",
                        "Are we allowed to pass this deal on to another business on our own?"],
    "Cap On Liability": ["What's the most money we could owe them if something goes wrong?",
                         "Is there a ceiling on how much either side can be made to pay?"],
    "Uncapped Liability": ["Are there situations where there's no ceiling on what we might have to pay?",
                           "What kinds of harm could cost us an unlimited amount?"],
    "Termination For Convenience": ["Can we walk away from this deal early even if nobody did anything wrong?",
                                    "If we just change our minds, how do we get out of this?"],
    "Change Of Control": ["What happens to this deal if one of the companies gets bought?",
                          "If someone takes over the other company, does anything change for us?"],
    "Non-Compete": ["Are we blocked from working with or becoming their rivals?",
                    "Does this stop anyone from going into a similar line of business?"],
    "Exclusivity": ["Are we only allowed to work with them and nobody else?",
                    "Can they sell the same thing through other companies, or is it just us?"],
    "Renewal Term": ["Does this keep going on its own when it runs out, or do we need to sign again?",
                     "When the deal ends, does it roll over by itself?"],
    "Audit Rights": ["Can they come in and look through our financial paperwork?",
                     "Are we allowed to check their numbers to make sure we're paid correctly?"],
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


def _phrase(cat: str, cid: str, style: str) -> str:
    if style == "plain":
        return _pick(PLAIN_QUESTIONS[cat], cid + cat) or QUESTIONS[cat]
    return QUESTIONS[cat]


def build_questions(split: str = "dev", style: str = "legal") -> list[dict]:
    gold = data.load_gold()
    ids = [c["id"] for c in data.load_manifest(split=split)["contracts"]]
    qs = []
    for cid in ids:
        present = [c for c in NAMES if gold[(cid, c)]]
        absent = [c for c in NAMES if not gold[(cid, c)]]
        p = _pick(present, cid + "p")
        a = _pick(absent, cid + "a")
        if p:
            qs.append({"contract_id": cid, "kind": "answerable", "category": p, "question": _phrase(p, cid, style)})
        if a:
            qs.append({"contract_id": cid, "kind": "unanswerable", "category": a,
                       "question": _phrase(a, cid, style)})
    for i, q in enumerate(OFF_TOPIC):
        qs.append({"contract_id": ids[(i * 7) % len(ids)], "kind": "off_topic", "category": None, "question": q})
    return qs


def _rate(rows: list[dict], ok) -> dict:
    v = [1.0 if ok(r) else 0.0 for r in rows]
    return {"k": int(sum(v)), "n": len(v), "rate": round(sum(v) / len(v), 3) if v else None,
            "ci95": cluster_bootstrap(v, [r["contract_id"] for r in rows])}


def summarize(rows: list[dict]) -> dict:
    summary: dict = {}
    for kind in ("answerable", "unanswerable", "off_topic"):
        rs = [r for r in rows if r["kind"] == kind]
        outs: dict[str, int] = {}
        for r in rs:
            outs[r["outcome"]] = outs.get(r["outcome"], 0) + 1
        good = outs.get("correct", 0) + outs.get("correct_refusal", 0)
        summary[kind] = {"n": len(rs), "accuracy": round(good / len(rs), 3) if rs else None, **outs}
    ans = [r for r in rows if r["kind"] == "answerable"]
    neg = [r for r in rows if r["kind"] != "answerable"]
    summary["answer_accuracy"] = _rate(ans, lambda r: r["outcome"] == "correct")
    summary["citation_accuracy"] = _rate([r for r in ans if r["status"] == "answered"],
                                         lambda r: r["outcome"] == "correct")
    summary["retrieval_hit"] = _rate(ans, lambda r: r["retrieval_hit"])
    summary["refusal_rate_unsupported"] = _rate(neg, lambda r: r["status"] == "not_supported")
    summary["gated"] = sum(1 for r in rows if r.get("gated"))
    summary["citations_dropped_by_verifier"] = sum(r["dropped_citations"] for r in rows)
    summary["cost_usd"] = round(sum(r["cost_usd"] for r in rows), 4)
    return summary


def run(provider_name: str = "replay", model: str | None = None, workers: int = 6, split: str = "dev",
        stem: bool = True, retriever: str = "bm25", style: str = "legal", gate: Gate | None = None,
        embedder=None, rewrite: bool = False) -> dict:
    prov = make_provider(provider_name, model)
    gold = data.load_gold()
    qs = build_questions(split, style)
    if retriever != "bm25" or gate is not None:
        from .retrieve import Embedder

        embedder = embedder or Embedder()

    def one(q):
        ans = ask(q["question"], data.load_text(q["contract_id"]), prov, stem=stem, retriever=retriever,
                  contract_id=q["contract_id"], embedder=embedder, gate=gate, rewrite=rewrite)
        row = {**q, "status": ans.status, "answer": ans.answer[:600],
               "citations": [c.__dict__ for c in ans.citations], "dropped_citations": ans.dropped_citations,
               "cost_usd": ans.cost_usd, "sources": ans.sources, "support": ans.support, "gated": ans.gated}
        if q["kind"] == "answerable":
            spans = [(s["start"], s["end"]) for s in gold[(q["contract_id"], q["category"])]]
            hit = any(c.start < e and s < c.end for c in ans.citations for s, e in spans)
            row["retrieval_hit"] = any(src["start"] < e and s < src["end"] for src in ans.sources for s, e in spans)
            row["outcome"] = ("correct" if ans.status == "answered" and hit else
                              "answered_wrong_citation" if ans.status == "answered" else
                              "error" if ans.status == "error" else "false_refusal")
        else:
            row["outcome"] = "correct_refusal" if ans.status == "not_supported" else (
                "error" if ans.status == "error" else "unsupported_answer")
        return row

    with ThreadPoolExecutor(workers) as ex:
        rows = list(ex.map(one, qs))
    if embedder is not None:
        embedder.save()
    return {"summary": summarize(rows), "rows": rows}


def tune_gate(rows: list[dict], max_answerable_lost: int = 0) -> Gate:
    """Pick the strictest gate on a dev run (rows carry `support`) that gates at most `max_answerable_lost`
    answerable questions; ties broken toward the smallest thresholds. Only off-topic / absent-clause questions
    should fall under it."""
    ans = [r["support"] for r in rows if r["kind"] == "answerable" and r.get("support")]
    neg = [r["support"] for r in rows if r["kind"] != "answerable" and r.get("support")]
    best, best_key = Gate(0.0, 0.0), (-1, 0.0)
    d_cands = sorted({s["dense_top"] for s in ans + neg})
    b_cands = sorted({s["bm25_top"] for s in ans + neg} | {0.0})
    for dm in d_cands:
        for bm in b_cands:
            lost = sum(1 for s in ans if s["dense_top"] < dm and s["bm25_top"] < bm)
            if lost > max_answerable_lost:
                continue
            caught = sum(1 for s in neg if s["dense_top"] < dm and s["bm25_top"] < bm)
            key = (caught, -(dm + bm))
            if key > best_key:
                best, best_key = Gate(round(dm, 4), round(bm, 3)), key
    return best
