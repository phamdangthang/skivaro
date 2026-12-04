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

from itertools import islice
from pathlib import Path

from ..schema import ModelCall, Session, SkillRead, ToolCall
from .base import (Adapter, as_float, as_int, find_skill_refs, iter_jsonl, make_tool_call, parse_ts, set_result,
                   text_of, update_span)


class ClaudeAdapter(Adapter):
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
        s.compactions = 0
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
                self._assistant(s, o, msg, ref, ts, sub, tools)
            elif t == "summary" or (t == "user" and o.get("isCompactSummary")):
                s.compactions += 1
            elif t == "user":
                content = msg.get("content")
                for b in content if isinstance(content, list) else []:
                    if isinstance(b, dict) and b.get("type") == "tool_result":
                        tc = tools.get(b.get("tool_use_id"))
                        if tc is not None:
                            set_result(tc, ts, bool(b.get("is_error", False)))
        return s

    def _assistant(self, s, o, msg, ref, ts, sub, tools):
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
                    s.skill_reads.append(SkillRead(s.id, ref, str(sk), "skill_tool", sub))
            else:
                for sk in find_skill_refs(args):
                    s.skill_reads.append(SkillRead(s.id, ref, sk, "file_read", sub))
