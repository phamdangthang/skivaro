"""Bundled list-price table (USD per 1M tokens) used ONLY when a log carries no cost.

Values are public list prices as last checked on ``AS_OF``; they drift, so every figure derived from this
table is an *estimate* (Metric status ``estimated``), never a bill. Override or extend with a JSON file
``{model: {input, output, cache_read, cache_write}}`` (``skivaro --pricing``); keys match exact model ids.
Reasoning tokens are assumed to be included in ``output`` (true for Anthropic, OpenAI, Google).
Sources (Anthropic and OpenAI re-checked on AS_OF): https://platform.claude.com/docs/en/about-claude/pricing,
https://developers.openai.com/api/docs/pricing (standard tier, short context). Retired Claude 3.x, Google and
DeepSeek values date from 2025-10 and were not re-checked: override them with ``--pricing`` if you rely on them.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from agent_eval.schema import ModelCall

AS_OF = "2026-12-04"
SOURCE = f"pricing table {AS_OF}"
_FIELDS = ("input", "output", "cache_read", "cache_write")


def _p(i, o, cr=None, cw=None):
    # No separate cache-write price (OpenAI/Google/DeepSeek): cache writes billed as plain input.
    return {"input": i, "output": o, "cache_read": i if cr is None else cr, "cache_write": i if cw is None else cw}


TABLE: dict[str, dict[str, float]] = {
    # Anthropic: (input, output, cache hit, 5-minute cache write)
    "claude-fable-5-2": _p(8, 40, 0.2, 10),
    "claude-mythos-5-2": _p(8, 40, 0.2, 10),
    "claude-fable-5-1": _p(10, 50, 0.25, 12.5),
    "claude-mythos-5-1": _p(10, 50, 0.25, 12.5),
    "claude-fable-5": _p(10, 50, 1, 12.5),
    "claude-mythos-5": _p(10, 50, 1, 12.5),
    "claude-opus-5-5": _p(4, 20, 0.2, 5),
    "claude-opus-5": _p(5, 25, 0.5, 6.25),
    "claude-opus-4-8": _p(5, 25, 0.5, 6.25),
    "claude-opus-4-7": _p(5, 25, 0.5, 6.25),
    "claude-opus-4-6": _p(5, 25, 0.5, 6.25),
    "claude-opus-4-5": _p(5, 25, 0.5, 6.25),
    "claude-opus-4-1": _p(15, 75, 1.5, 18.75),
    "claude-opus-4": _p(15, 75, 1.5, 18.75),
    "claude-sonnet-5-5": _p(2, 10, 0.1, 2.5),
    "claude-sonnet-5": _p(2, 10, 0.2, 2.5),
    "claude-sonnet-4-6": _p(3, 15, 0.3, 3.75),
    "claude-sonnet-4-5": _p(3, 15, 0.3, 3.75),
    "claude-sonnet-4": _p(3, 15, 0.3, 3.75),
    "claude-haiku-5-5": _p(0.1, 0.5, 0.01, 0.125),  # prompts <= 100k tokens; longer prompts cost 5x
    "claude-haiku-4-5": _p(1, 5, 0.1, 1.25),
    "claude-3-7-sonnet": _p(3, 15, 0.3, 3.75),
    "claude-3-5-sonnet": _p(3, 15, 0.3, 3.75),
    "claude-3-5-haiku": _p(0.8, 4, 0.08, 1.0),
    # OpenAI: (input, output, cached input, 30-minute cache write where listed), short context
    "gpt-6.2-astra": _p(8, 40, 0.4, 10),
    "gpt-6.2-sol": _p(2, 10, 0.1, 2.5),
    "gpt-6-astra": _p(10, 50, 1, 12.5),
    "gpt-6.1-sol": _p(2, 10, 0.1, 2.5),
    "gpt-6.1-terra": _p(1, 5, 0.05, 1.25),
    "gpt-6-luna": _p(0.1, 0.5, 0.01, 0.125),
    "gpt-6-sol": _p(2, 10, 0.2, 2.5),
    "gpt-5.6-sol": _p(5, 30, 0.5, 6.25),
    "gpt-5.6-terra": _p(2, 12, 0.2, 2.5),
    "gpt-5.6-luna": _p(0.2, 1.2, 0.02, 0.25),
    "gpt-5.5": _p(5, 30, 0.5),
    "gpt-5.4-mini": _p(0.75, 4.5, 0.075),
    "gpt-5.4-nano": _p(0.2, 1.25, 0.02),
    "gpt-5.4": _p(2.5, 15, 0.25),
    "gpt-5.2": _p(1.75, 14, 0.175),
    "gpt-5.1": _p(1.25, 10, 0.125),
    "gpt-5-nano": _p(0.05, 0.4, 0.005),
    "gpt-5-mini": _p(0.25, 2, 0.025),
    "gpt-5-codex": _p(1.25, 10, 0.125),
    "gpt-5": _p(1.25, 10, 0.125),
    "gpt-4.1-mini": _p(0.4, 1.6, 0.1),
    "gpt-4.1": _p(2, 8, 0.5),
    "gpt-4o-mini": _p(0.15, 0.6, 0.075),
    "gpt-4o": _p(2.5, 10, 1.25),
    "o3": _p(2, 8, 0.5),
    # Google (prompts <= 200k tokens) and DeepSeek
    "gemini-2.5-pro": _p(1.25, 10, 0.125),
    "gemini-2.5-flash-lite": _p(0.1, 0.4, 0.01),
    "gemini-2.5-flash": _p(0.3, 2.5, 0.03),
    "deepseek-chat": _p(0.28, 0.42, 0.028),
    "deepseek-reasoner": _p(0.28, 0.42, 0.028),
}

_DATE_RE = re.compile(r"[-@](?:20)?\d{6,8}$|-20\d\d-\d\d-\d\d$|-latest$|-preview.*$")


def normalize(model: str | None) -> str:
    """Lower-case; strip ``provider/`` prefix, ``:effort`` / ``[1m]`` suffixes and date suffix; dots in Claude
    versions become dashes."""
    m = (model or "").strip().lower().rsplit("/", 1)[-1]
    m = re.split(r"[:\[]", m, maxsplit=1)[0]
    m = _DATE_RE.sub("", m)
    return re.sub(r"(?<=\d)\.(?=\d)", "-", m) if m.startswith("claude") else m


def load(path: str | None) -> dict:
    """Bundled table merged with a user JSON override (override wins; missing fields fall back to input price)."""
    table = {k: dict(v) for k, v in TABLE.items()}
    if path:
        data = json.loads(Path(path).expanduser().read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("pricing override must be a JSON object {model: {input, output, ...}}")
        for k, v in data.items():
            if not isinstance(v, dict) or not all(isinstance(v.get(f, 0), (int, float)) for f in _FIELDS):
                raise ValueError(f"pricing entry '{k}' must map input/output/cache_read/cache_write to numbers")
            inp = v.get("input", 0)
            table[normalize(k)] = {"input": inp, "output": v.get("output", 0),
                                   "cache_read": v.get("cache_read", inp), "cache_write": v.get("cache_write", inp)}
    return table


def lookup(model: str | None, table: dict) -> dict | None:
    """Entry whose key equals the normalised model name.

    No prefix guessing: ``gpt-5.5-pro`` must not borrow ``gpt-5.5``'s price, nor ``claude-opus-5-6`` that of
    ``claude-opus-5``. An unknown model stays N/A (add it with ``--pricing``).
    """
    return table.get(normalize(model))


def estimate(call: ModelCall, table: dict | None) -> float | None:
    """List-price cost in USD, or None when the model is unknown or input/output tokens are missing."""
    price = lookup(call.model, TABLE if table is None else table)
    if price is None or call.input is None or call.output is None:
        return None
    return sum((getattr(call, f) or 0) * price[f] for f in _FIELDS) / 1e6
