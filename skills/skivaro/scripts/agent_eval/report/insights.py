"""Insights that need audit and trace together: skills that never activate, and what each skill costs in context.

Activation outside Claude's Skill tool is detected through reads of the skill's SKILL.md, so both results are
inferences from logs (`suspected` / `inferred`), never measurements of what the model actually used.
"""

from __future__ import annotations

import os
from pathlib import Path

MIN_DAYS = 7
DAY = 86400


def _name(s: dict) -> str:
    return str(s.get("name") or s.get("dir_name") or Path(str(s.get("path", ""))).name)


def _metric(audit: dict, metric: str, skill: str):
    for m in audit.get("metrics") or []:
        if m.get("metric") == metric and m.get("target") == skill and m.get("value") is not None:
            return m["value"]
    return None


def window_days(trace: dict) -> float | None:
    """Days covered by the trace: scope.first_ts/last_ts, else the span of the session files' mtimes."""
    sc = trace.get("scope") or {}
    lo, hi = sc.get("first_ts"), sc.get("last_ts")
    if not isinstance(lo, (int, float)) or not isinstance(hi, (int, float)):
        ts = []
        for s in trace.get("sessions") or []:
            try:
                ts.append(os.stat(s["path"]).st_mtime)
            except (OSError, KeyError, TypeError):
                continue
        if not ts:
            return None
        lo, hi = min(ts), max(ts)
    return (hi - lo) / DAY


def activations(trace: dict) -> dict[str, int]:
    out: dict[str, int] = {}
    for u in trace.get("skill_usage") or []:
        out[u["skill"]] = out.get(u["skill"], 0) + (u.get("activations") or 0)
    for x in trace.get("skills_observed") or []:
        out.setdefault(x["skill"], 0)
        if x.get("intent", "activation") == "activation" and x.get("outcome") != "failed" and not any(
                u.get("skill") == x["skill"] for u in trace.get("skill_usage") or []):
            out[x["skill"]] += x.get("count") or 0
    return out


def _runtime_of(path: str, roots: dict[str, list[Path]]) -> str | None:
    p = Path(path).expanduser().resolve()
    for rt, rs in roots.items():
        if any(r.resolve() in p.parents for r in rs):
            return rt
    return None


def _roots() -> dict[str, list[Path]]:
    from agent_eval.trace.adapters import builtin_adapters

    cwd = Path.cwd()
    return {n: [r for r in a.skill_roots(cwd) if r.exists()] for n, a in builtin_adapters().items()}


def unused_skills(audit: dict | None, trace: dict | None, roots: dict[str, list[Path]] | None = None) -> tuple[list[dict], list[dict]]:
    """(findings, metrics): audited skills never activated in a trace covering >= 7 days.

    Only skills installed under a runtime root whose logs were analysed are judged."""
    if not audit or not trace:
        return [], []
    days = window_days(trace)
    metric = {"metric": "unused_skills_count", "label": "Skills never activated", "unit": "count", "group": "context_efficiency",
              "source": "audit+trace", "value": None, "status": "not_tested"}
    if days is None or days < MIN_DAYS:
        return [], [{**metric, "status": "unavailable"}]
    roots = _roots() if roots is None else roots
    analysed = set((trace.get("scope") or {}).get("runtimes") or [])
    used = {k for k, v in activations(trace).items() if v}
    out = []
    for s in audit.get("skills") or []:
        name = _name(s)
        rt = _runtime_of(s.get("path", ""), roots)
        if rt is None or rt not in analysed or name in used:
            continue
        tokens = _metric(audit, "always_loaded_tokens", name)
        out.append({
            "id": "context-unused-skill", "title": f"Skill `{name}` never activated in {days:.0f} days of {rt} logs",
            "status": "suspected", "severity": "low", "category": "context_efficiency", "target": name,
            "detail": f"No activation of `{name}` found in the analysed {rt} sessions. Detection outside Claude's Skill tool "
                      "is by reads of its SKILL.md, so activations by other means are missed.",
            "evidence": [str(s.get("path"))], "evidence_type": "trace", "recommendation": None,
            "estimated_impact": f"~{tokens} tokens of metadata per session" if tokens is not None else None})
    return out, [{**metric, "value": len(out), "status": "inferred"}]


def skill_costs(audit: dict | None, trace: dict | None, top: int = 5) -> list[dict]:
    """Rows per activated skill: activations, SKILL.md tokens, context loaded (activations x tokens, estimated),
    tokens/cost after activation (inferred from the trace)."""
    if not audit or not trace:
        return []
    acts = activations(trace)
    usage = {u["skill"]: u for u in trace.get("skill_usage") or []}
    by_name: dict[str, list[dict]] = {}
    for s in audit.get("skills") or []:
        by_name.setdefault(_name(s), []).append(s)
    rows = []
    for name, copies in by_name.items():  # one row per skill name: the same skill may be installed in several roots
        n = acts.get(name, 0)
        if not n:
            continue
        toks = [m["value"] for m in audit.get("metrics") or []
                if m.get("metric") == "skill_md_tokens" and m.get("target") == name and m.get("value") is not None]
        toks = toks or [c["est_tokens_body"] for c in copies if c.get("est_tokens_body") is not None]
        tok = max(toks) if toks else None  # copies may differ: report the largest
        u = usage.get(name) or {}
        rows.append({"skill": name, "copies": len(copies), "activations": n, "skill_tokens": tok,
                     "context_tokens": n * tok if tok is not None else None,
                     "tokens_after": u.get("tokens_after_activation"), "cost_after_usd": u.get("cost_after_activation_usd")})
    return sorted(rows, key=lambda r: -(r["context_tokens"] or 0))[:top]


def apply(bundle: dict) -> dict:
    """Attach insights to the bundle: {"findings", "metrics", "skill_costs"} (None parts are skipped)."""
    a, t = bundle.get("audit"), bundle.get("trace")
    f, m = unused_skills(a, t)
    bundle["insights"] = {"kind": "insights", "findings": f, "metrics": m, "skill_costs": skill_costs(a, t)} if (a and t) else None
    return bundle
