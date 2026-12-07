"""Gemini CLI chat recordings (``<gemini home>/tmp/<project>/chats/session-*.json[l]``).

Schema source (primary): google-gemini/gemini-cli ``packages/core/src/services/chatRecordingTypes.ts`` and
``chatRecordingService.ts`` (``ConversationRecord`` / ``MessageRecord`` / ``ToolCallRecord`` / ``TokensSummary``),
cross-checked against 25 local legacy ``session-*.json`` files (same keys, same token arithmetic).

Two on-disk forms, both parsed:
* legacy ``session-<date>-<id8>.json``: one object ``{sessionId, projectHash, startTime, lastUpdated, messages[], summary?}``;
* current ``session-*.jsonl``: line 1 is the metadata record, then one ``MessageRecord`` per line (a record with a known
  ``id`` replaces the earlier one), ``{"$patch": ...}`` (content / tool-result patches, ``removeIds``, ``orderIds``),
  ``{"$rewindTo": id}`` (drops that message and all after it) and ``{"$set": {...}}`` (metadata update; a ``messages`` list
  there is a legacy checkpoint that replaces the history). Replay follows ``createJsonlRecordAccumulator``.

Mapping:
* ``type == "gemini"`` message with a ``tokens`` object -> one ``ModelCall`` (provider ``google``). ``input`` in the log is
  ``promptTokenCount`` which INCLUDES ``cached`` -> input = input - cached, cache_read = cached (verified locally:
  total == input + output + thoughts). ``thoughts`` -> reasoning. ``tool`` (toolUsePromptTokenCount) has no field in the
  schema and is dropped (a note is added when it is non-zero). A gemini message without ``tokens`` yields no model call.
* ``toolCalls[]`` -> ``ToolCall``; ``status`` success -> is_error False, error -> True, cancelled -> None (user abort is not
  a tool failure). Tool ``timestamp`` is the recording time, not a start time, so durations are N/A.
* ``activate_skill`` (``args.name``) -> a ``SkillRead`` (via ``skill_tool``); ``<skill>/SKILL.md`` paths / ``skill://`` URIs in
  any tool arguments are classified like the other runtimes.

Not in the log (N/A, never 0): cost, per-call duration, ttft, compaction, working directory (only a hash of it),
tool-call subagent attribution. ``kind == "subagent"`` marks the whole session as a subagent (parent unknown).
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from agent_eval.redact import mask_secrets
from agent_eval.schema import ModelCall
from agent_eval.schema import Session
from agent_eval.schema import SkillRead
from agent_eval.schema import ToolCall
from agent_eval.trace.adapters.base import CMD_MAX
from agent_eval.trace.adapters.base import Adapter
from agent_eval.trace.adapters.base import as_int
from agent_eval.trace.adapters.base import add_reference_reads
from agent_eval.trace.adapters.base import extract_target
from agent_eval.trace.adapters.base import iter_jsonl
from agent_eval.trace.adapters.base import parse_ts
from agent_eval.trace.adapters.base import settle_reads
from agent_eval.trace.adapters.base import skill_reads_for
from agent_eval.trace.adapters.base import stable_hash
from agent_eval.trace.adapters.base import update_span

_PREFIX = "session-"
_SUFFIXES = (".json", ".jsonl")
_SHELL_TOOLS = {"run_shell_command", "shell", "bash"}


def _home() -> Path:
    # Gemini CLI honours GEMINI_CLI_HOME as the base of its ``.gemini`` directory.
    return Path(os.environ.get("GEMINI_CLI_HOME") or Path.home()) / ".gemini"


class GeminiAdapter(Adapter):
    name = "gemini"
    capabilities = {
        "trace_import": True,
        "token_usage": True,
        "cost_reported": False,
        "duration": False,
        "ttft": False,
        "tool_duration": False,
        "compaction": False,
        "tool_errors": True,
        "subagents": False,
        "skill_reads": True,
    }

    version = 1

    def trace_roots(self):
        return [_home() / "tmp"]

    def skill_roots(self, cwd):
        return [Path.home() / ".gemini" / "skills", Path.home() / ".agents" / "skills",
                cwd / ".gemini" / "skills", cwd / ".agents" / "skills"]

    def agent_roots(self, cwd):  # docs/core/subagents.md: user-level, then project-level ``agents/*.md``
        return [Path.home() / ".gemini" / "agents", cwd / ".gemini" / "agents"]

    def sniff(self, obj):
        return isinstance(obj.get("sessionId"), str) and "projectHash" in obj

    def discover(self, roots: list[Path] | None = None) -> list[Path]:
        """Only ``session-*.json[l]`` files: the default root also holds ``logs.json``, ``bin/`` and other JSON that
        must not be opened. An explicitly passed file is taken as is; a ``.jsonl`` wins over a same-stem ``.json``."""
        files: set[Path] = set()
        for root in roots or self.trace_roots():
            if root.is_file():
                files.add(root)
            elif root.is_dir():
                files.update(_session_files(root))
        stems = {p.with_suffix("") for p in files if p.suffix == ".jsonl"}
        files = {p for p in files if not (p.suffix == ".json" and p.with_suffix("") in stems)}
        return sorted(files, key=lambda p: p.stat().st_mtime)

    def first_user_prompt(self, path):
        _, messages = _load(path, Session("", self.name, str(path)))
        for m in messages:
            if m.get("type") == "user":
                text = _text(m.get("content")).strip()
                if text:
                    return text
        return None

    def _parse(self, path: Path) -> Session:
        s = Session(id=path.stem, runtime=self.name, path=str(path))
        meta, messages = _load(path, s)
        if isinstance(meta.get("sessionId"), str):
            s.id = meta["sessionId"]
        s.is_subagent = meta.get("kind") == "subagent"
        update_span(s, parse_ts(meta.get("startTime")))
        update_span(s, parse_ts(meta.get("lastUpdated")))
        pending: dict[str, list[SkillRead]] = {}
        tool_tokens = 0
        for m in messages:
            mid = m.get("id") if isinstance(m.get("id"), str) else "?"
            ref = f"{path}#{mid}"
            ts = parse_ts(m.get("timestamp"))
            update_span(s, ts)
            if m.get("type") != "gemini":
                continue
            tokens = m.get("tokens")
            if isinstance(tokens, dict):
                inp, cached = as_int(tokens.get("input")), as_int(tokens.get("cached"))
                s.model_calls.append(ModelCall(
                    session_id=s.id, source_ref=ref, model=m.get("model") if isinstance(m.get("model"), str) else None,
                    provider="google", ts=ts,
                    input=None if inp is None else max(inp - (cached or 0), 0), output=as_int(tokens.get("output")),
                    cache_read=cached, reasoning=as_int(tokens.get("thoughts")), is_subagent=s.is_subagent))
                tool_tokens += as_int(tokens.get("tool")) or 0
            for tc in m.get("toolCalls") or ():
                if isinstance(tc, dict):
                    self._tool_call(s, f"{ref}/{tc.get('id')}", tc, ts, pending)
        if tool_tokens:
            s.notes.append(f"{tool_tokens} toolUsePromptTokenCount tokens are not represented in the schema")
        return s

    @staticmethod
    def _tool_call(s: Session, ref: str, tc: dict, msg_ts, pending: dict) -> None:
        name = str(tc.get("name"))
        args = tc.get("args") if isinstance(tc.get("args"), dict) else {}
        call_id = tc.get("id") if isinstance(tc.get("id"), str) else None
        ts = parse_ts(tc.get("timestamp"))
        update_span(s, ts)
        status = tc.get("status")
        call = ToolCall(s.id, ref, name, call_id=call_id, ts=ts if ts is not None else msg_ts,
                        args_hash=stable_hash(args), is_subagent=s.is_subagent, target=extract_target(args),
                        is_error=True if status == "error" else False if status == "success" else None)
        if name.lower() in _SHELL_TOOLS and isinstance(args.get("command"), str) and args["command"]:
            call.command = mask_secrets(args["command"], emails=False)[:CMD_MAX]
        s.tool_calls.append(call)
        add_reference_reads(s, args)
        reads = skill_reads_for(s, ref, name, args, s.is_subagent, call_id, pending)
        if name == "activate_skill" and isinstance(args.get("name"), str) and args["name"]:
            reads = [r for r in reads if r.skill != args["name"]]  # the explicit activation wins over a path mention
            act = SkillRead(s.id, ref, args["name"], "skill_tool", s.is_subagent, "activation", call_id)
            reads.append(act)
            if call_id:
                pending.setdefault(call_id, []).append(act)
        s.skill_reads += reads
        settle_reads(pending, call_id, call.is_error)


def _session_files(root: Path):
    for dirpath, dirnames, filenames in os.walk(root):
        for fn in filenames:
            if fn.startswith(_PREFIX) and fn.endswith(_SUFFIXES):
                yield Path(dirpath) / fn


def _text(content) -> str:
    """PartListUnion -> text: string, a ``{text}`` part, or a list of strings / parts."""
    if isinstance(content, str):
        return content
    if isinstance(content, dict):
        return content["text"] if isinstance(content.get("text"), str) else ""
    if isinstance(content, list):
        return "".join(x if isinstance(x, str) else _text(x) for x in content)
    return ""


def _load(path: Path, s: Session) -> tuple[dict, list[dict]]:
    """(metadata, ordered messages) of a legacy ``.json`` or an append-only ``.jsonl`` recording."""
    if path.suffix == ".jsonl":
        return _replay_jsonl(path, s)
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            d = json.load(fh)
    except (ValueError, OSError) as e:
        s.bad_lines += 1
        s.notes.append(f"unreadable Gemini session file: {e.__class__.__name__}")
        return {}, []
    if not isinstance(d, dict):
        s.bad_lines += 1
        return {}, []
    msgs = d.get("messages")
    return d, [m for m in msgs if isinstance(m, dict)] if isinstance(msgs, list) else []


def _replay_jsonl(path: Path, s: Session) -> tuple[dict, list[dict]]:
    meta: dict = {}
    msgs: dict[str, dict] = {}

    def patch(p: dict) -> None:
        m = msgs.get(p.get("id"))
        if m is None:
            return
        if "content" in p and p["content"] is not None:
            m["content"] = p["content"]
        if isinstance(p.get("toolCalls"), list) and m.get("type") == "gemini" and isinstance(m.get("toolCalls"), list):
            for tp in p["toolCalls"]:
                if isinstance(tp, dict) and "result" in tp:
                    for tc in m["toolCalls"]:
                        if isinstance(tc, dict) and tc.get("id") == tp.get("id"):
                            tc["result"] = tp["result"]

    for _, o in iter_jsonl(path, s):
        if isinstance(o.get("$rewindTo"), str):
            ids = list(msgs)
            cut = ids.index(o["$rewindTo"]) if o["$rewindTo"] in msgs else 0
            for i in ids[cut:]:
                del msgs[i]
        elif isinstance(o.get("$patch"), dict):
            p = o["$patch"]
            if isinstance(p.get("id"), str):
                patch(p)
            for u in p.get("updates") or ():
                if isinstance(u, dict):
                    patch(u)
            for rid in p.get("removeIds") or ():
                msgs.pop(rid, None)
            if isinstance(p.get("orderIds"), list):
                # listed messages move behind every message the list does not mention (upstream Map rebuild)
                ordered = [i for i in dict.fromkeys(p["orderIds"]) if isinstance(i, str) and i in msgs]
                moved = {i: msgs.pop(i) for i in ordered}
                msgs.update(moved)
        elif isinstance(o.get("id"), str):
            msgs[o["id"]] = o
        elif isinstance(o.get("$set"), dict):
            st = o["$set"]
            if isinstance(st.get("messages"), list):
                msgs.clear()
                for m in st["messages"]:
                    if isinstance(m, dict) and isinstance(m.get("id"), str):
                        msgs[m["id"]] = m
            meta.update({k: v for k, v in st.items() if k != "messages"})
        elif isinstance(o.get("sessionId"), str) and "projectHash" in o:
            meta.update({k: v for k, v in o.items() if k != "messages"})
    return meta, list(msgs.values())
