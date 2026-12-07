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

from agent_eval.schema import ModelCall
from agent_eval.schema import Session
from agent_eval.schema import ToolCall
from agent_eval.trace.adapters.base import Adapter
from agent_eval.trace.adapters.base import as_float
from agent_eval.trace.adapters.base import as_int
from agent_eval.trace.adapters.base import iter_jsonl
from agent_eval.trace.adapters.base import make_tool_call
from agent_eval.trace.adapters.base import parse_ts
from agent_eval.trace.adapters.base import set_result
from agent_eval.trace.adapters.base import settle_reads
from agent_eval.trace.adapters.base import skill_reads_for
from agent_eval.trace.adapters.base import text_of
from agent_eval.trace.adapters.base import update_span


class OmpAdapter(Adapter):
    name = "omp"
    version = 3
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
        if is_sub:
            s.agent_name, s.agent_source = self._agent_of(parent_file, path.stem)
        calls: dict[str, ToolCall] = {}
        pending: dict[str, list] = {}  # tool call id -> its skill reads, settled when the result arrives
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
                            s.skill_reads += skill_reads_for(s, ref, tc.name, args, is_sub, tc.call_id, pending)
                elif role == "toolResult":
                    tc = calls.get(m.get("toolCallId"))
                    if tc is not None:
                        err = m["isError"] if isinstance(m.get("isError"), bool) else None
                        set_result(tc, ts, err)
                        settle_reads(pending, tc.call_id, err)
        return s

    _task_agents: dict[str, tuple[tuple[int, int], dict[str, str | None]]] = {}

    @classmethod
    def _agent_of(cls, parent_file: Path, child_name: str) -> tuple[str, str]:
        """Agent of a subagent log, from the parent's ``task`` call whose task ``name`` is the child's file stem
        (``tasks[].agent``, or top-level ``agent``/``name`` of a single-task call). Never guessed."""
        key = str(parent_file)
        try:
            st = parent_file.stat()
            sig = (st.st_size, st.st_mtime_ns)
        except OSError:
            return "unknown", "unknown: parent log unreadable"
        hit = cls._task_agents.get(key)
        if hit is None or hit[0] != sig:
            names: dict[str, str | None] = {}
            for _, o in iter_jsonl(parent_file):
                m = o.get("message") if o.get("type") == "message" else None
                content = m.get("content") if isinstance(m, dict) and m.get("role") == "assistant" else None
                for b in content if isinstance(content, list) else []:
                    if not (isinstance(b, dict) and b.get("type") == "toolCall" and str(b.get("name")).lower() == "task"):
                        continue
                    a = b.get("arguments") if isinstance(b.get("arguments"), dict) else {}
                    tasks = a.get("tasks") if isinstance(a.get("tasks"), list) else [a]
                    for t in tasks:
                        if isinstance(t, dict) and isinstance(t.get("name"), str):
                            ag = t.get("agent") if isinstance(t.get("agent"), str) and t.get("agent") else a.get("agent")
                            names[t["name"]] = ag if isinstance(ag, str) and ag else None
            hit = cls._task_agents[key] = (sig, names)
        if child_name not in hit[1]:
            return "unknown", "unknown: no task call in the parent names this subagent"
        agent = hit[1][child_name]
        return (agent, "task call arguments (tasks[].agent)") if agent else ("unknown", "unknown: task call has no agent field")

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
