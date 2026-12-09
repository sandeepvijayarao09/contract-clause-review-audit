"""Build the local dataset from CUAD v1 (Atticus Project, CC BY 4.0).

CUAD's labels were written by law students and reviewed by lawyers; this repo uses them as gold labels for
the ten categories in taxonomy.py. The builder of this repo did not re-label the contracts; see the README's
"simulated vs real" section.

Two splits:
  dev      c001-c040, from CUAD's test.json. Used for error analysis and prompt iteration.
  holdout  h001-h040, from CUADv1.json minus every test.json title. Only used to score prompt versions
           that were designed on dev, so prompt changes are not graded on the data that motivated them.

    clausereview build-data --cuad-dir /path/to/cuad   # dir containing test.json and CUADv1.json
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .taxonomy import NAMES

DATA_DIR = Path(__file__).resolve().parents[2] / "data"
SOURCE = "CUAD v1, The Atticus Project, https://www.atticusprojectai.org/cuad (CC BY 4.0)"


def _category_of(qa_id: str) -> str:
    return qa_id.split("__")[-1]


def _select(docs: list[dict], n: int, min_chars: int, max_chars: int, exclude: set[str]) -> list[dict]:
    pool = [(hashlib.sha1(d["title"].encode()).hexdigest(), d) for d in docs
            if d["title"] not in exclude and min_chars <= len(d["paragraphs"][0]["context"]) <= max_chars]
    pool.sort(key=lambda t: t[0])
    return [d for _, d in pool[:n]]


def _write(docs: list[dict], prefix: str, split: str, out: Path) -> tuple[list[dict], list[dict]]:
    gold_rows, manifest = [], []
    for i, doc in enumerate(docs, 1):
        cid = f"{prefix}{i:03d}"
        para = doc["paragraphs"][0]
        text = para["context"]
        (out / "contracts" / f"{cid}.txt").write_text(text)
        by_cat: dict[str, list[dict]] = {c: [] for c in NAMES}
        for qa in para["qas"]:
            cat = _category_of(qa["id"])
            if cat not in by_cat:
                continue
            for a in qa["answers"]:
                s = a["answer_start"]
                e = s + len(a["text"])
                assert text[s:e] == a["text"], (cid, cat)
                by_cat[cat].append({"start": s, "end": e, "text": a["text"]})
        for cat in NAMES:
            spans = sorted({(sp["start"], sp["end"]): sp for sp in by_cat[cat]}.values(), key=lambda x: x["start"])
            gold_rows.append({"contract_id": cid, "category": cat, "spans": spans})
        manifest.append({"id": cid, "split": split, "title": doc["title"], "chars": len(text),
                         "sha256": hashlib.sha256(text.encode()).hexdigest()})
    return gold_rows, manifest


def build(cuad_dir: Path, out: Path = DATA_DIR, n: int = 40, n_holdout: int = 40, min_chars: int = 3000,
          max_chars: int = 45000) -> dict:
    cuad_dir = Path(cuad_dir)
    test = json.loads((cuad_dir / "test.json").read_text())["data"]
    full = json.loads((cuad_dir / "CUADv1.json").read_text())["data"]
    test_titles = {d["title"] for d in test}
    dev = _select(test, n, min_chars, max_chars, set())
    holdout = _select(full, n_holdout, min_chars, max_chars, test_titles)
    (out / "contracts").mkdir(parents=True, exist_ok=True)
    g1, m1 = _write(dev, "c", "dev", out)
    g2, m2 = _write(holdout, "h", "holdout", out)
    gold_rows, manifest = g1 + g2, m1 + m2
    with open(out / "gold.jsonl", "w") as f:
        for r in gold_rows:
            f.write(json.dumps(r) + "\n")
    (out / "manifest.json").write_text(json.dumps({
        "source": SOURCE,
        "selection": (f"dev: CUAD test.json, sha1(title) order, {min_chars}-{max_chars} chars, first {n}; "
                      f"holdout: CUADv1.json minus test.json titles, same rule, first {n_holdout}"),
        "contracts": manifest,
    }, indent=1))
    stats = {}
    for split, rows in (("dev", g1), ("holdout", g2)):
        stats[split] = {"contracts": len(rows) // len(NAMES), "positive_pairs": sum(1 for r in rows if r["spans"]),
                        "gold_spans": sum(len(r["spans"]) for r in rows)}
    return stats


def load_manifest(data_dir: Path = DATA_DIR, split: str = "all") -> dict:
    man = json.loads((data_dir / "manifest.json").read_text())
    if split != "all":
        man = {**man, "contracts": [c for c in man["contracts"] if c.get("split", "dev") == split]}
    return man


def load_text(cid: str, data_dir: Path = DATA_DIR) -> str:
    return (data_dir / "contracts" / f"{cid}.txt").read_text()


def load_gold(data_dir: Path = DATA_DIR) -> dict[tuple[str, str], list[dict]]:
    gold = {}
    for line in (data_dir / "gold.jsonl").read_text().splitlines():
        r = json.loads(line)
        gold[(r["contract_id"], r["category"])] = r["spans"]
    return gold
