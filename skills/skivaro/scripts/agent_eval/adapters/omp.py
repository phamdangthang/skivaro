"""omp (oh-my-pi) session JSONL.

Observed format (session version 3):
- ``session``: id, cwd.  ``session_init``: runtime.version.
- ``message`` role=assistant: ``usage`` {input, output, cacheRead, cacheWrite, reasoningTokens, cost.total},
  ``model``, ``provider``, ``duration``, ``ttft``, content blocks of type ``toolCall``.
- ``message`` role=toolResult: ``toolCallId``, ``toolName``, ``isError``.
- ``compaction`` (top-level entry): counted per session.
- ``model_usage``: usage of side calls outside the conversation (title, judge, ...). Not part of ``message``.
- Subagents write their own file at ``<session-stem>/<Name>.jsonl``; each file is parsed as its own
  session. The parent's ``task`` toolResult carried no ``details.usage``/results in any of 392 local samples
  (async tasks), so there is no rollup to use; ``related_files`` makes the CLI load a selected parent's
  child logs, and the analysis flags parents whose children are missing.
"""

from __future__ import annotations

from pathlib import Path

from ..schema import ModelCall, Session, SkillRead, ToolCall
from .base import (Adapter, as_float, as_int, find_skill_refs, iter_jsonl, make_tool_call, parse_ts, set_result,
                   text_of, update_span)


class OmpAdapter(Adapter):
    name = "omp"
    capabilities = {
        "trace_import": True,
        "token_usage": True,
        "cost_reported": True,
        "duration": True,
        "ttft": True,
        "tool_errors": True,
        "tool_duration": True,
        "compaction": True,
        "subagents": True,
        "skill_reads": True,
    }

    def trace_roots(self):
        return [Path.home() / ".omp" / "agent" / "sessions"]

    def skill_roots(self, cwd):
        return [Path.home() / ".omp" / "agent" / "skills", cwd / ".omp" / "skills", cwd / ".agents" / "skills"]

    def agent_roots(self, cwd):
        return [Path.home() / ".omp" / "agent" / "agents", cwd / ".omp" / "agents"]

    def related_files(self, path):
        d = path.with_suffix("")
        return sorted(d.rglob("*.jsonl")) if d.is_dir() else []

    def sniff(self, obj):
        return obj.get("type") == "session" and "version" in obj

    def first_user_prompt(self, path):
        for _, o in iter_jsonl(path):
            m = o.get("message") if o.get("type") == "message" else None
            if isinstance(m, dict) and m.get("role") == "user":
                text = text_of(m.get("content")).strip()
                if text:
                    return text
        return None

    def _parse(self, path: Path) -> Session:
        parent_file = path.parent.with_suffix(".jsonl")
        is_sub = path.parent.name != "sessions" and parent_file.exists()
        s = Session(id=path.stem, runtime=self.name, path=str(path), is_subagent=is_sub,
                    parent_id=parent_file.stem if is_sub else None)
        calls: dict[str, ToolCall] = {}
        s.compactions = 0
        for n, o in iter_jsonl(path, s):
            ref = f"{path}:{n}"
            t = o.get("type")
            ts = parse_ts(o.get("timestamp"))
            update_span(s, ts)
            if t == "session":
                s.id = o.get("id") or s.id
                s.cwd = o.get("cwd")
            elif t == "session_init":
                s.runtime_version = (o.get("runtime") or {}).get("version")
            elif t == "compaction":
                s.compactions += 1
            elif t == "model_usage":
                s.model_calls.append(self._call(s, o, o.get("usage"), ref, ts, "side"))
            elif t == "message":
                m = o.get("message") or {}
                role = m.get("role")
                if role == "assistant":
                    s.model_calls.append(self._call(s, m, m.get("usage"), ref, ts, "main"))
                    content = m.get("content")
                    for b in content if isinstance(content, list) else []:
                        if isinstance(b, dict) and b.get("type") == "toolCall":
                            args = b.get("arguments")
                            tc = make_tool_call(s, ref, str(b.get("name")), args, b.get("id"), ts, is_sub)
                            s.tool_calls.append(tc)
                            if tc.call_id:
                                calls[tc.call_id] = tc
                            for sk in find_skill_refs(args):
                                s.skill_reads.append(SkillRead(s.id, ref, sk, "file_read", is_sub))
                elif role == "toolResult":
                    tc = calls.get(m.get("toolCallId"))
                    if tc is not None:
                        set_result(tc, ts, m["isError"] if isinstance(m.get("isError"), bool) else None)
        return s

    @staticmethod
    def _call(s: Session, src: dict, usage, ref: str, ts, kind: str) -> ModelCall:
        u = usage if isinstance(usage, dict) else {}
        cost = u.get("cost")
        err = None
        if src.get("stopReason") is not None:
            err = src.get("stopReason") == "error"
        return ModelCall(
            session_id=s.id, source_ref=ref, model=src.get("model"), provider=src.get("provider"), ts=ts,
            input=as_int(u.get("input")), output=as_int(u.get("output")),
            cache_read=as_int(u.get("cacheRead")), cache_write=as_int(u.get("cacheWrite")),
            reasoning=as_int(u.get("reasoningTokens")),
            cost_usd=as_float(cost.get("total")) if isinstance(cost, dict) else None,
            duration_ms=as_float(src.get("duration")), ttft_ms=as_float(src.get("ttft")),
            kind=kind, is_error=err, is_subagent=s.is_subagent,
        )
