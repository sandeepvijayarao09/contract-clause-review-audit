"""End-to-end demo, offline: replayed model responses -> eval -> review DB -> live API -> audit verification.

    uv run python scripts/demo.py            # SQLite in a temp dir
    DATABASE_URL=postgresql+psycopg://... uv run python scripts/demo.py
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
BIN = Path(sys.executable).parent / "clausereview"
PORT = int(os.environ.get("DEMO_PORT", "8792"))


def run(*args: str) -> str:
    out = subprocess.run([str(BIN), *args], cwd=ROOT, capture_output=True, text=True, check=True)
    return out.stdout.strip()


def main() -> None:
    t0 = time.time()
    db = os.environ.get("DATABASE_URL") or f"sqlite:///{tempfile.mkdtemp()}/demo.db"
    print("1) eval from the committed model-response cache (no API calls):")
    print("   " + run("eval", "--provider", "replay", "--name", "demo-replay"))
    for f in ("extract-demo-replay.json", "eval-demo-replay.json"):
        (ROOT / "results" / f).unlink()
    print("2) " + run("load", "--db", db, "--results", str(ROOT / "results" / "extract-claude.json")))
    srv = subprocess.Popen([str(BIN), "serve", "--db", db, "--port", str(PORT)], cwd=ROOT,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        c = httpx.Client(base_url=f"http://127.0.0.1:{PORT}", timeout=30)
        for _ in range(50):
            try:
                c.get("/api/health")
                break
            except httpx.TransportError:
                time.sleep(0.2)
        cs = c.get("/api/contracts").json()
        print(f"3) API up: {len(cs)} contracts, {sum(x['findings'] for x in cs)} findings pending review")
        doc = c.get("/api/contracts/c002").json()
        f1, f2 = doc["findings"][0], doc["findings"][1]
        c.post(f"/api/findings/{f1['id']}/decision", json={"decision": "accepted", "reviewer": "demo"})
        c.post(f"/api/findings/{f2['id']}/decision",
               json={"decision": "rejected", "reviewer": "demo", "note": "second quote, same clause"})
        print(f"4) reviewer accepted '{f1['category']}', rejected '{f2['category']}'")
        from clausereview.qa_eval import OFF_TOPIC, build_questions

        qs = [(q["contract_id"], q["question"]) for q in build_questions() if q["contract_id"] == "c002"]
        qs.append(("c001", OFF_TOPIC[0]))  # an off-topic question whose model reply is in the cache
        for cid, question in qs:
            a = c.post(f"/api/contracts/{cid}/ask", json={"question": question, "reviewer": "demo"}).json()
            cite = a["citations"][0]["quote"][:70] if a["citations"] else "-"
            print(f"5) [{cid}] Q: {question}\n   -> {a['status']}: {a['answer'][:90]} | cite: {cite}")
        csv_rows = c.get("/api/export/findings.csv?reviewer=demo").text.count("\n") - 1
        audit = c.get("/api/export/audit.jsonl?reviewer=demo").text.strip().splitlines()
        v = c.get("/api/audit/verify").json()
        print(f"6) exported {csv_rows} findings (CSV) and {len(audit)} audit events (JSONL); "
              f"chain verified={v['ok']} over {v['events']} events")
        last = json.loads(audit[-1])
        print(f"   last event #{last['seq']} {last['action']} hash {last['hash'][:16]}… prev {last['prev_hash'][:16]}…")
    finally:
        srv.terminate()
        srv.wait()
    print(f"demo OK in {time.time() - t0:.1f}s")


if __name__ == "__main__":
    main()
