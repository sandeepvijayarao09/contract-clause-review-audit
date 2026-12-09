import json

import pytest
from fastapi.testclient import TestClient

from clausereview import data
from clausereview.api import create_app
from clausereview.db import AuditEvent, Store
from clausereview.evaluate import evaluate
from clausereview.extract import Finding, ExtractionResult, extract, verify
from clausereview.llm import Cache, LLMError, ScriptedProvider, make_provider, parse_json
from clausereview.qa import ask, bm25
from clausereview.rules import extract_rules
from clausereview.textutil import chunk, locate

CONTRACT = """MASTER SUPPLY AGREEMENT

1. Term. This Agreement starts on the Effective Date and shall automatically renew for successive one-year terms unless either party gives notice.

2. Assignment. Neither party may assign this Agreement without the prior written consent of the other party.

3. Governing Law. This Agreement shall be governed by the laws of the State of Delaware.

4. Limitation of Liability. In no event shall either party's aggregate liability exceed the fees paid in the twelve months before the claim.
"""


def scripted(findings):
    return ScriptedProvider(lambda s, p: json.dumps({"findings": findings}))


# ---------------- text utilities ----------------

def test_chunk_offsets_are_exact():
    cs = chunk(CONTRACT)
    assert len(cs) >= 4
    for c in cs:
        assert CONTRACT[c.start:c.end] == c.text
    assert all(a.end <= b.start for a, b in zip(cs, cs[1:]))


def test_chunk_splits_long_paragraphs():
    text = ("This is a sentence that goes on. " * 120).strip()
    cs = chunk(text, max_chars=500)
    assert all(len(c.text) <= 500 for c in cs)
    assert cs[0].start == 0 and cs[-1].end == len(text)


def test_locate_ignores_case_whitespace_and_quote_style():
    text = "The  Company\nshall \u201cnot\u201d assign this Agreement."
    span = locate('the company shall "not" assign this agreement', text)
    assert span is not None
    assert text[span[0]:span[1]].startswith("The  Company")


def test_locate_supports_ellipsis_in_order_and_rejects_fabrication():
    text = "Neither party may assign this Agreement without the prior written consent of the other party."
    assert locate("Neither party may assign ... prior written consent", text)
    assert locate("prior written consent ... Neither party may assign", text) is None
    assert locate("Either party may freely assign this Agreement", text) is None
    assert locate("short", text) is None  # too short to be a meaningful citation


# ---------------- extraction guardrails ----------------

def test_verified_finding_gets_exact_offsets_and_high_label():
    cs = chunk(CONTRACT)
    p = next(c for c in cs if "Delaware" in c.text)
    res = extract("x", CONTRACT, scripted([{"category": "Governing Law", "paragraph": p.idx,
                                             "quote": "governed by the laws of the State of Delaware",
                                             "confidence": "high"}]))
    assert len(res.findings) == 1
    f = res.findings[0]
    assert CONTRACT[f.start:f.end] == "governed by the laws of the State of Delaware"
    assert f.confidence == "high" and f.anchored == "cited_paragraph"


def test_fabricated_quote_is_dropped_not_shown():
    res = extract("x", CONTRACT, scripted([{"category": "Non-Compete", "paragraph": 1,
                                             "quote": "Supplier shall not compete with Buyer anywhere in the world",
                                             "confidence": "high"}]))
    assert res.findings == []
    assert res.dropped[0].reason == "unverified_quote"


def test_unknown_category_dropped_and_wrong_paragraph_reanchored_to_medium():
    res = extract("x", CONTRACT, scripted([
        {"category": "Force Majeure", "paragraph": 0, "quote": "Governing Law. This Agreement", "confidence": "high"},
        {"category": "Anti-Assignment", "paragraph": 0,
         "quote": "Neither party may assign this Agreement without the prior written consent", "confidence": "high"},
    ]))
    assert [d.reason for d in res.dropped] == ["unknown_category"]
    f = res.findings[0]
    assert f.anchored == "elsewhere" and f.confidence == "medium"
    assert "assign" in CONTRACT[f.start:f.end]


def test_duplicate_findings_are_merged_and_bad_json_is_an_error_not_a_crash():
    dup = {"category": "Renewal Term", "paragraph": 1, "quote": "shall automatically renew for successive one-year terms",
           "confidence": "medium"}
    assert len(extract("x", CONTRACT, scripted([dup, dup])).findings) == 1
    bad = extract("x", CONTRACT, ScriptedProvider(lambda s, p: "sorry, I can't"))
    assert bad.findings == [] and bad.errors


def test_long_contract_is_windowed():
    text = "\n\n".join(f"{i}. Clause number {i} says something about the parties and goods." for i in range(400))
    prompts = []
    prov = ScriptedProvider(lambda s, p: (prompts.append(p), '{"findings": []}')[1])
    res = extract("x", text, prov, window_chars=5000)
    assert res.calls == len(prompts) > 1
    assert all(len(p) < 9000 for p in prompts)


def test_prompt_versions_differ_only_where_intended():
    from clausereview.extract import build_prompt

    cs = chunk(CONTRACT)
    v1, v2 = build_prompt(cs, "t", "extract-v1"), build_prompt(cs, "t", "extract-v2")
    assert "another agreement" in v2 and "another agreement" not in v1
    assert "consequential" in v2 and "consequential" not in v1


def test_parse_json_tolerates_fences():
    assert parse_json('Here:\n```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_json('blah {"a": 2} blah') == {"a": 2}
    with pytest.raises(LLMError):
        parse_json("no json")


# ---------------- cache / replay ----------------

def test_cache_records_then_replays(tmp_path):
    calls = []
    inner = ScriptedProvider(lambda s, p: (calls.append(1), '{"ok": true}')[1], model="m")
    c = Cache(inner, tmp_path)
    assert not c.complete("s", "p").cached
    assert c.complete("s", "p").cached and len(calls) == 1
    replay = Cache(None, tmp_path, model="m")
    assert replay.complete("s", "p").text == '{"ok": true}'
    with pytest.raises(LLMError):
        replay.complete("s", "different prompt")


def test_committed_cache_replays_the_measured_dev_run():
    """The repo ships the recorded model responses, so the headline eval re-runs offline."""
    man = data.load_manifest(split="dev")
    prov = make_provider("replay")
    c = man["contracts"][0]
    res = extract(c["id"], data.load_text(c["id"]), prov, title=c["title"])
    assert res.calls == res.cached_calls == 1 and res.findings


# ---------------- eval ----------------

def test_evaluate_counts_detection_and_grounding():
    gold = {("c", "Governing Law"): [{"start": 10, "end": 50, "text": ""}],
            ("c", "Anti-Assignment"): [{"start": 100, "end": 140, "text": ""}]}
    for cat in ("Cap On Liability", "Uncapped Liability", "Termination For Convenience", "Change Of Control",
                "Non-Compete", "Exclusivity", "Renewal Term", "Audit Rights"):
        gold[("c", cat)] = []
    r = ExtractionResult("c")
    r.findings = [Finding("Governing Law", 20, 30, "", 0, "high", "high", "", "cited_paragraph"),
                  Finding("Anti-Assignment", 300, 320, "", 0, "medium", "medium", "", "cited_paragraph"),
                  Finding("Exclusivity", 0, 5, "", 0, "low", "low", "", "cited_paragraph")]
    rep = evaluate({"c": r}, gold)
    m = rep["micro"]
    assert (m["tp"], m["fp"], m["fn"], m["tn"]) == (2, 1, 0, 7)
    assert m["detected_ungrounded"] == 1
    assert m["grounded_detection"]["precision"] == pytest.approx(1 / 3)
    assert rep["confidence_calibration"]["high"]["precision"] == 1.0
    assert rep["per_category"]["Exclusivity"]["weighted_error_cost"] == 1


def test_rule_baseline_flags_keywords():
    res = extract_rules("x", CONTRACT)
    cats = {f.category for f in res.findings}
    assert {"Governing Law", "Anti-Assignment", "Renewal Term", "Cap On Liability"} <= cats


# ---------------- Q&A refusal ----------------

def test_bm25_ranks_relevant_paragraph_first():
    top = bm25("which state law governs", chunk(CONTRACT), k=2)
    assert "Delaware" in top[0].text


def test_answer_requires_verified_citation():
    good = ScriptedProvider(lambda s, p: json.dumps({"supported": True, "answer": "Delaware law",
                            "citations": [{"paragraph": [c.idx for c in chunk(CONTRACT) if "Delaware" in c.text][0],
                                           "quote": "governed by the laws of the State of Delaware"}]}))
    a = ask("Which law governs?", CONTRACT, good)
    assert a.status == "answered" and CONTRACT[a.citations[0].start:a.citations[0].end].endswith("Delaware")

    invented = ScriptedProvider(lambda s, p: json.dumps({"supported": True, "answer": "New York law",
                                "citations": [{"paragraph": 0, "quote": "governed by the laws of New York State"}]}))
    a = ask("Which law governs?", CONTRACT, invented)
    assert a.status == "not_supported" and a.dropped_citations == 1 and not a.citations

    refuse = ScriptedProvider(lambda s, p: '{"supported": false, "answer": "Not addressed.", "citations": []}')
    assert ask("What is the CEO's salary?", CONTRACT, refuse).status == "not_supported"


# ---------------- audit log + store + API ----------------

@pytest.fixture
def store(tmp_path):
    return Store(f"sqlite:///{tmp_path / 't.db'}")


def _load(store):
    man = {"source": "test", "contracts": [{"id": "c1", "title": "Supply", "chars": len(CONTRACT), "sha256": "x"}]}
    p = [c.idx for c in chunk(CONTRACT) if "Delaware" in c.text][0]
    res = extract("c1", CONTRACT, scripted([
        {"category": "Governing Law", "paragraph": p, "quote": "governed by the laws of the State of Delaware",
         "confidence": "high"},
        {"category": "Non-Compete", "paragraph": 1, "quote": "invented non-compete text that is not there",
         "confidence": "high"}]))
    return store.load(man, lambda cid: CONTRACT, {"c1": res})


def test_audit_chain_detects_tampering(store):
    from sqlalchemy.orm import Session

    _load(store)
    fid = store.contract("c1")["findings"][0]["id"]
    store.decide(fid, "accepted", "alice", "checked")
    ok, n, _ = store.verify_chain()
    actions = [e["action"] for e in store.audit_events()]
    assert ok and n == 4
    assert actions == ["contract_ingested", "finding_created", "finding_dropped_by_guardrail", "finding_accepted"]
    with Session(store.engine) as s:
        ev = s.get(AuditEvent, 2)
        ev.payload = {**ev.payload, "confidence": "low"}
        s.commit()
    ok, _, bad = store.verify_chain()
    assert not ok and bad == 2


def test_audit_chain_detects_deletion(store):
    from sqlalchemy.orm import Session

    _load(store)
    with Session(store.engine) as s:
        s.delete(s.get(AuditEvent, 2))
        s.commit()
    assert store.verify_chain()[0] is False


def test_api_review_flow_and_exports(tmp_path):
    p = [c.idx for c in chunk(CONTRACT) if "Delaware" in c.text][0]
    qa = ScriptedProvider(lambda s, prompt: json.dumps({"supported": True, "answer": "Delaware",
                          "citations": [{"paragraph": p, "quote": "laws of the State of Delaware"}]}))
    app = create_app(f"sqlite:///{tmp_path / 'a.db'}", provider=qa)
    _load(app.state.store)
    c = TestClient(app)
    assert c.get("/api/health").json()["audit_chain_ok"]
    assert c.get("/api/contracts").json()[0]["pending"] == 1
    f = c.get("/api/contracts/c1").json()["findings"][0]
    assert c.post(f"/api/findings/{f['id']}/decision", json={"decision": "maybe", "reviewer": "a"}).status_code == 422
    r = c.post(f"/api/findings/{f['id']}/decision", json={"decision": "rejected", "reviewer": "bob", "note": "dup"})
    assert r.json()["status"] == "rejected"
    a = c.post("/api/contracts/c1/ask", json={"question": "Which law governs?", "reviewer": "bob"}).json()
    assert a["status"] == "answered"
    assert c.get("/api/contracts/nope").status_code == 404
    csv_text = c.get("/api/export/findings.csv?reviewer=bob").text
    assert "rejected,bob,dup" in csv_text
    lines = c.get("/api/export/audit.jsonl").text.strip().splitlines()
    assert [json.loads(x)["action"] for x in lines][-3:] == ["question_answered", "findings_exported",
                                                              "audit_exported"]
    assert c.get("/api/audit/verify").json()["ok"]
