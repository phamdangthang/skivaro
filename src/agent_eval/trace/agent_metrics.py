"""Observations about multi-agent sessions, not judgments of task success.

The public entry points accept parsed sessions or a normalized telemetry document.
Session event IDs, rather than session IDs or agent names, identify instances: the
normalizer resolves parent links using the runtime's path-qualified log layout.
"""
from __future__ import annotations

from collections import defaultdict
from itertools import combinations

from agent_eval.trace import telemetry
from agent_eval.schema import Session

_TOKEN_FIELDS = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens", "reasoning_tokens")
_UNTESTED = (
    "agent_selection_accuracy", "delegation_accuracy", "handoff_quality", "handoff_token_overhead",
    "responsibility_overlap", "cross_agent_conflict", "information_loss", "unnecessary_delegation",
    "agent_loop", "parallelization_efficiency", "orchestration_overhead",
)


def _tokens(calls: list[dict], field: str) -> dict:
    values = [call["attributes"][field] for call in calls if call["attributes"][field] is not None]
    return {"value": sum(values) if values else None, "coverage": f"{len(values)}/{len(calls)}"}


def _interval(event: dict) -> tuple[float, float] | None:
    start, end = event["ts"], event["end_ts"]
    if start is None or end is None or end < start:
        return None
    return start, end


def analyze(sessions: list[Session]) -> dict:
    """Analyze parsed sessions, resolving links with telemetry's normalizer."""
    return _analyze_events(telemetry.normalize(sessions))

def analyze_events(doc: dict) -> dict:
    """Analyze a normalized telemetry document; invalid documents raise ValueError.

    Counts and token sums describe recorded events only, not contribution quality.
    Parallel overlap is calculated between direct siblings with known intervals;
    missing intervals make it a partial observation. It is not speedup or efficiency.
    """
    errors = telemetry.validate(doc)
    if errors:
        raise ValueError("invalid normalized telemetry: " + "; ".join(errors[:5]))
    return _analyze_events(doc)


def _analyze_events(doc: dict) -> dict:
    events = doc["events"]
    sessions = {e["event_id"]: e for e in events if e["type"] == "session"}
    calls: dict[str, list[dict]] = defaultdict(list)
    tools: dict[str, list[dict]] = defaultdict(list)
    children: dict[str, list[dict]] = defaultdict(list)
    for event in events:
        parent = event["parent_event_id"]
        if event["type"] == "session" and event["parent_relation"] == "parent_session" and parent in sessions:
            children[parent].append(event)
        elif event["parent_relation"] == "session" and parent in sessions:
            if event["type"] == "model_call":
                calls[parent].append(event)
            elif event["type"] == "tool_call":
                tools[parent].append(event)

    agents = []
    for eid, session in sessions.items():
        model_calls = calls[eid]
        interval = _interval(session)
        parent = session["parent_event_id"] if session["parent_relation"] == "parent_session" else None
        agents.append({
            "session_event_id": eid, "session_id": session["session_id"], "path": session["source_ref"],
            "runtime": session["attributes"]["runtime"], "agent": session["attributes"]["agent_name"],
            "is_subagent": session["is_subagent"], "parent_session_event_id": parent,
            "parent_session_id_reported": session["attributes"]["parent_session_id"],
            "tool_calls": len(tools[eid]), "model_calls": len(model_calls),
            "tokens": {field: _tokens(model_calls, field) for field in _TOKEN_FIELDS},
            "duration_ms": (interval[1] - interval[0]) * 1000 if interval is not None else None,
            "status": "measured",
        })

    parallel = []
    for parent, siblings in children.items():
        if len(siblings) < 2:
            continue
        pair_count = len(siblings) * (len(siblings) - 1) // 2
        known = overlapping = 0
        overlap_ms = 0.0
        for left, right in combinations(siblings, 2):
            a, b = _interval(left), _interval(right)
            if a is not None and b is not None:
                duration = max(0.0, min(a[1], b[1]) - max(a[0], b[0])) * 1000
                known += 1
                overlapping += duration > 0
                overlap_ms += duration
        parallel.append({
            "parent_session_event_id": parent,
            "sibling_pairs": pair_count, "known_interval_pairs": known,
            "overlapping_pairs": overlapping if known else None,
            "pairwise_overlap_ms": overlap_ms if known else None,
            "coverage": f"{known}/{pair_count}",
            "status": "calculated" if known else "unavailable",
        })
    return {
        "agents": agents,
        "parallel_overlap": parallel,
        "metrics": [{"id": name, "value": None, "status": "not_tested"} for name in _UNTESTED],
    }
