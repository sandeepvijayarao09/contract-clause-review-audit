"""Tests for hybrid retrieval, the support gate, query rewriting, the faithfulness judge and eval statistics."""

import json
import re

import numpy as np
import pytest
from fastapi.testclient import TestClient

from clausereview import data
from clausereview.api import create_app
from clausereview.judge import judge_rows
from clausereview.llm import ScriptedProvider
from clausereview.qa import Gate, ask
from clausereview.qa_eval import PLAIN_QUESTIONS, QUESTIONS, build_questions, summarize, tune_gate
from clausereview.retrieve import Embedder, EmbeddingMissing, retrieve
from clausereview.stats import cluster_bootstrap, paired_bootstrap_diff, wilson
from clausereview.textutil import chunk

from .test_core import CONTRACT

SYN = {"rules": "law", "legal": "law", "system": "law", "state": "law", "country": "law",
       "ceiling": "liability", "owe": "liability", "pay": "liability", "hand": "assign", "pass": "assign"}


def _vec(text: str) -> np.ndarray:
    """Toy semantic embedding: bag of words with a synonym map, hashed into 64 dims."""
    v = np.zeros(64, dtype=np.float32)
    for w in re.findall(r"[a-z]+", text.lower()):
        w = SYN.get(w, w)
        v[sum(map(ord, w)) % 64] += 1
    return v + 1e-3


class FakeEmbedder(Embedder):
    def __init__(self, cache_dir, compute=True):
        super().__init__(cache_dir, compute)
        self.calls = 0

    def _model(self):
        def fn(texts):
            self.calls += 1
            return [_vec(t) for t in texts]
        return fn


@pytest.fixture
def emb(tmp_path):
    return FakeEmbedder(tmp_path / "emb")


def test_dense_and_hybrid_find_plain_language_question_bm25_misses(emb):
    chunks = chunk(CONTRACT)
    q = "Whose legal system applies if this goes wrong?"
    bm = retrieve(q, chunks, "bm25", 1, embedder=emb)
    assert not bm.chunks or "Delaware" not in bm.chunks[0].text  # no shared keyword
    d = retrieve(q, chunks, "dense", 1, embedder=emb)
    assert "Delaware" in d.chunks[0].text
    h = retrieve(q, chunks, "hybrid", 2, embedder=emb)
    assert any("Delaware" in c.text for c in h.chunks)
    assert 0 < d.dense_top <= 1.0 + 1e-6


def test_hybrid_keeps_bm25_hits_for_keyword_questions(emb):
    h = retrieve("Can a party assign this agreement without consent?", chunk(CONTRACT), "hybrid", 1, embedder=emb)
    assert "assign" in h.chunks[0].text.lower()


def test_embedding_cache_round_trip_and_replay_mode(tmp_path):
    e = FakeEmbedder(tmp_path / "emb")
    a = e.embed(["alpha clause", "beta clause"], ns="c1")
    e.save()
    replay = FakeEmbedder(tmp_path / "emb", compute=False)
    b = replay.embed(["alpha clause", "beta clause"], ns="c1")
    assert np.allclose(a, b) and replay.calls == 0  # float16-rounded vectors are what both see
    with pytest.raises(EmbeddingMissing):
        replay.embed(["a text never embedded"], ns="c1")


def test_chroma_index_ranks_like_exact_cosine(emb):
    pytest.importorskip("chromadb")
    from clausereview.retrieve import ChromaIndex

    chunks = chunk(CONTRACT)
    idx = ChromaIndex(emb, name="test-index")
    idx.add("c1", chunks)
    q = "Which state's law governs the agreement?"
    hits = idx.query(q, k=3, contract_id="c1")
    exact = retrieve(q, chunks, "dense", 3, contract_id="c1", embedder=emb)
    assert [h["chunk"] for h in hits] == [c.idx for c in exact.chunks]


def _answer_provider(calls):
    p = [c.idx for c in chunk(CONTRACT) if "Delaware" in c.text][0]

    def fn(system, prompt):
        calls.append(system[:20])
        if system.startswith("You help search"):
            return "This Agreement shall be governed by the laws of the State of"
        return json.dumps({"supported": True, "answer": "Delaware",
                           "citations": [{"paragraph": p, "quote": "governed by the laws of the State of Delaware"}]})
    return ScriptedProvider(fn)


def test_query_rewrite_feeds_retrieval_only(emb):
    calls: list = []
    a = ask("If there's a dispute, whose rules apply?", CONTRACT, _answer_provider(calls), retriever="bm25",
            rewrite=True)
    assert a.status == "answered" and len(calls) == 2
    assert a.question == "If there's a dispute, whose rules apply?"  # answer step keeps the user's question
    assert any("Delaware" in CONTRACT[s["start"]:s["end"]] for s in a.sources)


def test_support_gate_refuses_without_model_call(emb):
    calls: list = []
    gate = Gate(dense_min=0.99, bm25_min=1e9)
    a = ask("What is the signatory's salary?", CONTRACT, _answer_provider(calls), retriever="hybrid",
            embedder=emb, gate=gate)
    assert a.status == "not_supported" and a.gated and calls == []
    assert set(a.support) == {"dense_top", "bm25_top"}
    a = ask("Which state's law governs?", CONTRACT, _answer_provider(calls), retriever="bm25", embedder=emb,
            gate=Gate(0.0, 0.0))
    assert a.status == "answered" and not a.gated and a.support["dense_top"] > 0  # bm25 mode still sees dense


def test_tune_gate_never_gates_dev_answerables():
    rows = [{"kind": "answerable", "support": {"dense_top": 0.5, "bm25_top": 3.0}},
            {"kind": "answerable", "support": {"dense_top": 0.45, "bm25_top": 9.0}},
            {"kind": "off_topic", "support": {"dense_top": 0.2, "bm25_top": 0.0}},
            {"kind": "unanswerable", "support": {"dense_top": 0.3, "bm25_top": 1.0}}]
    g = tune_gate(rows)
    lost = [r for r in rows if r["kind"] == "answerable"
            and r["support"]["dense_top"] < g.dense_min and r["support"]["bm25_top"] < g.bm25_min]
    caught = [r for r in rows if r["kind"] != "answerable"
              and r["support"]["dense_top"] < g.dense_min and r["support"]["bm25_top"] < g.bm25_min]
    assert not lost and len(caught) == 2


def test_plain_and_legal_question_sets_are_paired():
    legal, plain = build_questions("dev", "legal"), build_questions("dev", "plain")
    assert [(q["contract_id"], q["kind"], q["category"]) for q in legal] == \
           [(q["contract_id"], q["kind"], q["category"]) for q in plain]
    assert set(PLAIN_QUESTIONS) == set(QUESTIONS)
    assert sum(q["question"] != p["question"] for q, p in zip(legal, plain)) >= 70


def test_bootstrap_and_wilson_intervals():
    vals = [1.0] * 30 + [0.0] * 10
    lo, hi = cluster_bootstrap(vals, [f"c{i}" for i in range(40)])
    assert lo < 0.75 < hi and 0.55 < lo and hi < 0.9
    lo2, hi2 = cluster_bootstrap(vals, ["a"] * 20 + ["b"] * 20)  # two clusters: much wider
    assert hi2 - lo2 > hi - lo
    assert wilson(0, 10)[0] == 0.0 and wilson(10, 10)[1] == 1.0
    d = paired_bootstrap_diff([0.0] * 20, [1.0] * 10 + [0.0] * 10, [f"c{i}" for i in range(20)])
    assert d["mean_diff"] == 0.5 and d["share_resamples_not_better"] == 0.0


def test_judge_counts_verdicts_and_negative_answer_polarity():
    rows = [{"contract_id": "c1", "kind": "answerable", "status": "answered", "question": "q", "answer": "a",
             "citations": [{"quote": "x"}], "sources": []},
            {"contract_id": "c2", "kind": "unanswerable", "status": "answered", "question": "q", "answer": "no",
             "citations": [{"quote": "y"}], "sources": []},
            {"contract_id": "c3", "kind": "off_topic", "status": "not_supported"}]
    replies = iter(['{"verdict": "supported", "asserts": "affirms"}',
                    '```json\n{"verdict": "partially_supported", "asserts": "denies", "unsupported_claim": "z"}\n```'])
    import clausereview.judge as J

    orig = J.make_provider
    J.make_provider = lambda name, model: ScriptedProvider(lambda s, p: next(replies))
    try:
        out = judge_rows(rows, "replay", "sonnet", workers=1)
    finally:
        J.make_provider = orig
    assert out["judged"] == 2 and out["supported"] == 1 and out["partially_supported"] == 1
    assert out["faithfulness"] == 0.5 and out["unanswerable_answered_asserts"]["denies"] == 1


def test_summary_reports_citation_accuracy_with_ci():
    rows = [{"contract_id": f"c{i}", "kind": "answerable", "status": "answered", "outcome": "correct",
             "retrieval_hit": True, "dropped_citations": 0, "cost_usd": 0.0} for i in range(9)]
    rows.append({"contract_id": "c9", "kind": "answerable", "status": "answered",
                 "outcome": "answered_wrong_citation", "retrieval_hit": False, "dropped_citations": 0,
                 "cost_usd": 0.0})
    s = summarize(rows)
    assert s["citation_accuracy"]["rate"] == 0.9 and s["citation_accuracy"]["ci95"][1] == 1.0


def test_api_logs_sources_and_retriever_for_every_query(tmp_path, emb):
    calls: list = []
    app = create_app(f"sqlite:///{tmp_path / 'r.db'}", provider=_answer_provider(calls), retriever="hybrid",
                     rewrite=True, gate=Gate(0.0, 0.0))
    st = app.state.store
    man = {"source": "t", "contracts": [{"id": "c1", "title": "Supply", "chars": len(CONTRACT), "sha256": "x"}]}
    st.load(man, lambda cid: CONTRACT, {})
    import clausereview.retrieve as R

    orig = R.Embedder
    R.Embedder = lambda *a, **k: emb
    try:
        c = TestClient(app)
        a = c.post("/api/contracts/c1/ask", json={"question": "Whose rules apply?", "reviewer": "ann"}).json()
    finally:
        R.Embedder = orig
    assert a["status"] == "answered" and a["retriever"] == "hybrid"
    ev = [e for e in c.get("/api/audit").json() if e["action"] == "question_answered"][-1]
    assert ev["payload"]["rewrite"] and ev["payload"]["sources"] and ev["payload"]["retriever"] == "hybrid"
    assert c.get("/api/audit/verify").json()["ok"]


def test_committed_embeddings_replay_the_measured_retrieval_eval():
    """CI check: recall@6 recomputed from the committed float16 vectors matches results/retrieval-dev.json."""
    from clausereview.retrieval_eval import run

    path = data.DATA_DIR.parent / "results" / "retrieval-dev.json"
    want = json.loads(path.read_text())["summary"]["all"]
    got = run("dev", Embedder(compute=False))["summary"]["all"]
    for m in ("bm25@6", "dense@6", "hybrid@6"):
        assert got[m]["recall"] == want[m]["recall"]
