"""Declarative adapter for any runtime whose log is JSONL. Pure data: NO code from the spec is executed.

Spec (JSON file)::

    {
      "runtime": "my-agent",
      "roots": ["~/.my-agent/logs"],
      "glob": "*.jsonl",
      "session": {"id": "sessionId", "cwd": "cwd", "version": "version", "ts": "timestamp"},
      "rules": [
        {"when": {"type": "assistant"}, "emit": "model_call",
         "map": {"model": "message.model", "input": "message.usage.input", "output": "message.usage.output",
                 "cache_read": "message.usage.cached", "cost_usd": "message.cost"}},
        {"when": {"type": "tool_use"}, "emit": "tool_call",
         "map": {"name": "name", "call_id": "id", "args": "input"}},   # optional: duration_ms, target, command
        {"when": {"type": "tool_result"}, "emit": "tool_result",
         "map": {"call_id": "id", "is_error": "is_error"}},
        {"when": {"type": "compact"}, "emit": "compaction"}
      ]
    }

Values in ``map`` are dotted paths into the line object. ``when`` is exact-match on dotted paths.
Optional ``"dedupe": "<dotted path>"`` on a rule counts each distinct key once (streamed responses that a
runtime writes as several lines). Unmapped fields stay N/A.
"""

from __future__ import annotations

import json
from pathlib import Path

from agent_eval.schema import ModelCall
from agent_eval.schema import Session
from agent_eval.schema import ToolCall
from agent_eval.trace.adapters.base import Adapter
from agent_eval.trace.adapters.base import add_reference_reads
from agent_eval.trace.adapters.base import as_float
from agent_eval.trace.adapters.base import as_int
from agent_eval.trace.adapters.base import extract_command
from agent_eval.trace.adapters.base import extract_target
from agent_eval.trace.adapters.base import iter_jsonl
from agent_eval.trace.adapters.base import parse_ts
from agent_eval.trace.adapters.base import set_result
from agent_eval.trace.adapters.base import settle_reads
from agent_eval.trace.adapters.base import skill_reads_for
from agent_eval.trace.adapters.base import stable_hash
from agent_eval.trace.adapters.base import update_span

_EMIT = {"model_call", "tool_call", "tool_result", "compaction"}


def _get(obj, dotted):
    for part in str(dotted).split("."):
        if isinstance(obj, dict):
            obj = obj.get(part)
        elif isinstance(obj, list) and part.isdigit() and int(part) < len(obj):
            obj = obj[int(part)]
        else:
            return None
    return obj


class GenericAdapter(Adapter):
    version = 3
    def __init__(self, spec: dict):
        for key in ("runtime", "rules"):
            if key not in spec:
                raise ValueError(f"adapter spec missing '{key}'")
        for r in spec["rules"]:
            if r.get("emit") not in _EMIT:
                raise ValueError(f"rule emit must be one of {sorted(_EMIT)}: {r}")
        self.spec = spec
        self.name = spec["runtime"]
        self.glob = spec.get("glob", "*.jsonl")
        self.capabilities = {
            "trace_import": True,
            "token_usage": any("input" in r.get("map", {}) or "output" in r.get("map", {}) for r in spec["rules"]),
            "cost_reported": any("cost_usd" in r.get("map", {}) for r in spec["rules"]),
            "duration": any("duration_ms" in r.get("map", {}) for r in spec["rules"]),
            "tool_errors": any(r["emit"] == "tool_result" for r in spec["rules"]),
            "tool_duration": any(r["emit"] == "tool_result" or "duration_ms" in r.get("map", {})
                                 for r in spec["rules"] if r["emit"] != "model_call"),
            "compaction": any(r["emit"] == "compaction" for r in spec["rules"]),
        }

    @classmethod
    def from_file(cls, path: str | Path) -> "GenericAdapter":
        return cls(json.loads(Path(path).read_text(encoding="utf-8")))

    cacheable = False  # the declarative spec is not part of the cache key

    def trace_roots(self):
        return [Path(r).expanduser() for r in self.spec.get("roots", [])]

    def sniff(self, obj):
        return False

    def _parse(self, path: Path) -> Session:
        s = Session(id=path.stem, runtime=self.name, path=str(path))
        meta = self.spec.get("session", {})
        tools: dict[str, ToolCall] = {}
        pending: dict[str, list] = {}  # call id -> its skill reads, settled when the result arrives
        seen: set[tuple[int, str]] = set()
        for n, o in iter_jsonl(path, s):
            ref = f"{path}:{n}"
            ts = parse_ts(_get(o, meta.get("ts", "timestamp")))
            update_span(s, ts)
            if meta.get("id") and _get(o, meta["id"]):
                s.id = str(_get(o, meta["id"]))
            if meta.get("cwd") and not s.cwd:
                s.cwd = _get(o, meta["cwd"])
            if meta.get("version") and not s.runtime_version:
                s.runtime_version = _get(o, meta["version"])
            for rule in self.spec["rules"]:
                if any(_get(o, k) != v for k, v in rule.get("when", {}).items()):
                    continue
                if rule.get("dedupe"):
                    key = _get(o, rule["dedupe"])
                    if key is not None:
                        if (id(rule), str(key)) in seen:
                            continue
                        seen.add((id(rule), str(key)))
                m = {k: _get(o, v) for k, v in rule.get("map", {}).items()}
                emit = rule["emit"]
                if emit == "model_call":
                    s.model_calls.append(ModelCall(
                        session_id=s.id, source_ref=ref, ts=ts,
                        model=m.get("model"), provider=m.get("provider"),
                        input=as_int(m.get("input")), output=as_int(m.get("output")),
                        cache_read=as_int(m.get("cache_read")), cache_write=as_int(m.get("cache_write")),
                        reasoning=as_int(m.get("reasoning")), cost_usd=as_float(m.get("cost_usd")),
                        duration_ms=as_float(m.get("duration_ms")), ttft_ms=as_float(m.get("ttft_ms")),
                    ))
                elif emit == "compaction":
                    s.compactions = (s.compactions or 0) + 1
                elif emit == "tool_call":
                    name = str(m.get("name"))
                    cmd = m.get("command") if isinstance(m.get("command"), str) else extract_command(name, m.get("args"))
                    tgt = m.get("target") if isinstance(m.get("target"), str) else extract_target(m.get("args"))
                    tc = ToolCall(s.id, ref, name, call_id=m.get("call_id"), ts=ts,
                                  args_hash=stable_hash(m.get("args")), duration_ms=as_float(m.get("duration_ms")),
                                  target=tgt, command=cmd[:300] if cmd else None)
                    add_reference_reads(s, m.get("args"))
                    s.tool_calls.append(tc)
                    if tc.call_id:
                        tools[str(tc.call_id)] = tc
                    cid = str(tc.call_id) if tc.call_id else None
                    s.skill_reads += skill_reads_for(s, ref, name, m.get("args"), False, cid, pending)
                else:
                    tc = tools.get(str(m.get("call_id")))
                    if tc is not None:
                        err = None if m.get("is_error") is None else bool(m["is_error"])
                        set_result(tc, ts, err)
                        settle_reads(pending, str(tc.call_id), err)
                        if tc.duration_ms is None and m.get("duration_ms") is not None:
                            tc.duration_ms = as_float(m["duration_ms"])
        return s
