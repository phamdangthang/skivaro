"""Codex CLI rollout JSONL (``~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl``).

Observed format: ``{timestamp, type, payload}`` with types ``session_meta``, ``turn_context`` (model),
``response_item`` (function_call / custom_tool_call / *_output / message / reasoning) and
``event_msg`` (``token_count`` carrying ``info.total_token_usage`` (cumulative) and
``info.last_token_usage`` (per request)).

Token rule (HYPOTHESIS verified on local logs, not against Codex source): ``token_count`` events are
repeated and ``total_token_usage`` can reset inside one file, so totals/deltas are unusable. Each
event whose cumulative total differs from the previous event contributes its ``last_token_usage``;
repeats are skipped. ``input_tokens`` includes ``cached_input_tokens`` -> input = input - cached.
Checked on 170 local rollouts: 163 files sum to exactly their final cumulative total; the other 7 are files whose
counter resets (sum of segments > max) or forked sessions that start from an inherited parent total (sum < max).
Cost, duration and ttft are not in the log (N/A). ``web_search_call`` items are counted as ``web_search`` tool calls. Subagent relations are not modelled (N/A).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from agent_eval.schema import ModelCall
from agent_eval.schema import Session
from agent_eval.schema import ToolCall
from agent_eval.trace.adapters.base import Adapter
from agent_eval.trace.adapters.base import as_int
from agent_eval.trace.adapters.base import skill_reads_for
from agent_eval.trace.adapters.base import iter_jsonl
from agent_eval.trace.adapters.base import make_tool_call
from agent_eval.trace.adapters.base import parse_ts
from agent_eval.trace.adapters.base import set_result
from agent_eval.trace.adapters.base import settle_reads
from agent_eval.trace.adapters.base import text_of
from agent_eval.trace.adapters.base import update_span


class CodexAdapter(Adapter):
    name = "codex"
    capabilities = {
        "trace_import": True,
        "token_usage": True,
        "cost_reported": False,
        "duration": False,
        "ttft": False,
        "tool_duration": True,
        "compaction": True,
        "tool_errors": True,  # only for shell-style outputs that carry metadata.exit_code
        "subagents": False,
        "skill_reads": True,
    }

    version = 4

    def trace_roots(self):
        return [Path.home() / ".codex" / "sessions"]

    def skill_roots(self, cwd):
        return [Path.home() / ".codex" / "skills", cwd / ".codex" / "skills", cwd / ".agents" / "skills"]

    def agent_roots(self, cwd):
        return [Path.home() / ".codex" / "agents"]

    def sniff(self, obj):
        return obj.get("type") in {"session_meta", "response_item", "event_msg", "turn_context"} and "payload" in obj

    def first_user_prompt(self, path):
        """``user_message`` event when logged, else the first user message that is not injected context
        (injected blocks start with ``<`` or ``# AGENTS.md``)."""
        fallback = None
        for _, o in iter_jsonl(path):
            p = o.get("payload") if isinstance(o.get("payload"), dict) else {}
            if o.get("type") == "event_msg" and p.get("type") == "user_message" and isinstance(p.get("message"), str):
                return _request(p["message"]) or None
            if fallback is None and o.get("type") == "response_item" and p.get("type") == "message" \
                    and p.get("role") == "user":
                text = text_of(p.get("content")).strip()
                if text and not text.startswith(("<", "# AGENTS.md")):
                    fallback = _request(text)
        return fallback or None

    def _parse(self, path: Path) -> Session:
        s = Session(id=path.stem, runtime=self.name, path=str(path))
        model = None
        prev_total = None
        tools: dict[str, ToolCall] = {}
        pending: dict[str, list] = {}  # call id -> its skill reads, settled when the output arrives
        compacted = context_compacted = 0
        for n, o in iter_jsonl(path, s):
            ref = f"{path}:{n}"
            ts = parse_ts(o.get("timestamp"))
            update_span(s, ts)
            t = o.get("type")
            p = o.get("payload") if isinstance(o.get("payload"), dict) else {}
            pt = p.get("type")
            if t == "session_meta":
                s.id = p.get("id") or s.id
                s.cwd = p.get("cwd")
                s.runtime_version = p.get("cli_version")
            elif t == "compacted":
                compacted += 1
            elif t == "event_msg" and pt == "context_compacted":
                context_compacted += 1
            elif t == "turn_context":
                model = p.get("model") or model
            elif t == "event_msg" and pt == "token_count":
                info = p.get("info")
                if not isinstance(info, dict):
                    continue
                total, last = info.get("total_token_usage"), info.get("last_token_usage")
                if not isinstance(last, dict) or total == prev_total:
                    continue
                prev_total = total
                cached = as_int(last.get("cached_input_tokens")) or 0
                inp = as_int(last.get("input_tokens"))
                s.model_calls.append(ModelCall(
                    session_id=s.id, source_ref=ref, model=model, provider="openai", ts=ts,
                    input=None if inp is None else max(inp - cached, 0), output=as_int(last.get("output_tokens")),
                    cache_read=cached if inp is not None else None,
                    cache_write=as_int(last.get("cache_write_input_tokens")),
                    reasoning=as_int(last.get("reasoning_output_tokens")),
                ))
            elif t == "response_item" and pt in ("function_call", "custom_tool_call"):
                args = p.get("arguments", p.get("input"))
                tc = make_tool_call(s, ref, str(p.get("name")), args, p.get("call_id"), ts)
                s.tool_calls.append(tc)
                if tc.call_id:
                    tools[tc.call_id] = tc
                s.skill_reads += skill_reads_for(s, ref, tc.name, args, False, tc.call_id, pending)
            elif t == "response_item" and pt in ("function_call_output", "custom_tool_call_output"):
                tc = tools.get(p.get("call_id"))
                if tc is not None:
                    err = _is_error(p.get("output"))
                    set_result(tc, ts, err)
                    settle_reads(pending, tc.call_id, err)
            elif t == "response_item" and pt == "web_search_call":
                s.tool_calls.append(make_tool_call(s, ref, "web_search", p.get("action"), p.get("id"), ts))
        s.compactions = compacted or context_compacted  # both events can mark one compaction: never add them
        return s


_EXIT_RES = (re.compile(r"^Exit code: (\d+)", re.M), re.compile(r"^Process exited with code (\d+)", re.M))


def _request(text: str) -> str:
    """Codex IDE prefix ("# Context from my IDE setup ... ## My request for Codex:") -> the request itself."""
    head, sep, tail = text.partition("## My request for Codex:")
    return (tail if sep else text).strip()


def _is_error(output) -> bool | None:
    """Error flag of a tool output. Observed shapes: JSON ``{metadata.exit_code}``; text headed by
    ``Exit code: N`` / ``Process exited with code N`` (the header sits in the first lines, a body may quote
    other text); code-mode ``Script completed`` / ``Script failed`` (``Script running`` = still going, unknown);
    ``apply_patch verification failed``. Anything else: unknown (None)."""
    if isinstance(output, list):
        output = text_of(output)
    if not isinstance(output, str):
        return None
    if output.startswith("{"):
        try:
            meta = json.loads(output).get("metadata")
        except (ValueError, AttributeError):
            meta = None
        code = as_int(meta.get("exit_code")) if isinstance(meta, dict) else None
        return None if code is None else code != 0
    if output.startswith("Script failed") or output.startswith("apply_patch verification failed"):
        return True
    if output.startswith("Script completed"):
        return False
    head = "\n".join(output.split("\n", 4)[:4])
    for rx in _EXIT_RES:
        m = rx.search(head)
        if m:
            return int(m.group(1)) != 0
    return None
