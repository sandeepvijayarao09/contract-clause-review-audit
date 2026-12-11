"""LLM providers behind one interface, with a content-addressed response cache.

- ClaudeCLIProvider: `claude -p` (Claude Code CLI, used for the measured runs in RESULTS.md).
- OpenAIProvider: OpenAI chat completions, if OPENAI_API_KEY is set (implemented, not used for RESULTS.md).
- Every call goes through Cache: responses are stored in data/llm_cache/<sha256>.json keyed by
  (model, system, prompt). `--provider replay` serves only from the cache, so the eval re-runs offline/CI.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from .data import DATA_DIR

CACHE_DIR = DATA_DIR / "llm_cache"
# Point CLAUSEREVIEW_LLM_CACHE at an empty directory to force fresh model calls (live re-run) while still
# recording every response, so the re-run itself can be replayed.
CACHE_ENV = "CLAUSEREVIEW_LLM_CACHE"


def default_cache_dir() -> Path:
    return Path(os.environ[CACHE_ENV]) if os.environ.get(CACHE_ENV) else CACHE_DIR


@dataclass
class Completion:
    text: str
    model: str
    cost_usd: float = 0.0
    cached: bool = False
    latency_s: float = 0.0


class LLMError(RuntimeError):
    pass


class Provider:
    model: str = "?"

    def complete(self, system: str, prompt: str) -> Completion:  # pragma: no cover - interface
        raise NotImplementedError


class ClaudeCLIProvider(Provider):
    def __init__(self, model: str = "haiku", timeout_s: int = 180, retries: int = 2):
        self.model, self.timeout_s, self.retries = model, timeout_s, retries

    def complete(self, system: str, prompt: str) -> Completion:
        cmd = ["claude", "-p", "--model", self.model, "--tools", "", "--system-prompt", system,
               "--setting-sources", "", "--strict-mcp-config", "--no-session-persistence",
               "--output-format", "json", "--max-turns", "1"]
        last = None
        for attempt in range(self.retries + 1):
            t0 = time.time()
            try:
                p = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=self.timeout_s)
                out = json.loads(p.stdout)
                if out.get("is_error"):
                    raise LLMError(str(out.get("result"))[:300])
                return Completion(out["result"], self.model, float(out.get("total_cost_usd") or 0.0),
                                  latency_s=time.time() - t0)
            except (subprocess.TimeoutExpired, json.JSONDecodeError, KeyError, LLMError) as e:
                last = e
                time.sleep(2 * (attempt + 1))
        raise LLMError(f"claude CLI failed after retries: {last!r}")


class OpenAIProvider(Provider):
    def __init__(self, model: str = "gpt-4o-mini"):
        from openai import OpenAI  # optional dependency

        self.model, self.client = model, OpenAI()

    def complete(self, system: str, prompt: str) -> Completion:
        t0 = time.time()
        r = self.client.chat.completions.create(
            model=self.model, temperature=0,
            response_format={"type": "json_object"},
            messages=[{"role": "system", "content": system}, {"role": "user", "content": prompt}])
        return Completion(r.choices[0].message.content or "", self.model, latency_s=time.time() - t0)


class ScriptedProvider(Provider):
    """Test double: returns canned responses chosen by a function of the prompt."""

    def __init__(self, fn, model: str = "scripted"):
        self.fn, self.model = fn, model

    def complete(self, system: str, prompt: str) -> Completion:
        return Completion(self.fn(system, prompt), self.model)


class Cache(Provider):
    def __init__(self, inner: Provider | None, cache_dir: Path | None = None, model: str | None = None):
        cache_dir = cache_dir or default_cache_dir()
        self.inner, self.dir = inner, Path(cache_dir)
        self.model = inner.model if inner else (model or "haiku")

    def key(self, system: str, prompt: str) -> str:
        return hashlib.sha256(json.dumps([self.model, system, prompt]).encode()).hexdigest()

    def complete(self, system: str, prompt: str) -> Completion:
        k = self.key(system, prompt)
        f = self.dir / f"{k[:2]}" / f"{k}.json"
        if f.exists():
            d = json.loads(f.read_text())
            return Completion(d["text"], d["model"], d.get("cost_usd", 0.0), cached=True,
                              latency_s=d.get("latency_s", 0.0))
        if self.inner is None:
            raise LLMError(f"replay mode: no cached response for key {k[:12]}")
        c = self.inner.complete(system, prompt)
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({"model": c.model, "text": c.text, "cost_usd": c.cost_usd,
                                 "latency_s": round(c.latency_s, 2)}))
        return c


def make_provider(name: str, model: str | None = None, cache_dir: Path | None = None) -> Provider:
    cache_dir = cache_dir or default_cache_dir()
    if name == "claude":
        return Cache(ClaudeCLIProvider(model or "haiku"), cache_dir)
    if name == "openai":
        if not os.environ.get("OPENAI_API_KEY"):
            raise LLMError("OPENAI_API_KEY is not set")
        return Cache(OpenAIProvider(model or "gpt-4o-mini"), cache_dir)
    if name == "replay":
        return Cache(None, cache_dir, model=model or "haiku")
    raise ValueError(f"unknown provider {name}")


def parse_json(text: str) -> dict:
    """Parse a JSON object from a model reply, tolerating ```json fences and leading prose."""
    t = text.strip()
    if "```" in t:
        parts = t.split("```")
        for p in parts[1::2]:
            p = p.removeprefix("json").strip()
            try:
                return json.loads(p)
            except json.JSONDecodeError:
                continue
    s, e = t.find("{"), t.rfind("}")
    if s < 0 or e <= s:
        raise LLMError("no JSON object in reply")
    return json.loads(t[s:e + 1])
