"""Retrieval for contract Q&A: BM25, dense (all-MiniLM-L6-v2) and hybrid (reciprocal-rank fusion).

Chunks are the clause-level pieces from textutil.chunk (split at blank lines and numbered headings like
"12.3" / "(b)" / "TERMINATION:", long clauses cut at sentence ends), each with exact character offsets.

Dense vectors come from ChromaDB's bundled ONNX all-MiniLM-L6-v2 embedding function (CPU, 384 dims). They are
stored, rounded to float16, in data/emb_cache/<namespace>.npz keyed by sha1(text), so evals replay offline and
in CI without the model, and a live run scores exactly the same vectors a replay does. Similarity is exact
cosine over one contract's ~20-120 chunks (numpy); `ChromaIndex` puts the same vectors in a Chroma collection
for corpus-wide search and is checked to rank identically (tests).

Hybrid = reciprocal-rank fusion of the BM25 and dense rankings (score = sum 1 / (60 + rank)), the standard
parameter-free fusion; no weights are tuned.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .data import DATA_DIR
from .qa import bm25_scores
from .textutil import Chunk

EMB_DIR = DATA_DIR / "emb_cache"
RRF_K = 60
MODES = ("bm25", "dense", "hybrid")


class EmbeddingMissing(RuntimeError):
    pass


def _key(text: str) -> str:
    return hashlib.sha1(text.encode()).hexdigest()[:20]


class Embedder:
    """sha1(text) -> float16 vector cache over ChromaDB's default (ONNX MiniLM) embedding function."""

    def __init__(self, cache_dir: Path = EMB_DIR, compute: bool = True):
        self.dir, self.compute = Path(cache_dir), compute
        self._ns: dict[str, dict[str, np.ndarray]] = {}
        self._dirty: set[str] = set()
        self._fn = None

    def _load(self, ns: str) -> dict[str, np.ndarray]:
        if ns not in self._ns:
            f = self.dir / f"{ns}.npz"
            self._ns[ns] = dict(np.load(f)) if f.exists() else {}
        return self._ns[ns]

    def _model(self):
        if self._fn is None:
            try:
                from chromadb.utils.embedding_functions import DefaultEmbeddingFunction  # optional extra "rag"
            except ImportError as e:
                raise EmbeddingMissing("new text to embed but chromadb is not installed: uv sync --extra rag") from e

            self._fn = DefaultEmbeddingFunction()
        return self._fn

    def embed(self, texts: list[str], ns: str) -> np.ndarray:
        store = self._load(ns)
        missing = [t for t in dict.fromkeys(texts) if _key(t) not in store]
        if missing:
            if not self.compute:
                raise EmbeddingMissing(f"{len(missing)} texts not in embedding cache {ns!r} (replay mode)")
            vecs = np.asarray(self._model()(missing), dtype=np.float32)
            vecs /= np.linalg.norm(vecs, axis=1, keepdims=True) + 1e-12
            for t, v in zip(missing, vecs):
                store[_key(t)] = v.astype(np.float16)
            self._dirty.add(ns)
        out = np.stack([store[_key(t)].astype(np.float32) for t in texts]) if texts else np.zeros((0, 384))
        return out / (np.linalg.norm(out, axis=1, keepdims=True) + 1e-12)

    def save(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        for ns in self._dirty:
            np.savez_compressed(self.dir / f"{ns}.npz", **self._ns[ns])
        self._dirty.clear()


@dataclass
class Retrieval:
    mode: str
    chunks: list[Chunk]
    bm25_top: float = 0.0  # best BM25 score in the contract (0 = no query term occurs)
    dense_top: float = 0.0  # best cosine similarity in the contract
    scores: dict[int, float] = field(default_factory=dict)  # chunk idx -> fused/ranking score

    def sources(self) -> list[dict]:
        return [{"chunk": c.idx, "start": c.start, "end": c.end, "score": round(self.scores.get(c.idx, 0.0), 4)}
                for c in self.chunks]


def _rank(scores: np.ndarray | list[float]) -> list[int]:
    """Positions sorted by score desc, ties by position (deterministic)."""
    return sorted(range(len(scores)), key=lambda i: (-float(scores[i]), i))


def retrieve(query: str, chunks: list[Chunk], mode: str = "hybrid", k: int = 6, *, contract_id: str = "adhoc",
             embedder: Embedder | None = None, stem: bool = True, dense_weight: float = 1.0) -> Retrieval:
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}")
    if not chunks:
        return Retrieval(mode, [])
    b = bm25_scores(query, chunks, stem=stem)
    if mode == "bm25":
        order = [i for i in _rank(b) if b[i] > 0][:k]
        dtop = 0.0
        if embedder is not None:  # the support gate needs the dense signal even when ranking by BM25 only
            dtop = float((embedder.embed([c.text for c in chunks], ns=contract_id)
                          @ embedder.embed([query], ns="queries")[0]).max())
        return Retrieval(mode, [chunks[i] for i in order], max(b), dtop, {chunks[i].idx: b[i] for i in order})
    emb = embedder or Embedder()
    cv = emb.embed([c.text for c in chunks], ns=contract_id)
    qv = emb.embed([query], ns="queries")[0]
    d = cv @ qv
    if mode == "dense":
        order = _rank(d)[:k]
        return Retrieval(mode, [chunks[i] for i in order], max(b), float(d.max()),
                         {chunks[i].idx: float(d[i]) for i in order})
    fused = np.zeros(len(chunks))
    for r, i in enumerate(_rank(d)):
        fused[i] += dense_weight / (RRF_K + r + 1)
    for r, i in enumerate([i for i in _rank(b) if b[i] > 0]):  # chunks with no query term get no BM25 vote
        fused[i] += 1.0 / (RRF_K + r + 1)
    order = _rank(fused)[:k]
    return Retrieval(mode, [chunks[i] for i in order], max(b), float(d.max()),
                     {chunks[i].idx: float(fused[i]) for i in order})


class ChromaIndex:
    """Corpus-wide vector index in an in-memory Chroma collection, fed the cached vectors."""

    def __init__(self, embedder: Embedder | None = None, name: str = "contracts"):
        import chromadb

        self.emb = embedder or Embedder()
        self.client = chromadb.EphemeralClient()
        self.col = self.client.get_or_create_collection(name, metadata={"hnsw:space": "cosine"})

    def add(self, contract_id: str, chunks: list[Chunk]) -> None:
        vecs = self.emb.embed([c.text for c in chunks], ns=contract_id)
        self.col.add(ids=[f"{contract_id}:{c.idx}" for c in chunks], embeddings=vecs.tolist(),
                     metadatas=[{"contract_id": contract_id, "chunk": c.idx, "start": c.start, "end": c.end}
                                for c in chunks])

    def query(self, question: str, k: int = 6, contract_id: str | None = None) -> list[dict]:
        qv = self.emb.embed([question], ns="queries")[0]
        r = self.col.query(query_embeddings=[qv.tolist()], n_results=k,
                           where={"contract_id": contract_id} if contract_id else None)
        return [{**m, "similarity": 1 - dist} for m, dist in zip(r["metadatas"][0], r["distances"][0])]
