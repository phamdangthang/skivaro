import re

from agent_eval.report import dashboard
from agent_eval.schema import CATEGORIES

ANSI = re.compile(r"\x1b\[")

AUDIT = {"kind": "audit", "skills": [{"name": "a"}, {"name": "b"}], "agents": [{"name": "x"}], "token_note": "chars/4",
         "findings": [
             {"id": "security-secret", "title": "Secret in file", "status": "confirmed", "severity": "critical",
              "evidence": ["a/SKILL.md:3"], "recommendation": "rotate it"},
             {"id": "context-large", "title": "Large body", "status": "suspected", "severity": "low", "evidence": []}],
         "metrics": [{"metric": "always_loaded_tokens", "label": "Always-loaded tokens", "value": 420, "unit": "tokens",
                      "status": "estimated", "group": "context_efficiency"}],
         "compatibility": {"a": {"claude": {"status": "compatible", "basis": "static"},
                                 "codex": {"status": "partial", "basis": "static"}}}}
TRACE = {"kind": "trace", "scope": {"sessions": 3, "totals_complete": False}, "totals": {}, "findings": [],
         "metrics": [{"metric": "tool_failure_rate", "label": "Tool failure rate", "value": None, "unit": "%",
                      "status": "unavailable", "group": "tool_efficiency"},
                     {"metric": "total_tokens", "label": "Total tokens", "value": 12345, "unit": "tokens",
                      "status": "measured", "group": "token_cost", "coverage": "3/3"}]}
BENCH = {"kind": "bench", "runs": [{"success": True, "runtime": "claude"}, {"success": False, "runtime": "claude"}],
         "metrics": [], "findings": [],
         "tables": {"impact": [{"metric": "success_rate", "label": "Success rate", "unit": "", "baseline": 0.5,
                                "current": 0.6, "candidate": 0.8}],
                    "cases": [{"case": "c1", "change": "improved"}],
                    "cross_model": [{"runtime": "claude", "model": "m", "variant": "current", "success_rate": 0.5,
                                     "n": 2, "avg_tokens": 100, "avg_cost_usd": 0.01}]}}
BUNDLES = {"empty": {"kind": "report", "audit": None, "trace": None, "bench": None},
           "audit": {"kind": "report", "audit": AUDIT, "trace": None, "bench": None},
           "full": {"kind": "report", "audit": AUDIT, "trace": TRACE, "bench": BENCH},
           "sparse": {"kind": "report", "audit": {"findings": [{}], "skills": []}, "trace": {"scope": {}}, "bench": {"runs": []}},
           "none": {}}


def test_both_renderers_list_all_14_groups_without_crash():
    for name, b in BUNDLES.items():
        text, md = dashboard.render_text(b, color=False, width=100), dashboard.render_md(b)
        for _k, _l, title in CATEGORIES:
            assert title in text and title in md, (name, title)


def test_no_ansi_in_md_or_uncolored_text_and_color_when_asked():
    b = BUNDLES["full"]
    assert not ANSI.search(dashboard.render_md(b))
    assert not ANSI.search(dashboard.render_text(b, color=False))
    colored = dashboard.render_text(b, color=True)
    assert ANSI.search(colored) and "\x1b[1;31mcritical" in colored
    assert dashboard.strip_ansi(colored).count("┌") == dashboard.render_text(b, color=False).count("┌")


def test_na_and_status_preserved():
    md = dashboard.render_md(BUNDLES["full"])
    assert "N/A" in md and "test cases passed 1/2" in md and "not_tested" in md
    assert "| Tool failure rate | N/A |" in md or "Tool failure rate | N/A" in md
    empty = dashboard.render_md(BUNDLES["empty"])
    assert "agents N/A" in empty and "passed N/A" in empty
    assert "Unbenchmarked recommendations are not verified improvements" in empty


def test_verified_improvements_count_only_verified_paired_and_ablation():
    def md(tables):
        return dashboard.render_md({"kind": "report", "audit": None, "trace": None, "bench": {"runs": [], "tables": tables}})
    # raw deltas (impact rows improved) never count
    assert "| Verified improvements | 0 |" in dashboard.render_md(BUNDLES["full"])
    paired = {"candidate_vs_current": {"cells": 6, "wins": 5, "losses": 0, "effect_pp": 30.0, "p_value": 0.06, "verified": False, "reason": "x"}}
    assert "| Verified improvements | 0 |" in md({"paired": paired})
    paired["candidate_vs_current"].update(verified=True, p_value=0.03)
    assert "| Verified improvements | 1 |" in md({"paired": paired})
    both = md({"paired": paired, "ablation": [{"section": "s1", "verified": True, "removable": True},
                                              {"section": "s2", "verified": True, "removable": False}]})
    assert "| Verified improvements | 2 |" in both


def test_width_respected_and_ascii_fallback():
    b = BUNDLES["full"]
    for w in (60, 80, 120):
        assert max(len(line) for line in dashboard.render_text(b, width=w).splitlines()) <= w
    ascii_out = dashboard.render_text(b, width=80, unicode=False)
    assert "┌" not in ascii_out and "+--" in ascii_out


def test_top_opportunities_ranked_by_priority():
    md = dashboard.render_md(BUNDLES["audit"])
    assert md.index("| critical | Secret in file") < md.index("| low | Large body")


def test_compat_marks_bench_runtime_tested():
    md = dashboard.render_md(BUNDLES["full"], detail="full")
    assert "compatible (tested)" in md and "partial (static)" in md


def test_compare_reports_deltas_and_findings():
    old = {"kind": "report", "audit": AUDIT, "trace": TRACE, "bench": None}
    t2 = {**TRACE, "metrics": [{**TRACE["metrics"][1], "value": 10000}]}
    new = {"kind": "report", "audit": {**AUDIT, "findings": AUDIT["findings"][:1]}, "trace": t2, "bench": None}
    c = dashboard.compare(old, new)
    assert c["metrics"][0]["delta"] == -2345 and len(c["removed"]) == 1 and not c["added"]
    assert "-2,345" in dashboard.render_compare_md(c)


# ---------------------------------------------------------------- v0.3: verdict, primary metrics, drift
def _rep(**parts):
    return {"kind": "report", "audit": None, "trace": None, "bench": None, **parts}


def _cut(md: str, title: str) -> str:
    return md.split(f"### {title}", 1)[1].split("###", 1)[0]


def test_verdict_answers_three_questions_with_hypothesis_label():
    md = dashboard.render_md(BUNDLES["audit"])
    v = _cut(md, "Verdict")
    assert "Where are results worst?" in v and "Security & Safety" in v
    assert "Most likely cause" in v and "hypothesis, not verified" in v
    assert "Fix first" in v and "security-secret" in v and "not verified" in v
    assert md.index("### Verdict") < md.index("### Primary metrics") < md.index("### Evaluation coverage")


def test_verdict_cause_is_verified_only_when_finding_says_so_and_fix_when_bench_verified():
    f = {"id": "trigger-missed", "title": "t", "status": "confirmed", "severity": "medium", "evidence": [],
         "verification_status": "verified"}
    bench = {"runs": [], "findings": [f], "tables": {"paired": {"candidate_vs_current": {"verified": True, "reason": "+30pp over 6 cells"}}}}
    v = _cut(dashboard.render_md(_rep(bench=bench)), "Verdict")
    assert "(verified)" in v and "verified: candidate_vs_current" in v


def test_primary_metrics_default_fallback():
    md = dashboard.render_md(_rep())
    p = _cut(md, "Primary metrics")
    assert "Task success | N/A | not_tested" in p and "Tool failure rate | N/A" in p and "Regressions" in p
    stats = {"current": {"k": 4, "n": 5, "rate": 80.0, "ci_low": 37.6, "ci_high": 96.4},
             "baseline": {"k": 2, "n": 5, "rate": 40.0, "ci_low": 11.8, "ci_high": 76.9}}
    bench = {"runs": [], "tables": {"stats": stats, "paired": {"current_vs_baseline": {"cells": 5, "wins": 2, "losses": 1}}}}
    p = _cut(dashboard.render_md(_rep(bench=bench, trace=TRACE)), "Primary metrics")
    assert "80% [38–96]" in p and "1/5 cells" in p


def test_primary_metrics_use_objective_and_constraints():
    verdict = {"objective": {"primary": "success_rate", "direction": "max"}, "verdict": "fail", "reasons": ["cost over limit"],
               "constraints": [{"metric": "avg_cost_usd", "op": "max", "limit": 0.5, "value": 0.7, "ok": False},
                               {"metric": "regression_count", "op": "max", "limit": 0, "value": 0, "ok": True}]}
    stats = {"current": {"k": 4, "n": 5, "rate": 80.0, "ci_low": 37.6, "ci_high": 96.4}}
    p = _cut(dashboard.render_md(_rep(bench={"runs": [], "tables": {"stats": stats, "verdict": verdict}})), "Primary metrics")
    assert "success_rate (primary, max) | 80% [38–96]" in p
    assert "avg_cost_usd <= 0.5 | 0.7 | fail" in p and "regression_count <= 0 | 0 | ok" in p and "Objective verdict: fail" in p
    assert "Cost per session" not in p


def test_process_metrics_only_under_diagnostics():
    tr = {**TRACE, "metrics": [{"metric": "verification_after_edit_rate", "label": "Verification after edit", "value": 0.5,
                                "unit": "ratio", "status": "calculated", "group": "instruction_adherence"}]}
    md = dashboard.render_md(_rep(trace=tr))
    assert "Verification after edit" not in _cut(md, "Primary metrics")
    d = md.split("### Diagnostics", 1)[1]
    assert "supporting metrics, not goals" in md and "Verification after edit" in d


def test_bench_tables_show_ci_taxonomy_and_selection():
    t = {"stats": {"current": {"k": 8, "n": 10, "rate": 80.0, "ci_low": 49.0, "ci_high": 94.3}},
         "failures": {"current": {"env_error": 1, "no_activation": 1}},
         "selection": [{"case": "c1", "expected": "tested", "chosen": {"other": 2}}]}
    md = dashboard.render_md(_rep(bench={"runs": [], "tables": t}))
    assert "80% [49–94]" in md and "Failure taxonomy" in md and "env_error" in md
    assert "Only skill_or_model, no_activation and wrong_skill (in skill variants) implicate the skill" in md
    assert "no_skill = baseline failing without the skill" in md
    assert "Skill selection matrix" in md and "other x2" in md


def test_fingerprint_age_and_runtime_version_warning():
    from datetime import datetime, timezone
    now = datetime(2026, 12, 4, tzinfo=timezone.utc)
    bench = {"runs": [], "tables": {}, "fingerprint": {"created": "2026-11-01T00:00:00+00:00", "runtimes": {"claude": "1.0"}}}
    b = _rep(bench=bench, trace={"scope": {}, "sessions": [{"runtime": "claude", "version": "1.1"}]})
    notes = dashboard._drift(b, now)
    assert any("days old" in n and "re-run baseline" in n for n in notes)
    assert any("version changed" in n for n in notes)
    assert dashboard._drift(_rep(bench={**bench, "fingerprint": {"created": "2026-12-01T00:00:00+00:00", "runtimes": {"claude": "1.1"}}},
                                 trace=b["trace"]), now) == []


def test_md_summary_fits_budget_and_full_is_longer():
    f = [{"id": "repeated-tool-call", "title": f"t{i}", "status": "suspected", "severity": "medium", "evidence": [f"a:{i}"]} for i in range(12)]
    b = _rep(audit={**AUDIT, "findings": f}, trace=TRACE, bench=BENCH)
    summary, full = dashboard.render_md(b).splitlines(), dashboard.render_md(b, detail="full").splitlines()
    assert len(summary) <= 115 and len(full) > len(summary)


def test_filter_notes_show_suppressed_and_baseline():
    b = _rep(audit=AUDIT, filters={"suppressed": [{"id": "context-*", "reason": "accepted", "count": 2}], "baseline_hidden": 3})
    md = dashboard.render_md(b)
    assert "2 suppressed: context-* (accepted)" in md and "3 finding(s) already in the baseline" in md


def test_compare_regressions():
    def b(tokens, extra=()):
        return _rep(trace={"kind": "trace", "findings": list(extra), "metrics": [
            {"metric": "total_tokens", "label": "Total tokens", "value": tokens, "unit": "tokens", "status": "measured", "group": "token_cost"}]})
    assert dashboard.compare(b(1000), b(1030))["regressions"] == []
    assert dashboard.compare(b(1000), b(1200))["regressions"]
    assert dashboard.compare(b(1000), b(900))["regressions"] == []
    high = {"id": "security-secret", "severity": "high", "evidence": ["x:1"]}
    assert any("security-secret" in r for r in dashboard.compare(b(1000), b(1000, [high]))["regressions"])
    paired = {"candidate_vs_current": {"effect_pp": -30.0, "p_value": 0.01, "verified": False}}
    new = _rep(bench={"runs": [], "tables": {"paired": paired}})
    assert any("verified regression" in r for r in dashboard.compare(_rep(), new)["regressions"])
    assert "Regressions" in dashboard.render_compare_md(dashboard.compare(b(1000), b(1200)))


def test_cost_by_skill_row_marks_copies():
    ins = {"skill_costs": [{"skill": "a", "copies": 2, "activations": 3, "skill_tokens": 900, "context_tokens": 2700}], "findings": [], "metrics": []}
    assert "| a (2 copies) | 3 |" in dashboard.render_md(_rep(audit=AUDIT, trace=TRACE, insights=ins))


def test_opportunities_group_identical_findings():
    f = {"id": "structure-missing-file", "title": "Referenced file does not exist: evals/evals.json", "status": "confirmed", "severity": "medium"}
    md = dashboard.render_md(_rep(audit={**AUDIT, "findings": [{**f, "evidence": ["a:1"]}, {**f, "evidence": ["b:1"]}]}))
    assert md.count("Referenced file does not exist") == 1 and "evals/evals.json ×2" in md


def test_worst_prefers_severity_over_count_and_uses_labels():
    fs = [{"id": "context-x", "title": "t", "status": "suspected", "severity": "low"} for _ in range(40)]
    fs += [{"id": "context-y", "title": "t", "status": "suspected", "severity": "medium"}]
    fs += [{"id": "name-invalid", "title": "t", "status": "confirmed", "severity": "medium"} for _ in range(6)]
    metrics = [{"metric": "skill_md_tokens", "value": 1760, "unit": "tokens", "status": "estimated", "group": "context_efficiency"}]
    audit = {"kind": "audit", "skills": [], "agents": [], "findings": fs, "metrics": metrics}
    v = _cut(dashboard.render_md(_rep(audit=audit)), "Verdict")
    assert "Structure & Specification: 6 medium" in v and "skill_md_tokens" not in v
    ctx = {**audit, "findings": fs[:41]}
    assert "Skill md tokens 1,760" in _cut(dashboard.render_md(_rep(audit=ctx)), "Verdict")
