"""FastAPI app: review API + the built React UI (web/dist) served at /."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .db import Store
from .llm import LLMError, Provider, make_provider
from .qa import ask

WEB_DIST = Path(__file__).resolve().parents[2] / "web" / "dist"


class Decision(BaseModel):
    decision: str = Field(pattern="^(accepted|rejected|pending)$")
    reviewer: str = Field(min_length=1, max_length=64)
    note: str = ""


class Question(BaseModel):
    question: str = Field(min_length=3, max_length=500)
    reviewer: str = "reviewer"


def create_app(db_url: str | None = None, provider: str | Provider = "replay") -> FastAPI:
    store = Store(db_url)
    app = FastAPI(title="Contract Clause Review", version="0.1.0")
    app.state.store = store
    state = {"provider": provider}

    def prov() -> Provider:
        if isinstance(state["provider"], str):
            state["provider"] = make_provider(state["provider"])
        return state["provider"]

    @app.get("/api/health")
    def health():
        ok, n, _ = store.verify_chain()
        return {"ok": True, "audit_chain_ok": ok, "audit_events": n}

    @app.get("/api/contracts")
    def contracts():
        return store.contracts()

    @app.get("/api/contracts/{cid}")
    def contract(cid: str):
        c = store.contract(cid)
        if not c:
            raise HTTPException(404, "no such contract")
        return c

    @app.post("/api/findings/{fid}/decision")
    def decide(fid: int, d: Decision):
        f = store.decide(fid, d.decision, d.reviewer, d.note)
        if not f:
            raise HTTPException(404, "no such finding")
        return f

    @app.post("/api/contracts/{cid}/ask")
    def ask_q(cid: str, q: Question):
        c = store.contract(cid)
        if not c:
            raise HTTPException(404, "no such contract")
        try:
            a = ask(q.question, c["text"], prov())
        except LLMError as e:
            raise HTTPException(503, str(e))
        store.record(q.reviewer, "question_answered" if a.status == "answered" else "question_refused", cid,
                     {"question": q.question, "status": a.status, "answer": a.answer[:500],
                      "citations": [[x.start, x.end] for x in a.citations],
                      "dropped_citations": a.dropped_citations})
        return a.to_dict()

    @app.get("/api/audit")
    def audit(contract_id: str | None = None):
        return store.audit_events(contract_id)

    @app.get("/api/audit/verify")
    def verify():
        ok, n, bad = store.verify_chain()
        return {"ok": ok, "events": n, "first_bad_seq": bad}

    @app.get("/api/export/audit.jsonl")
    def export_audit(contract_id: str | None = None, reviewer: str = "reviewer"):
        store.record(reviewer, "audit_exported", contract_id, {"format": "jsonl"})
        return PlainTextResponse(store.export_jsonl(contract_id), media_type="application/x-ndjson",
                                 headers={"Content-Disposition": "attachment; filename=audit.jsonl"})

    @app.get("/api/export/findings.csv")
    def export_csv(contract_id: str | None = None, reviewer: str = "reviewer"):
        store.record(reviewer, "findings_exported", contract_id, {"format": "csv"})
        return Response(store.export_findings_csv(contract_id), media_type="text/csv",
                        headers={"Content-Disposition": "attachment; filename=findings.csv"})

    if WEB_DIST.exists():
        app.mount("/assets", StaticFiles(directory=WEB_DIST / "assets"), name="assets")

        @app.get("/{path:path}")
        def spa(path: str):
            return FileResponse(WEB_DIST / "index.html")

    return app
