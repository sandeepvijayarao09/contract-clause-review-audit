"""Compare a live re-run against the committed cached results (drift report).

    uv run python scripts/compare_rerun.py > results/rerun-2026-12-10.txt

Extraction: micro detection P/R/F1, finding precision, span recall, each with a contract-clustered 95% percentile
bootstrap CI (2,000 resamples, ratio of sums per resample), plus the number of (contract, category) detection
decisions that changed between the two runs. Q&A: the summary metrics (with the CIs qa_eval already computes),
paired old->new differences on the same questions, and the final-vs-baseline paired differences recomputed on the
re-run.
"""

from __future__ import annotations

import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from clausereview import data  # noqa: E402
from clausereview.cli import load_results  # noqa: E402
from clausereview.evaluate import evaluate  # noqa: E402
from clausereview.stats import paired_bootstrap_diff  # noqa: E402

RES = ROOT / "results"
EXTRACT_PAIRS = [("claude-v2-holdout", "claude-v2-holdout-rerun"), ("claude-holdout", "claude-holdout-rerun")]
QA_PAIRS = [("holdout-bm25-legal-rw-gate", "holdout-bm25-legal-rw-gate-rerun"),
            ("holdout-bm25-plain-rw-gate", "holdout-bm25-plain-rw-gate-rerun"),
            ("holdout-bm25-legal", "holdout-bm25-legal-rerun"),
            ("holdout-bm25-plain", "holdout-bm25-plain-rerun")]


def per_contract(name: str, gold) -> dict[str, dict]:
    res = load_results(RES / f"extract-{name}.json")
    return {cid: evaluate({cid: r}, gold)["micro"] for cid, r in res.items()}


def metrics(rows: list[dict]) -> dict[str, float]:
    s = {k: sum(r[k] for r in rows) for k in ("tp", "fp", "fn", "findings", "findings_correct", "gold_spans",
                                               "gold_spans_hit")}
    p = s["tp"] / (s["tp"] + s["fp"]) if s["tp"] + s["fp"] else 0.0
    r = s["tp"] / (s["tp"] + s["fn"]) if s["tp"] + s["fn"] else 0.0
    return {"detect_P": p, "detect_R": r, "detect_F1": 2 * p * r / (p + r) if p + r else 0.0,
            "finding_P": s["findings_correct"] / s["findings"] if s["findings"] else 0.0,
            "span_R": s["gold_spans_hit"] / s["gold_spans"] if s["gold_spans"] else 0.0}


def boot(pc: dict[str, dict], n_boot: int = 2000, seed: int = 0) -> dict[str, tuple[float, float]]:
    keys = sorted(pc)
    rng = random.Random(seed)
    draws = [metrics([pc[keys[rng.randrange(len(keys))]] for _ in keys]) for _ in range(n_boot)]
    out = {}
    for m in draws[0]:
        v = sorted(d[m] for d in draws)
        out[m] = (round(v[int(0.025 * n_boot)], 3), round(v[int(0.975 * n_boot) - 1], 3))
    return out


def detections(name: str) -> set[tuple[str, str]]:
    return {(cid, f["category"]) for cid, r in json.loads((RES / f"extract-{name}.json").read_text()).items()
            for f in r["findings"]}


def correct(rows: list[dict]) -> dict[tuple, float]:
    return {(r["contract_id"], r["kind"], r["category"], r["question"]): float(r["outcome"] == "correct")
            for r in rows}


def main() -> None:
    gold = data.load_gold()
    print("== Extraction (holdout, 40 contracts): committed cache vs live re-run 2026-12-10")
    for old, new in EXTRACT_PAIRS:
        for name in (old, new):
            pc = per_contract(name, gold)
            m, ci = metrics(list(pc.values())), boot(pc)
            rep = json.loads((RES / f"eval-{name}.json").read_text())
            print(f"{name:28s} " + "  ".join(f"{k}={m[k]:.3f} [{ci[k][0]:.3f}, {ci[k][1]:.3f}]" for k in m)
                  + f"  weighted_cost={rep['micro']['weighted_error_cost']}  cost=${rep['cost_usd']}")
        a, b = detections(old), detections(new)
        print(f"  detection decisions changed: {len(a ^ b)} of 400 (only old {len(a - b)}, only new {len(b - a)})")
    print("\n== Cited Q&A (holdout): committed cache vs live re-run")
    keys = ["answer_accuracy", "citation_accuracy", "refusal_rate_unsupported", "retrieval_hit"]
    for old, new in QA_PAIRS:
        reps = {n: json.loads((RES / f"qa-{n}.json").read_text()) for n in (old, new)}
        for n, rep in reps.items():
            s = rep["summary"]
            parts = [f"{k}={s[k]['k']}/{s[k]['n']}={s[k]['rate']:.3f} {s[k]['ci95']}" for k in keys]
            parts.append(f"absent_refused={s['unanswerable']['correct_refusal']}/{s['unanswerable']['n']}")
            parts.append(f"offtopic_refused={s['off_topic']['correct_refusal']}/{s['off_topic']['n']}")
            parts.append(f"gated={s['gated']}")
            for fk in ("faithfulness", "faithfulness_paragraph"):
                if fk in s:
                    f = s[fk]
                    parts.append(f"{fk}={f['faithfulness']:.3f} {f['faithfulness_ci95']} unsupported={f['unsupported']}")
            print(f"{n:36s} " + "  ".join(parts))
        a, b = correct(reps[old]["rows"]), correct(reps[new]["rows"])
        ks = sorted(k for k in a if k in b and k[1] == "answerable")
        d = paired_bootstrap_diff([a[k] for k in ks], [b[k] for k in ks], [k[0] for k in ks])
        flips = sum(a[k] != b[k] for k in ks)
        print(f"  answerable correct, new - old (paired, same questions): {d}  flipped {flips}/{len(ks)}")
    print("\n== Paired final-vs-baseline differences, recomputed on the re-run")
    for base, final in [("holdout-bm25-legal-rerun", "holdout-bm25-legal-rw-gate-rerun"),
                        ("holdout-bm25-plain-rerun", "holdout-bm25-plain-rw-gate-rerun")]:
        a = correct(json.loads((RES / f"qa-{base}.json").read_text())["rows"])
        b = correct(json.loads((RES / f"qa-{final}.json").read_text())["rows"])
        ks = sorted(k for k in a if k in b and k[1] == "answerable")
        print(f"{base} -> {final} {paired_bootstrap_diff([a[k] for k in ks], [b[k] for k in ks], [k[0] for k in ks])}")


if __name__ == "__main__":
    main()
