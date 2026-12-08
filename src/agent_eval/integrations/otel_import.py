"""Import explicitly supplied local OTLP/JSON GenAI span exports; never connects to a collector.

Input: an ``ExportTraceServiceRequest`` body (``resourceSpans`` / ``scopeSpans`` / ``spans``), as written by
``skivaro telemetry --format otlp``, by the OpenTelemetry collector file exporter (one request per line,
JSONL also accepted) or by SDK file exporters. Output: a ``skivaro.telemetry`` normalized document (validated
against the published schema), usable with ``skivaro telemetry --from-normalized`` and other consumers.

Lossy mapping (deliberate):
  * Event type comes from ``skivaro.event.type`` when present, else ``gen_ai.operation.name``:
    ``chat`` / ``text_completion`` / ``generate_content`` -> ``model_call``, ``execute_tool`` -> ``tool_call``,
    ``invoke_agent`` -> ``session``. Any other span is skipped (counted, listed with its ``source_ref``), never guessed.
  * Unknown values stay ``null``. ``status`` is ``error`` only for status code 2 or an ``error.type`` attribute,
    ``ok`` only for an explicit status code 1, otherwise ``null``: success is never inferred.
  * ``input_tokens`` is Skivaro's *uncached* count: taken from ``skivaro.usage.input_uncached_tokens`` or derived
    as ``gen_ai.usage.input_tokens`` minus both cache counts when all are present; otherwise ``null``. The raw
    OpenTelemetry total is kept as the extra attribute ``otel_input_tokens_total``.
  * ``session_id`` is ``skivaro.session.id``, else ``gen_ai.conversation.id`` / ``session.id``, else the trace id.
    ``is_subagent`` is true only when ``skivaro.is_subagent`` says so. ``cwd_known`` is ``null``.
  * A parent link is kept only when the parent span is itself an imported event of the same trace; links through
    skipped spans are left ``null``. ``parent_relation`` follows the parent/child event types.
  * Timestamps: ``"0"`` nanoseconds is "unset" (``null``); an end flagged ``skivaro.end_time_known=false`` is ``null``.
  * Prompts, responses, tool arguments/results, resource attributes and the original ``source_ref`` of Skivaro
    exports are not copied. ``source_ref`` is ``<file>#<JSON pointer>`` (``<file>:<line>#...`` for JSONL).
  * ``event_id`` is ``skivaro.event.id`` when present, else a stable hash of the trace/span ids.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
from pathlib import Path

from agent_eval.trace import telemetry

_HEX32 = re.compile(r"^[0-9a-f]{32}$")
_HEX16 = re.compile(r"^[0-9a-f]{16}$")
_MODEL_OPS = {"chat", "text_completion", "generate_content"}
_EVENT_TYPES = set(telemetry.EVENT_TYPES)
_ATTR_CODES = {"stringValue": str, "boolValue": bool, "intValue": int, "doubleValue": float}


def _attr_value(value: dict, where: str):
    if not isinstance(value, dict):
        raise ValueError(f"{where}: attribute value must be an object")
    for code in _ATTR_CODES:
        if code in value:
            v = value[code]
            if code == "intValue":
                if isinstance(v, bool) or not (isinstance(v, int) or (isinstance(v, str) and re.fullmatch(r"-?\d+", v))):
                    raise ValueError(f"{where}: intValue must be an integer or integer string")
                return int(v)
            if code == "doubleValue":
                if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
                    raise ValueError(f"{where}: doubleValue must be a finite number")
                return float(v)
            if not isinstance(v, _ATTR_CODES[code]):
                raise ValueError(f"{where}: {code} has the wrong type")
            return v
    return None  # arrays, maps and bytes are not mapped


def _attributes(span: dict, where: str) -> dict:
    items = span.get("attributes", [])
    if not isinstance(items, list):
        raise ValueError(f"{where}: attributes must be an array")
    out = {}
    for i, item in enumerate(items):
        loc = f"{where}/attributes/{i}"
        if not isinstance(item, dict) or not isinstance(item.get("key"), str):
            raise ValueError(f"{loc}: attribute needs a string key")
        value = _attr_value(item.get("value"), loc)
        if value is not None:
            out[item["key"]] = value
    return out


def _nanos(span: dict, key: str, where: str) -> int | None:
    v = span.get(key)
    if v is None:
        return None
    if isinstance(v, bool) or not (isinstance(v, int) or (isinstance(v, str) and v.isdigit())):
        raise ValueError(f"{where}: {key} must be an unsigned integer or integer string")
    n = int(v)
    if n < 0:
        raise ValueError(f"{where}: {key} must not be negative")
    return n or None  # 0 = unset in proto3


def _token(attrs: dict, key: str, where: str) -> int | None:
    v = attrs.get(key)
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, int) or v < 0:
        raise ValueError(f"{where}: {key} must be a non-negative integer")
    return v


def _str(attrs: dict, *keys: str) -> str | None:
    for k in keys:
        v = attrs.get(k)
        if isinstance(v, str) and v:
            return v
    return None


def _num(attrs: dict, key: str, where: str) -> float | None:
    v = attrs.get(key)
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0:
        raise ValueError(f"{where}: {key} must be a non-negative number")
    return v


def _bool(attrs: dict, key: str) -> bool | None:
    v = attrs.get(key)
    return v if isinstance(v, bool) else None


def _event_type(attrs: dict) -> str | None:
    declared = attrs.get("skivaro.event.type")
    if isinstance(declared, str) and declared in _EVENT_TYPES:
        return declared
    op = attrs.get("gen_ai.operation.name")
    if op in _MODEL_OPS:
        return "model_call"
    if op == "execute_tool":
        return "tool_call"
    if op == "invoke_agent":
        return "session"
    return None


def _attributes_for(typ: str, a: dict, span_name: str | None, where: str) -> tuple[dict, str | None]:
    if typ == "model_call":
        total = _token(a, "gen_ai.usage.input_tokens", where)
        read = _token(a, "gen_ai.usage.cache_read.input_tokens", where)
        write = _token(a, "gen_ai.usage.cache_creation.input_tokens", where)
        uncached = _token(a, "skivaro.usage.input_uncached_tokens", where)
        if uncached is None and None not in (total, read, write):
            uncached = total - read - write
            if uncached < 0:
                raise ValueError(f"{where}: cache token counts exceed gen_ai.usage.input_tokens")
        model = _str(a, "gen_ai.request.model", "gen_ai.response.model")
        return {"model": model, "provider": _str(a, "gen_ai.provider.name", "gen_ai.system"),
                "kind": _str(a, "skivaro.model_call.kind"), "input_tokens": uncached,
                "output_tokens": _token(a, "gen_ai.usage.output_tokens", where), "cache_read_tokens": read,
                "cache_write_tokens": write, "reasoning_tokens": _token(a, "gen_ai.usage.reasoning.output_tokens", where),
                "cost_usd": _num(a, "skivaro.cost_usd_logged", where), "ttft_ms": _num(a, "skivaro.ttft_ms", where),
                "otel_input_tokens_total": total}, model
    if typ == "tool_call":
        name = _str(a, "gen_ai.tool.name")
        return {"tool_name": name, "tool_category": _str(a, "skivaro.tool.category"),
                "call_id": _str(a, "gen_ai.tool.call.id"), "args_hash": _str(a, "skivaro.tool.args_hash")}, name
    if typ == "skill_read":
        skill = _str(a, "skivaro.skill.name")
        return {"skill": skill, "via": _str(a, "skivaro.skill.via"), "intent": _str(a, "skivaro.skill.intent"),
                "outcome": _str(a, "skivaro.skill.outcome"), "call_id": _str(a, "gen_ai.tool.call.id")}, skill
    compactions = _token(a, "skivaro.compactions", where)
    return {"runtime": _str(a, "skivaro.runtime"), "cwd_known": None, "is_subagent": _bool(a, "skivaro.is_subagent"),
            "parent_session_id": _str(a, "skivaro.parent_session_id"), "agent_name": _str(a, "gen_ai.agent.name"),
            "agent_source": _str(a, "skivaro.agent.name_source"), "compactions": compactions,
            "runtime_version": _str(a, "skivaro.runtime_version")}, span_name


def _spans(data: dict, source: str, prefix: str):
    rs = data.get("resourceSpans")
    if not isinstance(rs, list):
        raise ValueError(f"{source}: expected an OTLP/JSON object with a resourceSpans array")
    for i, resource in enumerate(rs):
        where = f"{source}#{prefix}/resourceSpans/{i}"
        if not isinstance(resource, dict) or not isinstance(resource.get("scopeSpans", []), list):
            raise ValueError(f"{where}: resourceSpans entry needs a scopeSpans array")
        for j, scope in enumerate(resource.get("scopeSpans", [])):
            loc = f"{where}/scopeSpans/{j}"
            if not isinstance(scope, dict) or not isinstance(scope.get("spans", []), list):
                raise ValueError(f"{loc}: scopeSpans entry needs a spans array")
            for k, span in enumerate(scope.get("spans", [])):
                if not isinstance(span, dict):
                    raise ValueError(f"{loc}/spans/{k}: span must be an object")
                yield span, f"{loc}/spans/{k}"


def convert(requests: list[tuple[dict, str]]) -> tuple[dict, list[str]]:
    """Convert ``(request, ref_prefix)`` pairs into ``(normalized document, skipped span source_refs)``.

    ``ref_prefix`` is ``"<file>"`` or ``"<file>:<line>"``. Raises ValueError on malformed input.
    """
    drafts, skipped = [], []
    for data, source in requests:
        if not isinstance(data, dict):
            raise ValueError(f"{source}: expected a JSON object")
        for span, where in _spans(data, source, ""):
            ref = where
            trace, sid = span.get("traceId"), span.get("spanId")
            if not isinstance(trace, str) or not _HEX32.match(trace) or set(trace) == {"0"}:
                raise ValueError(f"{ref}: traceId must be 32 lowercase hex characters, not all zero")
            if not isinstance(sid, str) or not _HEX16.match(sid) or set(sid) == {"0"}:
                raise ValueError(f"{ref}: spanId must be 16 lowercase hex characters, not all zero")
            parent = span.get("parentSpanId") or None
            if parent is not None and (not isinstance(parent, str) or not _HEX16.match(parent)):
                raise ValueError(f"{ref}: parentSpanId must be 16 lowercase hex characters")
            name = span.get("name")
            if name is not None and not isinstance(name, str):
                raise ValueError(f"{ref}: name must be a string")
            attrs = _attributes(span, ref)
            start, end = _nanos(span, "startTimeUnixNano", ref), _nanos(span, "endTimeUnixNano", ref)
            if attrs.get("skivaro.start_time_known") is False:
                start = None
            if attrs.get("skivaro.end_time_known") is False or start is None:
                end = None
            if start is not None and end is not None and end < start:
                raise ValueError(f"{ref}: endTimeUnixNano precedes startTimeUnixNano")
            status = span.get("status", {})
            if not isinstance(status, dict):
                raise ValueError(f"{ref}: status must be an object")
            code = status.get("code", 0)
            if code in ("STATUS_CODE_ERROR", 2):
                st = "error"
            elif code in ("STATUS_CODE_OK", 1):
                st = "ok"
            elif code in ("STATUS_CODE_UNSET", 0, None):
                st = "error" if "error.type" in attrs else None
            else:
                raise ValueError(f"{ref}: unsupported status code {code!r}")
            typ = _event_type(attrs)
            if typ is None:
                skipped.append(ref)
                continue
            extra, ename = _attributes_for(typ, attrs, name, ref)
            session = _str(attrs, "skivaro.session.id", "gen_ai.conversation.id", "session.id") or trace
            eid = _str(attrs, "skivaro.event.id") or "evt_" + hashlib.sha256(f"{trace}\0{sid}".encode()).hexdigest()[:16]
            drafts.append({"event_id": eid, "type": typ, "session_id": session, "trace_id": trace, "span_id": sid,
                           "_parent": parent, "source_ref": ref, "start": start, "end": end, "name": ename,
                           "status": st, "is_subagent": attrs.get("skivaro.is_subagent") is True,
                           "attributes": extra})
    by_span = {(d["trace_id"], d["span_id"]): d for d in drafts}
    if len(by_span) != len(drafts):
        raise ValueError("duplicate (traceId, spanId) in input")
    events = []
    for d in drafts:
        parent = by_span.get((d["trace_id"], d["_parent"])) if d["_parent"] else None
        if parent is not None and parent is not d:
            relation = ("parent_session" if d["type"] == "session" else
                        "tool_call" if parent["type"] == "tool_call" else "session")
        else:
            parent, relation = None, None
        start, end = d["start"], d["end"]
        events.append({
            "event_id": d["event_id"], "type": d["type"], "session_id": d["session_id"], "trace_id": d["trace_id"],
            "span_id": d["span_id"], "parent_event_id": parent["event_id"] if parent else None,
            "parent_relation": relation, "source_ref": d["source_ref"],
            "ts": None if start is None else start / 1e9, "end_ts": None if end is None else end / 1e9,
            "duration_ms": None if start is None or end is None else (end - start) / 1e6,
            "name": d["name"], "status": d["status"], "is_subagent": d["is_subagent"],
            "attributes": d["attributes"]})
    doc = {"schema": telemetry.SCHEMA_ID, "schema_version": telemetry.SCHEMA_VERSION,
           "generated_by": "skivaro otel-import", "events": events}
    errs = telemetry.validate(doc)
    if errs:
        raise ValueError("imported spans do not form a valid normalized document: " + "; ".join(errs[:5]))
    return doc, skipped


def _reject_constant(value):
    raise ValueError("non-finite JSON number")


def load(path: str) -> list[tuple[dict, str]]:
    """Read one OTLP/JSON file, or a JSONL file with one request per line."""
    text = Path(path).read_text(encoding="utf-8")
    try:
        return [(json.loads(text, parse_constant=_reject_constant), path)]
    except ValueError as whole:
        lines = [(n, ln) for n, ln in enumerate(text.splitlines(), 1) if ln.strip()]
        if len(lines) < 2:
            raise ValueError(f"invalid JSON: {whole}") from None
        out = []
        for n, ln in lines:
            try:
                out.append((json.loads(ln, parse_constant=_reject_constant), f"{path}:{n}"))
            except ValueError as e:
                raise ValueError(f"{path}:{n}: invalid JSON: {e}") from None
        return out


def cmd_import(args) -> int:
    try:
        doc, skipped = convert(load(args.path))
        text = json.dumps(doc, indent=2, allow_nan=False) + "\n"
        if args.output:
            Path(args.output).write_text(text, encoding="utf-8")
        else:
            sys.stdout.write(text)
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"error: cannot import local OTLP JSON: {exc}", file=sys.stderr)
        return 2
    print(f"imported {len(doc['events'])} events; skipped {len(skipped)} spans without a recognised GenAI/Skivaro "
          "operation", file=sys.stderr)
    return 0


def register(subparsers) -> argparse.ArgumentParser:
    """Register the local-file-only OTLP import command with a parent CLI."""
    parser = subparsers.add_parser("otel-import", help="import a local OTLP/JSON GenAI span export (offline)")
    parser.add_argument("path", metavar="FILE", help="explicit local OTLP/JSON (or JSONL) file; no network")
    parser.add_argument("-o", "--output", help="write normalized telemetry to a local file (default: stdout)")
    parser.set_defaults(fn=cmd_import)
    return parser
