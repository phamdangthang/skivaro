"""Offline telemetry export: normalized events, OTLP JSON and Langfuse ingestion JSON (PLAN sections 6-7).

Everything here is file-in / file-out: no network, no SDK, no dependency. Nothing is ever sent anywhere.

Normalized event document (``skivaro.telemetry`` v1, see :func:`json_schema`)
    One flat list of events built from parsed sessions: ``session``, ``model_call``, ``tool_call`` and
    ``skill_read``. Each event carries ``source_ref`` (``<path>:<line>`` of the raw log), ``parent_event_id``
    (only when the link is known) and ``attributes``. Unknown values are ``null``; they are never replaced
    by 0 and no prompt / response / command / file target text is exported.

OTLP JSON (``export_otlp``)
    Spans of the OTLP/JSON trace protocol, using OpenTelemetry GenAI attribute names (``gen_ai.operation.name``,
    ``gen_ai.usage.*`` ...) where the semantics match and ``skivaro.*`` attributes otherwise. Unknown attributes are
    omitted (OTLP has no null). A span whose timestamp the log did not record is written with ``"0"`` nanoseconds
    (proto3 "unset") and ``skivaro.start_time_known=false``; an unknown end time is written equal to the start
    with ``skivaro.end_time_known=false``.

Langfuse (``export_langfuse``)
    A batch for Langfuse's public ingestion API (``trace-create`` / ``span-create`` / ``generation-create`` /
    ``event-create``), written to a file for the user to import themselves.

Promptfoo is deliberately not exported: its assertions (``trajectory:*``, ``tool-used`` ...) are *expectations*
and deriving them from one observed run would invent a spec. Use the normalized events as the data source.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from agent_eval.schema import Session
from agent_eval.schema import tool_category

SCHEMA_ID = "skivaro.telemetry"
SCHEMA_VERSION = "1.0"
EVENT_TYPES = ("session", "model_call", "tool_call", "skill_read")
STATUSES = ("ok", "error", None)

# Attribute keys every event of a type must carry (value may be null).
ATTRIBUTE_KEYS = {
    "session": ("runtime", "cwd_known", "is_subagent", "parent_session_id", "agent_name", "agent_source",
                "compactions", "runtime_version"),
    "model_call": ("model", "provider", "kind", "input_tokens", "output_tokens", "cache_read_tokens",
                   "cache_write_tokens", "reasoning_tokens", "cost_usd", "ttft_ms"),
    "tool_call": ("tool_name", "tool_category", "call_id", "args_hash"),
    "skill_read": ("skill", "via", "intent", "outcome", "call_id"),
}


# ------------------------------------------------------------------ schema
def json_schema() -> dict:
    """Published JSON Schema (draft 2020-12) of the normalized document."""
    nullable = lambda *t: {"type": [*t, "null"]}  # noqa: E731
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "https://skivaro.dev/schemas/telemetry-1.0.json",
        "title": "skivaro normalized telemetry events",
        "type": "object",
        "required": ["schema", "schema_version", "events"],
        "additionalProperties": False,
        "properties": {
            "schema": {"const": SCHEMA_ID},
            "schema_version": {"const": SCHEMA_VERSION},
            "generated_by": nullable("string"),
            "events": {"type": "array", "items": {"$ref": "#/$defs/event"}},
        },
        "$defs": {
            "event": {
                "type": "object",
                "required": ["event_id", "type", "session_id", "trace_id", "span_id", "parent_event_id",
                             "parent_relation", "source_ref", "ts", "end_ts", "duration_ms", "name", "status",
                             "is_subagent", "attributes"],
                "additionalProperties": False,
                "properties": {
                    "event_id": {"type": "string", "minLength": 1},
                    "type": {"enum": list(EVENT_TYPES)},
                    "session_id": {"type": "string"},
                    "trace_id": {"type": "string", "pattern": "^[0-9a-f]{32}$"},
                    "span_id": {"type": "string", "pattern": "^[0-9a-f]{16}$"},
                    "parent_event_id": nullable("string"),
                    "parent_relation": {"enum": ["session", "tool_call", "parent_session", None]},
                    "source_ref": nullable("string"),
                    "ts": {"type": ["number", "null"], "description": "epoch seconds; null = not logged"},
                    "end_ts": {"type": ["number", "null"]},
                    "duration_ms": {"type": ["number", "null"], "minimum": 0},
                    "name": nullable("string"),
                    "status": {"enum": ["ok", "error", None], "description": "null = runtime does not say"},
                    "is_subagent": {"type": "boolean"},
                    "attributes": {"type": "object"},
                },
            }
        },
    }


def _type_ok(v, t: str) -> bool:
    if t == "null":
        return v is None
    if t == "boolean":
        return isinstance(v, bool)
    if t == "string":
        return isinstance(v, str)
    if t == "integer":
        return isinstance(v, int) and not isinstance(v, bool)
    if t == "number":
        return isinstance(v, (int, float)) and not isinstance(v, bool)
    if t == "array":
        return isinstance(v, list)
    if t == "object":
        return isinstance(v, dict)
    return False


def _check(v, sch: dict, root: dict, path: str, errs: list[str]) -> None:
    import re

    if "$ref" in sch:
        node = root
        for part in sch["$ref"].lstrip("#/").split("/"):
            node = node[part]
        return _check(v, node, root, path, errs)
    if "const" in sch and v != sch["const"]:
        errs.append(f"{path}: expected {sch['const']!r}, got {v!r}")
        return
    if "enum" in sch and v not in sch["enum"]:
        errs.append(f"{path}: {v!r} not in {sch['enum']}")
        return
    if "type" in sch:
        ts = sch["type"] if isinstance(sch["type"], list) else [sch["type"]]
        if not any(_type_ok(v, t) for t in ts):
            errs.append(f"{path}: expected {'|'.join(ts)}, got {type(v).__name__}")
            return
    if isinstance(v, str):
        if len(v) < sch.get("minLength", 0):
            errs.append(f"{path}: too short")
        if "pattern" in sch and not re.search(sch["pattern"], v):
            errs.append(f"{path}: {v!r} does not match {sch['pattern']}")
    if isinstance(v, (int, float)) and not isinstance(v, bool) and "minimum" in sch and v < sch["minimum"]:
        errs.append(f"{path}: {v} < {sch['minimum']}")
    if isinstance(v, dict):
        for k in sch.get("required", []):
            if k not in v:
                errs.append(f"{path}: missing required {k!r}")
        props = sch.get("properties", {})
        for k, x in v.items():
            if k in props:
                _check(x, props[k], root, f"{path}.{k}", errs)
            elif sch.get("additionalProperties") is False:
                errs.append(f"{path}: unexpected property {k!r}")
    if isinstance(v, list) and "items" in sch:
        for i, x in enumerate(v):
            _check(x, sch["items"], root, f"{path}[{i}]", errs)


def validate(doc) -> list[str]:
    """Schema + referential checks of a normalized document. Empty list = valid."""
    sch = json_schema()
    errs: list[str] = []
    _check(doc, sch, sch, "$", errs)
    if errs:
        return errs
    ids: dict[str, dict] = {}
    for i, e in enumerate(doc["events"]):
        if e["event_id"] in ids:
            errs.append(f"$.events[{i}]: duplicate event_id {e['event_id']!r}")
        ids[e["event_id"]] = e
        missing = [k for k in ATTRIBUTE_KEYS[e["type"]] if k not in e["attributes"]]
        if missing:
            errs.append(f"$.events[{i}].attributes: missing {missing} for {e['type']}")
        if e["end_ts"] is not None and e["ts"] is not None and e["end_ts"] < e["ts"]:
            errs.append(f"$.events[{i}]: end_ts before ts")
        if (e["parent_event_id"] is None) != (e["parent_relation"] is None):
            errs.append(f"$.events[{i}]: parent_event_id and parent_relation must be set together")
    for i, e in enumerate(doc["events"]):
        p = e["parent_event_id"]
        if p is not None and p not in ids:
            errs.append(f"$.events[{i}]: parent_event_id {p!r} not in document")
        elif p is not None and ids[p]["trace_id"] != e["trace_id"]:
            errs.append(f"$.events[{i}]: parent is in a different trace")
    return errs


# ------------------------------------------------------------------ normalization
def _h(*parts: str, n: int) -> str:
    return hashlib.sha256("\x00".join(parts).encode()).hexdigest()[:n]


def _session_parents(sessions: list[Session]) -> list[int | None]:
    """Resolve only unambiguous parent links, using runtime-specific log layouts."""
    paths: dict[tuple[str, Path], list[int]] = {}
    ids: dict[tuple[str, str], list[int]] = {}
    for i, session in enumerate(sessions):
        paths.setdefault((session.runtime, Path(session.path).resolve()), []).append(i)
        ids.setdefault((session.runtime, session.id), []).append(i)
    parents: list[int | None] = []
    for i, session in enumerate(sessions):
        if not session.parent_id:
            parents.append(None)
            continue
        path = Path(session.path)
        if session.runtime == "omp" and session.is_subagent:
            parent_path = path.parent.with_suffix(".jsonl")
            candidates = paths.get((session.runtime, parent_path.resolve()), []) if (
                parent_path.stem == session.parent_id
            ) else []
        elif session.runtime == "claude" and session.is_subagent:
            parent_dir = path.parent.parent
            parent_path = parent_dir.with_suffix(".jsonl")
            candidates = paths.get((session.runtime, parent_path.resolve()), []) if (
                path.parent.name == "subagents" and parent_dir.name == session.parent_id
            ) else []
        else:
            candidates = ids.get((session.runtime, session.parent_id), [])
        parents.append(candidates[0] if len(candidates) == 1 and candidates[0] != i else None)
    # Cycles cannot represent a valid span hierarchy; leave all links in a cycle unknown.
    for i in range(len(sessions)):
        chain: list[int] = []
        current: int | None = i
        while current is not None and current not in chain:
            chain.append(current)
            current = parents[current]
        if current is not None:
            for member in chain[chain.index(current):]:
                parents[member] = None
    return parents


def _root_session_index(index: int, parents: list[int | None]) -> int:
    while parents[index] is not None:
        index = parents[index]
    return index


def _end(ts: float | None, dur: float | None) -> float | None:
    return ts + dur / 1000.0 if ts is not None and dur is not None else None


def _status(is_error: bool | None) -> str | None:
    return None if is_error is None else ("error" if is_error else "ok")


def normalize(sessions: list[Session], generated_by: str | None = "skivaro") -> dict:
    """Sessions -> normalized event document (deterministic: same input, same ids)."""
    parents = _session_parents(sessions)
    events: list[dict] = []
    session_events = ["evt_" + _h(s.id, s.path, "session", str(i), n=16)
                      for i, s in enumerate(sessions)]
    for si, s in enumerate(sessions):
        root = sessions[_root_session_index(si, parents)]
        trace = _h(root.runtime, str(Path(root.path).resolve()), root.id, n=32)
        sev = session_events[si]
        parent = parents[si]
        events.append(_event(
            sev, "session", s, trace, session_events[parent] if parent is not None else None,
            "parent_session" if parent is not None else None,
            f"{s.path}", s.start, s.end, (s.end - s.start) * 1000.0 if s.start is not None and s.end is not None
            else None, f"{s.runtime} session", None, {
                "runtime": s.runtime, "cwd_known": s.cwd is not None, "is_subagent": s.is_subagent,
                "parent_session_id": s.parent_id, "agent_name": s.agent_name, "agent_source": s.agent_source,
                "compactions": s.compactions, "runtime_version": s.runtime_version}))
        tool_ev: dict[str, str] = {}
        for i, t in enumerate(s.tool_calls):
            teid = "evt_" + _h(s.id, s.path, "tool_call", str(i), t.source_ref, n=16)
            if t.call_id and t.call_id not in tool_ev:
                tool_ev[t.call_id] = teid
            events.append(_event(
                teid, "tool_call", s, trace, sev, "session", t.source_ref, t.ts, _end(t.ts, t.duration_ms),
                t.duration_ms, t.name, _status(t.is_error), {
                    "tool_name": t.name, "tool_category": tool_category(t.name), "call_id": t.call_id,
                    "args_hash": t.args_hash}, sub=t.is_subagent))
        for i, m in enumerate(s.model_calls):
            events.append(_event(
                "evt_" + _h(s.id, s.path, "model_call", str(i), m.source_ref, n=16),
                "model_call", s, trace, sev, "session", m.source_ref, m.ts, _end(m.ts, m.duration_ms),
                m.duration_ms, m.model, _status(m.is_error), {
                    "model": m.model, "provider": m.provider, "kind": m.kind, "input_tokens": m.input,
                    "output_tokens": m.output, "cache_read_tokens": m.cache_read,
                    "cache_write_tokens": m.cache_write, "reasoning_tokens": m.reasoning,
                    "cost_usd": m.cost_usd, "ttft_ms": m.ttft_ms}, sub=m.is_subagent))
        for i, r in enumerate(s.skill_reads):
            link = tool_ev.get(r.call_id) if r.call_id else None
            events.append(_event(
                "evt_" + _h(s.id, s.path, "skill_read", str(i), r.source_ref, n=16),
                "skill_read", s, trace, link or sev, "tool_call" if link else "session", r.source_ref,
                None, None, None, r.skill, {"ok": "ok", "failed": "error"}.get(r.outcome), {
                    "skill": r.skill, "via": r.via, "intent": r.intent, "outcome": r.outcome,
                    "call_id": r.call_id}, sub=r.is_subagent))
    return {"schema": SCHEMA_ID, "schema_version": SCHEMA_VERSION, "generated_by": generated_by, "events": events}


def _event(eid, typ, s, trace, parent, rel, ref, ts, end_ts, dur, name, status, attrs, sub=None) -> dict:
    return {
        "event_id": eid, "type": typ, "session_id": s.id, "trace_id": trace, "span_id": _h(eid, n=16),
        "parent_event_id": parent, "parent_relation": rel, "source_ref": ref, "ts": ts, "end_ts": end_ts,
        "duration_ms": dur, "name": name, "status": status,
        "is_subagent": s.is_subagent if sub is None else bool(sub or s.is_subagent), "attributes": attrs,
    }


# ------------------------------------------------------------------ OTLP JSON
def _anyval(v) -> dict:
    if isinstance(v, bool):
        return {"boolValue": v}
    if isinstance(v, int):
        return {"intValue": str(v)}
    if isinstance(v, float):
        return {"doubleValue": v}
    return {"stringValue": str(v)}


def _attrs(d: dict) -> list[dict]:
    return [{"key": k, "value": _anyval(v)} for k, v in d.items() if v is not None]


def _nano(t: float | None) -> str:
    return "0" if t is None else str(int(round(t * 1e6)) * 1000)


def _ensure_events_valid(doc: dict) -> None:
    errs = validate(doc)
    if errs:
        raise ValueError("invalid normalized telemetry: " + "; ".join(errs[:5]))


def _usage_attrs(a: dict) -> dict:
    out = {"skivaro.usage.input_uncached_tokens": a["input_tokens"],
           "gen_ai.usage.output_tokens": a["output_tokens"],
           "gen_ai.usage.cache_read.input_tokens": a["cache_read_tokens"],
           "gen_ai.usage.cache_creation.input_tokens": a["cache_write_tokens"],
           "gen_ai.usage.reasoning.output_tokens": a["reasoning_tokens"]}
    # OTel's gen_ai.usage.input_tokens includes cached tokens; ours is uncached, so sum only when fully known.
    if a["input_tokens"] is not None and a["cache_read_tokens"] is not None and a["cache_write_tokens"] is not None:
        out["gen_ai.usage.input_tokens"] = a["input_tokens"] + a["cache_read_tokens"] + a["cache_write_tokens"]
    return out


def export_otlp(doc: dict) -> dict:
    """Normalized document -> OTLP/JSON ``ExportTraceServiceRequest`` body."""
    _ensure_events_valid(doc)
    ids = {e["event_id"]: e for e in doc["events"]}
    spans = []
    for e in doc["events"]:
        a, typ = e["attributes"], e["type"]
        base: dict = {"skivaro.event.type": typ, "skivaro.event.id": e["event_id"],
                      "skivaro.session.id": e["session_id"], "skivaro.source_ref": e["source_ref"],
                      "skivaro.is_subagent": e["is_subagent"], "skivaro.runtime": None}
        kind = 1
        if typ == "model_call":
            kind = 3
            base.update({"gen_ai.operation.name": "chat", "gen_ai.request.model": a["model"],
                         "gen_ai.provider.name": a["provider"], "skivaro.model_call.kind": a["kind"],
                         "skivaro.cost_usd_logged": a["cost_usd"], "skivaro.ttft_ms": a["ttft_ms"]})
            base.update(_usage_attrs(a))
            name = f"chat {a['model']}" if a["model"] else "chat"
        elif typ == "tool_call":
            base.update({"gen_ai.operation.name": "execute_tool", "gen_ai.tool.name": a["tool_name"],
                         "gen_ai.tool.call.id": a["call_id"], "skivaro.tool.category": a["tool_category"],
                         "skivaro.tool.args_hash": a["args_hash"]})
            name = f"execute_tool {a['tool_name']}"
        elif typ == "skill_read":
            base.update({"skivaro.skill.name": a["skill"], "skivaro.skill.via": a["via"],
                         "skivaro.skill.intent": a["intent"], "skivaro.skill.outcome": a["outcome"],
                         "gen_ai.tool.call.id": a["call_id"]})
            name = f"skill_read {a['skill']}"
        else:
            base.update({"skivaro.runtime": a["runtime"], "skivaro.parent_session_id": a["parent_session_id"],
                         "skivaro.compactions": a["compactions"], "skivaro.runtime_version": a["runtime_version"]})
            if e["is_subagent"]:
                base.update({"gen_ai.operation.name": "invoke_agent", "gen_ai.agent.name": a["agent_name"],
                             "skivaro.agent.name_source": a["agent_source"]})
                name = f"invoke_agent {a['agent_name']}" if a["agent_name"] else "invoke_agent"
            else:
                name = f"session {a['runtime']}"
        start, end = e["ts"], e["end_ts"]
        base["skivaro.start_time_known"] = start is not None
        if start is not None and end is None:
            base["skivaro.end_time_known"] = False
            end = start
        span: dict = {"traceId": e["trace_id"], "spanId": e["span_id"], "name": name, "kind": kind,
                      "startTimeUnixNano": _nano(start), "endTimeUnixNano": _nano(end if start is not None else None),
                      "attributes": _attrs(base)}
        if e["parent_event_id"]:
            span["parentSpanId"] = ids[e["parent_event_id"]]["span_id"]
        st = e["status"]
        span["status"] = {"code": 2 if st == "error" else 1 if st == "ok" else 0}
        spans.append(span)
    return {"resourceSpans": [{
        "resource": {"attributes": _attrs({"service.name": "skivaro", "skivaro.schema": f"{SCHEMA_ID}/{SCHEMA_VERSION}"})},
        "scopeSpans": [{"scope": {"name": "skivaro.telemetry", "version": SCHEMA_VERSION}, "spans": spans}]}]}


# ------------------------------------------------------------------ Langfuse
def _iso(t: float | None) -> str | None:
    return None if t is None else datetime.fromtimestamp(t, timezone.utc).isoformat().replace("+00:00", "Z")


def export_langfuse(doc: dict, exported_at: str | None = None) -> dict:
    """Normalized document -> Langfuse ingestion batch (``{"batch": [...]}``), for manual import.

    The envelope ``timestamp`` is required by Langfuse; when an event has no logged time it is the export
    time (``exported_at``), while the body keeps ``startTime`` absent.
    """
    _ensure_events_valid(doc)
    now = exported_at or datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    ids = {e["event_id"]: e for e in doc["events"]}
    batch: list[dict] = []
    seen: set[str] = set()
    for e in doc["events"]:
        a, typ = e["attributes"], e["type"]
        if e["trace_id"] not in seen:
            seen.add(e["trace_id"])
            batch.append({"id": "tr_" + e["trace_id"], "type": "trace-create", "timestamp": now,
                          "body": {"id": e["trace_id"], "name": "skivaro trace",
                                   "metadata": {"skivaro_schema": f"{SCHEMA_ID}/{SCHEMA_VERSION}"}}})
        body: dict = {"id": e["span_id"], "traceId": e["trace_id"],
                      "metadata": {"source_ref": e["source_ref"], "event_id": e["event_id"],
                                   "session_id": e["session_id"], "is_subagent": e["is_subagent"]}}
        if e["parent_event_id"]:
            body["parentObservationId"] = ids[e["parent_event_id"]]["span_id"]
        if e["ts"] is not None:
            body["startTime"] = _iso(e["ts"])
        if e["end_ts"] is not None:
            body["endTime"] = _iso(e["end_ts"])
        if e["status"] == "error":
            body["level"] = "ERROR"
        if typ == "model_call":
            kind, body["name"], body["model"] = "generation-create", e["name"] or "chat", a["model"]
            usage = {"input": a["input_tokens"], "output": a["output_tokens"],
                     "cache_read_input_tokens": a["cache_read_tokens"],
                     "cache_creation_input_tokens": a["cache_write_tokens"],
                     "reasoning_tokens": a["reasoning_tokens"]}
            usage = {k: v for k, v in usage.items() if v is not None}
            if usage:
                body["usageDetails"] = usage
            if a["cost_usd"] is not None:
                body["costDetails"] = {"total": a["cost_usd"]}
            body["metadata"].update({"provider": a["provider"], "kind": a["kind"], "ttft_ms": a["ttft_ms"]})
        elif typ == "tool_call":
            kind, body["name"] = "span-create", f"tool:{a['tool_name']}"
            body["metadata"].update({"call_id": a["call_id"], "args_hash": a["args_hash"],
                                     "tool_category": a["tool_category"]})
        elif typ == "skill_read":
            kind, body["name"] = "event-create", f"skill:{a['skill']}"
            body["metadata"].update({k: a[k] for k in ("via", "intent", "outcome", "call_id")})
        else:
            kind, body["name"] = "span-create", f"agent:{a['agent_name']}" if e["is_subagent"] and a["agent_name"] \
                else e["name"]
            body["metadata"].update({"runtime": a["runtime"], "parent_session_id": a["parent_session_id"]})
        batch.append({"id": "ob_" + e["span_id"], "type": kind, "timestamp": body.get("startTime", now),
                      "body": body})
    return {"batch": batch}


# ------------------------------------------------------------------ CLI
def _load_sessions(args) -> list[Session] | int:
    from agent_eval.trace.adapters import GenericAdapter
    from agent_eval.trace.adapters import builtin_adapters
    from agent_eval.trace.adapters import sniff_adapter

    adapters = builtin_adapters()
    if args.adapter:
        try:
            g = GenericAdapter.from_file(args.adapter)
        except (OSError, ValueError) as e:
            print(f"error: invalid adapter spec: {e}", file=sys.stderr)
            return 2
        adapters = {g.name: g}
    if args.runtime != "auto" and args.runtime not in adapters:
        print(f"error: unknown runtime {args.runtime!r}; available: {', '.join(adapters)}", file=sys.stderr)
        return 2
    jobs = []
    if args.path:
        for p in args.path:
            first = adapters[args.runtime] if args.runtime != "auto" else next(iter(adapters.values()))
            for f in first.discover([Path(p).expanduser()]):
                ad = adapters[args.runtime] if args.runtime != "auto" else sniff_adapter(f, adapters)
                if ad is None:
                    print(f"skip (unknown format): {f}", file=sys.stderr)
                    continue
                jobs.append((ad, f))
    else:
        for name in (adapters if args.runtime == "auto" else [args.runtime]):
            if adapters[name].detect():
                jobs += [(adapters[name], f) for f in adapters[name].discover()]
    if args.limit:
        jobs = jobs[-args.limit:]
    have = {f.resolve() for _, f in jobs}
    for ad, f in list(jobs):
        for child in ad.related_files(f):
            if child.resolve() not in have:
                have.add(child.resolve())
                jobs.append((ad, child))
    if not jobs:
        print("no trace files found (try `skivaro doctor`)", file=sys.stderr)
        return 2
    return [ad.parse(f) for ad, f in jobs]


def cmd_telemetry(args) -> int:
    if args.print_schema:
        text = json.dumps(json_schema(), indent=2)
    else:
        if args.from_normalized:
            try:
                doc = json.loads(Path(args.from_normalized).read_text(encoding="utf-8"))
            except (OSError, ValueError) as e:
                print(f"error: cannot read {args.from_normalized}: {e}", file=sys.stderr)
                return 2
        else:
            sessions = _load_sessions(args)
            if isinstance(sessions, int):
                return sessions
            doc = normalize(sessions)
        errs = validate(doc)
        if errs:
            print("invalid normalized telemetry:\n  " + "\n  ".join(errs[:20]), file=sys.stderr)
            return 1
        if args.validate:
            print(f"ok: {len(doc['events'])} events valid against {SCHEMA_ID} {SCHEMA_VERSION}", file=sys.stderr)
            return 0
        out = {"normalized": lambda: doc, "otlp": lambda: export_otlp(doc),
               "langfuse": lambda: export_langfuse(doc)}[args.format]()
        text = json.dumps(out, indent=2)
    if args.output:
        Path(args.output).write_text(text + "\n", encoding="utf-8")
    else:
        print(text)
    return 0


def register(subparsers) -> argparse.ArgumentParser:
    """Add the ``telemetry`` command to an argparse subparsers action (parent CLI integration)."""
    p = subparsers.add_parser(
        "telemetry", help="export normalized events / OTLP JSON / Langfuse batch from trace logs (offline)")
    p.add_argument("--runtime", default="auto")
    p.add_argument("--path", action="append", help="file or directory of logs (repeatable); default: runtime roots")
    p.add_argument("--adapter", help="JSON spec of a custom runtime (declarative, never executed)")
    p.add_argument("--limit", type=int, help="most recent N files")
    p.add_argument("--from-normalized", metavar="FILE", help="convert an existing normalized JSON instead of parsing logs")
    p.add_argument("--format", choices=["normalized", "otlp", "langfuse"], default="normalized")
    p.add_argument("--validate", action="store_true", help="only validate the normalized events against the schema")
    p.add_argument("--print-schema", action="store_true", help="print the published JSON Schema and exit")
    p.add_argument("-o", "--output")
    p.set_defaults(fn=cmd_telemetry)
    return p
