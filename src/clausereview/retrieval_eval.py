"""Retrieval-only eval (no model calls): does the top-k contain a chunk overlapping a CUAD gold span?

Every (contract, category) pair CUAD marks present is one query, asked in two phrasings:
  legal - the lawyer-style question in qa_eval.QUESTIONS
  plain - how a non-lawyer business user might ask it (qa_eval.PLAIN_QUESTIONS)
Recall@k is reported per retriever with contract-clustered 95% bootstrap CIs, plus paired hybrid-vs-BM25 diffs.
"""

from __future__ import annotations

from . import data
from .qa_eval import PLAIN_QUESTIONS, QUESTIONS, _pick
from .retrieve import MODES, Embedder, retrieve
from .stats import cluster_bootstrap, paired_bootstrap_diff
from .taxonomy import NAMES
from .textutil import chunk

KS = (1, 3, 6)


def queries(split: str) -> list[dict]:
    gold = data.load_gold()
    out = []
    for c in data.load_manifest(split=split)["contracts"]:
        for cat in NAMES:
            spans = gold[(c["id"], cat)]
            if spans:
                out.append({"contract_id": c["id"], "category": cat,
                            "spans": [(s["start"], s["end"]) for s in spans]})
    return out


def run(split: str = "dev", embedder: Embedder | None = None) -> dict:
    emb = embedder or Embedder()
    rows = []
    for q in queries(split):
        chunks = chunk(data.load_text(q["contract_id"]))
        for style in ("legal", "plain"):
            text = QUESTIONS[q["category"]] if style == "legal" else _pick(
                PLAIN_QUESTIONS[q["category"]], q["contract_id"] + q["category"])
            row = {"contract_id": q["contract_id"], "category": q["category"], "style": style}
            for mode in MODES:
                r = retrieve(text, chunks, mode, max(KS), contract_id=q["contract_id"], embedder=emb)
                hits = [any(c.start < e and s < c.end for s, e in q["spans"]) for c in r.chunks]
                first = next((i + 1 for i, h in enumerate(hits) if h), None)
                row[mode] = {"first_hit_rank": first}
            rows.append(row)
    emb.save()
    summary: dict = {"split": split, "queries": len(rows) // 2}
    for style in ("legal", "plain", "all"):
        rs = [r for r in rows if style == "all" or r["style"] == style]
        cl = [r["contract_id"] for r in rs]
        s: dict = {}
        for mode in MODES:
            for k in KS:
                v = [1.0 if r[mode]["first_hit_rank"] and r[mode]["first_hit_rank"] <= k else 0.0 for r in rs]
                s[f"{mode}@{k}"] = {"recall": round(sum(v) / len(v), 3), "ci95": cluster_bootstrap(v, cl)}
        for k in KS:
            a = [1.0 if r["bm25"]["first_hit_rank"] and r["bm25"]["first_hit_rank"] <= k else 0.0 for r in rs]
            b = [1.0 if r["hybrid"]["first_hit_rank"] and r["hybrid"]["first_hit_rank"] <= k else 0.0 for r in rs]
            s[f"hybrid_minus_bm25@{k}"] = paired_bootstrap_diff(a, b, cl)
        summary[style] = s
    return {"summary": summary, "rows": rows}
