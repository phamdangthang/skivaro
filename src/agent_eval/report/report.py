"""Markdown + JSON rendering. Never prints prompt/response content, only metadata and source refs."""

from __future__ import annotations

import json


def to_json(data: dict) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False, default=str)


def _m(metric, money: bool = False) -> str:
    if isinstance(metric, dict):
        v, cov = metric.get("value"), metric.get("coverage")
        if v is None:
            return "N/A"
        s = f"${v:,.4f}" if money else (f"{v:,.0f}" if isinstance(v, (int, float)) else str(v))
        if money and metric.get("estimated"):
            s = "~" + s  # includes pricing-table estimates (calls whose log has no cost)
        n, d = (cov or "0/0").split("/")
        return s if n == d else f"{s} (data in {cov})"
    return "N/A" if metric is None else f"{metric:,}"


def _table(rows: list[list[str]], header: list[str]) -> str:
    out = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    out += ["| " + " | ".join(r) + " |" for r in rows]
    return "\n".join(out)


_SEV = ["critical", "high", "medium", "low", "info"]


def severity_line(findings: list[dict]) -> str:
    return " · ".join(f"{s}: {sum(1 for f in findings if f.get('severity') == s)}" for s in _SEV)


_NO_VALUE = ("unavailable", "not_tested", "not_applicable")


def _metric_value(m: dict) -> str:
    """A value the source does not provide is N/A / 'not tested' whatever number is stored; never a stray 0."""
    v, st = m.get("value"), m.get("status")
    if st == "not_tested":
        return "not tested"
    if v is None or st in _NO_VALUE:
        return "N/A"
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return str(v)
    if m.get("unit") == "ratio":
        return f"{v * 100:.1f}%"
    s = f"{v:,}" if isinstance(v, int) else f"{v:.4g}"
    return s + (f" {m['unit']}" if m.get("unit") and m["unit"] not in ("count", "tokens", "ratio") else "")


def metrics_md(metrics: list[dict]) -> str:
    if not metrics:
        return "_No metrics._\n"
    rows = []
    for m in metrics:
        cov = m.get("coverage") or (f"n={m['sample_size']}" if m.get("sample_size") is not None else "-")
        who = " / ".join(str(x) for x in (m.get("target"), m.get("runtime"), m.get("model")) if x)
        label = str(m.get("label") or m.get("metric"))
        src = str(m.get("source") or "-").replace("|", "\\|").replace("\n", " ")
        rows.append([str(m.get("group") or "-"), label + (f" [{who}]" if who and who not in label else ""), _metric_value(m),
                     str(m.get("status")), str(cov), src if len(src) <= 80 else src[:79] + "…"])
    return _table(rows, ["Group", "Metric", "Value", "Status", "Coverage", "Source"]) + "\n"


def compat_md(comp: dict) -> str:
    rts = ["claude", "codex", "omp", "opencode", "gemini"]
    rows = [[n] + [f"{(per.get(r) or {}).get('status', 'unknown')} ({(per.get(r) or {}).get('basis', 'static')})"
                   for r in rts] for n, per in comp.items()]
    return _table(rows, ["Target"] + rts) + "\n"


def findings_md(findings: list[dict], limit: int = 50) -> str:
    if not findings:
        return "_No findings._\n"
    lines = []
    for f in findings[:limit]:
        cat = f" · {f['category']}" if f.get("category") else ""
        lines.append(f"- **[{f['status']}/{f['severity']}] {f['title']}** (`{f['id']}`{cat})")
        if f.get("detail"):
            lines.append(f"  - {f['detail']}")
        for e in f.get("evidence", [])[:3]:
            lines.append(f"  - evidence: `{e}`")
        if f.get("root_cause"):
            lines.append(f"  - cause: {f['root_cause']}")
        if f.get("impact"):
            lines.append(f"  - impact: {f['impact']}")
        if f.get("recommendation"):
            lines.append(f"  - recommendation: {f['recommendation']}")
        if f.get("expected_benefit"):
            lines.append(f"  - expected benefit: {f['expected_benefit']}")
        if f.get("verification_status") and f["verification_status"] != "not_tested":
            lines.append(f"  - verification: {f['verification_status']}")
    if len(findings) > limit:
        lines.append(f"- ... {len(findings) - limit} more (see JSON output)")
    return "\n".join(lines) + "\n"


def trace_md(a: dict, top: int = 10) -> str:
    sc, t = a["scope"], a["totals"]
    out = ["# Trace report", "",
           f"Sessions: {sc['sessions']} ({sc['subagent_sessions']} subagent) · runtimes: {', '.join(sc['runtimes']) or '-'}"
           f" · malformed lines: {sc['malformed_lines']}", "",
           f"> {a['cost_note']}. `N/A` = the runtime's log does not provide it; `(data in x/y)` = partial coverage.", "",
           ]
    if not sc.get("totals_complete", True):
        why = []
        if sc.get("subagents_excluded"):
            why.append("subagent sessions were excluded")
        if sc.get("sessions_missing_subagent_logs"):
            why.append(f"{sc['sessions_missing_subagent_logs']} session(s) started subagents whose logs were not found")
        out += [f"> **Totals are a lower bound: {'; '.join(why)}.**", ""]
    out += ["## Totals", ""]
    rows = [["Model calls", str(t["model_calls"])],
            ["Input tokens (uncached)", _m(t["input_tokens"])], ["Output tokens", _m(t["output_tokens"])],
            ["Cache read tokens", _m(t["cache_read_tokens"])], ["Cache write tokens", _m(t["cache_write_tokens"])],
            ["Reasoning tokens (informational)", _m(t["reasoning_tokens"])],
            ["Estimated cost", _m(t["cost_usd"], True)], ["Model time (ms, summed)", _m(t["model_time_ms"])],
            ["Tool calls", str(t["tool_calls"])], ["Tool failures", _m(t["tool_failures"])],
            ["Failed model calls", _m(t["failed_model_calls"])]]
    out += [_table(rows, ["Metric", "Value"]), "", "## By runtime", ""]
    h = ["Runtime", "Calls", "Input", "Output", "Cache read", "Cost", "Tools", "Tool fail"]
    out += [_table([[k, str(v["model_calls"]), _m(v["input_tokens"]), _m(v["output_tokens"]),
                     _m(v["cache_read_tokens"]), _m(v["cost_usd"], True), str(v["tool_calls"]),
                     _m(v["tool_failures"])] for k, v in a["by_runtime"].items()], h), "", "## By model", ""]
    out += [_table([[k, str(v["model_calls"]), _m(v["input_tokens"]), _m(v["output_tokens"]),
                     _m(v["cache_read_tokens"]), _m(v["cost_usd"], True)] for k, v in a["by_model"].items()],
                   ["Runtime/model", "Calls", "Input", "Output", "Cache read", "Cost"]), ""]
    if a.get("skill_usage"):
        out += ["## Skill usage in traces", "",
                "Activation = a read-type tool or pure-read shell command loaded the SKILL.md (it was read, not proven followed). "
                "Authoring = edit/write/mkdir on it; mention = a task prompt, grep or glob that only names it. "
                "Only activations feed the activation metrics. Failed refs = reads whose tool result was an error "
                "(not activations); `outcome unknown` = no tool result in the log (still counted).", "",
                _table([[u["skill"], str(u["activations"]) + (f" (outcome unknown: {u['unknown_outcome']})"
                                                              if u.get("unknown_outcome") else ""),
                         str(u["sessions"]), str(u.get("authoring_refs", 0)),
                         str(u.get("mention_refs", 0)), str(u.get("failed_refs", 0))] for u in a["skill_usage"][:top]],
                       ["Skill", "Activations", "Sessions", "Authoring refs", "Mention refs", "Failed refs"]), ""]
    elif a["skills_observed"]:
        out += ["## Skills observed in traces", "",
                _table([[s["skill"], s["via"], str(s["count"])] for s in a["skills_observed"][:top]],
                       ["Skill", "Via", "Count"]), ""]
    if a.get("agent_skill_usage"):
        out += ["## Agent → skill activations (subagent sessions)", "",
                "`observed` = agent name from the spawning call / runtime metadata and a logged read inside that subagent; "
                "`inferred` = agent not derivable (`unknown`) or every read has no logged tool result (`outcome unknown`). "
                "Failed reads are excluded. A read means the file was loaded, not followed.", "",
                _table([[r["agent"], r["skill"], str(r["activations"]), str(r["sessions"]), r["status"]]
                        for r in a["agent_skill_usage"][:top]], ["Agent", "Skill", "Activations", "Sessions", "Status"]), ""]
    heavy = sorted(a["sessions"], key=lambda r: -((r["cost_usd"]["value"] or 0)
                                                   if r["cost_usd"]["value"] is not None else
                                                   (r["input_tokens"]["value"] or 0) + (r["output_tokens"]["value"] or 0)))
    out += [f"## Top {top} sessions", "",
            _table([[f"`{r['id'][:12]}`", r["runtime"], "sub" if r["is_subagent"] else "main", str(r["model_calls"]),
                     _m(r["input_tokens"]), _m(r["output_tokens"]), _m(r["cost_usd"], True), str(r["tool_calls"])]
                    for r in heavy[:top]], ["Session", "Runtime", "Kind", "Calls", "Input", "Output", "Cost", "Tools"]), "",
            *(["## Metrics", "", metrics_md(a["metrics"])] if a.get("metrics") else []),
            "## Findings", "", severity_line(a["findings"]), "", findings_md(a["findings"])]
    return "\n".join(out)


def audit_md(a: dict) -> str:
    out = ["# Static audit", "", f"Skills: {len(a['skills'])} · agents: {len(a['agents'])} · findings: {len(a['findings'])}",
           "", f"> {a['token_note']}. `confirmed` = directly checked against the spec/files; `suspected` = heuristic, review it.", ""]
    if a["skills"]:
        out += ["## Skills", "", _table([[i.get("name") or f"?({i['dir_name']})", str(i["lines"]),
                                         str(i["est_tokens_total"]), f"`{i['path']}`"] for i in a["skills"][:100]],
                                        ["Name", "Lines", "~Tokens", "Path"]), ""]
    if a["agents"]:
        out += ["## Agents", "", _table([[i.get("name") or "?", str(i["lines"]), str(i["est_tokens_total"]),
                                        f"`{i['path']}`"] for i in a["agents"][:100]], ["Name", "Lines", "~Tokens", "Path"]), ""]
    if a.get("review_queue"):
        out += ["## Semantic review queue", "",
                "Skills that need a human/model read, most suspicious first. Work through ALL of them.", "",
                _table([[str(n), q["name"] or "?", ", ".join(q["reasons"]) or "-", str(q["est_tokens"]), f"`{q['path']}`"]
                        for n, q in enumerate(a["review_queue"], 1)], ["#", "Skill", "Why", "~Tokens", "Path"]), ""]
    deep = [i for i in a["skills"] if i.get("outline")]
    if deep:
        out += ["## Skill outlines", "",
                "Read order = review queue first. Directive lines are keyword matches (always/never/must/...), not a full rule list.", ""]
        order = {q["path"]: n for n, q in enumerate(a.get("review_queue", []))}
        for i in sorted(deep, key=lambda x: order.get(x["path"], 10**6)):
            o = i["outline"]
            out += [f"### {i.get('name') or i['dir_name']}  (`{i['path']}`, ~{i['est_tokens_total']} tokens)", "",
                    f"- description: {o['description'] or 'N/A'}"]
            if o["headings"]:
                out += ["- headings: " + "; ".join(f"{'  ' * (h['level'] - 1)}L{h['line']} {h['title']}" for h in o["headings"])]
            for d in o["directives"]:
                out.append(f"- L{d['line']}: {d['text']}")
            if o["files"]:
                out.append("- other files: " + ", ".join(f"{f['path']} (~{f['est_tokens']}t)" for f in o["files"]))
            out.append("")
    if a.get("compatibility"):
        out += ["## Compatibility matrix", "", "`static` = judged from files, not run on the runtime.", "",
                compat_md(a["compatibility"])]
    if a.get("metrics"):
        out += ["## Metrics", "", metrics_md(a["metrics"])]
    out += ["## Findings", "", severity_line(a["findings"]), "", findings_md(a["findings"], 100)]
    return "\n".join(out)
