"""Claude Code session JSONL (``~/.claude/projects/<slug>/<session>.jsonl``).

Observed format:
- ``assistant`` lines: ``message.{id,model,usage,content[]}``. One API response is written as several
  lines (one per content block) that share ``message.id`` and (in observed logs) identical ``usage``;
  a response is therefore counted once per ``message.id``. If lines disagree, the largest
  ``output_tokens`` wins and a note is added.
- A resumed session may replay earlier messages: de-duplication is global per adapter instance, so
  parse files oldest-first.
- ``tool_use`` blocks in assistant lines, ``tool_result`` (``is_error``) in ``user`` lines.
- Tool duration = tool_result line ts - tool_use line ts; compactions = ``summary`` lines + ``isCompactSummary`` user lines.
- The log has no cost or duration for a model call: those stay N/A. Subagents are ``isSidechain`` lines,
  usually in ``<session>/subagents/*.jsonl``.
"""

from __future__ import annotations

import json
from itertools import islice
from pathlib import Path

from agent_eval.schema import ModelCall
from agent_eval.schema import Session
from agent_eval.schema import SkillRead
from agent_eval.schema import ToolCall
from agent_eval.trace.adapters.base import Adapter
from agent_eval.trace.adapters.base import as_float
from agent_eval.trace.adapters.base import as_int
from agent_eval.trace.adapters.base import skill_reads_for
from agent_eval.trace.adapters.base import iter_jsonl
from agent_eval.trace.adapters.base import make_tool_call
from agent_eval.trace.adapters.base import parse_ts
from agent_eval.trace.adapters.base import set_result
from agent_eval.trace.adapters.base import settle_reads
from agent_eval.trace.adapters.base import text_of
from agent_eval.trace.adapters.base import track_reads
from agent_eval.trace.adapters.base import update_span


class ClaudeAdapter(Adapter):
    version = 3
    name = "claude"
    capabilities = {
        "trace_import": True,
        "token_usage": True,
        "cost_reported": False,
        "duration": False,
        "ttft": False,
        "tool_errors": True,
        "tool_duration": True,
        "compaction": True,
        "subagents": True,
        "skill_reads": True,
    }

    def __init__(self):
        self._calls: dict[str, ModelCall] = {}
        self._tool_ids: dict[str, None] = {}  # insertion-ordered set
        self._file_mids: set[str] = set()
        self._file_tids: set[str] = set()
        self._cross_file = 0  # duplicates of ids registered by an earlier file (parse depends on context)

    def cache_state_begin(self):
        self._file_mids, self._file_tids, self._cross_file = set(), set(), 0
        return len(self._calls), len(self._tool_ids)

    def cache_state_end(self, begin):
        if self._cross_file:
            return None
        return {"mids": list(islice(self._calls, begin[0], None)), "tool_ids": list(islice(self._tool_ids, begin[1], None))}

    def cache_state_restore(self, session, state):
        mids, tids = state.get("mids", []), state.get("tool_ids", [])
        if any(m in self._calls for m in mids) or any(t in self._tool_ids for t in tids):
            return False  # an earlier file already holds these messages: a fresh parse must de-duplicate them
        self._calls.update(zip(mids, session.model_calls))
        self._tool_ids.update(dict.fromkeys(tids))
        return True

    def first_user_prompt(self, path):
        for _, o in iter_jsonl(path):
            if o.get("type") != "user" or o.get("isMeta") or o.get("isSidechain") or o.get("isCompactSummary"):
                continue
            msg = o.get("message")
            text = text_of(msg.get("content")).strip() if isinstance(msg, dict) else ""
            if text and not text.startswith(("<local-command", "[Request interrupted")):
                return text
        return None

    def trace_roots(self):
        return [Path.home() / ".claude" / "projects"]

    def skill_roots(self, cwd):
        return [Path.home() / ".claude" / "skills", cwd / ".claude" / "skills"]

    def agent_roots(self, cwd):
        return [Path.home() / ".claude" / "agents", cwd / ".claude" / "agents"]

    def related_files(self, path):
        d = path.with_suffix("") / "subagents"
        return sorted(d.rglob("*.jsonl")) if d.is_dir() else []

    def sniff(self, obj):
        return "sessionId" in obj or "parentUuid" in obj or obj.get("type") in {
            "user", "assistant", "summary", "file-history-snapshot", "last-prompt", "permission-mode", "mode",
        }

    def _parse(self, path: Path) -> Session:
        in_sub_dir = "subagents" in path.parts
        s = Session(id=path.stem, runtime=self.name, path=str(path), is_subagent=in_sub_dir,
                    parent_id=path.parent.parent.name if in_sub_dir else None)
        tools: dict[str, ToolCall] = {}
        pending: dict[str, list] = {}  # tool_use id -> its skill reads, settled when the result arrives
        s.compactions = 0
        if in_sub_dir:
            s.agent_name, s.agent_source = self._agent_type(path)
        for n, o in iter_jsonl(path, s):
            ref = f"{path}:{n}"
            ts = parse_ts(o.get("timestamp"))
            update_span(s, ts)
            if o.get("sessionId") and not in_sub_dir:
                s.id = o["sessionId"]
            s.cwd = s.cwd or o.get("cwd")
            s.runtime_version = s.runtime_version or o.get("version")
            sub = in_sub_dir or bool(o.get("isSidechain"))
            if sub:
                s.is_subagent = True
            t = o.get("type")
            msg = o.get("message") if isinstance(o.get("message"), dict) else {}
            if t == "assistant":
                self._assistant(s, o, msg, ref, ts, sub, tools, pending)
            elif t == "summary" or (t == "user" and o.get("isCompactSummary")):
                s.compactions += 1
            elif t == "user":
                content = msg.get("content")
                for b in content if isinstance(content, list) else []:
                    if isinstance(b, dict) and b.get("type") == "tool_result":
                        tc = tools.get(b.get("tool_use_id"))
                        if tc is not None:
                            err = bool(b.get("is_error", False))
                            set_result(tc, ts, err)
                            settle_reads(pending, tc.call_id, err)
        if s.is_subagent and s.agent_name is None:
            s.agent_name, s.agent_source = "unknown", "unknown: sidechain without subagent metadata"
        return s

    @staticmethod
    def _agent_type(path: Path) -> tuple[str, str]:
        """``agentType`` from the ``agent-<id>.meta.json`` Claude Code writes next to a subagent log."""
        try:
            meta = json.loads(path.with_suffix(".meta.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return "unknown", "unknown: no readable meta.json beside the subagent log"
        t = meta.get("agentType") if isinstance(meta, dict) else None
        return (t, "meta.json agentType") if isinstance(t, str) and t else ("unknown", "unknown: meta.json has no agentType")

    def _assistant(self, s, o, msg, ref, ts, sub, tools, pending):
        mid = msg.get("id")
        u = msg.get("usage") if isinstance(msg.get("usage"), dict) else None
        if mid and u is not None and msg.get("model") != "<synthetic>":
            new = ModelCall(
                session_id=s.id, source_ref=ref, model=msg.get("model"), provider="anthropic", ts=ts,
                input=as_int(u.get("input_tokens")), output=as_int(u.get("output_tokens")),
                cache_read=as_int(u.get("cache_read_input_tokens")),
                cache_write=as_int(u.get("cache_creation_input_tokens")),
                cost_usd=as_float(o.get("costUSD")), is_subagent=sub,
                is_error=True if o.get("isApiErrorMessage") else None,
            )
            prev = self._calls.get(mid)
            if prev is not None and mid not in self._file_mids:
                self._cross_file += 1
            self._file_mids.add(mid)
            if prev is None:
                self._calls[mid] = new
                s.model_calls.append(new)
            else:
                same = (prev.input, prev.cache_read, prev.cache_write) == (new.input, new.cache_read, new.cache_write)
                if (new.output or 0) > (prev.output or 0):
                    prev.output = new.output
                if not same or (new.output or 0) != (prev.output or 0):
                    s.notes.append(f"usage differs between lines of message {mid}; kept max output ({ref})")
        content = msg.get("content")
        for b in content if isinstance(content, list) else []:
            if not (isinstance(b, dict) and b.get("type") == "tool_use"):
                continue
            tid = b.get("id")
            if tid in self._tool_ids:
                self._cross_file += tid not in self._file_tids
                continue
            self._tool_ids[tid] = None
            self._file_tids.add(tid)
            args = b.get("input")
            name = str(b.get("name"))
            tc = make_tool_call(s, ref, name, args, tid, ts, sub)
            s.tool_calls.append(tc)
            tools[tid] = tc
            if name == "Skill" and isinstance(args, dict):
                sk = args.get("skill") or args.get("command") or args.get("name")
                if sk:
                    read = SkillRead(s.id, ref, str(sk), "skill_tool", sub, call_id=tid)
                    s.skill_reads.append(read)
                    track_reads(pending, tid, [read])
            else:
                s.skill_reads += skill_reads_for(s, ref, name, args, sub, tid, pending)
