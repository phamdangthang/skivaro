from __future__ import annotations

from pathlib import Path

from .base import Adapter, iter_jsonl
from .claude import ClaudeAdapter
from .codex import CodexAdapter
from .generic import GenericAdapter
from .omp import OmpAdapter

BUILTIN = {"omp": OmpAdapter, "claude": ClaudeAdapter, "codex": CodexAdapter}


def builtin_adapters() -> dict[str, Adapter]:
    """Fresh instances (Claude's adapter carries per-run de-duplication state)."""
    return {name: cls() for name, cls in BUILTIN.items()}


def sniff_adapter(path: Path, adapters: dict[str, Adapter]) -> Adapter | None:
    """Pick the adapter whose ``sniff`` accepts the first JSON object of the file."""
    try:
        for _, obj in iter_jsonl(path):
            for name in ("omp", "codex", "claude"):
                if name in adapters and adapters[name].sniff(obj):
                    return adapters[name]
            return None
    except OSError:
        return None
    return None


__all__ = ["Adapter", "GenericAdapter", "builtin_adapters", "sniff_adapter"]
