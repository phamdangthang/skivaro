"""Runtime-independent analysis over normalised sessions. Imports nothing from adapters."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from collections import Counter, defaultdict
from pathlib import Path
from dataclasses import asdict

from . import pricing as pricing_mod
from .schema import SCHEMA_VERSION, Finding, Metric, ModelCall, Session, ToolCall, tool_category

COST_NOTE = "cost is an estimate computed by the runtime from list prices and written in the log; it is not a bill"

SPAWN_TOOLS = {"task", "agent"}
_TOKEN_FIELDS = ("input", "output", "cache_read", "cache_write", "reasoning")


def _sum(calls: list[ModelCall], attr: str) -> dict:
    vals = [getattr(c, attr) for c in calls if getattr(c, attr) is not None]
    return {"value": (sum(vals) if vals else None), "coverage": f"{len(vals)}/{len(calls)}"}


def summarize_calls(calls: list[ModelCall], tools: list[ToolCall], table: dict | None = None) -> dict:
    """``table``: pricing table used for calls whose log has no cost (``cost_usd.estimated`` counts them)."""
    out = {"model_calls": len(calls)}
    for f in _TOKEN_FIELDS:
        out[f"{f}_tokens"] = _sum(calls, f)
    logged = [c.cost_usd for c in calls if c.cost_usd is not None]
    est = [e for e in (pricing_mod.estimate(c, table) for c in calls if c.cost_usd is None and table)
           if e is not None]
    vals = logged + est
    out["cost_usd"] = {"value": (sum(vals) if vals else None), "coverage": f"{len(vals)}/{len(calls)}",
                       "estimated": len(est)}
    out["model_time_ms"] = _sum(calls, "duration_ms")
    ttft = [c.ttft_ms for c in calls if c.ttft_ms is not None]
    out["avg_ttft_ms"] = {"value": (sum(ttft) / len(ttft) if ttft else None), "coverage": f"{len(ttft)}/{len(calls)}"}
    errs = [c.is_error for c in calls if c.is_error is not None]
    out["failed_model_calls"] = {"value": (sum(errs) if errs else None), "coverage": f"{len(errs)}/{len(calls)}"}
    with_result = [t for t in tools if t.is_error is not None]
    out["tool_calls"] = len(tools)
    out["tool_failures"] = {
        "value": (sum(1 for t in with_result if t.is_error) if with_result else None),
        "coverage": f"{len(with_result)}/{len(tools)}",
    }
    return out


def subagent_gaps(sessions: list[Session]) -> list[Session]:
    """Parent sessions that started subagents (`task`/`Task`/`Agent` tool calls) but have no child log in the set."""
    parents_with_kids = {s.parent_id for s in sessions if s.parent_id}
    return [s for s in sessions if not s.is_subagent and Path(s.path).stem not in parents_with_kids
            and any(t.name.lower() in SPAWN_TOOLS for t in s.tool_calls)]


def analyze(sessions: list[Session], capabilities: dict[str, dict[str, bool]] | None = None,
            subagents_excluded: bool = False, pricing: dict | None = None) -> dict:
    """``pricing``: table from ``pricing.load``; None = bundled list prices (used only where the log has no cost)."""
    calls = [c for s in sessions for c in s.model_calls]
    tools = [t for s in sessions for t in s.tool_calls]
    table = pricing_mod.TABLE if pricing is None else pricing
    by_runtime, by_model = {}, {}
    for rt in sorted({s.runtime for s in sessions}):
        by_runtime[rt] = summarize_calls(
            [c for s in sessions if s.runtime == rt for c in s.model_calls],
            [t for s in sessions if s.runtime == rt for t in s.tool_calls], table)
    grouped: dict[str, list[ModelCall]] = defaultdict(list)
    for s in sessions:
        for c in s.model_calls:
            grouped[f"{s.runtime}/{c.model or 'unknown'}"].append(c)
    for k in sorted(grouped):
        by_model[k] = summarize_calls(grouped[k], [], table)
        del by_model[k]["tool_calls"], by_model[k]["tool_failures"]
    gaps = subagent_gaps(sessions)
    skills = Counter((r.skill, r.via) for s in sessions for r in s.skill_reads)
    stats = [_session_stats(s) for s in sessions]
    metrics, by_cat, reliability = _metrics(sessions, stats, gaps, subagents_excluded, table)
    usage = skill_usage(sessions, table)
    for u in usage:
        metrics.append(Metric("skill_tokens_after_activation", u["tokens_after_activation"], "tokens",
                              "inferred" if u["tokens_after_activation"] is not None else "unavailable", "token_cost",
                              label="Tokens after skill activation", source="trace: model calls after first activation "
                              "(skills overlap, not exclusive)", sample_size=u["sessions"], target=u["skill"]))
    starts = [s.start for s in sessions if s.start is not None]
    ends = [s.end for s in sessions if s.end is not None]
    return {
        "kind": "trace",
        "schema_version": SCHEMA_VERSION,
        "cost_note": COST_NOTE,
        "scope": {
            "sessions": len(sessions),
            "subagent_sessions": sum(1 for s in sessions if s.is_subagent),
            "runtimes": sorted({s.runtime for s in sessions}),
            "malformed_lines": sum(s.bad_lines for s in sessions),
            "subagents_excluded": subagents_excluded,
            "sessions_missing_subagent_logs": len(gaps),
            "totals_complete": not subagents_excluded and not gaps,
            "first_ts": min(starts) if starts else None,
            "last_ts": max(ends) if ends else None,
            "window": {"start": _iso(min(starts)) if starts else None, "end": _iso(max(ends)) if ends else None},
        },
        "capabilities": capabilities or {},
        "totals": summarize_calls(calls, tools, table),
        "by_runtime": by_runtime,
        "by_model": by_model,
        "skills_observed": [
            {"skill": k[0], "via": k[1], "count": v} for k, v in sorted(skills.items(), key=lambda kv: -kv[1])
        ],
        "skill_usage": usage,
        "metrics": [asdict(m) for m in metrics],
        "tools_by_category": by_cat,
        "reliability": reliability,
        "findings": [asdict(f) for f in find_issues(sessions)] + [asdict(f) for f in _gap_findings(gaps)]
                    + [asdict(f) for f in _trace_findings(sessions, stats)],
        "sessions": [_session_row(s, table) for s in sessions],
    }


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _line(ref: str) -> int | None:
    tail = ref.rsplit(":", 1)[-1]
    return int(tail) if tail.isdigit() else None


def skill_usage(sessions: list[Session], table: dict | None = None) -> list[dict]:
    """Per skill: activations (skill tool + SKILL.md reads), distinct sessions, reference reads, and the tokens /
    cost of the model calls logged after the skill's first activation in each session (log line order). Skills
    overlap inside a session, so these are association figures (status ``inferred``), not the skill's own cost."""
    acc: dict[str, dict] = {}

    def entry(skill):
        return acc.setdefault(skill, {"skill": skill, "activations": 0, "sessions": set(), "reference_reads": 0,
                                      "tokens": [], "costs": []})
    for s in sessions:
        first: dict[str, int] = {}
        for r in s.skill_reads:
            e = entry(r.skill)
            e["activations"] += 1
            e["sessions"].add(s.path)
            n = _line(r.source_ref)
            if n is not None:
                first[r.skill] = min(n, first.get(r.skill, n))
        for ref in s.reference_reads:
            entry(ref.split("/", 1)[0])["reference_reads"] += 1
        for skill, n in first.items():
            for c in s.model_calls:
                if (_line(c.source_ref) or 0) <= n:
                    continue
                toks = [getattr(c, f) for f in _TOKEN_FIELDS if f != "reasoning" and getattr(c, f) is not None]
                if toks:
                    acc[skill]["tokens"].append(sum(toks))
                cost = c.cost_usd if c.cost_usd is not None else (pricing_mod.estimate(c, table) if table else None)
                if cost is not None:
                    acc[skill]["costs"].append(cost)
    rows = [{"skill": e["skill"], "activations": e["activations"], "sessions": len(e["sessions"]),
             "reference_reads": e["reference_reads"],
             "tokens_after_activation": sum(e["tokens"]) if e["tokens"] else None,
             "cost_after_activation_usd": sum(e["costs"]) if e["costs"] else None, "status": "inferred"}
            for e in acc.values()]
    return sorted(rows, key=lambda r: (-r["activations"], r["skill"]))


def _session_row(s: Session, table: dict | None = None) -> dict:
    row = summarize_calls(s.model_calls, s.tool_calls, table)
    row.update(id=s.id, runtime=s.runtime, path=s.path, cwd=s.cwd, version=s.runtime_version,
               is_subagent=s.is_subagent, parent_id=s.parent_id,
               wall_seconds=(s.end - s.start) if s.start is not None and s.end is not None else None)
    return row


def find_issues(sessions: list[Session], repeat_min: int = 3, err_min_calls: int = 5, err_rate: float = 0.3) -> list[Finding]:
    out: list[Finding] = []
    # 1. identical tool call repeated inside one session (one finding per session, top groups only)
    for s in sessions:
        groups: dict[tuple, list[ToolCall]] = defaultdict(list)
        for t in s.tool_calls:
            groups[(t.name, t.args_hash)].append(t)
        reps = sorted((g for g in groups.values() if len(g) >= repeat_min), key=len, reverse=True)
        if reps:
            top = ", ".join(f"`{g[0].name}` x{len(g)}" for g in reps[:3])
            out.append(Finding(
                id="repeated-tool-call", title=f"{len(reps)} tool call(s) repeated with identical arguments ({s.id[:12]})",
                status="suspected", severity="low",
                detail=f"{s.runtime}: top groups {top}. May be legitimate (re-read after edit, polling).",
                evidence=[t.source_ref for g in reps[:3] for t in g[:1]],
                recommendation="Check whether results could be reused or a failed call was blindly retried."))
    # 2. tools with high observed failure rate
    stat: dict[tuple, list[ToolCall]] = defaultdict(list)
    for s in sessions:
        for t in s.tool_calls:
            if t.is_error is not None:
                stat[(s.runtime, t.name)].append(t)
    for (rt, name), g in sorted(stat.items()):
        bad = [t for t in g if t.is_error]
        if len(g) >= err_min_calls and len(bad) / len(g) >= err_rate:
            out.append(Finding(
                id="tool-failure-rate", title=f"`{name}` failed {len(bad)}/{len(g)} times ({rt})",
                status="confirmed", severity="medium",
                detail="Failure ratio over calls whose result was observed in the log.",
                evidence=[t.source_ref for t in bad[:3]],
                recommendation="Inspect the errors: unclear tool instructions or wrong arguments are common causes."))
    # 3. failed model calls
    failed = [c for s in sessions for c in s.model_calls if c.is_error]
    if failed:
        out.append(Finding(
            id="failed-model-calls", title=f"{len(failed)} model call(s) ended with an error",
            status="confirmed", severity="medium", detail="stopReason/status reported as error by the runtime.",
            evidence=[c.source_ref for c in failed[:3]]))
    # 4. cache that does not pay off
    for rt in sorted({s.runtime for s in sessions}):
        cs = [c for s in sessions if s.runtime == rt for c in s.model_calls]
        w, r = _sum(cs, "cache_write")["value"], _sum(cs, "cache_read")["value"]
        if w and r is not None and r < w:
            out.append(Finding(
                id="cache-not-reused", title=f"{rt}: cache written ({w}) exceeds cache read ({r})",
                status="suspected", severity="low",
                detail="Cache writes are usually priced above plain input; low reuse can raise cost.",
                evidence=[cs[0].source_ref]))
    # 5. parser warnings (never silent)
    for s in sessions:
        if s.bad_lines or s.notes:
            out.append(Finding(
                id="parser-notes", title=f"Parser notes for {s.id}", status="confirmed", severity="info",
                detail=f"{s.bad_lines} malformed line(s). " + "; ".join(s.notes[:3]), evidence=[s.path]))
    return out


def _gap_findings(gaps: list[Session]) -> list[Finding]:
    return [Finding(
        id="subagent-logs-missing", title=f"Subagent usage may be missing for {s.id[:12]} ({s.runtime})",
        status="suspected", severity="medium",
        detail="The session spawned subagents but no child log was found, so their tokens/cost are not in the totals "
               "(the runtime's log does not carry a usable rollup, and adding one would double count when child logs exist).",
        evidence=[s.path], recommendation="Analyse the parent's subagent folder too, or treat totals as a lower bound.")
        for s in gaps]


# ---- per-session tool behaviour, metrics and PLAN-group findings --------------------------------------------------

LOOP_MIN = 5  # consecutive identical calls
STUCK_MIN = 15  # consecutive calls without edit/write
RETRY_WINDOW = 3
HIGH_CONTEXT = 150_000
_VERIFY_RE = re.compile(r"test|pytest|check|lint|tsc|build|cargo|go test|npm test|make", re.I)


def _session_stats(s: Session) -> dict:
    """Counts and source_refs for one session (no command/target text leaves this function)."""
    tcs = s.tool_calls
    st = {"dup_calls": 0, "dup_reads": [], "dup_searches": 0, "retries": 0, "retry_ok": 0, "retry_chains": [],
          "loops": [], "stuck": False, "interrupted": False, "has_edit": False, "verified": None, "has_cmd": False}
    key = lambda t: (t.name, t.args_hash)
    seen = Counter(key(t) for t in tcs)
    st["dup_calls"] = sum(n - 1 for n in seen.values())
    # duplicate searches / file reads
    searched: set = set()
    read_since_edit: set = set()
    for t in tcs:
        cat = tool_category(t.name)
        if cat == "search":
            if key(t) in searched:
                st["dup_searches"] += 1
            searched.add(key(t))
        elif cat == "read" and t.target:
            if t.target in read_since_edit:
                st["dup_reads"].append(t.source_ref)
            read_since_edit.add(t.target)
        elif cat == "edit":
            if t.target:
                read_since_edit.discard(t.target)
            else:
                read_since_edit.clear()
    # retries: a failed call followed within RETRY_WINDOW calls by the same tool
    run = 0
    for i, t in enumerate(tcs):
        run = run + 1 if t.is_error else 0
        if run == 3:
            st["retry_chains"].append(t.source_ref)
        if not t.is_error:
            continue
        nxt = next((u for u in tcs[i + 1:i + 1 + RETRY_WINDOW] if u.name == t.name), None)
        if nxt is not None:
            st["retries"] += 1
            st["retry_ok"] += nxt.is_error is False
    # loops: LOOP_MIN+ consecutive identical calls
    i = 0
    while i < len(tcs):
        j = i
        while j + 1 < len(tcs) and key(tcs[j + 1]) == key(tcs[i]):
            j += 1
        if j - i + 1 >= LOOP_MIN:
            st["loops"].append(tcs[i].source_ref)
        i = j + 1
    # stuck: STUCK_MIN+ consecutive calls without edit, with a target (or args) hit repeatedly
    run_calls: list[ToolCall] = []
    for t in tcs + [None]:
        if t is not None and tool_category(t.name) != "edit":
            run_calls.append(t)
            continue
        if len(run_calls) >= STUCK_MIN:
            top = Counter(c.target or c.args_hash for c in run_calls).most_common(1)[0][1]
            st["stuck"] = st["stuck"] or top >= 4
        run_calls = []
    # interrupted: last call without result although this tool's results are observed elsewhere in the session
    if tcs and tcs[-1].is_error is None and tool_category(tcs[-1].name) != "subagent":
        st["interrupted"] = any(u.name == tcs[-1].name and u.is_error is not None for u in tcs[:-1])
    # verification after edit
    edits = [i for i, t in enumerate(tcs) if tool_category(t.name) == "edit"]
    st["has_edit"] = bool(edits)
    st["has_cmd"] = any(t.command for t in tcs)
    if edits:
        st["verified"] = any(tool_category(t.name) == "exec" and t.command and _VERIFY_RE.search(t.command)
                             for t in tcs[edits[0] + 1:])
    return st


def _peak_context(s: Session) -> int | None:
    vals = [(c.input or 0) + (c.cache_read or 0) + (c.cache_write or 0)
            for c in s.model_calls if c.kind == "main" and c.input is not None]
    return max(vals) if vals else None


def _metrics(sessions, stats, gaps, subagents_excluded, table):
    M = lambda *a, **k: Metric(*a, **k)
    calls = [c for s in sessions for c in s.model_calls]
    tools = [t for s in sessions for t in s.tool_calls]
    out: list[Metric] = []
    n_calls, n_tools, n_sess = len(calls), len(tools), len(sessions)

    def total(metric, label, vals, unit, status, group, total_n, **kw):
        vals = [v for v in vals if v is not None]
        out.append(M(metric, sum(vals) if vals else None, unit, status if vals else "unavailable", group, label=label,
                     source="trace", sample_size=total_n, coverage=f"{len(vals)}/{total_n}", **kw))

    for f, label in (("input", "Input tokens"), ("output", "Output tokens"), ("cache_read", "Cache read tokens"),
                     ("cache_write", "Cache write tokens"), ("reasoning", "Reasoning tokens")):
        total(f"{f}_tokens", label, [getattr(c, f) for c in calls], "tokens", "measured", "token_cost", n_calls)
    out.append(M("model_requests", n_calls, "count", "measured" if n_calls else "unavailable", "token_cost",
                 label="Model requests", source="trace", sample_size=n_calls))
    # cost: log-written = measured, pricing-table = estimated
    logged = [c.cost_usd for c in calls if c.cost_usd is not None]
    est = [pricing_mod.estimate(c, table) for c in calls if c.cost_usd is None]
    est = [e for e in est if e is not None]
    cov = f"{len(logged) + len(est)}/{n_calls}"
    if est:
        out.append(M("estimated_cost_usd", sum(logged) + sum(est), "usd", "estimated", "token_cost",
                     label="Estimated cost", source=f"pricing table {pricing_mod.AS_OF}"
                     + (" + runtime log" if logged else ""), sample_size=n_calls, coverage=cov))
    elif logged:
        out.append(M("estimated_cost_usd", sum(logged), "usd", "measured", "token_cost", label="Estimated cost",
                     source="runtime log, list-price estimate", sample_size=n_calls, coverage=cov))
    else:
        out.append(M("estimated_cost_usd", None, "usd", "unavailable", "token_cost", label="Estimated cost",
                     source="no cost in log and no pricing for the models", sample_size=n_calls, coverage=cov))
    peaks = [p for p in map(_peak_context, sessions) if p is not None]
    out.append(M("peak_context_tokens", max(peaks) if peaks else None, "tokens", "calculated" if peaks else "unavailable",
                 "token_cost", label="Peak context", source="trace: max input+cache per request",
                 sample_size=n_sess, coverage=f"{len(peaks)}/{n_sess}"))
    out.append(M("avg_peak_context_tokens", round(sum(peaks) / len(peaks)) if peaks else None, "tokens",
                 "calculated" if peaks else "unavailable", "token_cost", label="Avg peak context per session",
                 source="trace", sample_size=n_sess, coverage=f"{len(peaks)}/{n_sess}"))
    comp = [s.compactions for s in sessions if s.compactions is not None]
    out.append(M("compactions", sum(comp) if comp else None, "count", "measured" if comp else "unavailable",
                 "token_cost", label="Compactions", source="trace", sample_size=n_sess, coverage=f"{len(comp)}/{n_sess}"))
    ttft = [c.ttft_ms for c in calls if c.ttft_ms is not None]
    out.append(M("avg_ttft_ms", round(sum(ttft) / len(ttft), 1) if ttft else None, "ms",
                 "measured" if ttft else "unavailable", "token_cost", label="Avg time to first token", source="trace",
                 sample_size=n_calls, coverage=f"{len(ttft)}/{n_calls}"))
    walls = [s.end - s.start for s in sessions if s.start is not None and s.end is not None]
    out.append(M("total_execution_s", round(sum(walls), 1) if walls else None, "s", "calculated" if walls else "unavailable",
                 "token_cost", label="Total execution time", source="trace: session end - start",
                 sample_size=n_sess, coverage=f"{len(walls)}/{n_sess}"))
    mt = [c.duration_ms for c in calls if c.duration_ms is not None]
    out.append(M("model_time_s", round(sum(mt) / 1000, 1) if mt else None, "s", "measured" if mt else "unavailable",
                 "token_cost", label="Model time", source="trace", sample_size=n_calls, coverage=f"{len(mt)}/{n_calls}"))
    tt = [t.duration_ms for t in tools if t.duration_ms is not None]
    out.append(M("tool_time_s", round(sum(tt) / 1000, 1) if tt else None, "s", "measured" if tt else "unavailable",
                 "token_cost", label="Tool time", source="trace: result ts - call ts",
                 sample_size=n_tools, coverage=f"{len(tt)}/{n_tools}"))
    per = []
    for s in sessions:
        v = [x for c in s.model_calls for x in (c.input, c.output, c.cache_read, c.cache_write) if x is not None]
        if v:
            per.append(sum(v))
    out.append(M("tokens_per_session", round(sum(per) / len(per)) if per else None, "tokens",
                 "calculated" if per else "unavailable", "token_cost", label="Tokens per session",
                 source="trace: input+output+cache", sample_size=n_sess, coverage=f"{len(per)}/{n_sess}"))

    # tool efficiency
    observed = [t for t in tools if t.is_error is not None]
    failed = sum(1 for t in observed if t.is_error)
    cov_t = f"{len(observed)}/{n_tools}"
    TE = "tool_efficiency"
    out.append(M("total_tool_calls", n_tools, "count", "measured" if n_tools else "unavailable", TE,
                 label="Tool calls", source="trace", sample_size=n_tools))
    out.append(M("successful_tool_calls", len(observed) - failed if observed else None, "count",
                 "measured" if observed else "unavailable", TE, label="Successful tool calls", source="trace",
                 sample_size=n_tools, coverage=cov_t))
    out.append(M("failed_tool_calls", failed if observed else None, "count", "measured" if observed else "unavailable",
                 TE, label="Failed tool calls", source="trace", sample_size=n_tools, coverage=cov_t))
    out.append(M("tool_failure_rate", round(100 * failed / len(observed), 1) if observed else None, "%",
                 "calculated" if observed else "unavailable", TE, label="Tool failure rate", source="trace",
                 sample_size=len(observed), coverage=cov_t))
    for metric, label, val in (
            ("duplicate_tool_calls", "Duplicate tool calls", sum(x["dup_calls"] for x in stats)),
            ("duplicate_file_reads", "Duplicate file reads", sum(len(x["dup_reads"]) for x in stats)),
            ("duplicate_searches", "Duplicate searches", sum(x["dup_searches"] for x in stats))):
        has = bool(n_tools) and (metric != "duplicate_file_reads" or any(t.target for t in tools))
        out.append(M(metric, val if has else None, "count", "calculated" if has else "unavailable", TE, label=label,
                     source="trace", sample_size=n_tools))
    retries, ok = sum(x["retries"] for x in stats), sum(x["retry_ok"] for x in stats)
    out.append(M("retry_count", retries if observed else None, "count", "calculated" if observed else "unavailable", TE,
                 label="Retries after failure", source="trace", sample_size=len(observed), coverage=cov_t))
    out.append(M("retry_success_rate", round(100 * ok / retries, 1) if retries else None, "%",
                 "calculated" if retries else "not_applicable", TE, label="Retry success rate", source="trace",
                 sample_size=retries))
    out.append(M("subagent_sessions", sum(1 for s in sessions if s.is_subagent), "count", "measured", TE,
                 label="Subagent sessions", source="trace", sample_size=n_sess))
    by_cat: dict[str, dict] = {}
    for t in tools:
        d = by_cat.setdefault(tool_category(t.name), {"calls": 0, "failures": None})
        d["calls"] += 1
        if t.is_error is not None:
            d["failures"] = (d["failures"] or 0) + bool(t.is_error)
    for cat, d in sorted(by_cat.items(), key=lambda kv: -kv[1]["calls"]):
        out.append(M("calls_per_category", d["calls"], "count", "measured", TE, label=f"{cat} calls", source="trace",
                     sample_size=n_tools, target=cat))

    # reliability
    failed_models = [c.is_error for c in calls if c.is_error is not None]
    RL = "reliability"
    err_sessions = sum(1 for s, x in zip(sessions, stats)
                       if any(c.is_error for c in s.model_calls) or any(t.is_error for t in s.tool_calls))
    loops, stuck = sum(len(x["loops"]) for x in stats), sum(x["stuck"] for x in stats)
    intr = sum(x["interrupted"] for x in stats)
    out.append(M("failed_model_calls", sum(failed_models) if failed_models else None, "count",
                 "measured" if failed_models else "unavailable", RL, label="Failed model calls", source="trace",
                 sample_size=n_calls, coverage=f"{len(failed_models)}/{n_calls}"))
    out.append(M("sessions_with_errors", err_sessions if n_sess else None, "count",
                 "measured" if n_sess and (failed_models or observed) else "unavailable", RL,
                 label="Sessions with errors", source="trace", sample_size=n_sess))
    out.append(M("loop_incidents", loops, "count", "inferred", RL, label="Loop incidents",
                 source=f"heuristic: >= {LOOP_MIN} identical consecutive calls", sample_size=n_sess))
    out.append(M("stuck_sessions", stuck, "count", "inferred", RL, label="Stuck sessions",
                 source=f"heuristic: >= {STUCK_MIN} calls without edit, repeated targets", sample_size=n_sess))
    out.append(M("interrupted_sessions", intr, "count", "inferred", RL, label="Interrupted sessions",
                 source="heuristic: last tool call has no result", sample_size=n_sess))
    notes = []
    if observed and len(observed) < n_tools:
        notes.append(f"tool results observed for {len(observed)}/{n_tools} calls")
    if gaps:
        notes.append(f"{len(gaps)} session(s) spawned subagents without child logs")
    if subagents_excluded:
        notes.append("subagent sessions excluded")
    if sum(s.bad_lines for s in sessions):
        notes.append(f"{sum(s.bad_lines for s in sessions)} malformed log line(s) skipped")
    out.append(M("partial_coverage", len(notes), "count", "measured", RL, label="Partial-coverage notes",
                 source="; ".join(notes) or "none", sample_size=n_sess))
    reliability = {
        "failed_model_calls": sum(failed_models) if failed_models else None, "sessions_with_errors": err_sessions,
        "loop_incidents": loops, "stuck_sessions": stuck, "interrupted_sessions": intr, "partial_coverage": notes}

    # instruction adherence + task effectiveness
    edited = [x for x in stats if x["has_edit"]]
    if edited and any(x["has_cmd"] for x in edited):
        v = sum(1 for x in edited if x["verified"])
        out.append(M("verification_after_edit_rate", round(100 * v / len(edited), 1), "%", "inferred",
                     "instruction_adherence", label="Verification after edit", sample_size=len(edited),
                     source="heuristic: later exec command matching test/check/lint/build"))
    else:
        out.append(M("verification_after_edit_rate", None, "%", "unavailable" if edited else "not_applicable",
                     "instruction_adherence", label="Verification after edit", sample_size=len(edited),
                     source="no edits observed" if not edited else "no command text in the log"))
    out.append(M("task_success_rate", None, "%", "not_tested", "task_effectiveness", label="Task success rate",
                 source="needs bench ground truth"))

    # skills
    act: dict[str, list] = defaultdict(list)
    for s in sessions:
        for r in s.skill_reads:
            act[r.skill].append((s, r))
    for skill, items in sorted(act.items(), key=lambda kv: -len(kv[1])):
        via_tool = all(r.via == "skill_tool" for _, r in items)
        out.append(M("skill_activations", len(items), "count", "measured" if via_tool else "inferred",
                     "context_efficiency", label="Skill activations", source="trace", sample_size=n_sess, target=skill))
        act_sessions = {id(s) for s, _ in items}
        with_ref = sum(1 for s in sessions if id(s) in act_sessions and any(r.startswith(skill + "/") for r in s.reference_reads))
        out.append(M("reference_loading_frequency", round(100 * with_ref / len(act_sessions), 1), "%", "calculated",
                     "context_efficiency", label="Reference loading frequency", source="trace",
                     sample_size=len(act_sessions), target=skill))
    out.append(M("reference_reads", sum(len(s.reference_reads) for s in sessions), "count", "measured",
                 "context_efficiency", label="Skill reference/script reads", source="trace", sample_size=n_sess))
    return out, {c: d for c, d in by_cat.items()}, reliability


def _tf(id_, title, sev, detail, refs, rec=None) -> Finding:
    return Finding(id=id_, title=title, status="suspected", severity=sev, detail=detail, evidence=refs[:5],
                   recommendation=rec, evidence_type="trace", verification_method="trace heuristic")


def _trace_findings(sessions, stats) -> list[Finding]:
    out: list[Finding] = []
    dup = [(s, r) for s, x in zip(sessions, stats) for r in x["dup_reads"]]
    if len(dup) >= 3:
        n_s = len({id(s) for s, _ in dup})
        out.append(_tf("tool-duplicate-file-read", f"{len(dup)} file(s) re-read with no edit in between ({n_s} session(s))",
                       "low", "Same path read again although it was not edited since; may be legitimate (large files, "
                       "external changes).", [r for _, r in dup],
                       "Keep needed file content in context or point to line ranges instead of re-reading."))
    for s, x in zip(sessions, stats):
        if x["retry_chains"]:
            out.append(_tf("tool-retry-loop", f"Tool retried after repeated failures ({s.id[:12]})", "medium",
                           f"{len(x['retry_chains'])} chain(s) of >= 3 consecutive failed tool calls.", x["retry_chains"],
                           "Check the error messages: unclear tool instructions or wrong arguments are common causes."))
        if x["loops"]:
            out.append(_tf("reliability-loop", f"Loop: >= {LOOP_MIN} identical consecutive tool calls ({s.id[:12]})",
                           "medium", f"{len(x['loops'])} loop incident(s) in {s.runtime}.", x["loops"],
                           "Add a stop condition or change approach after a repeated identical call."))
    intr = [s for s, x in zip(sessions, stats) if x["interrupted"]]
    if intr:
        out.append(_tf("reliability-interrupted", f"{len(intr)} session(s) end on a tool call without a result", "low",
                       "Likely interrupted, timed out or still running when the log was read.", [s.path for s in intr]))
    nov = [s for s, x in zip(sessions, stats) if x["has_edit"] and x["verified"] is False]
    if nov and any(x["has_cmd"] for x in stats):
        out.append(_tf("adherence-no-verification", f"{len(nov)} session(s) edited files and never ran a check", "low",
                       "No later exec command matched test/check/lint/build (command-name heuristic).",
                       [s.path for s in nov], "Ask the agent to run tests/lint after edits."))
    hi = [(s, p) for s in sessions if (p := _peak_context(s)) is not None and p > HIGH_CONTEXT]
    if hi:
        out.append(_tf("cost-high-context", f"{len(hi)} session(s) exceeded {HIGH_CONTEXT // 1000}k tokens of context",
                       "low", f"Peak context up to {max(p for _, p in hi)} tokens (input + cache per request).",
                       [s.path for s, _ in hi], "Trim loaded instructions/references or split the task."))
    return out
