"""Question answering over one contract, with refusal when the contract does not support an answer.

Guardrails (in order):
  0. optional retrieval-support gate: refuse without a model call when nothing in the contract is close
  1. retrieval: BM25, dense or hybrid over clause chunks (retrieve.py); the model only sees the top-k
  2. the model must either answer with verbatim citations or set "supported": false
  3. every citation is verified against the source text; unverified citations are removed
  4. an answer with zero verified citations is converted into a refusal ("not_supported")
So the tool never shows an answer it cannot point to in the contract.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import asdict, dataclass, field

from .llm import LLMError, Provider, parse_json
from .textutil import Chunk, chunk, locate

PROMPT_VERSION = "qa-v1"

SYSTEM = (
    "You answer questions about a single contract for a lawyer. Use ONLY the numbered paragraphs provided. "
    "If they do not contain the answer, say so: set supported to false. Never use outside knowledge. "
    "Reply with a single JSON object and nothing else."
)

_TOK = re.compile(r"[a-z0-9]+")
_STOP = set("the a an of to and or in on for by is are be this that with any as at it its does do what which "
            "who whom contract agreement party parties shall may there".split())


def _stem(t: str) -> str:
    """Tiny suffix stripper so 'governs' / 'governed' / 'governing' and 'law' / 'laws' meet."""
    for suf in ("ing", "ed", "es", "s"):
        if len(t) > len(suf) + 3 and t.endswith(suf):
            return t[: -len(suf)]
    return t


def _toks(s: str, stem: bool = True) -> list[str]:
    toks = [t for t in _TOK.findall(s.lower()) if t not in _STOP]
    return [_stem(t) for t in toks] if stem else toks


def bm25(query: str, paragraphs: list[Chunk], k: int = 6, k1: float = 1.5, b: float = 0.75,
         stem: bool = True) -> list[Chunk]:
    sc = bm25_scores(query, paragraphs, k1, b, stem)
    ranked = sorted(zip(sc, [c.idx for c in paragraphs], paragraphs), key=lambda t: (-t[0], t[1]))
    return [c for s, _, c in ranked[:k] if s > 0]


def bm25_scores(query: str, paragraphs: list[Chunk], k1: float = 1.5, b: float = 0.75,
                stem: bool = True) -> list[float]:
    """BM25 score of every chunk (same order as paragraphs)."""
    docs = [_toks(c.text, stem) for c in paragraphs]
    n = len(docs)
    avg = sum(map(len, docs)) / max(n, 1)
    df = Counter(t for d in docs for t in set(d))
    q = _toks(query, stem)
    scores = []
    for d in docs:
        tf = Counter(d)
        s = 0.0
        for t in q:
            if t in tf:
                idf = math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5))
                s += idf * tf[t] * (k1 + 1) / (tf[t] + k1 * (1 - b + b * len(d) / avg))
        scores.append(s)
    return scores


@dataclass
class Citation:
    paragraph: int
    start: int
    end: int
    quote: str


@dataclass
class Answer:
    question: str
    status: str  # "answered" | "not_supported" | "error"
    answer: str
    citations: list[Citation] = field(default_factory=list)
    dropped_citations: int = 0
    retrieved: list[int] = field(default_factory=list)
    cost_usd: float = 0.0
    retriever: str = "bm25"
    sources: list[dict] = field(default_factory=list)  # retrieved chunks with offsets + scores (audit log)
    gated: bool = False  # refused by the retrieval-support gate before any model call
    support: dict = field(default_factory=dict)  # best dense cosine / BM25 score seen by retrieval

    def to_dict(self) -> dict:
        return asdict(self)


def build_prompt(question: str, ctx: list[Chunk]) -> str:
    body = "\n\n".join(f"[P{c.idx}] {c.text}" for c in ctx) or "(no relevant paragraphs found)"
    return (
        f"PARAGRAPHS:\n{body}\n\nQUESTION: {question}\n\n"
        'Reply as JSON: {"supported": true|false, "answer": "short answer", '
        '"citations": [{"paragraph": 0, "quote": "verbatim span from that paragraph"}]}\n'
        "If the paragraphs do not answer the question, reply "
        '{"supported": false, "answer": "The contract excerpts provided do not address this.", "citations": []}'
    )


REWRITE_SYSTEM = (
    "You help search a commercial contract. Given a question from a business user, write the one or two "
    "sentences of contract language that would answer it, in the formal wording contracts typically use "
    "(e.g. 'governed by the laws of', 'may not assign', 'terminate for convenience upon notice'). Output only "
    "that clause text, no preamble."
)


def rewrite_query(question: str, provider: Provider) -> tuple[str, float]:
    """Query expansion: append a model-written hypothetical clause in contract vocabulary to the question.
    It is used only to retrieve; the answer step still sees the original question and the real contract text."""
    comp = provider.complete(REWRITE_SYSTEM, f"QUESTION: {question}")
    return f"{question} {comp.text.strip()[:600]}", comp.cost_usd


@dataclass(frozen=True)
class Gate:
    """Refuse before calling the model when retrieval finds no support: best cosine similarity below
    dense_min AND best BM25 score below bm25_min. Thresholds are picked on the dev split (qa_eval.tune_gate)."""

    dense_min: float
    bm25_min: float


def ask(question: str, text: str, provider: Provider, k: int = 6, stem: bool = True, retriever: str = "bm25",
        contract_id: str = "adhoc", embedder=None, gate: Gate | None = None, rewrite: bool = False) -> Answer:
    paragraphs = chunk(text)
    query, rw_cost = question, 0.0
    if rewrite:
        try:
            query, rw_cost = rewrite_query(question, provider)
        except LLMError:
            query = question  # retrieval falls back to the raw question
    if retriever == "bm25" and gate is None:
        ctx = bm25(query, paragraphs, k=k, stem=stem)
        sources = [{"chunk": c.idx, "start": c.start, "end": c.end} for c in ctx]
        top_d = top_b = None
    else:
        from .retrieve import retrieve

        r = retrieve(query, paragraphs, retriever, k, contract_id=contract_id, embedder=embedder, stem=stem)
        ctx, sources, top_d, top_b = r.chunks, r.sources(), r.dense_top, r.bm25_top
    ans = Answer(question, "error", "", retrieved=[c.idx for c in ctx], retriever=retriever, sources=sources)
    ans.cost_usd = rw_cost
    if top_d is not None:
        ans.support = {"dense_top": round(float(top_d), 4), "bm25_top": round(float(top_b), 3)}
    if gate is not None and top_d is not None and top_b is not None and top_d < gate.dense_min \
            and top_b < gate.bm25_min:
        ans.status, ans.gated = "not_supported", True
        ans.answer = "Not supported by the contract: no passage is close enough to this question to answer it."
        return ans
    try:
        comp = provider.complete(SYSTEM, build_prompt(question, ctx))
        ans.cost_usd += comp.cost_usd
        d = parse_json(comp.text)
    except (LLMError, ValueError) as e:
        ans.answer = f"model error: {e}"
        return ans
    by_idx = {c.idx: c for c in ctx}
    for raw in d.get("citations") or []:
        try:
            p = int(str(raw.get("paragraph")).lstrip("Pp"))
        except (ValueError, AttributeError):
            ans.dropped_citations += 1
            continue
        c = by_idx.get(p)
        span = locate(str(raw.get("quote", "")), text, c.start, c.end) if c else None
        if span is None:
            ans.dropped_citations += 1
            continue
        ans.citations.append(Citation(p, span[0], span[1], text[span[0]:span[1]]))
    if d.get("supported") and ans.citations:
        ans.status, ans.answer = "answered", str(d.get("answer", ""))[:1000]
    else:
        ans.status = "not_supported"
        ans.answer = ("Not supported by the contract: no verifiable passage answers this question."
                      if d.get("supported") else str(d.get("answer") or "The contract does not address this."))
    return ans
