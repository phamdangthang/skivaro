"""Import explicitly supplied local Langfuse JSON; never connects or handles credentials.

Accepts a trace object, a list of traces, a Langfuse trace-list envelope
(``data``), or a Langfuse ingestion ``batch`` of create events. The result is
an intentionally lossless-in-identity, not payload, history: generic spans are
not mislabeled as tool calls, and absent status and usage stay unknown. Input,
output, metadata and credentials are deliberately not copied.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import datetime
from pathlib import Path


_TYPES = {"GENERATION", "SPAN", "EVENT"}
_CREATE_TYPES = {"generation-create": "GENERATION", "span-create": "SPAN", "event-create": "EVENT"}
_USAGE_FIELDS = ("input", "output", "total", "cache_read_input_tokens", "cache_creation_input_tokens", "reasoning_tokens")


def _string(obj: dict, key: str, where: str, *, required: bool = False) -> str | None:
    value = obj.get(key)
    if value is None and not required:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{where}: {key} must be a non-empty string")
    return value


def _time(obj: dict, key: str, where: str) -> str | None:
    value = _string(obj, key, where)
    if value is None:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError
    except ValueError:
        raise ValueError(f"{where}: {key} must be an ISO 8601 timestamp with timezone") from None
    return value


def _usage(obj: dict, where: str) -> dict | None:
    usage = obj.get("usageDetails")
    if usage is None:
        return None
    if not isinstance(usage, dict):
        raise ValueError(f"{where}: usageDetails must be an object")
    result = {}
    for key in _USAGE_FIELDS:
        if key in usage and usage[key] is not None:
            value = usage[key]
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
                raise ValueError(f"{where}: usageDetails.{key} must be a non-negative number")
            result[key] = value
    return result or None


def _observation(obj: dict, where: str, trace_id: str, kind: str | None = None) -> dict:
    oid = _string(obj, "id", where, required=True)
    actual_trace = _string(obj, "traceId", where)
    if actual_trace is not None and actual_trace != trace_id:
        raise ValueError(f"{where}: traceId does not match its trace")
    kind = kind or _string(obj, "type", where, required=True)
    if kind not in _TYPES:
        raise ValueError(f"{where}: unsupported observation type")
    start, end = _time(obj, "startTime", where), _time(obj, "endTime", where)
    if start and end and datetime.fromisoformat(end.replace("Z", "+00:00")) < datetime.fromisoformat(start.replace("Z", "+00:00")):
        raise ValueError(f"{where}: endTime precedes startTime")
    level = _string(obj, "level", where)
    if level is not None and level not in ("DEBUG", "DEFAULT", "WARNING", "ERROR"):
        raise ValueError(f"{where}: unsupported level")
    return {"id": oid, "trace_id": trace_id, "parent_id": _string(obj, "parentObservationId", where),
            "type": kind.lower(), "name": _string(obj, "name", where), "start_time": start, "end_time": end,
            "status": "error" if level == "ERROR" else None, "level": level,
            "model": _string(obj, "model", where), "usage": _usage(obj, where), "source_ref": where}


def normalize(data, source: str = "<memory>") -> dict:
    """Normalize supported local export data, raising ValueError on malformed input.

    ``source_ref`` identifies the file and JSON pointer, not the original payload.
    Parent IDs remain explicit even for partial exports; no parent is invented.
    """
    traces, observations = [], []
    if isinstance(data, dict) and "batch" in data:
        batch = data["batch"]
        if not isinstance(batch, list):
            raise ValueError("batch must be an array")
        pending = []
        for i, item in enumerate(batch):
            where = f"{source}#/batch/{i}/body"
            if not isinstance(item, dict) or not isinstance(item.get("body"), dict):
                raise ValueError(f"{where}: expected event body object")
            kind, body = item.get("type"), item["body"]
            if kind == "trace-create":
                traces.append(_trace(body, where))
            elif isinstance(kind, str) and kind in _CREATE_TYPES:
                pending.append((body, where, _CREATE_TYPES[kind]))
            else:
                raise ValueError(f"{where}: unsupported ingestion event type")
        for body, where, kind in pending:
            trace_id = _string(body, "traceId", where, required=True)
            observations.append(_observation(body, where, trace_id, kind))
    else:
        if isinstance(data, dict) and "data" in data:
            records, prefix = data["data"], "/data"
        elif isinstance(data, list):
            records, prefix = data, ""
        elif isinstance(data, dict):
            records, prefix = [data], None
        else:
            raise ValueError("expected trace object, trace array, data envelope, or ingestion batch")
        if not isinstance(records, list):
            raise ValueError("data must be an array")
        for i, record in enumerate(records):
            where = f"{source}#{prefix}/{i}" if prefix is not None else f"{source}#"
            if not isinstance(record, dict):
                raise ValueError(f"{where}: trace must be an object")
            trace = _trace(record, where)
            traces.append(trace)
            items = record.get("observations", [])
            if not isinstance(items, list):
                raise ValueError(f"{where}: observations must be an array")
            for j, item in enumerate(items):
                loc = f"{where}/observations/{j}"
                if not isinstance(item, dict):
                    raise ValueError(f"{loc}: observation must be an object")
                observations.append(_observation(item, loc, trace["id"]))
    trace_ids = set()
    for trace in traces:
        if trace["id"] in trace_ids:
            raise ValueError(f"{trace['source_ref']}: duplicate trace id")
        trace_ids.add(trace["id"])
    observation_ids = set()
    for obs in observations:
        key = (obs["trace_id"], obs["id"])
        if key in observation_ids:
            raise ValueError(f"{obs['source_ref']}: duplicate observation id in trace")
        observation_ids.add(key)
    return {"schema": "skivaro.langfuse-history", "schema_version": "1.0", "traces": traces, "observations": observations}


def _trace(obj: dict, where: str) -> dict:
    return {"id": _string(obj, "id", where, required=True), "name": _string(obj, "name", where),
            "timestamp": _time(obj, "timestamp", where), "session_id": _string(obj, "sessionId", where),
            "source_ref": where}


def analyze(history: dict) -> dict:
    """Build an evidence-backed report from a history returned by ``normalize``.

    Counts describe only the supplied export, which may be partial. Generic
    observations are not interpreted as tools, sessions, or successful calls.
    """
    observations = history["observations"]
    generations = [obs for obs in observations if obs["type"] == "generation"]
    usage = {}
    for field in _USAGE_FIELDS:
        observed = [(obs["usage"][field], obs["source_ref"]) for obs in generations
                    if obs["usage"] is not None and field in obs["usage"]]
        usage[field] = {
            "value": sum(value for value, _ in observed) if observed else None,
            "coverage": f"{len(observed)}/{len(generations)}",
            "source_refs": [ref for _, ref in observed],
        }
    return {
        "kind": "langfuse_trace_report",
        "schema_version": "1.0",
        "scope": {
            "traces_in_export": len(history["traces"]),
            "observations_in_export": len(observations),
            "completeness": "unknown",
        },
        "observation_counts": {kind: sum(obs["type"] == kind for obs in observations)
                               for kind in ("generation", "span", "event")},
        "error_observations": {
            "value": sum(obs["status"] == "error" for obs in observations),
            "source_refs": [obs["source_ref"] for obs in observations if obs["status"] == "error"],
            "note": "Explicit ERROR levels only; other levels do not establish success.",
        },
        "generation_usage": usage,
        "traces": history["traces"],
        "observations": observations,
    }


def cmd_import(args) -> int:
    try:
        data = json.loads(Path(args.path).read_text(encoding="utf-8"),
                          parse_constant=lambda value: (_ for _ in ()).throw(ValueError("non-finite JSON number")))
        result = normalize(data, args.path)
        if args.format == "report":
            result = analyze(result)
        text = json.dumps(result, indent=2, allow_nan=False) + "\n"
        if args.output:
            Path(args.output).write_text(text, encoding="utf-8")
        else:
            sys.stdout.write(text)
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"error: cannot import local Langfuse JSON: {exc}", file=sys.stderr)
        return 2
    return 0


def register(subparsers) -> argparse.ArgumentParser:
    """Register a local-file-only import command with a parent CLI."""
    parser = subparsers.add_parser("langfuse-import", help="import a local Langfuse JSON export (offline)")
    parser.add_argument("path", metavar="FILE", help="explicit local JSON export; no network or credentials")
    parser.add_argument("--format", choices=("history", "report"), default="history",
                        help="normalized history or evidence-backed trace report")
    parser.add_argument("-o", "--output", help="write normalized history to a local file (default: stdout)")
    parser.set_defaults(fn=cmd_import)
    return parser
