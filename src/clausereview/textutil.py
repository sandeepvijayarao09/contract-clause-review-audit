"""Paragraph chunking with exact character offsets, and quote verification against the source text."""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Chunk:
    idx: int
    start: int
    end: int
    text: str


_BREAK = re.compile(r"\n\s*\n|\n(?=\s*(?:\d+(?:\.\d+)*\.?|\([a-z0-9]+\)|[A-Z][A-Z ]{3,}:?)\s)")


def chunk(text: str, max_chars: int = 1200, min_chars: int = 80) -> list[Chunk]:
    """Split on blank lines / numbered headings; merge tiny pieces; split long ones at sentence ends."""
    spans, pos = [], 0
    for m in _BREAK.finditer(text):
        spans.append((pos, m.start()))
        pos = m.end()
    spans.append((pos, len(text)))

    merged: list[list[int]] = []
    for s, e in spans:
        while s < e and text[s].isspace():
            s += 1
        while e > s and text[e - 1].isspace():
            e -= 1
        if s >= e:
            continue
        if merged and (merged[-1][1] - merged[-1][0] < min_chars) and (e - merged[-1][0] <= max_chars):
            merged[-1][1] = e
        else:
            merged.append([s, e])

    out: list[tuple[int, int]] = []
    for s, e in merged:
        while e - s > max_chars:
            window = text[s:s + max_chars]
            cut = max(window.rfind(". "), window.rfind("; "), window.rfind("\n"))
            cut = cut + 1 if cut > max_chars // 3 else max_chars
            out.append((s, s + cut))
            s += cut
            while s < e and text[s].isspace():
                s += 1
        if s < e:
            out.append((s, e))
    return [Chunk(i, s, e, text[s:e]) for i, (s, e) in enumerate(out)]


_QUOTES = str.maketrans({"\u201c": '"', "\u201d": '"', "\u2018": "'", "\u2019": "'", "\u2013": "-", "\u2014": "-",
                         "\u00a0": " "})


def _normalize(text: str) -> tuple[str, list[int]]:
    """Lowercase, unify quotes, collapse whitespace; return the normalized string and a map to source offsets."""
    out, idx, prev_space = [], [], False
    for i, ch in enumerate(text.translate(_QUOTES)):
        if ch.isspace():
            if prev_space:
                continue
            prev_space = True
            out.append(" ")
        else:
            prev_space = False
            out.append(ch.lower())
        idx.append(i)
    return "".join(out), idx


def locate(quote: str, text: str, start: int = 0, end: int | None = None) -> tuple[int, int] | None:
    """Find quote in text[start:end] ignoring case/whitespace/quote style. Returns absolute (start, end) or None."""
    end = len(text) if end is None else end
    q, _ = _normalize(quote.strip().strip('"').strip())
    q = q.strip().rstrip(".").strip()
    q = q.replace("...", "\u2026")
    if len(q) < 12:
        return None
    hay, idx = _normalize(text[start:end])
    parts = [p.strip() for p in q.split("\u2026") if p.strip()]  # allow "a ... b" elisions, in order
    pos, first, last = 0, None, None
    for p in parts:
        k = hay.find(p, pos)
        if k < 0:
            return None
        if first is None:
            first = k
        last = k + len(p)
        pos = last
    if first is None or last is None:
        return None
    return start + idx[first], start + idx[last - 1] + 1
