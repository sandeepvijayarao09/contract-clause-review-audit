"""Faithfulness judge: is each answer fully supported by the passages it cites?

A different, stronger model (Claude Sonnet by default) than the answering model (Haiku) reads only the question,
the answer and the verified cited quotes, and returns one of
  supported            - every claim in the answer is stated in or directly implied by the quotes
  partially_supported  - the gist is supported, but some detail (number, party, condition) is not in the quotes
  unsupported          - the answer's main claim is not in the quotes, or contradicts them
Faithfulness = share `supported`. Judge calls go through the same response cache, so they replay offline.
Judge reliability was spot-checked by hand against a sample (see RESULTS.md), not assumed.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from .llm import LLMError, make_provider, parse_json
from .stats import cluster_bootstrap

JUDGE_VERSION = "faith-v1"
SYSTEM = ("You audit answers produced by a contract Q&A tool. Judge ONLY whether the answer is supported by the "
          "quoted contract passages shown; ignore whether the passages are the best ones and do not use outside "
          "knowledge. Reply with a single JSON object and nothing else.")
VERDICTS = ("supported", "partially_supported", "unsupported")


def build_prompt(question: str, answer: str, quotes: list[str]) -> str:
    q = "\n".join(f'[{i + 1}] "{t}"' for i, t in enumerate(quotes))
    return (f"QUESTION: {question}\n\nANSWER: {answer}\n\nCITED PASSAGES:\n{q}\n\n"
            "Verdicts: supported = every claim in the answer is stated in or directly implied by the passages; "
            "partially_supported = the main point is supported but some detail (a number, party, condition or "
            "scope) is not; unsupported = the main claim is not in the passages or contradicts them.\n"
            "Also classify what the answer asserts about the question: affirms = it says the contract does "
            "contain / provide what was asked (e.g. yes, there is a cap of X); denies = it says the contract does "
            "not, or that the passages do not address it; mixed = partly each.\n"
            'Reply as JSON: {"verdict": "supported|partially_supported|unsupported", '
            '"asserts": "affirms|denies|mixed", '
            '"unsupported_claim": "the claim not backed by the passages, or empty"}')


def _passages(r: dict, mode: str) -> list[str]:
    """quotes: the verified cited spans only (what a reviewer sees highlighted).
    paragraph: the full retrieved chunk around each citation (what the answering model read)."""
    if mode == "quotes":
        return [x["quote"] for x in r["citations"]]
    from .data import load_text

    text = load_text(r["contract_id"])
    out: list[str] = []
    for x in r["citations"]:
        src = next((s for s in r["sources"] if s["start"] <= x["start"] and x["end"] <= s["end"]), None)
        p = text[src["start"]:src["end"]] if src else x["quote"]
        if p not in out:
            out.append(p)
    return out


def judge_rows(rows: list[dict], provider_name: str = "replay", model: str = "sonnet", workers: int = 6,
               mode: str = "quotes") -> dict:
    prov = make_provider(provider_name, model)
    todo = [r for r in rows if r["status"] == "answered"]
    key = "judge" if mode == "quotes" else f"judge_{mode}"

    def one(r):
        try:
            c = prov.complete(SYSTEM, build_prompt(r["question"], r["answer"], _passages(r, mode)))
            d = parse_json(c.text)
            v = str(d.get("verdict", "")).strip().lower()
            return {"verdict": v if v in VERDICTS else "invalid", "asserts": str(d.get("asserts", "")).lower(),
                    "unsupported_claim": str(d.get("unsupported_claim", ""))[:300], "cost_usd": c.cost_usd}
        except (LLMError, ValueError) as e:
            return {"verdict": "error", "asserts": "", "unsupported_claim": str(e)[:200], "cost_usd": 0.0}

    with ThreadPoolExecutor(workers) as ex:
        verdicts = list(ex.map(one, todo))
    for r, v in zip(todo, verdicts):
        r[key] = v
    counts = {k: sum(1 for v in verdicts if v["verdict"] == k) for k in (*VERDICTS, "invalid", "error")}
    cl = [r["contract_id"] for r in todo]
    sup = [1.0 if v["verdict"] == "supported" else 0.0 for v in verdicts]
    sup_or_part = [1.0 if v["verdict"] in ("supported", "partially_supported") else 0.0 for v in verdicts]
    # Absent-clause / off-topic questions the model answered instead of refusing: a "denies" answer
    # ("no, there is no cap") is safe; an "affirms" answer claims a clause CUAD's lawyers did not find.
    neg = [r for r in todo if r["kind"] != "answerable"]
    neg_counts = {k: sum(1 for r in neg if r[key]["asserts"] == k) for k in ("affirms", "denies", "mixed")}
    return {"judge_model": model, "judge_version": JUDGE_VERSION, "passages": mode, "judged": len(todo), **counts,
            "faithfulness": round(sum(sup) / len(sup), 3) if sup else None,
            "faithfulness_ci95": cluster_bootstrap(sup, cl),
            "supported_or_partial": round(sum(sup_or_part) / len(sup_or_part), 3) if sup else None,
            "unanswerable_answered": len(neg), "unanswerable_answered_asserts": neg_counts,
            "cost_usd": round(sum(v["cost_usd"] for v in verdicts), 4)}
