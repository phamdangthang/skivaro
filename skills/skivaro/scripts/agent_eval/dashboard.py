"""Statistics dashboard: one section model, two renderers (coloured box tables for terminals, GFM for agent chats).

Input is a report bundle {kind:'report', audit, trace, bench}; any part may be None and every key is read
defensively. No 0-100 score: only counts, measured values and their data status.
"""

from __future__ import annotations

import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import playbook
from .schema import CATEGORIES, categorize

SEV = ["critical", "high", "medium", "low", "info"]
_SEV_LETTER = {"critical": "C", "high": "H", "medium": "M", "low": "L", "info": "I"}
_RUNTIMES = ["claude", "codex", "omp", "opencode", "gemini"]
_OPS = {"max": "<=", "min": ">=", "<=": "<=", ">=": ">="}
FRESH_DAYS = 14
_HIGHER_BETTER = ("success", "rate_pass", "precision", "recall", "pass", "uplift")
# Substring priority for picking the most important metric of a group (earlier = more important).
_PRIORITY = ["cost_per_success", "total_tokens", "tokens", "cost", "tool_failure", "failure_rate", "duplicate",
             "retr", "peak_context", "always_loaded", "precision", "recall", "success", "latency", "duration"]
_ANSI = {"critical": "1;31", "high": "31", "medium": "33", "low": "36", "info": "2", "measured": "32",
         "static": "32", "partial": "33", "not_tested": "2", "unavailable": "2", "N/A": "2", "confirmed": "32",
         "suspected": "33", "estimated": "33", "inferred": "33", "calculated": "32", "not_applicable": "2", "compatible": "32", "incompatible": "31", "unknown": "2", "improved": "32",
         "regressed": "31", "added": "31", "removed": "32"}


def normalize(obj: dict) -> dict:
    """Wrap an audit / trace / bench result into a report bundle; bundles pass through."""
    k = (obj or {}).get("kind")
    if k == "report":
        return obj
    if k in ("audit", "trace", "bench"):
        return {"kind": "report", "audit": None, "trace": None, "bench": None, k: obj}
    if k == "ablation":
        return {"kind": "report", "audit": None, "trace": None, "bench": obj}
    if "skills" in obj and "findings" in obj:
        return {"kind": "report", "audit": obj, "trace": None, "bench": None}
    if "totals" in obj and "scope" in obj:
        return {"kind": "report", "audit": None, "trace": obj, "bench": None}
    return {"kind": "report", "audit": None, "trace": None, "bench": obj if obj.get("runs") is not None else None}


# ------------------------------------------------------------------ formatting
def _num(v) -> str:
    if isinstance(v, bool):
        return str(v)
    if isinstance(v, int) or (isinstance(v, float) and v.is_integer()):
        return f"{v:,.0f}"
    if isinstance(v, float):
        return f"{v:,.0f}" if abs(v) >= 1000 else f"{v:.4g}"
    return "N/A" if v is None else str(v)


def _val(m: dict) -> str:
    v = m.get("value")
    if v is None:
        return "N/A"
    u = m.get("unit")
    if u in ("usd", "USD", "$"):
        return (f"${v:,.2f}" if abs(v) >= 1 else f"${v:,.4f}") if isinstance(v, (int, float)) else str(v)
    if u in (None, "", "count"):
        return _num(v)
    return f"{_num(v)} {u}" if u != "%" else f"{_num(v)}%"


def _findings(b: dict) -> list[dict]:
    out = []
    for part in ("audit", "trace", "bench", "insights"):
        out += [f for f in ((b.get(part) or {}).get("findings") or []) if isinstance(f, dict)]
    return out


def _metrics(b: dict) -> list[dict]:
    out = []
    for part in ("audit", "trace", "bench", "insights"):
        out += [m for m in ((b.get(part) or {}).get("metrics") or []) if isinstance(m, dict)]
    return out


def _cat(f: dict) -> str:
    return f.get("category") or categorize(f.get("id", ""))


def _sev_counts(fs: list[dict]) -> dict:
    c = {s: {"confirmed": 0, "suspected": 0} for s in SEV}
    for f in fs:
        s = f.get("severity") if f.get("severity") in c else "info"
        c[s]["confirmed" if f.get("status") == "confirmed" else "suspected"] += 1
    return c


def _lower(s: str) -> str:
    return (s or "").lower()


def _is_valued(m: dict) -> bool:
    return m.get("value") is not None and m.get("status") not in ("unavailable", "not_tested", "not_applicable")


# ------------------------------------------------------------------ derived tables
_STATUS_RANK = ["measured", "calculated", "estimated", "inferred"]


def _coverage(b: dict) -> tuple[list[list[str]], list[str]]:
    audit, trace, bench = b.get("audit"), b.get("trace"), b.get("bench")
    ms, fs = _metrics(b), _findings(b)
    rows, notes = [], []
    for key, layer, title in CATEGORIES:
        gm = [m for m in ms if m.get("group") == key]
        gf = [f for f in fs if _cat(f) == key]
        valued = [m for m in gm if _is_valued(m)]
        source = audit if layer == "static" else trace if layer == "runtime" else bench
        if key == "architecture" and audit is not None and not (audit.get("agents") or []) and not gf:
            st = "not_applicable"
            notes.append("Architecture: no agents audited.")
        elif layer == "static":
            st = "static" if audit else "not_tested"
        elif valued:
            best = min(valued, key=lambda m: _STATUS_RANK.index(m["status"]) if m.get("status") in _STATUS_RANK else 9)
            st = best["status"] if best.get("status") in _STATUS_RANK else "measured"
            if any(m.get("status") == "unavailable" for m in gm):
                st = "partial"
        elif gf and (source or bench):
            st = "inferred"
        elif gm and all(m.get("status") == "not_tested" for m in gm):
            st = "not_tested"
        elif layer == "runtime" and trace:
            st = "unavailable"
        else:
            st = "not_tested"
        sc = _sev_counts(gf)
        fcell = " ".join(f"{_SEV_LETTER[s]}{sum(sc[s].values())}" for s in SEV if sum(sc[s].values())) or "-"
        rows.append([layer, title, st, str(len(gm)), fcell])
    return rows, notes


def _dur(v: float) -> str:
    return f"{v / 3600:.1f} h" if v >= 3600 else f"{v / 60:.1f} min" if v >= 120 else f"{v:.1f} s"


def _fmt(m: dict) -> str:
    v = m.get("value")
    if isinstance(v, (int, float)) and m.get("unit") == "s":
        return _dur(v)
    if isinstance(v, (int, float)) and m.get("unit") == "ratio":
        return f"{v * 100:.0f}%"
    return _val(m)


def _agg(ms: list[dict], name: str, label: str, how: str = "sum") -> dict | None:
    """One row for a metric that exists once per skill: sum it (or take max) when there are several."""
    xs = [m for m in ms if m.get("metric") == name and m.get("value") is not None]
    if not xs:
        return None
    vals = [m["value"] for m in xs]
    return {**xs[0], "label": label + (f" (all {len(xs)} skills)" if len(xs) > 1 else ""),
            "value": sum(vals) if how == "sum" else max(vals), "target": None}


_LABELS = {"model_requests": "Model requests", "total_tool_calls": "Tool calls", "retry_count": "Retries after failure",
           "loop_incidents": "Loop incidents", "interrupted_sessions": "Interrupted sessions",
           "verification_after_edit_rate": "Verification after edit"}
_KEY_IDS = ["model_requests", "input_tokens", "output_tokens", "cache_read_tokens", "estimated_cost_usd",
            "peak_context_tokens", "compactions", "total_execution_s", "total_tool_calls", "tool_failure_rate",
            "duplicate_file_reads", "retry_count", "loop_incidents", "interrupted_sessions",
            "verification_after_edit_rate"]


_DIAG_IDS = ["estimated_cost_usd", "peak_context_tokens", "duplicate_file_reads", "retry_count", "loop_incidents",
             "verification_after_edit_rate", "compactions"]


def _key_metrics(b: dict, cap: int = 30, ids: list[str] | None = None) -> list[list[str]]:
    ms = _metrics(b)
    trace = b.get("trace") or {}
    by_id: dict[str, dict] = {}
    for m in ms:
        if m.get("target") is None and m.get("metric") not in by_id:
            by_id[m["metric"]] = m
    chosen: list[dict] = []
    t = trace.get("totals") or {}
    if not ids and not by_id.get("input_tokens") and isinstance(t.get("input_tokens"), dict):  # trace without metrics list
        for lab, k, g in (("Input tokens", "input_tokens", "token_cost"), ("Output tokens", "output_tokens", "token_cost"),
                          ("Estimated cost", "cost_usd", "token_cost")):
            d = t.get(k)
            if isinstance(d, dict):
                chosen.append({"metric": k, "label": lab, "value": d.get("value"), "unit": "usd" if k == "cost_usd" else "tokens",
                               "status": "estimated" if k == "cost_usd" else "measured", "group": g, "coverage": d.get("coverage")})
    chosen += [by_id[k] for k in (ids or _KEY_IDS) if k in by_id]
    for m in (_agg(ms, "always_loaded_tokens", "Always-loaded tokens"), _agg(ms, "on_demand_tokens", "On-demand tokens")):
        if m and not ids:
            chosen.append(m)
    low = lambda m: _lower(m.get("metric"))  # noqa: E731
    for m in [] if ids else ms:
        n = low(m)
        if (m.get("source") == "benchmark" or m.get("group") in ("trigger", "skill_impact", "cross_model", "task_effectiveness")) \
                and any(x in n for x in ("success", "uplift", "precision", "recall", "cost_per", "worst")):
            chosen.append(m)
    rows, seen = [], set()
    for m in chosen:
        k = (m.get("metric"), m.get("target"), m.get("runtime"), m.get("model"))
        if k in seen:
            continue
        seen.add(k)
        lab = m.get("label") or _LABELS.get(m.get("metric")) or str(m.get("metric")).replace("_", " ").capitalize()
        who = " / ".join(str(x) for x in (m.get("target"), m.get("runtime"), m.get("model")) if x)
        cov = m.get("coverage") or (f"n={m['sample_size']}" if m.get("sample_size") is not None else "-")
        st = "N/A" if m.get("value") is None and m.get("status") != "not_tested" else str(m.get("status"))
        rows.append([str(m.get("group") or "-").replace("_", " "),
                     lab + (f" [{who}]" if who and f"({who})" not in lab else ""), _fmt(m), st, str(cov)])
    return rows[:cap]


def _cv(d, money: bool = False) -> str:
    if not isinstance(d, dict):
        return _num(d)
    v = d.get("value")
    if v is None:
        return "N/A"
    s = f"${v:,.2f}" if money else _num(v)
    if money and d.get("estimated"):
        s = "~" + s  # includes pricing-table estimates
    n, _, t = str(d.get("coverage") or "").partition("/")
    return s if not t or n == t else f"{s} ({d['coverage']})"


def _usage(b: dict, cap_models: int = 2) -> list[list[str]]:
    t = b.get("trace") or {}
    if not t:
        return []
    sess = [x for x in (t.get("sessions") or []) if isinstance(x, dict)]
    rows = []
    for tag, items in (("runtime", (t.get("by_runtime") or {}).items()), ("model", list((t.get("by_model") or {}).items())[:cap_models])):
        for k, v in items:
            n = str(sum(1 for x in sess if x.get("runtime") == k)) if tag == "runtime" and sess else "-"
            rows.append([k, n, _num(v.get("model_calls")), _cv(v.get("input_tokens")), _cv(v.get("output_tokens")),
                         _cv(v.get("cache_read_tokens")), _cv(v.get("cost_usd"), True)])
    return rows


def _tools(b: dict) -> list[list[str]]:
    tc = (b.get("trace") or {}).get("tools_by_category") or {}
    rows = [[k, _num(v.get("calls")), _num(v.get("failures"))] for k, v in sorted(tc.items(), key=lambda kv: -(kv[1].get("calls") or 0))
            if (v.get("calls") or 0) > 0]
    return rows[:4]


def _short_ev(e, maxlen: int = 56) -> str:
    e = str(e)
    path, sep, line = e.partition(":")
    if path.startswith(("/", "~")):
        p = os.path.expanduser(path)
        for base, pre in ((Path.cwd(), ""), (Path.home(), "~/")):
            try:
                path = pre + str(Path(p).relative_to(base))
                break
            except ValueError:
                continue
    e = path + sep + line
    if len(e) > maxlen:
        tail = min(max(maxlen // 2, len(Path(path).name) + len(sep + line)), maxlen - 2)
        e = e[: maxlen - tail - 1] + "…" + e[-tail:]
    return e


def _clip(s, n: int) -> str:
    s = str(s)
    return s if len(s) <= n else s[: n - 1] + "…"


def _opportunities(b: dict, top: int = 5) -> list[list[str]]:
    rows, groups = [], {}
    for f in playbook.ranked(_findings(b)):  # identical findings from duplicate copies collapse into one row
        key = (f.get("id"), f.get("title"))
        if key in groups:
            groups[key][1] += 1
        elif len(groups) < top:
            groups[key] = [f, 1]
    for f, n in groups.values():
        impact = f.get("estimated_impact") or f.get("impact") or "-"
        title = _clip(f.get("title", ""), 52) + (f" ×{n}" if n > 1 else "")
        rows.append([("NEW " if f.get("new") else "") + str(f.get("severity")), title, _clip(impact, 44),
                     str(f.get("effort") or "-"), str(f.get("regression_risk") or "-"), playbook.verify_by(f)])
    return rows


def _lower_is_better(metric: str) -> bool:
    return not any(h in _lower(metric) for h in _HIGHER_BETTER)


def _tables(bench: dict | None) -> dict:
    return (bench or {}).get("tables") or {}


def _verified_items(bench: dict | None) -> list[str]:
    """Verified improvements: bench paired comparisons flagged `verified` and ablated sections verified removable.
    Raw deltas never count."""
    t = _tables(bench)
    items = [f"{k}: {p.get('reason') or 'verified'}" for k, p in (t.get("paired") or {}).items()
             if isinstance(p, dict) and p.get("verified")]
    items += [f"ablation {a.get('section')}: removable" for a in t.get("ablation") or []
              if isinstance(a, dict) and a.get("verified") and a.get("removable")]
    return items


def _pct(v) -> str:
    return "N/A" if not isinstance(v, (int, float)) else f"{v:.0f}%"


def _ci(d) -> str:
    """'80% [49–94]': rate with its Wilson interval (percentages)."""
    if not isinstance(d, dict) or d.get("rate") is None:
        return "N/A"
    lo, hi = d.get("ci_low"), d.get("ci_high")
    return _pct(d["rate"]) + (f" [{lo:.0f}–{hi:.0f}]" if lo is not None and hi is not None else "")


def _main_variant(stats: dict) -> str | None:
    for v in ("current", "candidate"):
        if v in stats:
            return v
    return next((k for k in stats if k != "baseline"), None)


def _bench_value(bench: dict | None, metric: str) -> tuple[str, str]:
    """(display value, status) of a bench metric for the variant under evaluation."""
    stats = _tables(bench).get("stats") or {}
    mv = _main_variant(stats) or "current"
    if metric == "success_rate":
        return (_ci(stats[mv]), "calculated") if mv in stats else ("N/A", "not_tested")
    for r in _tables(bench).get("impact") or []:
        if r.get("metric") == metric and r.get(mv) is not None:
            return _val({"value": r[mv], "unit": r.get("unit")}), "calculated"
    for m in (bench or {}).get("metrics") or []:
        if m.get("metric") == metric and m.get("target") == mv and m.get("value") is not None:
            return _fmt(m), m.get("status") or "calculated"
    return "N/A", "not_tested"


def _primary(b: dict) -> tuple[list[list[str]], list[str]]:
    bench, trace = b.get("bench"), b.get("trace") or {}
    v = _tables(bench).get("verdict") or {}
    obj = v.get("objective") or b.get("objective")
    rows, notes = [], []
    if obj or v.get("constraints"):
        metric = (obj or {}).get("primary", "success_rate")
        val, st = _bench_value(bench, metric)
        rows.append([f"{metric} (primary, {(obj or {}).get('direction', 'max')})", val, st, "objective"])
        for c in v.get("constraints") or []:
            ok = c.get("ok")
            op = _OPS.get(c.get("op"), str(c.get("op")))
            val = c.get("value")
            shown = _bench_value(bench, c.get("metric"))[0] if c.get("metric") == "success_rate" else _num(val)
            rows.append([f"{c.get('metric')} {op} {_num(c.get('limit'))}", shown,
                         "unknown" if ok is None else "ok" if ok else "fail", "constraint"])
        if v.get("verdict"):
            notes.append(f"Objective verdict: {v['verdict']}" + (f" ({'; '.join(map(str, v['reasons'][:2]))})" if v.get("reasons") else "") + ".")
        return rows[:5], notes
    stats = _tables(bench).get("stats") or {}
    mv = _main_variant(stats)
    d = stats.get(mv) if mv else None
    rows.append([f"Task success ({mv})" if mv else "Task success", _ci(d), "calculated" if d else "not_tested",
                 f"{d.get('k')}/{d.get('n')} runs, Wilson 95% CI" if d else "needs a benchmark"])
    cps = _bench_value(bench, "cost_per_successful_task")
    t = trace.get("totals") or {}
    if cps[0] != "N/A":
        rows.append(["Cost per successful task", cps[0], cps[1], "benchmark"])
    else:
        cost = (t.get("cost_usd") or {}).get("value") if isinstance(t.get("cost_usd"), dict) else None
        n = (trace.get("scope") or {}).get("sessions")
        if cost is not None and n:
            rows.append(["Cost per session", f"~${cost / n:,.2f}", "estimated", f"{n} sessions, list prices"])
        else:
            rows.append(["Cost per successful task", "N/A", "unavailable" if trace else "not_tested", "-"])
    pr = _tables(bench).get("paired") or {}
    losses = [(k, p) for k, p in pr.items() if isinstance(p, dict) and p.get("cells")]
    rows.append(["Regressions (paired losses)", "; ".join(f"{p.get('losses', 0)}/{p['cells']} cells ({k.split('_vs_')[0]})" for k, p in losses) or "N/A",
                 "calculated" if losses else "not_tested", "cases worse than the reference"])
    tm = next((m for m in _metrics(b) if m.get("metric") == "tool_failure_rate" and m.get("target") is None), None)
    rows.append(["Tool failure rate", _fmt(tm) if tm else "N/A", (tm or {}).get("status") or ("unavailable" if trace else "not_tested"),
                 "trace" if trace else "needs a trace"])
    return rows, notes


def _headline(ms: list[dict]) -> str:
    ms = [m for m in ms if _is_valued(m)]
    if not ms:
        return ""
    m = min(ms, key=lambda m: next((i for i, p in enumerate(_PRIORITY) if p in _lower(m.get("metric"))), 99))
    return f"; {m.get('label') or str(m.get('metric')).replace('_', ' ').capitalize()} {_fmt(m)}"


def _worst(b: dict, fs: list[dict]) -> str:
    t = _tables(b.get("bench"))
    failing = [c for c in (t.get("verdict") or {}).get("constraints") or [] if c.get("ok") is False]
    if failing:
        c = failing[0]
        return f"Constraint failed: {c.get('metric')} {_OPS.get(c.get('op'), c.get('op'))} {_num(c.get('limit'))} (value {_num(c.get('value'))})"
    reg = [c for c in t.get("cases") or [] if c.get("change") == "regressed"]
    if reg:
        return f"Benchmark case `{reg[0].get('case')}` regressed vs baseline ({len(reg)} regressed case(s))"
    cm = [r for r in t.get("cross_model") or [] if isinstance(r.get("success_rate"), (int, float)) and r.get("variant") != "baseline"]
    if len(cm) >= 2 and min(r["success_rate"] for r in cm) < max(r["success_rate"] for r in cm):
        w = min(cm, key=lambda r: r["success_rate"])
        return f"{w.get('runtime')}/{w.get('model') or 'default'}/{w.get('variant')}: success {_val({'value': w['success_rate'], 'unit': '%'})} (n={w.get('n')})"
    if not fs:
        return "No findings or benchmark results to rank"
    sevs: dict[str, list[float]] = {}
    for f in fs:
        sevs.setdefault(_cat(f), []).append(playbook.SEVERITY_WEIGHT.get(f.get("severity"), 0.5))
    # most severe finding first, then how many findings share that severity, then the weight sum: severity beats sheer count
    score = {c: (max(w), w.count(max(w)), sum(w)) for c, w in sevs.items()}
    cat = max(score, key=score.get)
    gf = [f for f in fs if _cat(f) == cat]
    sc = _sev_counts(gf)
    counts = ", ".join(f"{sum(sc[s].values())} {s}" for s in SEV if sum(sc[s].values()))
    title = next((t for k, _, t in CATEGORIES if k == cat), cat)
    return f"{title}: {counts} finding(s){_headline([m for m in _metrics(b) if m.get('group') == cat])}"


def _verdict(b: dict) -> list[list[str]]:
    ranked = playbook.ranked(_findings(b))
    top = ranked[0] if ranked else None
    items = _verified_items(b.get("bench"))
    rows = [["Where are results worst?", _worst(b, ranked)]]
    if not top:
        return rows + [["Most likely cause", "No finding to explain"], ["Fix first", "Nothing to fix; no verified change"]]
    proven = top.get("verification_status") == "verified"
    rows.append(["Most likely cause", f"{top.get('root_cause') or 'unknown'} ({'verified' if proven else 'hypothesis, not verified'})"])
    state = f"verified: {items[0]}" if items else f"not verified: verify by {playbook.verify_by(top)}"
    rows.append(["Fix first", f"`{top.get('id')}` {_clip(top.get('recommendation') or '-', 90)} [effort {top.get('effort')}, risk {top.get('regression_risk')}; {state}]"])
    return rows


def _drift(b: dict, now: datetime | None = None) -> list[str]:
    bench = b.get("bench") or {}
    fp = bench.get("fingerprint") or {}
    out = []
    now = now or datetime.now(timezone.utc)
    try:
        created = datetime.fromisoformat(str(fp.get("created")))
        age = (now - (created if created.tzinfo else created.replace(tzinfo=timezone.utc))).days
        if age > FRESH_DAYS:
            out.append(f"Bench results are {age} days old: re-run baseline.")
    except ValueError:
        pass
    cur = {s["runtime"]: s["version"] for s in (b.get("trace") or {}).get("sessions") or []
           if isinstance(s, dict) and s.get("version") and s.get("runtime")}
    cur.update(b.get("runtime_versions") or {})
    for rt, ver in (fp.get("runtimes") or {}).items():
        if ver and cur.get(rt) and cur[rt] != ver:
            out.append(f"Runtime version changed ({rt} {ver} -> {cur[rt]}): re-run baseline.")
    return out


def _bench_sections(b: dict, full: bool) -> list[dict]:
    t = _tables(b.get("bench"))
    secs = []
    stats, splits = t.get("stats") or {}, t.get("splits") or {}
    if stats:
        sp = sorted(splits)
        secs.append({"title": "Success by variant (95% CI)", "header": ["Variant", "Success", "n"] + sp,
                     "rows": [[v, _ci(d), f"{d.get('k')}/{d.get('n')}"] + [_pct((splits.get(s) or {}).get(v)) for s in sp]
                              for v, d in stats.items()], "notes": ["Wilson interval; never tune on the holdout split."] if sp else []})
    pr = {k: p for k, p in (t.get("paired") or {}).items() if isinstance(p, dict)}
    if pr:
        secs.append({"title": "Paired comparison", "header": ["Pair", "Cells", "Wins", "Losses", "Effect", "p", "Verified"],
                     "rows": [[k, _num(p.get("cells")), _num(p.get("wins")), _num(p.get("losses")),
                               "N/A" if p.get("effect_pp") is None else f"{p['effect_pp']:+.1f}pp", _num(p.get("p_value")),
                               ("yes" if p.get("verified") else "no") + (f": {_clip(p.get('reason') or '', 50)}" if not p.get("verified") else "")]
                              for k, p in pr.items()], "notes": []})
    fl = t.get("failures") or {}
    classes = [c for c in dict.fromkeys(c for d in fl.values() for c in d)]
    if classes:
        secs.append({"title": "Failure taxonomy", "header": ["Variant"] + classes,
                     "rows": [[v] + [_num(d.get(c, 0)) for c in classes] for v, d in fl.items()],
                     "notes": ["Only skill_or_model, no_activation and wrong_skill (in skill variants) implicate the skill; "
                               "no_skill = baseline failing without the skill (expected); fix env_error, timeout, budget, "
                               "did_not_finish, tool_error and judge_fail in the harness or task first."]})
    sel = t.get("selection") or []
    if sel:
        secs.append({"title": "Skill selection matrix", "header": ["Case", "Expected", "Chosen"],
                     "rows": [[str(r.get("case")), str(r.get("expected") or "none"),
                               ", ".join(f"{k} x{v}" for k, v in (r.get("chosen") or {}).items())] for r in sel[: 20 if full else 5]],
                     "notes": [f"+{len(sel) - 5} more (--detail full)."] if len(sel) > 5 and not full else []})
    if full and t.get("impact"):
        secs.append({"title": "Skill impact", "header": ["Metric", "Baseline", "Current", "Candidate"],
                     "rows": [[str(r.get("label") or r.get("metric")), _val({"value": r.get("baseline"), "unit": r.get("unit")}),
                               _val({"value": r.get("current"), "unit": r.get("unit")}),
                               _val({"value": r.get("candidate"), "unit": r.get("unit")})] for r in t["impact"][:8]], "notes": []})
    if full and t.get("cross_model"):
        secs.append({"title": "Cross-model", "header": ["Runtime", "Model", "Variant", "Success", "n", "Avg tokens", "Avg cost"],
                     "rows": [[str(r.get("runtime")), str(r.get("model")), str(r.get("variant")),
                               _val({"value": r.get("success_rate"), "unit": "%"}), _num(r.get("n")),
                               _num(r.get("avg_tokens")), _val({"value": r.get("avg_cost_usd"), "unit": "usd"})]
                              for r in t["cross_model"][:8]], "notes": []})
    return secs






def _bench_runtimes(bench: dict | None) -> set:
    rts = {r.get("runtime") for r in ((bench or {}).get("runs") or []) if isinstance(r, dict)}
    rts |= {r.get("runtime") for r in (((bench or {}).get("tables") or {}).get("cross_model") or [])}
    return {r for r in rts if r}


def _compat(b: dict, cap: int = 6) -> list[list[str]]:
    comp = (b.get("audit") or {}).get("compatibility") or {}
    tested = _bench_runtimes(b.get("bench"))
    rows = []
    for name, per in list(comp.items())[:cap]:
        row = [name]
        for rt in _RUNTIMES:
            c = (per or {}).get(rt) or {}
            basis = "tested" if rt in tested else c.get("basis", "static")
            row.append(f"{c.get('status', 'unknown')} ({basis})")
        rows.append(row)
    if len(comp) > cap:
        rows.append([f"+{len(comp) - cap} more (see JSON)"] + [""] * len(_RUNTIMES))
    return rows


def _test_counts(bench: dict | None) -> str:
    runs = [r for r in ((bench or {}).get("runs") or []) if isinstance(r, dict)]
    ok = [r.get("success") if "success" in r else r.get("passed") for r in runs]
    known = [x for x in ok if x is not None]
    return f"{sum(1 for x in known if x)}/{len(known)}" if known else "N/A"


def _limitations(b: dict) -> list[str]:
    audit, trace, bench = b.get("audit"), b.get("trace"), b.get("bench")
    out = []
    if audit:
        out.append((audit.get("token_note") or "Static token counts are chars/4 estimates") + ".")
    if not trace:
        out.append("No trace data: runtime groups (effectiveness, adherence, tools, cost, reliability) are not tested.")
    else:
        sc = trace.get("scope") or {}
        if sc.get("totals_complete") is False:
            out.append("Trace totals are a lower bound (subagent logs missing or excluded).")
        if (sc.get("sessions") or 0) and sc["sessions"] < 5:
            out.append(f"Small sample: {sc['sessions']} session(s); do not generalise.")
        if trace.get("cost_note"):
            out.append(str(trace["cost_note"]) + ".")
    if not bench:
        out.append("No benchmark: trigger, skill impact and cross-model groups are not tested; recommendations are unverified.")
    else:
        n = (((bench.get("tables") or {}).get("trigger") or {}).get("n"))
        if isinstance(n, int) and n < 10:
            out.append(f"Small benchmark sample (n={n}).")
    miss = [r for r in _RUNTIMES if r not in _bench_runtimes(bench)]
    if audit and miss and not (audit.get("compatibility") or {}):
        out.append(f"Runtime compatibility is static only for: {', '.join(miss)}.")
    na = sum(1 for m in _metrics(b) if m.get("value") is None)
    if na:
        out.append(f"{na} metric(s) are N/A: the data source does not provide them (never estimated).")
    return out[:5]



def _skill_cost_rows(b: dict) -> list[list[str]]:
    rows = []
    for r in ((b.get("insights") or {}).get("skill_costs") or [])[:5]:
        cost = r.get("cost_after_usd")
        rows.append([str(r.get("skill")) + (f" ({r['copies']} copies)" if (r.get("copies") or 1) > 1 else ""), _num(r.get("activations")), _num(r.get("skill_tokens")),
                     "~" + _num(r.get("context_tokens")) if r.get("context_tokens") is not None else "N/A",
                     _num(r.get("tokens_after")), "N/A" if cost is None else f"~${cost:,.2f}"])
    return rows


def _filter_notes(b: dict) -> list[str]:
    fl = b.get("filters") or {}
    out = []
    sup = fl.get("suppressed") or []
    if sup:
        out.append(f"{sum(s.get('count', 0) for s in sup)} suppressed: " + "; ".join(f"{s['id']} ({s['reason']}) x{s.get('count', 0)}" for s in sup[:3]) + ".")
    if fl.get("baseline_hidden"):
        out.append(f"{fl['baseline_hidden']} finding(s) already in the baseline are hidden; only new ones are listed.")
    return out


# ------------------------------------------------------------------ section model
def sections(b: dict, detail: str = "summary", now: datetime | None = None) -> tuple[str, list[dict]]:
    """Return (summary line, sections); a section = {title, header, rows, notes}. `detail` = summary | full."""
    full = detail == "full"
    audit, trace, bench = b.get("audit"), b.get("trace"), b.get("bench")
    na = "N/A"
    summary = (f"agents {len(audit.get('agents') or []) if audit else na} · "
               f"skills {len(audit.get('skills') or []) if audit else na} · "
               f"sessions {(trace.get('scope') or {}).get('sessions', na) if trace else na} · "
               f"test cases passed {_test_counts(bench)}")
    fs = _findings(b)
    sc = _sev_counts(fs)
    cov, cnotes = _coverage(b)
    drift = _drift(b, now)
    prim, pnotes = _primary(b)
    secs = [
        {"title": "Verdict", "header": ["Question", "Answer"], "rows": _verdict(b), "notes": drift},
        {"title": "Primary metrics", "header": ["Metric", "Value", "Status", "Detail"], "rows": prim, "notes": pnotes},
    ]
    costs = _skill_cost_rows(b)
    if costs:
        secs.append({"title": "Cost by skill (top 5; estimated / inferred)",
                     "header": ["Skill", "Activations", "SKILL.md tokens", "Context loaded", "Tokens after", "Cost after"], "rows": costs, "notes": []})
    ins = b.get("insights")
    if ins:
        unused = [f for f in ins.get("findings") or [] if f.get("id") == "context-unused-skill"]
        um = next((m for m in ins.get("metrics") or [] if m.get("metric") == "unused_skills_count"), {})
        note = ("Trace covers < 7 days: unused skills not assessed." if um.get("status") == "unavailable"
                else "Suspected: activation outside Claude's Skill tool is detected by SKILL.md reads.")
        if unused:
            secs.append({"title": "Unused skills", "header": ["Skill", "Metadata cost", "Evidence"],
                         "rows": [[str(f.get("target")), str(f.get("estimated_impact") or "N/A"), _short_ev((f.get("evidence") or ["-"])[0])]
                                  for f in unused[:5]], "notes": [note]})
        else:
            secs.append({"title": "Unused skills", "header": [], "rows": [], "notes": ["None found. " + note]})
    opp = _opportunities(b)
    secs.append({"title": "Top opportunities (by priority)",
                 "header": ["Severity", "Title", "Impact", "Effort", "Risk", "Verify by"],
                 "rows": opp or [["-", "none found", "-", "-", "-", "-"]], "notes": []})
    ver = _verified_items(bench)
    conf = sum(1 for f in fs if f.get("status") == "confirmed")
    secs.append({"title": "Verification status", "header": ["Item", "Count"],
                 "rows": [["Confirmed findings", str(conf)], ["Suspected findings", str(len(fs) - conf)],
                          ["Verified improvements", str(len(ver))]],
                 "notes": [] if ver else ["Unbenchmarked recommendations are not verified improvements."]})
    secs += _bench_sections(b, full)
    secs.append({"title": "Findings by severity", "header": ["Status"] + SEV,
                 "rows": [[k] + [str(sc[s][k]) for s in SEV] for k in ("confirmed", "suspected")], "notes": _filter_notes(b)})
    secs.append({"title": "Evaluation coverage (14 groups)", "header": ["Layer", "Group", "Status", "Metrics", "Findings"],
                 "rows": cov, "notes": ["Findings: C critical, H high, M medium, L low, I info."] + cnotes})
    has_cost = any("ost" in r[0] for r in prim)
    km = _key_metrics(b) if full else _key_metrics(b, 6, [i for i in _DIAG_IDS if not (has_cost and i == "estimated_cost_usd")])
    secs.append({"title": "Diagnostics (supporting metrics, not goals)", "header": ["Group", "Metric", "Value", "Status", "Coverage"],
                 "rows": km or [["-", "no metrics available", "N/A", "unavailable", "-"]], "notes": []})
    us, tl = _usage(b, 2 if full else 0), _tools(b)
    if us:
        secs.append({"title": "Usage by runtime / model", "header": ["Runtime / model", "Sessions", "Calls", "Input", "Output", "Cache read", "Cost"],
                     "rows": us, "notes": []})
    if tl:
        secs.append({"title": "Tool usage by category", "header": ["Category", "Calls", "Failures"], "rows": tl, "notes": []})
    so = (trace or {}).get("skills_observed") or []
    if full and so:
        secs.append({"title": "Skills observed in traces (top 5)", "header": ["Skill", "Via", "Count"],
                     "rows": [[str(x.get("skill")), str(x.get("via")), _num(x.get("count"))] for x in so[:5]], "notes": []})
    comp = _compat(b)
    if full and comp:
        secs.append({"title": "Compatibility matrix", "header": ["Target"] + _RUNTIMES, "rows": comp,
                     "notes": ["(static) = judged from files; (tested) = runtime covered by benchmark runs."]})
    lim = _limitations(b)
    if not full:
        lim = lim[:3] + ["More detail: --detail full."]
    secs.append({"title": "Limitations", "header": [], "rows": [], "notes": lim})
    return summary, secs

# ------------------------------------------------------------------ renderers
def _esc(s) -> str:
    return str(s).replace("|", "\\|").replace("\n", " ")


def _md_sections(title: str, summary: str, secs: list[dict]) -> str:
    # Blank line around every block: some chat renderers do not end a table or paragraph at a heading.
    out = [f"## {title}", "", summary]
    for s in secs:
        out += ["", f"### {s['title']}", ""]
        if s["header"]:
            out += ["| " + " | ".join(s["header"]) + " |", "|" + "|".join("---" for _ in s["header"]) + "|"]
            out += ["| " + " | ".join(_esc(c) for c in r) + " |" for r in s["rows"]]
            if s["notes"]:
                out += ["", "_" + " ".join(s["notes"]) + "_"]
        else:
            out += [f"- {n}" for n in s["notes"]]
    return "\n".join(out) + "\n"


def render_md(bundle: dict, detail: str = "summary") -> str:
    summary, secs = sections(bundle, detail)
    return _md_sections("Skivaro dashboard", summary, secs)


def _can_unicode() -> bool:
    try:
        "┌─│…".encode(getattr(sys.stdout, "encoding", None) or "ascii")
        return True
    except (UnicodeEncodeError, LookupError):
        return False


def _trunc(s: str, w: int, uni: bool) -> str:
    s = str(s).replace("\n", " ")
    return s if len(s) <= w else (s[: max(w - 1, 0)] + ("…" if uni else ".")) if w > 1 else s[:w]


def _box(header, rows, width, color, uni) -> list[str]:
    tl, tm, tr, ml, mm, mr, bl, bm, br, h, v = ("┌┬┐├┼┤└┴┘─│" if uni else "+++++++++-|")
    n = len(header)
    widths = [max(len(str(c)) for c in col) for col in zip(header, *rows)]
    avail = max(width - (3 * n + 1), n * 4)
    while sum(widths) > avail and max(widths) > 4:
        widths[widths.index(max(widths))] -= 1

    def paint(cell: str, w: int) -> str:
        t = _trunc(cell, w, uni)
        pad = " " * (w - len(t))
        code = _ANSI.get(t) if color else None
        return f"\x1b[{code}m{t}\x1b[0m{pad}" if code else t + pad

    def line(l, m, r):
        return l + m.join(h * (w + 2) for w in widths) + r

    out = [line(tl, tm, tr), v + v.join(f" {_trunc(c, w, uni).ljust(w)} " for c, w in zip(header, widths)) + v,
           line(ml, mm, mr)]
    if color:
        out[1] = v + v.join(f" \x1b[1m{_trunc(c, w, uni).ljust(w)}\x1b[0m " for c, w in zip(header, widths)) + v
    out += [v + v.join(" " + paint(str(c), w) + " " for c, w in zip(r, widths)) + v for r in rows]
    out.append(line(bl, bm, br))
    return out


def _text_sections(title: str, summary: str, secs: list[dict], color: bool, width: int, uni: bool | None) -> str:
    uni = _can_unicode() if uni is None else uni
    b = (lambda s: f"\x1b[1m{s}\x1b[0m") if color else (lambda s: s)
    out = [b(title), summary, ""]
    for s in secs:
        out.append(b(s["title"]))
        if s["header"]:
            out += _box(s["header"], s["rows"], width, color, uni)
        out += [("  " if s["header"] else "  - ") + _trunc(n, width - 4, uni) for n in s["notes"]]
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def render_text(bundle: dict, color: bool = False, width: int = 100, unicode: bool | None = None, detail: str = "summary") -> str:
    summary, secs = sections(bundle, detail)
    return _text_sections("Skivaro dashboard", summary, secs, color, width, unicode)


# ------------------------------------------------------------------ comparative evaluation
def _mkey(m: dict) -> tuple:
    return (m.get("metric"), m.get("target"), m.get("runtime"))


def compare(old: dict, new: dict, tolerance: float = 0.05) -> dict:
    old, new = normalize(old), normalize(new)
    om = {_mkey(m): m for m in _metrics(old)}
    nm = {_mkey(m): m for m in _metrics(new)}
    deltas = []
    for k, m in nm.items():
        o = om.get(k)
        if o is None:
            continue
        a, c = o.get("value"), m.get("value")
        d = c - a if isinstance(a, (int, float)) and isinstance(c, (int, float)) else None
        if d != 0:
            deltas.append({"id": k[0], "metric": m.get("label") or k[0], "target": k[1] or "-", "runtime": k[2] or "-",
                           "old": o.get("value"), "new": m.get("value"), "unit": m.get("unit"), "delta": d})
    fk = lambda f: (f.get("id"), (f.get("evidence") or [""])[0])  # noqa: E731
    of = {fk(f): f for f in _findings(old)}
    nf = {fk(f): f for f in _findings(new)}
    bench = []
    cm = lambda x: {(r.get("runtime"), r.get("model"), r.get("variant")): r  # noqa: E731
                    for r in (((x.get("bench") or {}).get("tables") or {}).get("cross_model") or [])}
    ocm, ncm = cm(old), cm(new)
    for k, r in ncm.items():
        if k in ocm:
            a, c = ocm[k].get("success_rate"), r.get("success_rate")
            bench.append({"case": "/".join(str(x) for x in k), "old": a, "new": c,
                          "delta": c - a if isinstance(a, (int, float)) and isinstance(c, (int, float)) else None})
    added = [nf[k] for k in nf if k not in of]
    reg = []
    for r in deltas:
        a, c = r["old"], r["new"]
        if r["delta"] is None or not isinstance(a, (int, float)):
            continue
        worse = c > a if _lower_is_better(r["id"]) else c < a
        if worse and (a == 0 or abs(r["delta"]) / abs(a) > tolerance):
            reg.append(f"{r['metric']} worsened {a} -> {c} (tolerance {tolerance:.0%})")
    reg += [f"new {f.get('severity')} finding {f.get('id')}" for f in added if f.get("severity") in ("high", "critical")]
    reg += [f"bench {k}: verified regression ({p.get('effect_pp')}pp, p={p.get('p_value')})"
            for k, p in _tables(new.get("bench")).get("paired", {}).items()
            if isinstance(p, dict) and (p.get("effect_pp") or 0) < 0 and (p.get("p_value") if p.get("p_value") is not None else 1) <= 0.05]
    return {"kind": "compare", "metrics": deltas, "added": added, "removed": [of[k] for k in of if k not in nf],
            "bench": bench, "regressions": reg}


def _compare_sections(c: dict) -> tuple[str, list[dict]]:
    def d(r):
        x = r.get("delta")
        return "N/A" if x is None else (f"{x:+,.0f}" if float(x).is_integer() else f"{x:+.4g}")

    fr = lambda fs, tag: [[tag, str(f.get("severity")), f.get("id", ""), (f.get("evidence") or ["-"])[0]]  # noqa: E731
                          for f in fs[:20]]
    secs = [
        {"title": "Metric deltas", "header": ["Metric", "Target", "Runtime", "Old", "New", "Delta"],
         "rows": [[r["metric"], r["target"], r["runtime"], _val({"value": r["old"], "unit": r["unit"]}),
                   _val({"value": r["new"], "unit": r["unit"]}), d(r)] for r in c["metrics"][:30]]
         or [["no metric changed", "-", "-", "-", "-", "-"]], "notes": []},
        {"title": "Findings added / removed", "header": ["Change", "Severity", "Id", "Evidence"],
         "rows": fr(c["added"], "added") + fr(c["removed"], "removed") or [["none", "-", "-", "-"]], "notes": []},
    ]
    if c["bench"]:
        secs.append({"title": "Benchmark success delta", "header": ["Runtime/model/variant", "Old", "New", "Delta"],
                     "rows": [[r["case"], _num(r["old"]), _num(r["new"]), d(r)] for r in c["bench"][:20]], "notes": []})
    if c.get("regressions"):
        secs.insert(0, {"title": "Regressions", "header": ["Regression"], "rows": [[r] for r in c["regressions"][:20]], "notes": []})
    return (f"metrics changed {len(c['metrics'])} · findings added {len(c['added'])} · removed {len(c['removed'])}", secs)


def render_compare_md(c: dict) -> str:
    s, secs = _compare_sections(c)
    return _md_sections("Skivaro comparison", s, secs)


def render_compare_text(c: dict, color: bool = False, width: int = 100, unicode: bool | None = None) -> str:
    s, secs = _compare_sections(c)
    return _text_sections("Skivaro comparison", s, secs, color, width, unicode)


def strip_ansi(s: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*m", "", s)
