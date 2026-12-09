"""Clause extraction: LLM proposes findings, guardrails decide what a reviewer sees.

Pipeline per contract:
  1. chunk the text into numbered paragraphs with exact offsets (textutil.chunk)
  2. pack paragraphs into windows (<= window_chars) and ask the model, per window, for findings as JSON:
     category, paragraph number, a verbatim quote, the model's confidence, a one-line rationale
  3. guardrails on every proposed finding:
       - unknown category              -> dropped (reason "unknown_category")
       - quote not found in the source -> dropped (reason "unverified_quote"); never shown as a citation
       - quote found, but in another paragraph than cited -> kept, re-anchored, confidence capped at medium
  4. confidence label shown to reviewers:
       high   = model said high AND the quote verified inside the paragraph it cited
       medium = model said medium, or the quote was re-anchored
       low    = model said low
Dropped findings are returned too, so the audit log records what the guardrails removed.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field

from .llm import LLMError, Provider, parse_json
from .taxonomy import BY_NAME, CATEGORIES
from .textutil import Chunk, chunk, locate

PROMPT_VERSION = "extract-v1"

SYSTEM = (
    "You are a careful contract review assistant. You flag clauses for a lawyer to review. "
    "You only report clauses that are actually present in the text you are given, and you always quote the "
    "contract verbatim. You reply with a single JSON object and nothing else."
)

# extract-v2 was written after reading the extract-v1 errors on the dev split (docs/error-analysis.md) and is
# scored on the holdout split. It changes two category definitions and adds one rule.
V2_DESCRIPTIONS = {
    "Cap On Liability": ("A cap or limit on liability upon breach: damages limited to an amount (e.g. fees paid), "
                         "a time limit for bringing claims, or an exclusion of a type of damages such as "
                         "consequential, incidental, special or punitive damages or lost profits."),
    "Termination For Convenience": ("A party can terminate the whole contract without cause, solely by giving "
                                    "notice. NOT termination for breach, insolvency or a product's end of life, "
                                    "and NOT simply choosing not to renew at the end of a term."),
}
V2_RULE = ("- Only flag clauses this contract itself creates. Do not flag a sentence that merely refers to, "
           "amends or deletes a clause in another agreement.\n")
PROMPT_VERSIONS = ("extract-v1", "extract-v2")


def _category_block(version: str = PROMPT_VERSION) -> str:
    desc = {c.name: c.description for c in CATEGORIES}
    if version == "extract-v2":
        desc.update(V2_DESCRIPTIONS)
    return "\n".join(f"- {name}: {d}" for name, d in desc.items())


def build_prompt(paragraphs: list[Chunk], title: str = "", version: str = PROMPT_VERSION) -> str:
    body = "\n\n".join(f"[P{c.idx}] {c.text}" for c in paragraphs)
    return (
        f"Contract: {title}\n\n"
        f"Find every clause in the contract excerpt below that belongs to one of these categories:\n"
        f"{_category_block(version)}\n\n"
        "Rules:\n"
        "- Report a finding only if the text clearly contains that kind of clause. If a category is absent, "
        "report nothing for it. Do not guess.\n"
        + (V2_RULE if version == "extract-v2" else "") +
        "- quote: copy the shortest verbatim span (one sentence or clause, under 400 characters) that shows the "
        "clause. Copy it exactly; do not paraphrase, fix typos or join text from different paragraphs.\n"
        "- paragraph: the [P#] number the quote comes from (integer).\n"
        "- confidence: high (unambiguous), medium (likely but wording is indirect), low (borderline).\n"
        "- One clause may belong to several categories; report it once per category.\n\n"
        'Reply as JSON: {"findings": [{"category": "...", "paragraph": 0, "quote": "...", '
        '"confidence": "high|medium|low", "rationale": "one short sentence"}]}\n\n'
        f"CONTRACT EXCERPT:\n{body}"
    )


@dataclass
class Finding:
    category: str
    start: int
    end: int
    quote: str
    paragraph: int
    confidence: str
    model_confidence: str
    rationale: str
    anchored: str  # "cited_paragraph" | "elsewhere"


@dataclass
class Dropped:
    category: str
    quote: str
    paragraph: int | None
    reason: str


@dataclass
class ExtractionResult:
    contract_id: str
    findings: list[Finding] = field(default_factory=list)
    dropped: list[Dropped] = field(default_factory=list)
    calls: int = 0
    cost_usd: float = 0.0
    cached_calls: int = 0
    errors: list[str] = field(default_factory=list)
    model: str = ""
    prompt_version: str = PROMPT_VERSION

    def to_dict(self) -> dict:
        return asdict(self)


def windows(paragraphs: list[Chunk], window_chars: int) -> list[list[Chunk]]:
    out, cur, size = [], [], 0
    for c in paragraphs:
        if cur and size + len(c.text) > window_chars:
            out.append(cur)
            cur, size = [], 0
        cur.append(c)
        size += len(c.text) + 8
    if cur:
        out.append(cur)
    return out


def _label(model_conf: str, anchored: str) -> str:
    if model_conf == "low":
        return "low"
    if model_conf == "high" and anchored == "cited_paragraph":
        return "high"
    return "medium"


def verify(raw: dict, text: str, by_idx: dict[int, Chunk]) -> Finding | Dropped:
    cat = str(raw.get("category", "")).strip()
    quote = str(raw.get("quote", "")).strip()
    try:
        pidx = int(str(raw.get("paragraph", "")).lstrip("Pp"))
    except ValueError:
        pidx = None
    if cat not in BY_NAME:
        return Dropped(cat, quote, pidx, "unknown_category")
    conf = str(raw.get("confidence", "medium")).lower()
    conf = conf if conf in ("high", "medium", "low") else "medium"
    span, anchored = None, "cited_paragraph"
    if pidx is not None and pidx in by_idx:
        c = by_idx[pidx]
        span = locate(quote, text, c.start, c.end)
    if span is None:
        span, anchored = locate(quote, text), "elsewhere"
    if span is None:
        return Dropped(cat, quote, pidx, "unverified_quote")
    if anchored == "elsewhere":
        pidx = next((c.idx for c in by_idx.values() if c.start <= span[0] < c.end), pidx)
    return Finding(cat, span[0], span[1], text[span[0]:span[1]], pidx if pidx is not None else -1,
                   _label(conf, anchored), conf, str(raw.get("rationale", ""))[:300], anchored)


def extract(contract_id: str, text: str, provider: Provider, title: str = "",
            window_chars: int = 48000, version: str = PROMPT_VERSION) -> ExtractionResult:
    paragraphs = chunk(text)
    by_idx = {c.idx: c for c in paragraphs}
    res = ExtractionResult(contract_id, model=provider.model, prompt_version=version)
    seen: set[tuple[str, int, int]] = set()
    for win in windows(paragraphs, window_chars):
        prompt = build_prompt(win, title, version)
        try:
            comp = provider.complete(SYSTEM, prompt)
            res.calls += 1
            res.cost_usd += comp.cost_usd
            res.cached_calls += int(comp.cached)
            items = parse_json(comp.text).get("findings", [])
        except (LLMError, json.JSONDecodeError, AttributeError) as e:
            res.errors.append(f"window P{win[0].idx}-P{win[-1].idx}: {e}")
            continue
        for raw in items if isinstance(items, list) else []:
            if not isinstance(raw, dict):
                continue
            v = verify(raw, text, by_idx)
            if isinstance(v, Dropped):
                res.dropped.append(v)
                continue
            key = (v.category, v.start, v.end)
            if key not in seen:
                seen.add(key)
                res.findings.append(v)
    res.findings.sort(key=lambda f: (f.start, f.category))
    return res
