"""Evaluation against CUAD gold spans.

Two levels, reported per category and micro-averaged:
  detection  - per (contract, category): did the system flag the category at all? (TP/FP/FN/TN)
  grounded   - per finding: does the cited span overlap a gold span of that category? (finding precision)
               per gold span: is it overlapped by some finding? (span recall)
A detection TP whose findings overlap no gold span is counted as "detected_ungrounded" (right answer,
wrong citation), which matters for trust: the reviewer is pointed at the wrong text.
Cost-weighted error = sum(fn_cost * FN + fp_cost * FP) using taxonomy weights.
"""

from __future__ import annotations

from collections import defaultdict

from .extract import ExtractionResult
from .taxonomy import BY_NAME, NAMES


def _overlap(a: tuple[int, int], b: tuple[int, int]) -> bool:
    return a[0] < b[1] and b[0] < a[1]


def _prf(tp: int, fp: int, fn: int) -> dict:
    p = tp / (tp + fp) if tp + fp else None
    r = tp / (tp + fn) if tp + fn else None
    f = 2 * p * r / (p + r) if p and r else (0.0 if p is not None and r is not None else None)
    return {"precision": p, "recall": r, "f1": f}


def evaluate(results: dict[str, ExtractionResult], gold: dict[tuple[str, str], list[dict]]) -> dict:
    per = {c: defaultdict(int) for c in NAMES}
    cases = []  # error-analysis rows
    conf = defaultdict(lambda: [0, 0])  # label -> [correct, total]
    for cid, res in results.items():
        by_cat = defaultdict(list)
        for f in res.findings:
            by_cat[f.category].append(f)
        for cat in NAMES:
            g = [(s["start"], s["end"]) for s in gold.get((cid, cat), [])]
            fs = by_cat.get(cat, [])
            m = per[cat]
            correct = [f for f in fs if any(_overlap((f.start, f.end), s) for s in g)]
            for f in fs:
                ok = f in correct
                conf[f.confidence][0] += int(ok)
                conf[f.confidence][1] += 1
            m["findings"] += len(fs)
            m["findings_correct"] += len(correct)
            m["gold_spans"] += len(g)
            m["gold_spans_hit"] += sum(1 for s in g if any(_overlap((f.start, f.end), s) for f in fs))
            if g and fs:
                m["tp"] += 1
                if not correct:
                    m["detected_ungrounded"] += 1
                    cases.append({"contract_id": cid, "category": cat, "type": "wrong_citation",
                                  "quote": fs[0].quote[:300], "confidence": fs[0].confidence})
            elif g and not fs:
                m["fn"] += 1
                cases.append({"contract_id": cid, "category": cat, "type": "missed",
                              "gold": gold[(cid, cat)][0]["text"][:300]})
            elif fs and not g:
                m["fp"] += 1
                cases.append({"contract_id": cid, "category": cat, "type": "false_alarm",
                              "quote": fs[0].quote[:300], "confidence": fs[0].confidence})
            else:
                m["tn"] += 1

    out = {"per_category": {}, "cases": cases}
    keys = ("tp", "fp", "fn", "tn", "detected_ungrounded", "findings", "findings_correct", "gold_spans",
            "gold_spans_hit")
    tot = {k: 0 for k in keys}
    cost = 0
    for cat in NAMES:
        m = per[cat]
        for k in keys:
            tot[k] += m[k]
        c = BY_NAME[cat]
        ccost = c.fn_cost * m["fn"] + c.fp_cost * m["fp"]
        cost += ccost
        out["per_category"][cat] = {
            **dict(m),
            "detection": _prf(m["tp"], m["fp"], m["fn"]),
            "finding_precision": m["findings_correct"] / m["findings"] if m["findings"] else None,
            "span_recall": m["gold_spans_hit"] / m["gold_spans"] if m["gold_spans"] else None,
            "weighted_error_cost": ccost,
        }
    out["micro"] = {
        **dict(tot),
        "detection": _prf(tot["tp"], tot["fp"], tot["fn"]),
        "grounded_detection": _prf(tot["tp"] - tot["detected_ungrounded"],
                                   tot["fp"] + tot["detected_ungrounded"], tot["fn"]),
        "finding_precision": tot["findings_correct"] / tot["findings"] if tot["findings"] else None,
        "span_recall": tot["gold_spans_hit"] / tot["gold_spans"] if tot["gold_spans"] else None,
        "weighted_error_cost": cost,
    }
    out["confidence_calibration"] = {k: {"correct": v[0], "total": v[1], "precision": v[0] / v[1]}
                                     for k, v in sorted(conf.items())}
    out["guardrails"] = {
        "dropped_unverified_quote": sum(1 for r in results.values() for d in r.dropped
                                        if d.reason == "unverified_quote"),
        "dropped_unknown_category": sum(1 for r in results.values() for d in r.dropped
                                        if d.reason == "unknown_category"),
        "reanchored": sum(1 for r in results.values() for f in r.findings if f.anchored == "elsewhere"),
        "kept": sum(len(r.findings) for r in results.values()),
    }
    out["calls"] = sum(r.calls for r in results.values())
    out["cost_usd"] = round(sum(r.cost_usd for r in results.values()), 4)
    out["errors"] = [e for r in results.values() for e in r.errors]
    return out
