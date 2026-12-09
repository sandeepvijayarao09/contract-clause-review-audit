"""Render eval JSON files as markdown tables (used to write RESULTS.md)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from .taxonomy import BY_NAME, NAMES


def _f(x) -> str:
    return "-" if x is None else f"{x:.2f}"


def per_category(rep: dict) -> str:
    rows = ["| category | gold + | TP | FP | FN | detect P | detect R | finding P | span R | weighted cost |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for c in NAMES:
        m = rep["per_category"][c]
        rows.append(f"| {c} (FN×{BY_NAME[c].fn_cost}) | {m['tp'] + m['fn']} | {m['tp']} | {m['fp']} | {m['fn']} | "
                    f"{_f(m['detection']['precision'])} | {_f(m['detection']['recall'])} | "
                    f"{_f(m['finding_precision'])} | {_f(m['span_recall'])} | {m['weighted_error_cost']} |")
    return "\n".join(rows)


def summary_row(name: str, rep: dict) -> str:
    m = rep["micro"]
    return (f"| {name} | {_f(m['detection']['precision'])} | {_f(m['detection']['recall'])} | "
            f"{_f(m['detection']['f1'])} | {_f(m['finding_precision'])} | {_f(m['span_recall'])} | "
            f"{m['fp']} | {m['fn']} | {m['weighted_error_cost']} | {rep['calls']} | ${rep['cost_usd']} | "
            f"{rep['wall_s']} s |")


def main(paths: list[str]) -> None:
    print("| system | detect P | detect R | detect F1 | finding P | span R | FP | FN | weighted cost | calls | "
          "cost | wall |")
    print("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    reps = {}
    for p in paths:
        rep = json.loads(Path(p).read_text())
        name = Path(p).stem.removeprefix("eval-")
        reps[name] = rep
        print(summary_row(name, rep))
    for name, rep in reps.items():
        print(f"\n### {name}\n")
        print(per_category(rep))
        cc = rep.get("confidence_calibration")
        if cc:
            print("\n| confidence label | findings | correct (overlaps gold) | precision |\n|---|---:|---:|---:|")
            for k in ("high", "medium", "low"):
                if k in cc:
                    print(f"| {k} | {cc[k]['total']} | {cc[k]['correct']} | {cc[k]['precision']:.2f} |")
        print(f"\nguardrails: {rep['guardrails']}")


if __name__ == "__main__":
    main(sys.argv[1:])
