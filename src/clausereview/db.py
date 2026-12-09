"""Review store (SQLAlchemy: SQLite by default, PostgreSQL via DATABASE_URL) and a hash-chained audit log.

Audit log: every event (finding created by the pipeline, dropped by a guardrail, accepted/rejected/edited by a
reviewer, question asked/refused, export) is an append-only row. Each row stores
    hash = sha256(prev_hash || canonical_json(seq, ts, actor, action, contract_id, finding_id, payload))
so editing or deleting any earlier row breaks verification of every later row (`clausereview audit verify`).
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import threading
from datetime import datetime, timezone

from sqlalchemy import JSON, ForeignKey, Integer, String, Text, create_engine, func, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

GENESIS = "0" * 64


class Base(DeclarativeBase):
    pass


class Contract(Base):
    __tablename__ = "contracts"
    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    title: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(String(64))
    text: Mapped[str] = mapped_column(Text)


class FindingRow(Base):
    __tablename__ = "findings"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    contract_id: Mapped[str] = mapped_column(ForeignKey("contracts.id"), index=True)
    category: Mapped[str] = mapped_column(String(64))
    start: Mapped[int] = mapped_column(Integer)
    end: Mapped[int] = mapped_column(Integer)
    quote: Mapped[str] = mapped_column(Text)
    paragraph: Mapped[int] = mapped_column(Integer)
    confidence: Mapped[str] = mapped_column(String(8))
    model_confidence: Mapped[str] = mapped_column(String(8))
    rationale: Mapped[str] = mapped_column(Text, default="")
    model: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending|accepted|rejected
    reviewer: Mapped[str | None] = mapped_column(String(64), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)


class AuditEvent(Base):
    __tablename__ = "audit_events"
    seq: Mapped[int] = mapped_column(Integer, primary_key=True)
    ts: Mapped[str] = mapped_column(String(40))
    actor: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(40))
    contract_id: Mapped[str | None] = mapped_column(String(16), nullable=True, index=True)
    finding_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    payload: Mapped[dict] = mapped_column(JSON)
    prev_hash: Mapped[str] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64))


def event_hash(prev: str, seq: int, ts: str, actor: str, action: str, contract_id, finding_id, payload) -> str:
    body = json.dumps([seq, ts, actor, action, contract_id, finding_id, payload], sort_keys=True,
                      separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256((prev + body).encode()).hexdigest()


class Store:
    def __init__(self, url: str | None = None):
        self.url = url or os.environ.get("DATABASE_URL", "sqlite:///review.db")
        kw = {"connect_args": {"check_same_thread": False}} if self.url.startswith("sqlite") else {}
        self.engine = create_engine(self.url, **kw)
        Base.metadata.create_all(self.engine)
        self._lock = threading.Lock()  # serialises appends so seq/prev_hash never fork

    # ---------- audit ----------
    def log(self, s: Session, actor: str, action: str, contract_id=None, finding_id=None,
            payload: dict | None = None) -> AuditEvent:
        last = s.execute(select(AuditEvent).order_by(AuditEvent.seq.desc()).limit(1)).scalar_one_or_none()
        seq = (last.seq + 1) if last else 1
        prev = last.hash if last else GENESIS
        ts = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        payload = payload or {}
        ev = AuditEvent(seq=seq, ts=ts, actor=actor, action=action, contract_id=contract_id,
                        finding_id=finding_id, payload=payload, prev_hash=prev,
                        hash=event_hash(prev, seq, ts, actor, action, contract_id, finding_id, payload))
        s.add(ev)
        s.flush()
        return ev

    def verify_chain(self) -> tuple[bool, int, int | None]:
        prev, n = GENESIS, 0
        with Session(self.engine) as s:
            for ev in s.execute(select(AuditEvent).order_by(AuditEvent.seq)).scalars():
                n += 1
                h = event_hash(prev, ev.seq, ev.ts, ev.actor, ev.action, ev.contract_id, ev.finding_id, ev.payload)
                if ev.prev_hash != prev or ev.hash != h:
                    return False, n, ev.seq
                prev = ev.hash
        return True, n, None

    def audit_events(self, contract_id: str | None = None) -> list[dict]:
        with Session(self.engine) as s:
            q = select(AuditEvent).order_by(AuditEvent.seq)
            if contract_id:
                q = q.where(AuditEvent.contract_id == contract_id)
            return [_ev_dict(e) for e in s.execute(q).scalars()]

    def export_jsonl(self, contract_id: str | None = None) -> str:
        return "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in self.audit_events(contract_id))

    # ---------- data ----------
    def load(self, manifest: dict, load_text, results: dict, actor: str = "pipeline") -> int:
        with self._lock, Session(self.engine) as s:
            n = 0
            for c in manifest["contracts"]:
                if s.get(Contract, c["id"]) or (results and c["id"] not in results):
                    continue
                s.add(Contract(id=c["id"], title=c["title"], source=manifest["source"], sha256=c["sha256"],
                               text=load_text(c["id"])))
                s.flush()
                self.log(s, actor, "contract_ingested", c["id"], payload={"sha256": c["sha256"],
                                                                         "chars": c["chars"]})
                res = results.get(c["id"])
                if res is None:
                    continue
                for f in res.findings:
                    row = FindingRow(contract_id=c["id"], category=f.category, start=f.start, end=f.end,
                                     quote=f.quote, paragraph=f.paragraph, confidence=f.confidence,
                                     model_confidence=f.model_confidence, rationale=f.rationale, model=res.model)
                    s.add(row)
                    s.flush()
                    self.log(s, actor, "finding_created", c["id"], row.id,
                             {"category": f.category, "start": f.start, "end": f.end, "confidence": f.confidence,
                              "model": res.model, "prompt_version": res.prompt_version, "anchored": f.anchored})
                for d in res.dropped:
                    self.log(s, actor, "finding_dropped_by_guardrail", c["id"],
                             payload={"category": d.category, "reason": d.reason, "quote": d.quote[:500]})
                n += 1
            s.commit()
            return n

    def contracts(self) -> list[dict]:
        with Session(self.engine) as s:
            counts = dict(s.execute(select(FindingRow.contract_id, func.count()).group_by(FindingRow.contract_id)).all())
            pending = dict(s.execute(select(FindingRow.contract_id, func.count())
                                     .where(FindingRow.status == "pending").group_by(FindingRow.contract_id)).all())
            return [{"id": c.id, "title": c.title, "chars": len(c.text), "findings": counts.get(c.id, 0),
                     "pending": pending.get(c.id, 0)}
                    for c in s.execute(select(Contract).order_by(Contract.id)).scalars()]

    def contract(self, cid: str) -> dict | None:
        with Session(self.engine) as s:
            c = s.get(Contract, cid)
            if not c:
                return None
            fs = s.execute(select(FindingRow).where(FindingRow.contract_id == cid)
                           .order_by(FindingRow.start)).scalars()
            return {"id": c.id, "title": c.title, "source": c.source, "sha256": c.sha256, "text": c.text,
                    "findings": [_f_dict(f) for f in fs]}

    def decide(self, finding_id: int, decision: str, reviewer: str, note: str = "") -> dict | None:
        if decision not in ("accepted", "rejected", "pending"):
            raise ValueError("decision must be accepted, rejected or pending")
        with self._lock, Session(self.engine) as s:
            f = s.get(FindingRow, finding_id)
            if not f:
                return None
            before = f.status
            f.status, f.reviewer, f.note = decision, reviewer, note or None
            self.log(s, reviewer, f"finding_{decision}", f.contract_id, f.id,
                     {"before": before, "after": decision, "note": note, "category": f.category})
            s.commit()
            return _f_dict(f)

    def record(self, actor: str, action: str, contract_id=None, payload=None) -> dict:
        with self._lock, Session(self.engine) as s:
            ev = self.log(s, actor, action, contract_id, payload=payload)
            s.commit()
            return _ev_dict(ev)

    def export_findings_csv(self, contract_id: str | None = None) -> str:
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["finding_id", "contract_id", "category", "start", "end", "confidence", "status", "reviewer",
                    "note", "model", "quote"])
        with Session(self.engine) as s:
            q = select(FindingRow).order_by(FindingRow.contract_id, FindingRow.start)
            if contract_id:
                q = q.where(FindingRow.contract_id == contract_id)
            for f in s.execute(q).scalars():
                w.writerow([f.id, f.contract_id, f.category, f.start, f.end, f.confidence, f.status,
                            f.reviewer or "", f.note or "", f.model, f.quote])
        return buf.getvalue()


def _f_dict(f: FindingRow) -> dict:
    return {k: getattr(f, k) for k in ("id", "contract_id", "category", "start", "end", "quote", "paragraph",
                                       "confidence", "model_confidence", "rationale", "model", "status",
                                       "reviewer", "note")}


def _ev_dict(e: AuditEvent) -> dict:
    return {k: getattr(e, k) for k in ("seq", "ts", "actor", "action", "contract_id", "finding_id", "payload",
                                       "prev_hash", "hash")}
