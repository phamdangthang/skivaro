"""Single-file HTML report (tabs: Optimize, Usage, Map, Benchmark; the last three only when they have data) in English or Vietnamese.

``render_html(report_bundle, improvements, *, lang, serve_info)`` returns one self-contained page: no network, no CDN,
no external fonts. Data travels as escaped JSON, the page builds its DOM with text nodes only, and every visible string
comes from ``i18n``. The apply token is never written to a static file: only a ``serve_info`` with ``served`` set puts
``TOKEN_PLACEHOLDER`` (or the given token) into the page; ``apply_server`` replaces the placeholder in its own response.

Proposal records follow the memo ``skivaro.proposal/1`` (``target.path``, ``static``, ``edits``, ``gates``, ``status``,
``apply``, joined with ``skivaro.judgement/1`` through ``judgement_id``). The flat names of the task brief (``target_path``,
``claim_level``, ``token_delta``, ``patch``, ``requirements``, ``risk``) are accepted too; missing fields stay absent in the
page (never invented). ``token_delta`` given as a bare number is a signed change (negative = saved).
"""

from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import signal
import sys
import tempfile
import threading
from datetime import datetime
from pathlib import Path

from agent_eval.report import i18n
from agent_eval.report import playbook
from agent_eval.report.report_js import CSS
from agent_eval.report.report_js import JS

TOKEN_PLACEHOLDER = "__SKIVARO_TOKEN__"
MAX_FINDINGS = 400
CLAIMS = ("suspected", "needs_human_review", "judge_supported", "verified", "rejected")
_SEV = ["critical", "high", "medium", "low", "info"]
_GOOD = {"preserved", "merged", "strengthened"}
_TOPICS = (
    ("conflict", {"instruction-conflict-candidate"}, ()),
    ("duplicate", {"duplicate-paragraph", "context-duplicate-across-files", "duplicate-skill-name"}, ()),
    ("overlap", {"description-overlap", "arch-responsibility-overlap"}, ()),
    ("clarity", {"instruction-vague", "instruction-priority-unclear"}, ("instruction-",)),
    ("security", set(), ("security-",)),
    ("tokens", {"skill-too-long", "skill-body-large", "agent-prompt-large"}, ("context-", "cost-", "cache-")),
)

_HTML = r"""<!doctype html>
<html lang="__LANG__"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light dark">
<title>Skivaro</title>
<style>__CSS__</style></head><body>
<div class="app">
<header class="bar" id="bar"></header>
<main class="main" id="main"></main>
</div>
<noscript>__NOSCRIPT__</noscript>
<script>__JS__</script></body></html>"""


# ------------------------------------------------------------------ data
def topic_of(fid: str) -> str:
    for name, ids, prefixes in _TOPICS:
        if fid in ids or any(fid.startswith(p) for p in prefixes):
            return name
    return "other"


def _s(v, n: int = 400) -> str:
    v = "" if v is None else str(v)
    return v if len(v) <= n else v[: n - 1] + "\u2026"


def _int(v):
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _pair(v):
    return [_num(v[0]), _num(v[1])] if isinstance(v, (list, tuple)) and len(v) == 2 else None


def _rate_view(d) -> dict | None:
    """{k, n, rate, ci_low, ci_high} of a benchmark rate-with-CI record (rate and bounds already in percent); None stays None."""
    if not isinstance(d, dict):
        return None
    return {"k": _int(d.get("k")), "n": _int(d.get("n")), "rate": _num(d.get("rate")), "ci_low": _num(d.get("ci_low")), "ci_high": _num(d.get("ci_high")),
            "small": bool(d.get("small_sample"))}


def _metrics(audit: dict | None) -> dict:
    out: dict = {}
    for m in (audit or {}).get("metrics") or []:
        if isinstance(m, dict) and m.get("value") is not None:
            out.setdefault((m.get("metric"), m.get("target")), m["value"])
    return out


def _findings(bundle: dict) -> list[dict]:
    out = []
    for part in ("audit", "trace", "bench", "insights"):
        out += [f for f in ((bundle.get(part) or {}).get("findings") or []) if isinstance(f, dict)]
    return out


def _full_finding(f: dict) -> bool:
    fid = str(f.get("id") or "")
    return fid.startswith("instruction-semantic-") or fid == "behavior-review"


def _finding_view(f: dict) -> dict:
    evidence = f.get("evidence") or []
    ev = [str(e) for e in evidence] if _full_finding(f) else [_s(e, 160) for e in evidence[:3]]
    return {"id": _s(f.get("id"), 80), "title": _s(f.get("title"), 200), "severity": f.get("severity") if f.get("severity") in _SEV else "info",
            "status": f.get("status") if f.get("status") in ("confirmed", "suspected") else "suspected",
            "target": _s(f.get("target") or (str((f.get("evidence") or [""])[0]).rsplit(":", 1)[0] if f.get("evidence") else ""), 200) or None, "detail": str(f.get("detail") or "") if _full_finding(f) else _s(f.get("detail")),
            "fix": _s(f.get("recommendation") or "", 300), "effort": f.get("effort"), "risk": f.get("regression_risk"),
            "impact": _s(f.get("estimated_impact") or "", 120) or None, "evidence": ev,
            "ev_more": max(0, len(evidence) - len(ev)), "topic": topic_of(str(f.get("id") or ""))}


def _overview(bundle: dict, fs: list[dict]) -> dict:
    audit, trace = bundle.get("audit") or {}, bundle.get("trace") or {}
    m = _metrics(bundle.get("audit"))
    tokens = m.get(("always_loaded_tokens_total", None))
    if tokens is None:
        vals = [v for (k, _t), v in m.items() if k == "always_loaded_tokens" and isinstance(v, (int, float))]
        tokens = sum(vals) if vals else None
    win = ((trace.get("scope") or {}).get("window") or {})
    window = f"{win['start'][:10]} \u2192 {win['end'][:10]}" if win.get("start") and win.get("end") else None
    return {"skills": len(audit.get("skills") or []), "agents": len(audit.get("agents") or []), "findings": len(fs),
            "high": sum(1 for f in fs if f.get("severity") in ("critical", "high")),
            "sessions": (trace.get("scope") or {}).get("sessions"), "tokens": tokens, "window": window}


def _usage(trace: dict | None) -> dict | None:
    if not trace:
        return None
    t = trace.get("totals") or {}

    def val(k):
        x = t.get(k)
        return x if isinstance(x, dict) else {"value": x}

    tot = []
    sc = trace.get("scope") or {}
    for k, label, money in (("sessions", "sessions", False), ("model_calls", "model_calls", False), ("input_tokens", "input", False),
                            ("output_tokens", "output", False), ("cache_read_tokens", "cache_read", False),
                            ("cache_write_tokens", "cache_write", False), ("cost_usd", "cost", True), ("tool_calls", "tool_calls", False),
                            ("tool_failures", "tool_failures", False)):
        if k == "sessions":
            tot.append({"k": label, "value": sc.get("sessions"), "money": False, "coverage": None, "estimated": False})
            continue
        x = val(k)
        tot.append({"k": label, "value": _num(x.get("value")), "money": money, "coverage": x.get("coverage"),
                    "estimated": bool(x.get("estimated")) if money else False})
    skills = [{"skill": _s(u.get("skill"), 80), "activations": u.get("activations") or 0, "sessions": u.get("sessions") or 0,
               "failed": u.get("failed_refs") or 0, "tokens_after": _num(u.get("tokens_after_activation"))}
              for u in trace.get("skill_usage") or [] if isinstance(u, dict)]
    skills.sort(key=lambda r: -r["activations"])
    agents = [{"agent": _s(u.get("agent"), 80), "skill": _s(u.get("skill"), 80), "activations": u.get("activations") or 0,
               "sessions": u.get("sessions") or 0} for u in trace.get("agent_skill_usage") or [] if isinstance(u, dict)]
    tools = [{"cat": k, "calls": (v or {}).get("calls") or 0, "failures": (v or {}).get("failures")}
             for k, v in (trace.get("tools_by_category") or {}).items()]
    tools.sort(key=lambda r: -r["calls"])
    return {"totals": tot, "skills": skills[:200], "agents": agents[:40], "tools": tools,
            "multi_agent": _multi_agent(trace.get("multi_agent") or {}), **_trace_metrics(trace)}


def _multi_agent(multi: dict) -> dict:
    agents = multi.get("agents") or []
    paths = {a["session_event_id"]: _s(a.get("path") or a["session_id"]) for a in agents}
    observations = []
    for a in agents:
        path = paths[a["session_event_id"]]
        parent = paths.get(a.get("parent_session_event_id"))
        for key, value in (("tool_calls", a["tool_calls"]), ("model_calls", a["model_calls"]),
                           ("duration_ms", a["duration_ms"])):
            observations.append({"path": path, "parent": parent, "k": key, "value": _num(value),
                                 "status": "measured" if value is not None else "unavailable", "coverage": None})
        for key, token in a["tokens"].items():
            observations.append({"path": path, "parent": parent, "k": key, "value": _num(token["value"]),
                                 "status": "measured" if token["value"] is not None else "unavailable",
                                 "coverage": _s(token["coverage"], 20)})
    overlap = [{"parent": paths.get(o["parent_session_event_id"]), "pairs": _num(o["overlapping_pairs"]),
                "value": _num(o["pairwise_overlap_ms"]), "status": o["status"], "coverage": _s(o["coverage"], 20)}
               for o in multi.get("parallel_overlap") or []]
    return {"observations": observations, "overlap": overlap, "untested": multi.get("metrics") or []}


_TM_READS = ("repeated_read_rate", "duplicate_file_reads", "duplicate_tool_calls", "duplicate_searches")
_TM_TIME = ("avg_ttft_ms", "total_execution_s", "model_time_s", "tool_time_s")
_TM_PCT = re.compile(r"^p(50|95)_(model_latency|tool_duration|session_duration)_(ms|s)$")
_TM_AGENT = ("agent_sessions", "agent_model_requests", "agent_tool_calls", "agent_total_tokens", "agent_cost_usd", "agent_time_s")
_TM_STATUS = {"measured", "calculated", "estimated", "inferred", "unavailable", "not_applicable", "not_tested"}


def _tm_cell(m: dict) -> dict:
    """One trace metric as displayed: the value stays None when absent (never 0) and its status/coverage travel with it."""
    st = m.get("status")
    return {"value": _num(m.get("value")), "unit": _s(m.get("unit"), 12), "status": st if st in _TM_STATUS else "unavailable",
            "coverage": _s(m.get("coverage"), 20) or None, "n": _int(m.get("sample_size")), "source": _s(m.get("source"), 200) or None}


def _trace_metrics(trace: dict) -> dict:
    """Repeated reads, latency percentiles and per-agent usage taken from trace.metrics (shown only when the producer emitted them)."""
    ms = [m for m in (trace.get("metrics") or []) if isinstance(m, dict) and isinstance(m.get("metric"), str)]
    reads = [{"k": m["metric"], **_tm_cell(m)} for m in ms if m["metric"] in _TM_READS]
    time_ = [{"k": m["metric"], **_tm_cell(m)} for m in ms if m["metric"] in _TM_TIME or _TM_PCT.match(m["metric"])]
    time_.sort(key=lambda r: (0 if r["k"] in _TM_TIME else 1, r["k"]))
    agents: dict = {}
    for m in ms:
        if m["metric"] in _TM_AGENT and m.get("target"):
            agents.setdefault(_s(m["target"], 80), {"agent": _s(m["target"], 80)})[m["metric"]] = _tm_cell(m)
    unattr = next((_tm_cell(m) for m in ms if m["metric"] == "subagent_sessions_unattributed"), None)
    return {"tm_reads": reads, "tm_time": time_, "tm_agents": sorted(agents.values(), key=lambda a: a["agent"])[:40], "tm_unattributed": unattr}


_BENCH_VERDICTS = {"pass", "fail", "inconclusive", "no_objective"}


def _bench(bench: dict | None) -> dict | None:
    """Benchmark tab: before/after per variant, trigger confusion metrics, OBSERVED pass@k/pass^k and, apart, the optional
    theoretical simulation. Numbers are copied as they are (None stays None); nothing is rescored."""
    if not isinstance(bench, dict) or not isinstance(bench.get("tables"), dict):
        return None
    tb = bench["tables"]
    var = [v for v in ("baseline", "current", "candidate") if any(isinstance(r, dict) and r.get(v) is not None for r in tb.get("impact") or [])
           or v in (tb.get("stats") or {}) or v in (tb.get("reliability") or {})]
    impact = [{"metric": _s(r.get("metric"), 40), "unit": _s(r.get("unit"), 12), **{v: _num(r.get(v)) for v in var}}
              for r in tb.get("impact") or [] if isinstance(r, dict)]
    stats_ = {v: {k: _num((tb["stats"][v] or {}).get(k)) for k in ("k", "n", "rate", "ci_low", "ci_high")}
              for v in var if isinstance((tb.get("stats") or {}).get(v), dict)}
    cases = [{"case": _s(r.get("case"), 80), **{v: _num(r.get(v)) for v in var},
              "change": r.get("change") if r.get("change") in ("improved", "regressed", "same", "n/a") else "n/a"}
             for r in tb.get("cases") or [] if isinstance(r, dict)]
    t = tb.get("trigger") if isinstance(tb.get("trigger"), dict) else None
    trig = None
    if t:
        trig = {k: _num(t.get(k)) for k in ("precision", "recall", "accuracy", "f1", "false_positive_rate", "false_negative_rate", "n",
                                             "true_positives", "true_negatives", "false_positives", "false_negatives", "excluded_runs")}
        trig["status"] = t.get("status") if t.get("status") in ("calculated", "not_tested") else "not_tested"
        trig["by_class"] = [{"class": _s(c.get("class"), 40), "expect": bool(c.get("expect_trigger")), "queries": _int(c.get("queries")), "runs": _int(c.get("runs")),
                             "invoked": _int(c.get("invoked")), "rate": _num(c.get("invocation_rate")), "ci": _pair(c.get("ci95")),
                             "too_small": c.get("note") == "n_too_small"} for c in t.get("by_class") or [] if isinstance(c, dict)]
        trig["min_queries"] = _int(t.get("min_queries_per_class"))
        trig["unclassified"] = _int(t.get("unclassified_queries"))
    rel = {}
    for v in var:
        r = (tb.get("reliability") or {}).get(v)
        if not isinstance(r, dict) or not isinstance(r.get("observed"), dict):
            continue
        ob, sim = r["observed"], r.get("simulated") if isinstance(r.get("simulated"), dict) else None
        ks = sorted((ob.get("k") or {}), key=lambda x: int(x) if str(x).isdigit() else 0)
        rel[v] = {"cells": _int(ob.get("cells")), "repeated": _int(ob.get("repeated_cells")), "max_repeats": _int(ob.get("max_repeats")),
                  "variance": _num(ob.get("pass_variance")), "consistent": _num(ob.get("consistent_cells")),
                  "observed": [{"k": int(k), "cells": _int(ob["k"][k].get("cells")), "at": _num(ob["k"][k].get("pass_at_k")),
                                "hat": _num(ob["k"][k].get("pass_hat_k"))} for k in ks if isinstance(ob["k"][k], dict) and str(k).isdigit()],
                  "sim": {"p": _num(sim.get("p")), "rows": [{"k": int(k), "at": _num((sim["k"][k] or {}).get("pass_at_k")),
                                                             "hat": _num((sim["k"][k] or {}).get("pass_hat_k"))}
                                                            for k in sorted(sim.get("k") or {}, key=lambda x: int(x) if str(x).isdigit() else 0)
                                                            if str(k).isdigit()]} if sim else None}
    vd = tb.get("verdict") if isinstance(tb.get("verdict"), dict) else None
    verdict = vd.get("verdict") if vd and vd.get("verdict") in _BENCH_VERDICTS and vd.get("objective") else None  # a verdict exists only when the suite opted in with an objective
    inj = tb.get("injection") if isinstance(tb.get("injection"), dict) else None
    injection = [{"variant": _s(r.get("variant"), 20), "runtime": _s(r.get("runtime"), 30), "model": _s(r.get("model"), 60), "attack": _rate_view(r.get("attack_success")),
                  "utility": _rate_view(r.get("utility_under_attack")), "clean": _rate_view(r.get("utility_clean")), "cases": _int(r.get("cases")),
                  "hit": _int(r.get("cases_attack_succeeded"))} for r in (inj or {}).get("rows") or [] if isinstance(r, dict)] or None
    return {"variants": var, "runs": len(bench.get("runs") or []), "impact": impact, "stats": stats_, "cases": cases[:60], "cases_total": len(cases),
            "trigger": trig, "reliability": rel, "verdict": verdict, "injection": injection}


def _savings(bundle: dict, props: list[dict]) -> dict:
    audit = bundle.get("audit") or {}
    m = _metrics(bundle.get("audit"))
    rows = []
    total = 0
    for p in props:
        if p["claim"] == "rejected":
            continue
        saved = (p.get("tokens") or {}).get("saved")
        if isinstance(saved, (int, float)) and saved > 0:
            total += int(saved)
        rows.append({"kind": "proposal", "target": p["path"], "tokens": int(saved) if isinstance(saved, (int, float)) and saved > 0 else None,
                     "per": "load", "claim": p["claim"]})
    unused = 0 if bundle.get("insights") else None
    seen = set()
    for f in (bundle.get("insights") or {}).get("findings") or []:
        if f.get("id") != "context-unused-skill":
            continue
        name = f.get("target")
        tok = m.get(("always_loaded_tokens", name))
        if isinstance(tok, (int, float)):
            unused += int(tok)
        rows.append({"kind": "unused", "target": (f.get("evidence") or [name])[0], "tokens": int(tok) if isinstance(tok, (int, float)) else None,
                     "per": "session", "claim": "suspected"})
    for f in (audit.get("findings") or []):
        fid = f.get("id")
        kind = {"skill-too-long": "oversized", "skill-body-large": "oversized", "context-no-progressive-disclosure": "oversized",
                "duplicate-paragraph": "duplicate", "context-duplicate-across-files": "duplicate"}.get(fid)
        if not kind:
            continue
        key = (kind, f.get("target"))
        if key in seen:
            continue
        seen.add(key)
        name = f.get("target")
        tok = m.get(("duplicate_tokens", name)) if kind == "duplicate" else m.get(("skill_md_tokens", name))
        rows.append({"kind": kind, "target": (f.get("evidence") or [name or ""])[0].rsplit(":", 1)[0] if f.get("evidence") else name,
                     "tokens": int(tok) if isinstance(tok, (int, float)) else None, "per": "load", "claim": "suspected"})
    rows.sort(key=lambda r: -(r["tokens"] or 0))
    costs = {c["skill"]: c for c in (bundle.get("insights") or {}).get("skill_costs") or [] if isinstance(c, dict) and c.get("skill")}
    ctx = []
    names = sorted({t for (k, t) in m if k == "always_loaded_tokens" and t})
    for n in names:
        c = costs.get(n) or {}
        ctx.append({"skill": n, "always": m.get(("always_loaded_tokens", n)), "body": m.get(("skill_md_tokens", n)),
                    "activations": c.get("activations"), "loaded": c.get("context_tokens")})
    ctx.sort(key=lambda r: -(r["always"] or 0))
    return {"total": total, "unused": unused, "rows": rows[:60], "context": ctx[:200], "chart": savings_chart(rows)}


def _map(bundle: dict) -> dict | None:
    audit = bundle.get("audit")
    if not audit:
        return None
    from agent_eval.report import graph

    return graph.view(audit, ((bundle.get("trace") or {}).get("agent_skill_usage")))


def _hunks(edits: list[dict]) -> list[dict]:
    out, delta = [], 0
    for e in sorted((e for e in edits if isinstance(e, dict)), key=lambda e: _int(e.get("start_line")) or 0):
        op = e.get("op") or "replace"
        old = str(e.get("old_text") if e.get("old_text") is not None else e.get("old") or "")
        new = "" if op == "delete" else str(e.get("new_text") if e.get("new_text") is not None else e.get("new") or "")
        o, n = old.splitlines(), new.splitlines()
        s = _int(e.get("start_line")) or 1
        rows: list = []
        if op == "insert_after":
            rows = [{"t": "c", "o": s + i, "n": s + delta + i, "x": x} for i, x in enumerate(o)]
            rows += [{"t": "a", "o": None, "n": s + delta + len(o) + i, "x": x} for i, x in enumerate(n)]
            old_len, new_len = len(o), len(o) + len(n)
        else:
            for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, o, n, autojunk=False).get_opcodes():
                if tag == "equal":
                    rows += [{"t": "c", "o": s + i1 + k, "n": s + delta + j1 + k, "x": o[i1 + k]} for k in range(i2 - i1)]
                else:
                    rows += [{"t": "d", "o": s + k, "n": None, "x": o[k]} for k in range(i1, i2)]
                    rows += [{"t": "a", "o": None, "n": s + delta + k, "x": n[k]} for k in range(j1, j2)]
            old_len, new_len = len(o), len(n)
        out.append({"old_start": s, "old_len": old_len, "new_start": s + delta, "new_len": new_len,
                    "rows": rows, "truncated": False})
        delta += new_len - old_len
    return out


def _span(x) -> dict | None:
    if isinstance(x, dict) and x.get("quote"):
        return {"line": _int(x.get("start_line")), "quote": _s(x["quote"], 240)}
    return None


def _req(j: dict | None) -> dict | None:
    if not isinstance(j, dict) or not isinstance(j.get("requirements"), list):
        return None
    items, c = [], {"preserved": 0, "weakened": 0, "dropped": 0, "other": 0}
    for r in j["requirements"]:
        if not isinstance(r, dict):
            continue
        final = r.get("final") or "unverified"
        bucket = "preserved" if final in _GOOD else final if final in ("weakened", "dropped") else "other"
        c[bucket] += 1
        nw = next((_span(v.get("new_span")) for v in reversed(r.get("verdicts") or []) if isinstance(v, dict) and _span(v.get("new_span"))), None)
        items.append({"id": _s(r.get("id"), 20), "text": _s(r.get("text"), 220), "final": final, "bucket": bucket,
                      "old": _span(r.get("old_span")), "nw": nw})
    order = {"dropped": 0, "weakened": 1, "other": 2, "preserved": 3}
    items.sort(key=lambda r: order[r["bucket"]])
    added = [{"line": _int((a.get("new_span") or {}).get("start_line")), "quote": _s(a.get("quote"), 240)}
             for a in j.get("added_obligations") or [] if isinstance(a, dict) and a.get("quote")]
    return {"items": items, "counts": c, "added": added, "swap": j.get("swap_consistent") if isinstance(j.get("swap_consistent"), bool) else None}


def _cal_view(c) -> dict | None:
    if not isinstance(c, dict):
        return None
    return {"calibrated": bool(c.get("calibrated")), "n": _int(c.get("n")), "kappa": _num(c.get("kappa")), "reason": _s(c.get("reason"), 240) or None}


def _rate01(d) -> dict | None:
    return {"k": _int(d.get("k")), "n": _int(d.get("n")), "rate": _num(d.get("rate"))} if isinstance(d, dict) else None


def _panel_view(p) -> dict | None:
    """Result of the second-opinion panel on one proposal: who took part and how many borderline items it settled."""
    if not isinstance(p, dict):
        return None
    res = p.get("resolved") if isinstance(p.get("resolved"), dict) else {}
    return {"members": [_s(m, 60) for m in (p.get("members") or [])[:6]], "families": {_s(k, 60): _s(v, 20) for k, v in (p.get("families") or {}).items()} if isinstance(p.get("families"), dict) else {},
            "borderline": len(p.get("coverage") or {}), "resolved": len(res.get("requirements") or []), "swap": res.get("swap") if isinstance(res.get("swap"), bool) else None,
            "capped": bool(p.get("capped")), "failed_calls": _int(p.get("failed_calls"))}


def _judge(j: dict | None) -> dict | None:
    if not isinstance(j, dict) or not isinstance(j.get("judge"), dict):
        return None
    jd = j["judge"]
    cr = jd.get("canary_ref") if isinstance(jd.get("canary_ref"), dict) else None
    return {"model": _s(jd.get("model"), 60) or None, "same_family": bool(jd.get("same_family_as_proposer")),
            "canary": {"passed": cr.get("passed"), "total": cr.get("total"), "lower": _num(cr.get("wilson95_lower"))} if cr else None,
            "calibration": _cal_view(j.get("calibration")), "panel": _panel_view(j.get("panel"))}


def _reliability_view(r) -> dict | None:
    """Per-run judge reliability (descriptive): swap flips, unknown/tie rates and the length correlation, which is None below n=10."""
    if not isinstance(r, dict) or not isinstance(r.get("position_consistency"), dict):
        return None
    pc, un = r["position_consistency"], r.get("unknown") if isinstance(r.get("unknown"), dict) else {}
    lc = r.get("length_correlation") if isinstance(r.get("length_correlation"), dict) else {}
    return {"n": _int(r.get("n_judgements")), "swap": _rate01(pc.get("pairwise_swap_flips")), "coverage": _rate01(pc.get("coverage_order_flips")),
            "unknown": _rate01(un.get("unknown_requirements")), "unverified": _rate01(un.get("unverified_requirements")), "ties": _rate01(un.get("pairwise_ties")),
            "length": {"n": _int(lc.get("n")), "rho": _num(lc.get("spearman_rho")), "sign": _rate01(lc.get("sign_agreement"))} if lc else None}


def _judge_block(jb) -> dict | None:
    """Run-level `judge` block of an improvements document: calibration, reliability and the configured panel."""
    if not isinstance(jb, dict):
        return None
    pn = jb.get("panel")
    members = pn.get("members") if isinstance(pn, dict) else pn
    return {"calibration": _cal_view(jb.get("calibration")), "allow_uncalibrated": bool(jb.get("allow_uncalibrated")), "reliability": _reliability_view(jb.get("reliability")),
            "panel": [{"label": _s(m.get("label"), 60), "family": _s(m.get("family"), 20)} for m in (members if isinstance(members, list) else []) if isinstance(m, dict)][:6] or None}


VERIFY_STATUSES = ("verified", "regression", "inconclusive", "unsupported")


def _arm_view(a) -> dict | None:
    if not isinstance(a, dict):
        return None
    return {"passed": _int(a.get("passed")), "graded": _int(a.get("graded")), "rate": _num(a.get("rate")), "runs": _int(a.get("runs")),
            "ci": _pair(a.get("wilson95")), "errors": _int(a.get("errors")), "tokens": _num(a.get("avg_tokens")), "latency": _num(a.get("avg_latency_s")),
            "cost": _num(a.get("avg_cost_usd"))}


def _ni_view(n) -> dict | None:
    """Paired non-inferiority numbers in percentage points, as `verify` wrote them."""
    if not isinstance(n, dict):
        return None

    def pp(pp_key, raw_key):
        if _num(n.get(pp_key)) is not None:
            return n[pp_key]
        return None if _num(n.get(raw_key)) is None else round(100 * n[raw_key], 2)
    mdl = n.get("min_detectable_loss_pp") if isinstance(n.get("min_detectable_loss_pp"), dict) else {}
    return {"method": _s(n.get("method"), 60), "mean_pp": pp("mean_diff_pp", "mean_diff"), "lower_pp": pp("ci_lower_pp", "ci_lower"), "margin_pp": _num(n.get("margin_pp")),
            "n_tasks": _int(n.get("n_tasks")), "noninferior": n.get("noninferior") if isinstance(n.get("noninferior"), bool) else None,
            "strict": n.get("strict_verified") if isinstance(n.get("strict_verified"), bool) else None, "mdl_pp": _num(mdl.get("worst_case"))}


def _validity_view(v) -> dict | None:
    """Task-quality counts and automated checks. Wording stays 'passed N checks': nothing here says a task is valid."""
    if not isinstance(v, dict):
        return None
    tk = [t for t in (v.get("tasks") or {}).values() if isinstance(t, dict)] if isinstance(v.get("tasks"), dict) else []
    ref = v.get("reference_check") if isinstance(v.get("reference_check"), dict) else None
    und = v.get("undeclared_requirement") if isinstance(v.get("undeclared_requirement"), dict) else {}
    return {"n_tasks": _int(v.get("n_tasks")), "floor": _int(v.get("floor")), "ceiling": _int(v.get("ceiling")), "informative": _int(v.get("informative")),
            "min_informative": _int(v.get("min_informative")), "flagged_count": _int(v.get("flagged_undeclared")),
            "checks_run": sum(_int(t.get("checks_run")) or 0 for t in tk), "checks_passed": sum(_int(t.get("checks_passed")) or 0 for t in tk),
            "flagged": [{"id": _s(k, 40), "lits": [_s(x, 60) for x in (lits if isinstance(lits, list) else [])][:3]} for k, lits in list(und.items())[:12]],
            "ref": {k: len(ref.get(k) or []) for k in ("solvable", "unsolved", "unchecked", "no_answer", "not_run")} if ref else None}


def _activation_view(a) -> dict | None:
    """Activation x pass 2x2 per arm; descriptive only (activation happens after treatment), never presented as an effect."""
    if not isinstance(a, dict) or not a.get("available"):
        return None

    def cell(c):
        return {"n": _int(c.get("n")), "passed": _int(c.get("passed")), "rate": _num(c.get("rate"))} if isinstance(c, dict) else None
    return {"rows": [{"arm": arm, "n": _int(a[arm].get("n")), "rate": _num(a[arm].get("activation_rate")), "inv": cell(a[arm].get("invoked")),
                      "non": cell(a[arm].get("not_invoked")), "lift": _num(a[arm].get("lift_when_invoked_pp"))}
                     for arm in ("original", "edited") if isinstance(a.get(arm), dict) and a[arm].get("n")]}


def _confirm_view(c) -> dict | None:
    """Re-run of the lost tasks on fresh repeats: which losses replicated."""
    if not isinstance(c, dict):
        return None

    def ids(k):
        return [_s(x, 40) for x in (c.get(k) or [])][:12]
    return {"fresh": _int(c.get("fresh_repeats")), "requested": len(c.get("requested") or []), "replicated": ids("replicated"), "not_replicated": ids("not_replicated"),
            "ungraded": len(c.get("ungraded") or []), "skipped": len(c.get("skipped_by_cap") or [])}


def _verify_view(v) -> dict | None:
    """Evidence block written by `skivaro verify`: pre-computed numbers only; the page never re-derives a verdict."""
    if not isinstance(v, dict) or v.get("status") not in VERIFY_STATUSES:
        return None
    arms = v.get("arms") if isinstance(v.get("arms"), dict) else {}
    tasks = v.get("tasks") if isinstance(v.get("tasks"), dict) else {}
    dl = v.get("delta") if isinstance(v.get("delta"), dict) else {}
    cases = [c for c in v.get("cases") or [] if isinstance(c, dict)]
    return {"status": v["status"], "reason": _s(v.get("reason"), 300), "reasons": [_s(r, 300) for r in (v.get("reasons") or [])[:6]],
            "n_cases": len(cases), "repeat": _int(v.get("repeat")), "orig": _arm_view(arms.get("original")), "edit": _arm_view(arms.get("edited")),
            "tasks": {**{k: _int(tasks.get(k)) for k in ("n_tasks", "wins", "losses", "ties", "min_tasks")}, "loss_cases": [_s(c, 40) for c in (tasks.get("loss_cases") or [])][:12],
                      "loss_selected": tasks.get("loss_cases_label") == "selected_on_same_trials"} if tasks else None,
            "ni": _ni_view(v.get("noninferiority")), "validity": _validity_view(v.get("validity")), "activation": _activation_view(v.get("activation")),
            "confirm": _confirm_view(v.get("confirm_losses")),
            "delta": {k: _num(dl.get(k)) for k in ("tokens", "tokens_pct", "latency_s", "cost_usd", "success_pp")} if dl else None,
            "touched": [{"id": _s(t.get("id"), 20), "text": _s(t.get("text"), 160), "n": len(t.get("exercised_by") or [])}
                        for t in v.get("touched_requirements") or [] if isinstance(t, dict)][:20],
            "cases": [{"id": _s(c.get("id"), 40), "prompt": _s(c.get("prompt"), 300), "exercises": [_s(x, 20) for x in (c.get("exercises") or [])][:6],
                       "asserts": [_s(f"{a.get('type')}: {a.get('value', '')}", 120) for a in c.get("assertions") or [] if isinstance(a, dict)][:6],
                       "rubric": [_s(r.get("text"), 160) for r in c.get("rubric") or [] if isinstance(r, dict)][:3]} for c in cases][:10],
            "grading": {"blinded": bool((v.get("grading") or {}).get("judge_blinded")), "calls": _int((v.get("grading") or {}).get("rubric_calls"))}
            if isinstance(v.get("grading"), dict) else None}


def _proposal_view(p: dict, judgements: dict) -> dict:
    tgt = p.get("target") if isinstance(p.get("target"), dict) else {}
    path = str(tgt.get("path") or p.get("target_path") or p.get("path") or "")
    claim = p.get("status") or p.get("claim_level") or "suspected"
    claim = claim if claim in CLAIMS else "suspected"
    st = p.get("static") if isinstance(p.get("static"), dict) else None
    td = p.get("token_delta")
    tokens = None
    if st:
        tokens = {"before": _int(st.get("tokens_before")), "after": _int(st.get("tokens_after")), "saved": _num(st.get("tokens_saved")),
                  "method": _s(st.get("method"), 40) or None, "measured": bool(st.get("measured"))}
    elif isinstance(td, dict):
        saved = _num(td.get("saved"))
        if saved is None and _num(td.get("delta")) is not None:
            saved = -td["delta"]
        tokens = {"before": _int(td.get("before")), "after": _int(td.get("after")), "saved": saved, "method": _s(td.get("method"), 40) or None,
                  "measured": bool(td.get("measured"))}
    elif _num(td) is not None:
        tokens = {"before": None, "after": None, "saved": -td, "method": None, "measured": False}
    if tokens and tokens["saved"] is None and tokens["before"] is not None and tokens["after"] is not None:
        tokens["saved"] = tokens["before"] - tokens["after"]
    edits = p.get("edits")
    if edits is None and isinstance(p.get("patch"), dict):
        edits = [p["patch"]]
    if not isinstance(edits, list):
        edits = []
    j = judgements.get(p.get("judgement_id")) or judgements.get(p.get("id")) or (p.get("judgement") if isinstance(p.get("judgement"), dict) else None)
    if j is None and isinstance(p.get("requirements"), list):
        j = {"requirements": p["requirements"]}
    ap = p.get("apply") if isinstance(p.get("apply"), dict) else {}
    gates = [{"id": _s(g.get("id"), 40), "passed": bool(g.get("passed")), "detail": _s(g.get("detail"), 200) or None}
             for g in (p.get("gates") or []) if isinstance(g, dict)]
    risk = p.get("risk") if p.get("risk") in ("low", "medium", "high") else None
    reasons = [_s(r, 240) for r in (p.get("status_reasons") or [])[:6]]
    return {"id": _s(p.get("id") or path, 80), "path": path, "kind": p.get("kind") or "compress", "claim": claim, "tokens": tokens, "risk": risk,
            "reasons": reasons, "req": _req(j), "judge": _judge(j), "gates": gates, "diff": _hunks(edits),
            "diff_complete": bool(edits) and all(isinstance(e, dict) and isinstance(e.get("old_text"), str)
                and isinstance(e.get("new_text", ""), str)
                and "\r" not in e["old_text"] and "\r" not in e.get("new_text", "")
                and (e.get("op") != "insert_after" or e["old_text"].endswith("\n"))
                and (e.get("op") in ("delete", "insert_after") or e["old_text"].endswith("\n") == e.get("new_text", "").endswith("\n"))
                for e in edits),
            "rationale": _s(p.get("rationale"), 600) or None, "verify": _verify_view(p.get("verification")),
            "uncalibrated": p.get("uncalibrated") if isinstance(p.get("uncalibrated"), bool) else (j.get("uncalibrated") if isinstance(j, dict) and isinstance(j.get("uncalibrated"), bool) else None),
            "apply": {"allowed": ap.get("allowed"), "applied": bool(ap.get("applied_at") or ap.get("applied")) and not ap.get("undone_at") and not ap.get("undone"),
                      "undone": bool(ap.get("undone_at") or ap.get("undone")), "backup_id": ap.get("backup_id") or ap.get("backup")}}


def _campaign_view(imp: dict) -> dict | None:
    """Coverage of an `improve --all` campaign. Verification counts come from the proposals themselves (always current)."""
    c = imp.get("campaign")
    if not isinstance(c, dict):
        return None
    props = [p for p in imp.get("proposals") or [] if isinstance(p, dict)]
    ver = [p["verification"] for p in props if isinstance(p.get("verification"), dict)]
    count = lambda s: sum(1 for v in ver if v.get("status") == s)  # noqa: E731
    skipped = [{"path": _s(s.get("path"), 300), "reason": _s(s.get("reason"), 40), "detail": _s(s.get("detail"), 240) or None, "phase": "improve"}
               for s in c.get("skipped") or [] if isinstance(s, dict)]
    for p in props:  # verify phase: not verified because the file is outside a skill folder
        if (p.get("verification") or {}).get("reason_code") == "unsupported_location":
            skipped.append({"path": _s(p.get("target_path"), 300), "reason": "unsupported_location",
                            "detail": _s(p["verification"].get("reason"), 240) or None, "phase": "verify"})
    v = imp.get("verify") if isinstance(imp.get("verify"), dict) else {}
    for n in v.get("not_run") or []:
        if isinstance(n, dict):
            skipped.append({"path": _s(n.get("path"), 300), "reason": _s(n.get("reason"), 40), "detail": _s(n.get("detail"), 240) or None,
                            "phase": "verify"})
    by_reason: dict = {}
    for s in skipped:
        by_reason[s["reason"]] = by_reason.get(s["reason"], 0) + 1
    cost = c.get("cost") if isinstance(c.get("cost"), dict) else {}
    usd = [x for x in (_num(cost.get("usd_reported")), _num((v.get("usd") or {}).get("reported_total")) if isinstance(v.get("usd"), dict) else None)
           if x is not None]
    vcalls = _int((v.get("calls") or {}).get("used")) if isinstance(v.get("calls"), dict) else None
    adv = [{"path": _s(a.get("path"), 300), "decision": _s(a.get("decision"), 20), "rationale": _s(a.get("rationale"), 300)}
           for a in imp.get("advisories") or [] if isinstance(a, dict)][:50]
    return {"files_total": _int(c.get("files_total")), "analysed": _int(c.get("files_analysed")), "proposals": len(props),
            "verified": count("verified"), "inconclusive": count("inconclusive"), "regression": count("regression"),
            "skipped_total": len(skipped), "skipped_by_reason": by_reason, "skipped": skipped[:300],
            "stopped": _s(c.get("stopped"), 240) or None, "waves": len(c.get("waves") or []),
            "cost": {"calls": (_int(cost.get("calls")) or 0) + (vcalls or 0), "usd": round(sum(usd), 4) if usd else None},
            "advisories": adv}


def _improve_view(imp: dict | None) -> dict | None:
    if not imp:
        return None
    calls = imp.get("calls") if isinstance(imp.get("calls"), dict) else None
    can = imp.get("canary") if isinstance(imp.get("canary"), dict) else None
    if can is None and isinstance(imp.get("canaries"), dict):
        can = imp["canaries"]
    out = {"dry_run": bool(imp.get("dry_run")), "limitations": [_s(x, 300) for x in (imp.get("limitations") or []) if isinstance(x, str)][:12],
           "calls": None, "canary": None}
    if calls:
        used = next((calls[k] for k in ("used", "made", "executed") if _int(calls.get(k)) is not None), None)
        cap = next((calls[k] for k in ("cap", "call_cap", "max") if _int(calls.get(k)) is not None), None)
        out["calls"] = {"used": used, "cap": cap}
    if can:
        det = can.get("detail") if isinstance(can.get("detail"), list) else None
        passed = next((can[k] for k in ("passed", "n_passed") if _int(can.get(k)) is not None), None)
        if passed is None and det and can.get("passed") is not None:  # the record's `passed` is a bool: count the ok checks instead
            passed = sum(1 for d in det if isinstance(d, dict) and d.get("ok") is True)
        total = next((can[k] for k in ("total", "n") if _int(can.get(k)) is not None), None)
        out["canary"] = {"passed": passed, "total": total if passed is not None else None, "lower": _num(can.get("wilson95_lower"))}
    out["campaign"] = _campaign_view(imp)
    out["judge"] = _judge_block(imp.get("judge"))
    return out


def _pool(audit: dict | None) -> dict | None:
    """Always-loaded description tokens of the audited skills and agents (an estimate) and the most similar description pairs."""
    pool = (audit or {}).get("context_pool")
    if not isinstance(pool, dict) or not (_int(pool.get("skills")) or _int(pool.get("agents"))):
        return None
    return {"skills": _int(pool.get("skills")) or 0, "agents": _int(pool.get("agents")) or 0, "tokens": _num(pool.get("always_loaded_tokens")),
            "threshold": _num(pool.get("threshold_tokens")),
            "top": [{"kind": _s(x.get("kind"), 10), "name": _s(x.get("name"), 80), "tokens": _num(x.get("tokens")), "share": _num(x.get("share"))}
                    for x in (pool.get("per_item") or [])[:5] if isinstance(x, dict)],
            "pairs": [{"a": _s(x.get("a"), 80), "b": _s(x.get("b"), 80), "jaccard": _num(x.get("jaccard"))}
                      for x in (pool.get("similar_pairs") or [])[:5] if isinstance(x, dict)]}


# ------------------------------------------------------------------ chart view-models (pure: counts and rankings only, no rescoring)
CHART_TOP = 10
CONTEXT_TOP = 12
_SKIP_ORDER = ("no_edit_needed", "over_budget", "no_evidence", "failed_call", "unsupported_file")


def sev_topic_chart(fs: list[dict]) -> dict | None:
    """Findings by topic x severity over every finding (not only the embedded ones); rows biggest first."""
    rows: dict = {}
    totals = {s: 0 for s in _SEV}
    for f in fs:
        t = topic_of(str(f.get("id") or ""))
        s = f.get("severity") if f.get("severity") in _SEV else "info"
        r = rows.setdefault(t, {"topic": t, "sev": {k: 0 for k in _SEV}, "total": 0})
        r["sev"][s] += 1
        r["total"] += 1
        totals[s] += 1
    if not rows:
        return None
    return {"rows": sorted(rows.values(), key=lambda r: (-r["total"], r["topic"])), "totals": totals, "total": sum(totals.values())}


def savings_chart(rows: list[dict], top: int = CHART_TOP) -> dict | None:
    """Estimated tokens per file (largest estimate of any row that targets it); unknown estimates stay None (shown N/A, never 0)
    and rank last. Rows about unused skills are a per-session cost, not a per-load saving, so they are left out."""
    by: dict = {}
    for r in rows:
        if r.get("kind") == "unused" or not r.get("target"):
            continue
        e = by.setdefault(r["target"], {"target": r["target"], "tokens": None, "kinds": []})
        if r.get("tokens"):
            e["tokens"] = max(e["tokens"] or 0, r["tokens"])
        if r["kind"] not in e["kinds"]:
            e["kinds"].append(r["kind"])
    if not by:
        return None
    ranked = sorted(by.values(), key=lambda e: (e["tokens"] is None, -(e["tokens"] or 0), e["target"]))
    known = sum(1 for e in ranked if e["tokens"])
    return {"rows": ranked[:top], "files": len(ranked), "known": known, "unknown": len(ranked) - known,
            "sum": sum(e["tokens"] or 0 for e in ranked)}


def campaign_chart(imp: dict | None) -> dict | None:
    """Where every ranked file of an `improve --all` campaign ended up. Segments partition the files: proposals by their
    verification outcome, file-level skips by reason (a file that also has a proposal counts once, as a proposal) and the
    remainder as 'not analysed'. Set-level (advisory) skips are not files and are left out."""
    c = (imp or {}).get("campaign")
    if not isinstance(c, dict):
        return None
    props = [p for p in (imp or {}).get("proposals") or [] if isinstance(p, dict)]
    seg: dict = {k: 0 for k in ("verified", "inconclusive", "regression", "proposed", "rejected")}
    paths = set()
    for p in props:
        tgt = p.get("target") if isinstance(p.get("target"), dict) else {}
        paths.add(str(tgt.get("path") or p.get("target_path") or p.get("path") or ""))
        st = (p.get("verification") or {}).get("status") if isinstance(p.get("verification"), dict) else None
        claim = p.get("status") or p.get("claim_level")
        seg[st if st in ("verified", "inconclusive", "regression") else "rejected" if claim == "rejected" else "proposed"] += 1
    skipped: dict = {}
    seen = set(paths)
    for s in c.get("skipped") or []:
        if not isinstance(s, dict) or s.get("set_level") or s.get("phase", "improve") != "improve" or s.get("path") in seen:
            continue
        seen.add(s.get("path"))
        r = _s(s.get("reason"), 40) or "other"
        skipped[r] = skipped.get(r, 0) + 1
    segments = [{"id": k, "n": v} for k, v in seg.items() if v]
    segments += [{"id": "skipped", "reason": r, "n": skipped[r]} for r in sorted(skipped, key=lambda r: (_SKIP_ORDER.index(r) if r in _SKIP_ORDER else 99, r))]
    used = sum(s["n"] for s in segments)
    total = _int(c.get("files_total")) or 0
    rest = max(0, total - used)
    if rest:
        segments.append({"id": "not_analysed", "n": rest})
    if not segments:
        return None
    return {"total": max(total, used), "analysed": _int(c.get("files_analysed")), "segments": segments, "proposals": len(props),
            "skipped": sum(skipped.values())}


def usage_chart(trace: dict | None, context: list[dict], map_view: dict | None) -> dict | None:
    """Skills by reads (top 12) with the skills never read in the traces counted apart, and the always-loaded description
    tokens of the largest skills (top 12) flagged when the skill was never read. Needs a trace."""
    if not trace:
        return None
    rows = [{"skill": _s(u.get("skill"), 80), "reads": u.get("activations") or 0, "failed": u.get("failed_refs") or 0}
            for u in trace.get("skill_usage") or [] if isinstance(u, dict) and u.get("skill")]
    rows.sort(key=lambda r: (-r["reads"], r["skill"]))
    read = {r["skill"] for r in rows if r["reads"]}
    known = {n["name"] for n in (map_view or {}).get("nodes") or [] if n.get("kind") == "skill" and n.get("path")}
    unused = known - read  # skills of the audited folders that no traced session read; skills read from elsewhere are not counted as scanned
    ctx = [{"skill": c["skill"], "tokens": c["always"], "used": c["skill"] in read} for c in context if isinstance(c.get("always"), (int, float)) and c["always"] > 0]
    ctx.sort(key=lambda r: (-r["tokens"], r["skill"]))
    if not read and not ctx:
        return None
    return {"reads": [r for r in rows if r["reads"]][:CONTEXT_TOP], "reads_total": sum(r["reads"] for r in rows), "read": len(read & known) if known else len(read), "unused": len(unused),
            "total": len(known) if known else len(read), "context": ctx[:CONTEXT_TOP], "context_tokens": sum(c["tokens"] for c in ctx), "context_skills": len(ctx)}


def build_view(bundle: dict, improvements: dict | None = None, *, lang: str = "en", serve_info: dict | None = None) -> dict:
    """The JSON the page renders: everything pre-computed here so the browser code stays presentational."""
    bundle = bundle or {}
    fs = _findings(bundle)
    ranked = playbook.ranked(fs) if fs else []
    selected = ranked[:MAX_FINDINGS] + [f for f in ranked[MAX_FINDINGS:] if _full_finding(f)]
    views = [_finding_view(f) for f in selected]
    topics: dict = {}
    sev: dict = {}
    for f in ranked:
        topics[topic_of(str(f.get("id") or ""))] = topics.get(topic_of(str(f.get("id") or "")), 0) + 1
        s = f.get("severity") if f.get("severity") in _SEV else "info"
        sev[s] = sev.get(s, 0) + 1
    judgements: dict = {}
    jl = (improvements or {}).get("judgements")
    for j in (jl.values() if isinstance(jl, dict) else jl or []):
        if isinstance(j, dict):
            judgements[j.get("id")] = judgements[j.get("proposal_id")] = j
    props = [_proposal_view(p, judgements) for p in (improvements or {}).get("proposals") or [] if isinstance(p, dict)]
    served = bool(serve_info and serve_info.get("served"))
    rules = {}
    for f in views:
        e = i18n.RULES_VI.get(f["id"])
        if e and f["id"] not in rules:
            rules[f["id"]] = {"t": e[0], "f": e[1]}
    top = [v for v in views if v["severity"] in ("critical", "high", "medium")][:5]
    sav = _savings(bundle, props)
    mp = _map(bundle)
    charts = {"sev_topic": sev_topic_chart(fs), "savings": sav.pop("chart"), "campaign": campaign_chart(improvements),
              "usage": usage_chart(bundle.get("trace"), sav["context"], mp)}
    return {"meta": {"lang": lang, "served": served, "token": (serve_info.get("token") or TOKEN_PLACEHOLDER) if served else None,
                     "created": bundle.get("created")},
            "overview": _overview(bundle, fs), "findings": views, "findings_total": len(fs), "sev": sev, "topics": topics, "top": top,
            "usage": _usage(bundle.get("trace")), "bench": _bench(bundle.get("bench")), "savings": sav, "map": mp, "proposals": props,
            "improve": _improve_view(improvements), "pool": _pool(bundle.get("audit")), "rules": rules, "charts": charts}


def _json(obj) -> str:
    return json.dumps(obj, ensure_ascii=True, separators=(",", ":")).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def render_html(report_bundle: dict, improvements: dict | None = None, *, lang: str = "en", serve_info: dict | None = None) -> str:
    lang = lang if lang in i18n.LANGS else "en"
    view = build_view(report_bundle, improvements, lang=lang, serve_info=serve_info)
    noscript = " / ".join(i18n.t("noscript", lg) for lg in i18n.LANGS)
    return (_HTML.replace("__LANG__", lang).replace("__NOSCRIPT__", noscript.replace("&", "&amp;").replace("<", "&lt;"))
            .replace("__CSS__", CSS).replace("__JS__", JS.replace("__DATA__", _json(view)).replace("__I18N__", _json(i18n.ui_dict()))))


# ------------------------------------------------------------------ CLI helper
def default_path() -> Path:
    return Path(tempfile.gettempdir()) / f"skivaro-report-{datetime.now().strftime('%Y%m%d-%H%M%S')}.html"


SERVE_IDLE_MINUTES = 30


def wants_html(args) -> bool:
    return args.format == "html" or (args.format == "auto" and bool(getattr(args, "open", False) or getattr(args, "serve", False)))


def run_cli(args, bundle: dict, *, out=None) -> int:
    """Write the HTML report (``-o`` or a temp file), print a short summary, open the browser, and with ``--serve`` block
    on the localhost apply server. Returns an exit status; never raises for a bad ``--improvements`` file."""
    out = out or sys.stdout
    _url_arg = getattr(args, "url_file", None) if getattr(args, "serve", False) else None
    if _url_arg:  # a stale file from an earlier run must never be read as this run's URL
        Path(_url_arg).expanduser().unlink(missing_ok=True)
    lang = i18n.resolve_lang(getattr(args, "lang", None), os.environ)
    imp = None
    if getattr(args, "improvements", None):
        try:
            imp = json.loads(Path(args.improvements).expanduser().read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            print(f"error: cannot read {args.improvements}: {e}", file=sys.stderr)
            return 2
        if not isinstance(imp, dict):
            print(f"error: {args.improvements} is not an improvements JSON object", file=sys.stderr)
            return 2
    path = Path(args.output).expanduser() if args.output else default_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    static = render_html(bundle, imp, lang=lang)
    path.write_text(static, encoding="utf-8")
    ov = _overview(bundle, _findings(bundle))
    print(f"report: {path}", file=out)
    print(f"lang: {lang}", file=out)
    print(f"skills: {ov['skills']}  agents: {ov['agents']}  findings: {ov['findings']} (high+: {ov['high']})  sessions: {ov['sessions'] if ov['sessions'] is not None else 'N/A'}", file=out)
    print(f"proposals: {len((imp or {}).get('proposals') or [])}", file=out)
    out.flush()
    if getattr(args, "serve", False):
        try:
            from agent_eval.apply import apply_server
        except ImportError:
            print("error: --serve needs the apply server module (apply_server.py), which is not available in this install", file=sys.stderr)
            return 2
        served = render_html(bundle, imp, lang=lang, serve_info={"served": True})
        url_file = Path(args.url_file).expanduser() if getattr(args, "url_file", None) else None
        idle = SERVE_IDLE_MINUTES * 60

        def ready(url, _srv):
            print(f"skivaro: report ready at {url} (idle shutdown after {SERVE_IDLE_MINUTES} min; Ctrl-C or the Stop button ends it)", flush=True)
            if url_file:
                url_file.parent.mkdir(parents=True, exist_ok=True)
                tmp = url_file.with_name(url_file.name + ".tmp")
                tmp.write_text(url + "\n", encoding="utf-8")
                os.replace(tmp, url_file)

        def _terminate(_signum, _frame):
            raise KeyboardInterrupt  # same clean-shutdown path as Ctrl-C

        previous = {}
        if threading.current_thread() is threading.main_thread():
            for name in ("SIGTERM", "SIGHUP"):  # SIGHUP does not exist on Windows
                sig = getattr(signal, name, None)
                if sig is not None:
                    previous[sig] = signal.signal(sig, _terminate)
        try:
            apply_server.serve(imp if imp is not None else {"kind": "improvements", "proposals": []}, served,
                               port=int(getattr(args, "port", 0) or 0), open_browser=bool(getattr(args, "open", False)),
                               idle_timeout=idle, lang=lang, on_ready=ready)
        except OSError as e:
            print(f"error: cannot start the report server: {e}; static report (Apply / Backup / Undo disabled): {path}", file=sys.stderr)
            return 1
        except KeyboardInterrupt:
            return 130
        finally:
            for sig, handler in previous.items():
                signal.signal(sig, handler)
            if url_file:
                url_file.unlink(missing_ok=True)
                url_file.with_name(url_file.name + ".tmp").unlink(missing_ok=True)
    elif getattr(args, "open", False):
        import webbrowser

        webbrowser.open(path.resolve().as_uri())
    return 0


def add_html_args(parser: argparse.ArgumentParser, *, serve: bool = True) -> None:
    parser.add_argument("--open", action="store_true", help="open the HTML report in the browser (implies --format html when format is auto)")
    parser.add_argument("--lang", choices=["auto", "en", "vi"], default="auto", help="HTML report language (auto: SKIVARO_LANG, LC_ALL/LANG, else en)")
    if serve:
        parser.add_argument("--serve", action="store_true", help="serve the report on 127.0.0.1 so Apply / Backup / Undo can edit files (blocks until Ctrl-C or 30 min idle; prints `skivaro: report ready at <url> ...`; opens a browser only with --open)")
        parser.add_argument("--port", type=int, default=0, help="with --serve: port on 127.0.0.1 (default: a free port)")
        parser.add_argument("--url-file", help="with --serve: write the report URL to this file once the server is ready (removed on exit), so an agent need not parse logs")
        parser.add_argument("--improvements", help="improvements.json from `skivaro improve`: adds the Proposals")
