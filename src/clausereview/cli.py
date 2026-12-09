"""Command line: build data, run extraction + eval, Q&A eval, load the DB, serve the UI, export/verify audit."""

from __future__ import annotations

import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import data
from .extract import ExtractionResult, Finding, extract
from .rules import extract_rules

RUNS = Path(__file__).resolve().parents[2] / "results"


def _run_extract(provider_name: str, model: str | None, ids: list[str] | None, workers: int,
                 split: str = "dev", version: str = "extract-v1") -> dict:
    from .llm import make_provider

    man = data.load_manifest(split=split)
    rows = [c for c in man["contracts"] if not ids or c["id"] in ids]
    if provider_name == "rules":
        return {c["id"]: extract_rules(c["id"], data.load_text(c["id"])) for c in rows}
    prov = make_provider(provider_name, model)

    def one(c):
        return c["id"], extract(c["id"], data.load_text(c["id"]), prov, title=c["title"], version=version)

    out = {}
    with ThreadPoolExecutor(workers) as ex:
        for cid, res in ex.map(one, rows):
            out[cid] = res
            print(f"  {cid}: {len(res.findings)} findings, {len(res.dropped)} dropped, "
                  f"{res.calls} calls (cached {res.cached_calls}), ${res.cost_usd:.4f}"
                  + (f" ERR {res.errors}" if res.errors else ""), file=sys.stderr)
    return dict(sorted(out.items()))


def load_results(path: Path) -> dict[str, ExtractionResult]:
    raw = json.loads(Path(path).read_text())
    out = {}
    for cid, r in raw.items():
        res = ExtractionResult(cid, model=r["model"], calls=r["calls"], cost_usd=r["cost_usd"],
                               cached_calls=r["cached_calls"], errors=r["errors"])
        res.findings = [Finding(**f) for f in r["findings"]]
        from .extract import Dropped
        res.dropped = [Dropped(**d) for d in r["dropped"]]
        out[cid] = res
    return out


def cmd_eval(a) -> None:
    from .evaluate import evaluate

    t0 = time.time()
    results = _run_extract(a.provider, a.model, a.ids, a.workers, a.split, a.prompt)
    wall = time.time() - t0
    rep = evaluate(results, data.load_gold())
    rep["wall_s"] = round(wall, 1)
    rep["provider"], rep["model"] = a.provider, a.model or ("haiku" if a.provider != "rules" else "-")
    rep["split"], rep["prompt_version"] = a.split, a.prompt
    rep["contracts"] = len(results)
    RUNS.mkdir(exist_ok=True)
    name = a.name or a.provider
    (RUNS / f"extract-{name}.json").write_text(json.dumps({k: v.to_dict() for k, v in results.items()}, indent=1))
    (RUNS / f"eval-{name}.json").write_text(json.dumps(rep, indent=1))
    m = rep["micro"]
    fmt = lambda x: "n/a" if x is None else f"{x:.3f}"  # noqa: E731
    print(f"{name}: contracts={len(results)} detection P={fmt(m['detection']['precision'])} "
          f"R={fmt(m['detection']['recall'])} F1={fmt(m['detection']['f1'])} | grounded P="
          f"{fmt(m['grounded_detection']['precision'])} R={fmt(m['grounded_detection']['recall'])} | "
          f"finding precision={fmt(m['finding_precision'])} span recall={fmt(m['span_recall'])} | "
          f"weighted cost={m['weighted_error_cost']} | calls={rep['calls']} ${rep['cost_usd']} {wall:.0f}s")


def cmd_qa_eval(a) -> None:
    from .qa_eval import run

    rep = run(a.provider, a.model, a.workers, a.split, not a.no_stem)
    rep["summary"].update(split=a.split, retrieval="bm25" if a.no_stem else "bm25+stem")
    RUNS.mkdir(exist_ok=True)
    (RUNS / f"qa-{a.name or a.provider}.json").write_text(json.dumps(rep, indent=1))
    print(json.dumps(rep["summary"], indent=1))


def cmd_load(a) -> None:
    from .db import Store

    st = Store(a.db)
    n = st.load(data.load_manifest(), data.load_text, load_results(a.results), actor=a.actor)
    print(f"loaded {n} contracts into {st.url}")


def cmd_serve(a) -> None:
    import uvicorn

    from .api import create_app

    uvicorn.run(create_app(a.db, provider=a.provider), host=a.host, port=a.port)


def cmd_audit(a) -> None:
    from .db import Store

    st = Store(a.db)
    if a.action == "verify":
        ok, n, bad = st.verify_chain()
        print(f"chain {'OK' if ok else 'BROKEN at seq ' + str(bad)}: {n} events")
        sys.exit(0 if ok else 1)
    sys.stdout.write(st.export_jsonl())


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser("clausereview")
    sub = p.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("build-data", help="select dev + holdout contracts and gold labels from CUAD v1")
    b.add_argument("--cuad-dir", required=True, help="directory with CUAD's test.json and CUADv1.json")
    b.add_argument("--n", type=int, default=40)
    b.set_defaults(fn=lambda a: print(json.dumps(data.build(Path(a.cuad_dir), n=a.n, n_holdout=a.n))))

    e = sub.add_parser("eval", help="run extraction over the dataset and score it")
    e.add_argument("--provider", default="replay", choices=["claude", "openai", "replay", "rules"])
    e.add_argument("--model")
    e.add_argument("--ids", nargs="*")
    e.add_argument("--split", default="dev", choices=["dev", "holdout", "all"])
    e.add_argument("--prompt", default="extract-v1", choices=["extract-v1", "extract-v2"])
    e.add_argument("--workers", type=int, default=6)
    e.add_argument("--name")
    e.set_defaults(fn=cmd_eval)

    q = sub.add_parser("qa-eval", help="answerable / unanswerable question eval (refusal guardrail)")
    q.add_argument("--provider", default="replay", choices=["claude", "openai", "replay"])
    q.add_argument("--model")
    q.add_argument("--workers", type=int, default=6)
    q.add_argument("--split", default="dev", choices=["dev", "holdout"])
    q.add_argument("--no-stem", action="store_true", help="retrieval without suffix stemming (qa-v1 behaviour)")
    q.add_argument("--name")
    q.set_defaults(fn=cmd_qa_eval)

    lo = sub.add_parser("load", help="load contracts + extraction results into the review DB")
    lo.add_argument("--db", default="sqlite:///review.db")
    lo.add_argument("--results", default=str(RUNS / "extract-claude.json"))
    lo.add_argument("--actor", default="pipeline")
    lo.set_defaults(fn=cmd_load)

    s = sub.add_parser("serve", help="FastAPI + React review UI")
    s.add_argument("--db", default="sqlite:///review.db")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8791)
    s.add_argument("--provider", default="replay")
    s.set_defaults(fn=cmd_serve)

    au = sub.add_parser("audit", help="verify the hash chain or export the audit log as JSONL")
    au.add_argument("action", choices=["verify", "export"])
    au.add_argument("--db", default="sqlite:///review.db")
    au.set_defaults(fn=cmd_audit)

    a = p.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    main()
