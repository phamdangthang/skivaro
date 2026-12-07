from __future__ import annotations

from pathlib import Path

from agent_eval.trace.adapters.base import Adapter
from agent_eval.trace.adapters.base import iter_jsonl
from agent_eval.trace.adapters.claude import ClaudeAdapter
from agent_eval.trace.adapters.codex import CodexAdapter
from agent_eval.trace.adapters.gemini import GeminiAdapter
from agent_eval.trace.adapters.generic import GenericAdapter
from agent_eval.trace.adapters.omp import OmpAdapter

BUILTIN = {"omp": OmpAdapter, "claude": ClaudeAdapter, "codex": CodexAdapter, "gemini": GeminiAdapter}


def builtin_adapters() -> dict[str, Adapter]:
    """Fresh instances (Claude's adapter carries per-run de-duplication state)."""
    return {name: cls() for name, cls in BUILTIN.items()}


def sniff_adapter(path: Path, adapters: dict[str, Adapter]) -> Adapter | None:
    """Pick the adapter whose ``sniff`` accepts the first JSON object of the file."""
    if path.suffix == ".json" and path.name.startswith("session-") and "gemini" in adapters:
        return adapters["gemini"]  # legacy Gemini recording: one pretty-printed JSON object, not JSONL
    try:
        for _, obj in iter_jsonl(path):
            for name in ("omp", "codex", "gemini", "claude"):  # gemini before claude: both carry ``sessionId``
                if name in adapters and adapters[name].sniff(obj):
                    return adapters[name]
            return None
    except OSError:
        return None
    return None


__all__ = ["Adapter", "GeminiAdapter", "GenericAdapter", "builtin_adapters", "sniff_adapter"]
