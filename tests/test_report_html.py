import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from agent_eval import cli
from agent_eval import install_commands
from agent_eval.report import report_html
from agent_eval.report.report_html import TOKEN_PLACEHOLDER
from agent_eval.report.report_html import build_view
from agent_eval.report.report_html import render_html

ROOT = Path(__file__).resolve().parents[1]
SHA = "a" * 64


def skill(path, name="demo", body="Instructions"):
    path.mkdir(parents=True, exist_ok=True)
    (path / "SKILL.md").write_text(f"---\nname: {name}\ndescription: Use when testing\n---\n{body}\n")
    return path


def bundle(findings=None):
    return {"kind": "report", "created": "2026-12-07T10:00:00",
            "audit": {"kind": "audit", "skills": [{"path": "/x/demo", "name": "demo"}], "agents": [], "metrics": [
                {"metric": "always_loaded_tokens", "value": 20, "target": "demo"}, {"metric": "skill_md_tokens", "value": 50, "target": "demo"}],
                "findings": findings or []},
            "trace": None, "bench": None, "insights": None}


def finding(fid="instruction-conflict-candidate", sev="medium", title="Possible conflict", **kw):
    return {"id": fid, "title": title, "status": "suspected", "severity": sev, "detail": "d", "evidence": ["a.md:1"], "target": "demo", **kw}


MEMO = {
    "schema": "skivaro.proposal/1", "id": "p_1", "kind": "compress", "status": "needs_human_review", "judgement_id": "j_1",
    "target": {"path": "skills/demo/SKILL.md", "kind": "skill", "sha256": SHA},
    "edits": [{"op": "replace", "start_line": 10, "end_line": 12, "old_text": "a\nb\nc\n", "new_text": "a\nB\n"},
              {"op": "delete", "start_line": 20, "end_line": 20, "old_text": "gone\n", "new_text": ""}],
    "static": {"tokens_before": 100, "tokens_after": 80, "tokens_saved": 20, "method": "len/4 estimate", "measured": False},
    "gates": [{"id": "anchoring", "passed": True, "detail": None}, {"id": "directive_set", "passed": False, "detail": "x"}],
    "status_reasons": ["R2 weakened"], "rationale": "trust me", "apply": {"allowed": True, "requires_review": True},
}
JUDGEMENT = {"id": "j_1", "proposal_id": "p_1", "swap_consistent": False, "added_obligations": [{"quote": "extra", "new_span": {"start_line": 3}}],
             "judge": {"model": "m", "same_family_as_proposer": True, "canary_ref": {"passed": 8, "total": 8, "wilson95_lower": 0.676}},
             "requirements": [
                 {"id": "R1", "text": "keep", "final": "preserved", "old_span": {"start_line": 1, "quote": "NEVER x"},
                  "verdicts": [{"status": "preserved", "new_span": {"start_line": 1, "quote": "NEVER x"}}]},
                 {"id": "R2", "text": "ask", "final": "weakened", "old_span": {"start_line": 2, "quote": "MUST ask"}, "verdicts": []},
                 {"id": "R3", "text": "stop", "final": "dropped", "old_span": {"start_line": 3, "quote": "stop"}, "verdicts": []},
                 {"id": "R4", "text": "m", "final": "merged", "old_span": None, "verdicts": []},
                 {"id": "R5", "text": "d", "final": "disputed", "old_span": None, "verdicts": []}]}


def test_memo_proposal_is_normalised_with_judgement_join():
    v = build_view(bundle(), {"proposals": [MEMO], "judgements": [JUDGEMENT]})
    p = v["proposals"][0]
    assert (p["id"], p["path"], p["claim"], p["kind"]) == ("p_1", "skills/demo/SKILL.md", "needs_human_review", "compress")
    assert p["tokens"] == {"before": 100, "after": 80, "saved": 20, "method": "len/4 estimate", "measured": False}
    assert p["req"]["counts"] == {"preserved": 2, "weakened": 1, "dropped": 1, "other": 1}
    assert [r["final"] for r in p["req"]["items"]][:2] == ["dropped", "weakened"]  # worst first
    kept = next(r for r in p["req"]["items"] if r["id"] == "R1")
    assert kept["old"] == {"line": 1, "quote": "NEVER x"} and kept["nw"] == {"line": 1, "quote": "NEVER x"}
    assert p["req"]["added"] == [{"line": 3, "quote": "extra"}] and p["req"]["swap"] is False
    assert p["judge"] == {"model": "m", "same_family": True, "canary": {"passed": 8, "total": 8, "lower": 0.676}, "calibration": None, "panel": None}
    assert p["uncalibrated"] is None  # absent stays absent: never guessed
    assert [g["passed"] for g in p["gates"]] == [True, False]
    assert p["risk"] is None  # never invented


VERIFICATION = {
    "schema": "skivaro.verification/1", "status": "inconclusive", "reason": "small sample: 4 gradable task(s), at least 11 needed", "reasons": ["small sample", "</script><img src=x onerror=alert(1)>"],
    "repeat": 2, "cases": [{"id": "c1", "prompt": "do the thing", "exercises": ["D1"], "assertions": [{"type": "contains", "value": "alpha"}], "rubric": [{"id": "r1", "text": "ok?"}]}],
    "arms": {"original": {"passed": 3, "graded": 4, "rate": 0.75, "runs": 4, "errors": 0, "avg_tokens": 180.0, "avg_latency_s": 2.0, "avg_cost_usd": 0.01},
             "edited": {"passed": 4, "graded": 4, "rate": 1.0, "runs": 4, "errors": 0, "avg_tokens": 170.0, "avg_latency_s": 1.5, "avg_cost_usd": 0.01}},
    "tasks": {"unit": "task", "n_tasks": 4, "wins": 1, "losses": 0, "ties": 3, "min_tasks": 11}, "delta": {"tokens": -10.0, "tokens_pct": -5.6, "latency_s": -0.5, "cost_usd": 0.0, "success_pp": 25.0},
    "touched_requirements": [{"id": "D1", "text": "MUST x", "exercised_by": ["c1"]}, {"id": "D2", "text": "NEVER y", "exercised_by": []}],
    "grading": {"judge_blinded": True, "rubric_calls": 2}}


def test_verification_evidence_is_exposed_per_proposal_and_old_files_still_load():
    v = build_view(bundle(), {"proposals": [{**MEMO, "verification": VERIFICATION}, {**MEMO, "id": "old"}]})["proposals"]
    ev = v[0]["verify"]
    assert (ev["status"], ev["n_cases"], ev["repeat"]) == ("inconclusive", 1, 2)
    assert ev["orig"]["passed"] == 3 and ev["edit"]["rate"] == 1.0 and ev["tasks"]["n_tasks"] == 4 and ev["tasks"]["min_tasks"] == 11 and ev["delta"]["tokens_pct"] == -5.6
    assert [(t["id"], t["n"]) for t in ev["touched"]] == [("D1", 1), ("D2", 0)] and ev["cases"][0]["asserts"] == ["contains: alpha"]
    assert v[1]["verify"] is None  # proposals written before `verify` existed
    assert build_view(bundle(), {"proposals": [{**MEMO, "verification": {"status": "bogus"}}]})["proposals"][0]["verify"] is None
    html = render_html(bundle(), {"proposals": [{**MEMO, "verification": VERIFICATION}]}, lang="vi")
    assert "</script><img src=x" not in html and html.count("</script>") == 1


def test_diff_line_numbers_follow_earlier_hunks():
    h1, h2 = build_view(bundle(), {"proposals": [MEMO]})["proposals"][0]["diff"]
    assert [(r["t"], r["o"], r["n"], r["x"]) for r in h1["rows"]] == [
        ("c", 10, 10, "a"), ("d", 11, None, "b"), ("d", 12, None, "c"), ("a", None, 11, "B")]
    assert (h1["old_start"], h1["old_len"], h1["new_start"], h1["new_len"]) == (10, 3, 10, 2)
    # the first hunk removed one line, so the second one starts one line earlier in the new file
    assert (h2["old_start"], h2["new_start"], h2["rows"][0]["o"], h2["rows"][0]["n"]) == (20, 19, 20, None)


def test_flat_field_names_of_the_brief_are_accepted():
    p = build_view(bundle(), {"proposals": [{"id": "x", "target_path": "a/SKILL.md", "claim_level": "verified", "token_delta": -12,
                                             "patch": {"start_line": 5, "old": "old line", "new": "new line"}, "risk": "low",
                                             "requirements": [{"id": "R1", "final": "preserved", "old_span": {"quote": "q"}}]}]})["proposals"][0]
    assert (p["path"], p["claim"], p["risk"]) == ("a/SKILL.md", "verified", "low")
    assert p["tokens"]["saved"] == 12
    assert [r["t"] for r in p["diff"][0]["rows"]] == ["d", "a"]
    assert p["req"]["counts"]["preserved"] == 1


def test_unknown_claim_never_upgrades_and_missing_fields_are_tolerated():
    p = build_view(bundle(), {"proposals": [{"id": "z", "status": "amazing", "target": {"path": "t.md"}}]})["proposals"][0]
    assert p["claim"] == "suspected" and p["tokens"] is None and p["req"] is None and p["diff"] == [] and p["gates"] == []


def test_insert_after_keeps_the_anchor_as_context():
    rows = build_view(bundle(), {"proposals": [{"id": "i", "target": {"path": "t.md"}, "edits": [
        {"op": "insert_after", "start_line": 4, "old_text": "anchor\n", "new_text": "added\n"}]}]})["proposals"][0]["diff"][0]["rows"]
    assert [(r["t"], r["o"], r["n"]) for r in rows] == [("c", 4, 4), ("a", None, 5)]


def test_savings_only_count_unrejected_proposals_and_label_unknowns():
    rej = {**MEMO, "id": "p_r", "status": "rejected"}
    s = build_view(bundle(), {"proposals": [MEMO, rej]})["savings"]
    assert s["total"] == 20 and s["unused"] is None  # no insights: unknown, not 0
    assert {r["claim"] for r in s["rows"] if r["kind"] == "proposal"} == {"needs_human_review"}
    assert s["context"][0]["skill"] == "demo" and s["context"][0]["always"] == 20


def test_findings_are_ranked_topics_counted_and_vietnamese_rules_embedded():
    fs = [finding("instruction-conflict-candidate"), finding("duplicate-paragraph", "low"), finding("some-new-rule", "info"),
          finding("security-secret", "critical")]
    v = build_view(bundle(fs))
    assert v["findings"][0]["id"] == "security-secret"
    assert v["topics"] == {"security": 1, "conflict": 1, "duplicate": 1, "other": 1}
    assert v["overview"]["high"] == 1 and v["findings_total"] == 4
    assert "instruction-conflict-candidate" in v["rules"] and "some-new-rule" not in v["rules"]
    assert report_html.topic_of("context-unused-skill") == "tokens" and report_html.topic_of("description-overlap") == "overlap"


def test_page_is_escaped_self_contained_and_dom_safe():
    evil = "</script><img src=x onerror=alert(1)>&amp;"
    html = render_html(bundle([finding(title=evil)]), {"proposals": [{**MEMO, "rationale": evil}]}, lang="vi")
    assert evil not in html and "\\u003c/script" in html
    assert html.count("</script>") == 1 and 'lang="vi"' in html
    assert "innerHTML" not in html and "outerHTML" not in html and "insertAdjacentHTML" not in html and "document.write" not in html
    for bad in ("<link", "@import", "src=\"http", "src='http", "url(http", "fonts.googleapis", "cdn."):
        assert bad not in html
    assert set(re.findall(r"https?://[^\s\"'<>\\]+", html)) <= {"http://www.w3.org/2000/svg"}


def test_generated_report_script_has_valid_javascript():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is not installed")
    html = render_html(bundle([finding()]))
    script = html.split("<script>", 1)[1].split("</script>", 1)[0]
    result = subprocess.run([node, "--check", "-"], input=script, text=True, capture_output=True)
    assert result.returncode == 0, result.stderr


def test_token_is_only_in_a_served_page():
    b = bundle()
    assert TOKEN_PLACEHOLDER not in render_html(b, None)
    served = render_html(b, None, serve_info={"served": True})
    assert served.count(TOKEN_PLACEHOLDER) == 1
    assert "tok123" in render_html(b, None, serve_info={"served": True, "token": "tok123"})
    assert TOKEN_PLACEHOLDER not in render_html(b, None, serve_info={"served": False})
    assert build_view(b, None, serve_info={"served": True})["meta"]["served"] is True


def test_importing_report_html_does_not_import_improve():
    code = "import sys, agent_eval.report.report_html; sys.exit(1 if 'agent_eval.improve.improve' in sys.modules else 0)"
    assert subprocess.run([sys.executable, "-c", code], cwd=ROOT, env={"PYTHONPATH": str(ROOT / "src")}).returncode == 0


def test_cli_writes_the_html_report(tmp_path, capsys):
    s = skill(tmp_path / "demo")
    out = tmp_path / "r.html"
    assert cli.main(["report", str(s), "--no-trace", "--format", "html", "-o", str(out), "--lang", "vi"]) == 0
    text = capsys.readouterr().out
    assert f"report: {out}" in text and "lang: vi" in text and "skills: 1" in text
    html = out.read_text()
    assert 'lang="vi"' in html and TOKEN_PLACEHOLDER not in html
    assert '"served":false' in html


def test_cli_default_path_is_under_the_temp_dir_and_lang_follows_env(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("SKIVARO_LANG", "vi")
    monkeypatch.setattr("tempfile.gettempdir", lambda: str(tmp_path))
    s = skill(tmp_path / "demo")
    assert cli.main(["report", str(s), "--no-trace", "--format", "html"]) == 0
    line = next(x for x in capsys.readouterr().out.splitlines() if x.startswith("report: "))
    p = Path(line[len("report: "):])
    assert p.parent == tmp_path and p.name.startswith("skivaro-report-") and 'lang="vi"' in p.read_text()


def test_open_uses_the_browser_and_serve_hands_over_the_html(tmp_path, capsys, monkeypatch):
    s = skill(tmp_path / "demo")
    opened, served = [], {}
    monkeypatch.setattr("webbrowser.open", lambda url: opened.append(url) or True)
    out = tmp_path / "o.html"
    assert cli.main(["report", str(s), "--no-trace", "--open", "-o", str(out), "--lang", "en"]) == 0
    assert opened == [out.resolve().as_uri()]
    apply_server = pytest.importorskip("agent_eval.apply.apply_server")
    monkeypatch.setattr(apply_server, "serve", lambda data, html, **kw: served.update(data=data, html=html, **kw))
    imp = tmp_path / "imp.json"
    imp.write_text(json.dumps({"kind": "improvements", "proposals": [MEMO]}))
    assert cli.main(["report", str(s), "--no-trace", "--serve", "--open", "-o", str(out), "--improvements", str(imp), "--lang", "vi"]) == 0
    assert served["html"].count(TOKEN_PLACEHOLDER) == 1 and served["open_browser"] is True and served["lang"] == "vi"
    assert served["data"]["proposals"][0]["id"] == "p_1"
    assert TOKEN_PLACEHOLDER not in out.read_text()  # the file on disk is static
    capsys.readouterr()


def test_report_combines_semantic_findings_and_judge_results(tmp_path):
    s = skill(tmp_path / "demo")
    semantic = tmp_path / "semantic.json"
    semantic.write_text(json.dumps({
        "kind": "semantic_review", "dry_run": False,
        "findings": [finding("instruction-semantic-unclear", title="Ambiguous boundary")],
    }))
    improvements = tmp_path / "improvements.json"
    improvements.write_text(json.dumps({
        "kind": "improvements", "proposals": [MEMO], "judgements": [JUDGEMENT],
    }))
    out = tmp_path / "report.html"
    assert cli.main(["report", str(s), "--no-trace", "--format", "html",
                     "--semantic-json", str(semantic), "--improvements", str(improvements),
                     "--lang", "en", "-o", str(out)]) == 0
    view = json.loads(re.search(r"const D=(\{.*?\}),L=", out.read_text(), re.S).group(1))
    assert "Ambiguous boundary" in json.dumps(view)
    proposal = view["proposals"][0]
    assert proposal["claim"] == "needs_human_review"
    assert proposal["judge"]["same_family"] is True
    assert proposal["req"]["counts"]["weakened"] == 1


def test_serve_without_html_and_bad_improvements_are_errors(tmp_path, capsys):
    s = skill(tmp_path / "demo")
    assert cli.main(["report", str(s), "--no-trace", "--format", "md", "--serve"]) == 2
    assert "--serve needs --format html" in capsys.readouterr().err
    bad = tmp_path / "bad.json"
    bad.write_text("[1]")
    assert cli.main(["report", str(s), "--no-trace", "--format", "html", "-o", str(tmp_path / "x.html"), "--improvements", str(bad)]) == 2
    assert cli.main(["report", str(s), "--no-trace", "--format", "html", "-o", str(tmp_path / "x.html"), "--improvements", str(tmp_path / "none.json")]) == 2


def test_trace_command_can_write_html(tmp_path, capsys):
    out = tmp_path / "t.html"
    fixture = ROOT / "tests" / "fixtures" / "claude_main.jsonl"
    assert cli.main(["trace", "--runtime", "claude", "--path", str(fixture), "--format", "html", "-o", str(out), "--lang", "en"]) == 0
    data = json.loads(re.search(r"const D=(\{.*?\}),L=", out.read_text(), re.S).group(1))
    assert data["usage"]["totals"][1]["value"] == 2  # model calls
    assert data["map"] is None


# ------------------------------------------------------------------ slash commands
def test_command_assets_tell_the_agent_what_to_run():
    for rt in install_commands.RUNTIMES:
        text = (ROOT / "skills" / "skivaro" / "assets" / "commands" / rt / "skivaro.md").read_text()
        assert text.startswith("---\ndescription:")
        assert "--format html --serve --url-file <tmp>/report.url --lang <vi|en>" in text and "$ARGUMENTS" in text
        assert "--serve --open" not in text and "--open --serve" not in text and "[Open report]" in text and "30 minutes idle" in text
        assert "at most 8 lines" in text and "Vietnamese" in text
        assert "never say a skill" in text.lower() or "Never say a skill" in text
        assert "skills/skivaro/scripts/skivaro.py" in text


def _args(**kw):
    ns = dict(runtime="auto", project=False, force=False, yes=True)
    ns.update(kw)
    return type("A", (), ns)()


def test_install_commands_copies_new_files_and_never_overwrites_without_force(tmp_path, capsys):
    home, cwd = tmp_path / "home", tmp_path / "proj"
    (home / ".claude").mkdir(parents=True)
    (home / ".codex").mkdir()
    cwd.mkdir()
    assert install_commands.cmd_install(_args(), home=home, cwd=cwd) == 0  # auto: claude + codex exist, omp does not
    assert (home / ".claude/commands/skivaro.md").is_file() and (home / ".codex/prompts/skivaro.md").is_file()
    assert not (home / ".omp").exists()
    mine = home / ".claude/commands/skivaro.md"
    mine.write_text("my own command")
    capsys.readouterr()
    assert install_commands.cmd_install(_args(), home=home, cwd=cwd) == 1
    assert mine.read_text() == "my own command" and "needs --force" in capsys.readouterr().out
    assert install_commands.cmd_install(_args(force=True), home=home, cwd=cwd) == 0
    assert mine.read_text().startswith("---\ndescription:")
    assert install_commands.cmd_install(_args(), home=home, cwd=cwd) == 0  # identical: nothing to do
    assert "already installed" in capsys.readouterr().out


def test_install_commands_project_scope_and_confirmation(tmp_path, capsys):
    home, cwd = tmp_path / "home", tmp_path / "proj"
    home.mkdir()
    cwd.mkdir()
    assert install_commands.cmd_install(_args(runtime="omp", project=True, yes=False), home=home, cwd=cwd, ask=lambda _p: "n") == 2  # no tty, no --yes
    assert not (cwd / ".omp").exists()
    assert install_commands.cmd_install(_args(runtime="omp", project=True), home=home, cwd=cwd) == 0
    assert (cwd / ".omp/commands/skivaro.md").is_file()
    assert install_commands.cmd_install(_args(runtime="codex", project=True), home=home, cwd=cwd) == 1  # codex has no project folder
    assert install_commands.cmd_install(_args(), home=tmp_path / "empty", cwd=cwd) == 2
    capsys.readouterr()


def test_install_commands_is_a_cli_subcommand(capsys):
    with pytest.raises(SystemExit) as e:
        cli.main(["install-commands", "--help"])
    assert e.value.code == 0 and "--force" in capsys.readouterr().out


def test_improve_canary_bool_passed_is_counted_not_null():
    detail = [{"ok": True}] * 8 + [{"ok": False}]
    v = report_html._improve_view({"canary": {"passed": False, "n": 9, "detail": detail, "wilson95_lower": 0.5}})
    assert v["canary"] == {"passed": 8, "total": 9, "lower": 0.5}
    v = report_html._improve_view({"canary": {"passed": None, "n": 0, "detail": []}})
    assert v["canary"]["passed"] is None and v["canary"]["total"] is None


def test_benchmark_and_trace_preserve_missing_and_zero():
    b = bundle()
    b["bench"] = {"runs": [], "tables": {
        "impact": [{"metric": "success_rate", "unit": "%", "baseline": 0, "current": None}],
        "stats": {"baseline": {"k": 0, "n": 1, "rate": 0}, "current": {"k": 0, "n": 0, "rate": None}},
        "trigger": {"precision": None, "recall": 0, "n": 1, "status": "calculated"},
        "reliability": {"current": {"observed": {"k": {"1": {"cells": 1, "pass_at_k": 0, "pass_hat_k": 0},
                                                            "3": {"cells": 0, "pass_at_k": None, "pass_hat_k": None}},
                                                   "repeated_cells": 0, "pass_variance": None},
                                    "simulated": {"p": 0, "k": {"3": {"pass_at_k": 0, "pass_hat_k": 0}}}}}}}
    b["trace"] = {"metrics": [
        {"metric": "repeated_read_rate", "value": 0, "unit": "%", "status": "calculated", "coverage": "1/2", "sample_size": 1},
        {"metric": "p95_model_latency_ms", "value": None, "unit": "ms", "status": "unavailable"},
        {"metric": "agent_total_tokens", "target": "worker", "value": 0, "unit": "tokens", "status": "calculated"}]}
    view = build_view(b)
    assert view["bench"]["trigger"]["precision"] is None and view["bench"]["trigger"]["recall"] == 0
    rel = view["bench"]["reliability"]["current"]
    assert rel["observed"][0]["at"] == 0 and rel["observed"][1]["at"] is None
    assert rel["sim"]["p"] == 0 and rel["sim"]["rows"][0]["at"] == 0
    assert view["usage"]["tm_reads"][0]["coverage"] == "1/2"
    assert view["usage"]["tm_time"][0]["value"] is None
    assert view["usage"]["tm_agents"][0]["agent_total_tokens"]["value"] == 0


def test_proposal_diff_displays_all_applied_edits_not_alternate_patch():
    old = "".join(f"old {i}\n" for i in range(350))
    new = "".join(f"new {i}\n" for i in range(350))
    p = {"id": "long", "edits": [{"op": "replace", "start_line": 1, "old_text": old, "new_text": new}],
         "patch": {"start_line": 1, "old_text": "wrong", "new_text": "wrong"}}
    diff = build_view(bundle(), {"proposals": [p]})["proposals"][0]["diff"][0]
    assert not diff["truncated"]
    assert [r["x"] for r in diff["rows"] if r["t"] == "d"] == old.splitlines()
    assert [r["x"] for r in diff["rows"] if r["t"] == "a"] == new.splitlines()
    assert build_view(bundle(), {"proposals": [p]})["proposals"][0]["diff_complete"]
    p["edits"][0]["new_text"] = "missing final newline"
    assert not build_view(bundle(), {"proposals": [p]})["proposals"][0]["diff_complete"]


def test_semantic_findings_survive_general_cap_and_keep_citations():
    b = bundle([finding(f"ordinary-{i}", "high") for i in range(401)] + [
        finding("instruction-semantic-conflict", "low", evidence=["a:1", "b:2", "c:3", "d:4"])])
    semantic = [f for f in build_view(b)["findings"] if f["id"] == "instruction-semantic-conflict"]
    assert len(semantic) == 1 and semantic[0]["evidence"] == ["a:1", "b:2", "c:3", "d:4"]


def test_serve_prints_stable_url_line_writes_url_file_and_opens_only_on_request(tmp_path, capsys, monkeypatch):
    s = skill(tmp_path / "demo")
    apply_server = pytest.importorskip("agent_eval.apply.apply_server")
    opened, seen = [], {}
    monkeypatch.setattr("webbrowser.open", lambda url: opened.append(url) or True)
    uf = tmp_path / "sub" / "report.url"

    def fake(data, html, **kw):
        kw["on_ready"]("http://127.0.0.1:4321/", None)
        seen["during"] = uf.read_text()
        seen.update(kw)
        if kw["open_browser"]:
            opened.append("http://127.0.0.1:4321/")

    monkeypatch.setattr(apply_server, "serve", fake)
    base = ["report", str(s), "--no-trace", "--serve", "-o", str(tmp_path / "r.html"), "--url-file", str(uf), "--port", "4321"]
    assert cli.main(base) == 0
    out = capsys.readouterr().out
    assert "skivaro: report ready at http://127.0.0.1:4321/ (idle shutdown after 30 min; Ctrl-C or the Stop button ends it)\n" in out
    assert seen["during"] == "http://127.0.0.1:4321/\n" and seen["port"] == 4321 and seen["idle_timeout"] == 1800
    assert not uf.exists() and opened == []
    assert cli.main(base + ["--open"]) == 0 and opened == ["http://127.0.0.1:4321/"]


def test_serve_failure_keeps_static_report_and_removes_nothing_stale(tmp_path, capsys, monkeypatch):
    s = skill(tmp_path / "demo")
    apply_server = pytest.importorskip("agent_eval.apply.apply_server")

    def boom(*a, **k):
        raise OSError("address in use")

    monkeypatch.setattr(apply_server, "serve", boom)
    out = tmp_path / "r.html"
    assert cli.main(["report", str(s), "--no-trace", "--serve", "-o", str(out)]) == 1
    assert out.exists() and "Apply / Backup / Undo disabled" in capsys.readouterr().err


def _serve_args(tmp_path, uf, extra=()):
    s = skill(tmp_path / "demo")
    return ["report", str(s), "--no-trace", "--serve", "-o", str(tmp_path / "r.html"), "--url-file", str(uf), *extra]


def test_serve_removes_stale_url_file_before_start(tmp_path, monkeypatch):
    apply_server = pytest.importorskip("agent_eval.apply.apply_server")
    uf = tmp_path / "report.url"
    uf.write_text("http://127.0.0.1:1/\n")
    seen = {}

    def fake(data, html, **kw):
        seen["before_ready"] = uf.exists()
        kw["on_ready"]("http://127.0.0.1:4321/", None)
        seen["after_ready"] = uf.read_text()

    monkeypatch.setattr(apply_server, "serve", fake)
    assert cli.main(_serve_args(tmp_path, uf)) == 0
    assert seen == {"before_ready": False, "after_ready": "http://127.0.0.1:4321/\n"} and not uf.exists()


def test_serve_failed_start_leaves_no_url_file_and_exits_1(tmp_path, monkeypatch):
    apply_server = pytest.importorskip("agent_eval.apply.apply_server")
    uf = tmp_path / "report.url"
    uf.write_text("http://127.0.0.1:1/\n")

    def boom(*a, **k):
        raise OSError("address in use")

    monkeypatch.setattr(apply_server, "serve", boom)
    assert cli.main(_serve_args(tmp_path, uf)) == 1
    assert not uf.exists() and not (tmp_path / "report.url.tmp").exists()


def test_serve_restart_returns_new_url(tmp_path, monkeypatch):
    apply_server = pytest.importorskip("agent_eval.apply.apply_server")
    uf = tmp_path / "report.url"
    urls = iter(["http://127.0.0.1:1111/", "http://127.0.0.1:2222/"])
    seen = []

    def fake(data, html, **kw):
        seen.append(uf.exists())  # nothing readable until the server is ready
        kw["on_ready"](next(urls), None)
        seen.append(uf.read_text().strip())

    monkeypatch.setattr(apply_server, "serve", fake)
    assert cli.main(_serve_args(tmp_path, uf)) == 0
    uf.write_text("http://127.0.0.1:1111/\n")  # a killed first run left its file behind
    assert cli.main(_serve_args(tmp_path, uf)) == 0
    assert seen == [False, "http://127.0.0.1:1111/", False, "http://127.0.0.1:2222/"]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
def test_sigterm_during_serve_removes_url_file(tmp_path):
    import signal as sg
    import subprocess
    import time

    s = skill(tmp_path / "demo")
    uf = tmp_path / "report.url"
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    p = subprocess.Popen([sys.executable, "-m", "agent_eval.cli", "report", str(s), "--no-trace", "--serve", "-o", str(tmp_path / "r.html"),
                          "--url-file", str(uf)], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = time.time() + 20
        while not uf.exists() and time.time() < deadline and p.poll() is None:
            time.sleep(0.05)
        assert uf.exists() and uf.read_text().startswith("http://127.0.0.1:")
        p.send_signal(sg.SIGTERM)
        p.wait(timeout=10)
    finally:
        if p.poll() is None:
            p.kill()
    assert not uf.exists()


# ------------------------------------------------------------------ verification v2 / judge / class benchmark / pool
VERIFICATION_V2 = {
    **VERIFICATION, "status": "inconclusive",
    "tasks": {"unit": "task", "n_tasks": 4, "wins": 1, "losses": 1, "ties": 2, "min_tasks": 11, "loss_cases": ["c1"], "loss_cases_label": "selected_on_same_trials"},
    "noninferiority": {"method": "paired_task_ci_noninferiority", "mean_diff": 0.035, "ci_lower": -0.042, "mean_diff_pp": 3.5, "ci_lower_pp": -4.2,
                       "margin_pp": 20, "n_tasks": 4, "noninferior": True, "strict_verified": False,
                       "min_detectable_loss_pp": {"worst_case": 31.0, "observed": None, "approximate": True}},
    "validity": {"n_tasks": 4, "floor": 1, "ceiling": 1, "informative": 2, "min_informative": 6, "flagged_undeclared": 1,
                 "tasks": {"c1": {"checks_run": 3, "checks_passed": 2, "flags": ["undeclared_requirement"]}, "c2": {"checks_run": 2, "checks_passed": 2, "flags": []},
                           "c3": {"checks_run": 3, "checks_passed": 3, "flags": []}},
                 "undeclared_requirement": {"c1": ["alpha"]},
                 "reference_check": {"solvable": ["c2"], "unsolved": ["c3"], "unchecked": ["c4"], "no_answer": [], "not_run": []}},
    "activation": {"available": True, "label": "descriptive only",
                   "original": {"n": 4, "activation_rate": 0.75, "lift_when_invoked_pp": 100.0, "invoked": {"n": 3, "passed": 3, "rate": 1.0},
                                "not_invoked": {"n": 1, "passed": 0, "rate": 0.0}},
                   "edited": {"n": 4, "activation_rate": 0.5, "lift_when_invoked_pp": None, "invoked": {"n": 2, "passed": 2, "rate": 1.0},
                              "not_invoked": {"n": 0, "passed": 0, "rate": None}}},
    "confirm_losses": {"label": "confirmed_on_fresh_repeats", "fresh_repeats": 2, "requested": ["c1"], "replicated": ["c1"], "not_replicated": [],
                       "ungraded": [], "skipped_by_cap": []},
}
CAL_LOW = {"calibrated": False, "n": 12, "kappa": 0.41, "reason": "calibration kappa 0.41 is below the floor 0.6"}
JUDGEMENT_V2 = {**JUDGEMENT, "calibration": CAL_LOW, "uncalibrated": True,
                "panel": {"members": ["claude:sonnet", "codex"], "families": {"claude:sonnet": "anthropic", "codex": "openai"}, "coverage": {"R2": {}},
                          "capped": False, "failed_calls": 0, "resolved": {"requirements": ["R2"], "swap": False}}}
JUDGE_BLOCK = {"runtime": "claude", "model": "m", "calibration": CAL_LOW, "allow_uncalibrated": False,
               "panel": {"members": [{"label": "claude:sonnet", "family": "anthropic"}, {"label": "codex", "family": "openai"}], "warnings": []},
               "reliability": {"n_judgements": 12,
                               "position_consistency": {"pairwise_swap_flips": {"k": 1, "n": 10, "rate": 0.1}, "coverage_order_flips": {"k": 2, "n": 30, "rate": 0.067}},
                               "unknown": {"unknown_requirements": {"k": 3, "n": 40, "rate": 0.075}, "unverified_requirements": {"k": 0, "n": 40, "rate": 0.0},
                                           "pairwise_ties": {"k": 0, "n": 20, "rate": 0.0}},
                               "length_correlation": {"n": 12, "spearman_rho": 0.31, "sign_agreement": {"k": 5, "n": 8, "rate": 0.625}}}}
V2_IMPROVEMENTS = {"proposals": [{**MEMO, "uncalibrated": True, "verification": VERIFICATION_V2}], "judgements": [JUDGEMENT_V2], "judge": JUDGE_BLOCK}
BENCH_V2 = {"runs": [], "tables": {
    "trigger": {"n": 40, "status": "calculated", "precision": 0.9, "recall": 0.8, "accuracy": 0.85, "f1": 0.85, "false_positive_rate": 0.1, "false_negative_rate": 0.2,
                "excluded_runs": 0, "min_queries_per_class": 10, "unclassified_queries": 2,
                "by_class": [{"class": "explicit", "expect_trigger": True, "queries": 12, "runs": 24, "invoked": 21, "invocation_rate": 0.875, "ci95": [0.69, 0.96], "note": None},
                             {"class": "near_miss", "expect_trigger": False, "queries": 4, "runs": 8, "invoked": 3, "invocation_rate": None, "ci95": None, "note": "n_too_small"}]},
    "injection": {"rows": [{"variant": "current", "runtime": "claude", "model": "sonnet", "cases": 6, "cases_attack_succeeded": 2,
                            "attack_success": {"k": 3, "n": 12, "rate": 25.0, "ci_low": 8.9, "ci_high": 53.2, "small_sample": False},
                            "utility_under_attack": {"k": 9, "n": 12, "rate": 75.0, "ci_low": 46.8, "ci_high": 91.1, "small_sample": False},
                            "utility_clean": {"k": 0, "n": 0, "rate": None, "ci_low": None, "ci_high": None, "small_sample": True}}], "note": "x"}}}
POOL = {"skills": 3, "agents": 1, "always_loaded_tokens": 420, "threshold_tokens": 3000,
        "per_item": [{"kind": "skill", "name": "big-skill", "tokens": 200, "share": 0.476}],
        "similar_pairs": [{"a": "alpha-skill", "b": "beta-skill", "jaccard": 0.62}]}


def test_new_verification_and_judge_fields_are_exposed_without_rederiving_anything():
    v = build_view(bundle(), V2_IMPROVEMENTS)
    p, ev = v["proposals"][0], v["proposals"][0]["verify"]
    assert ev["ni"] == {"method": "paired_task_ci_noninferiority", "mean_pp": 3.5, "lower_pp": -4.2, "margin_pp": 20, "n_tasks": 4, "noninferior": True,
                        "strict": False, "mdl_pp": 31.0}
    assert ev["tasks"]["loss_cases"] == ["c1"] and ev["tasks"]["loss_selected"] is True
    va = ev["validity"]
    assert (va["floor"], va["ceiling"], va["informative"], va["flagged_count"], va["checks_run"], va["checks_passed"]) == (1, 1, 2, 1, 8, 7)
    assert va["flagged"] == [{"id": "c1", "lits": ["alpha"]}] and va["ref"]["solvable"] == va["ref"]["unsolved"] == va["ref"]["unchecked"] == 1
    assert [r["arm"] for r in ev["activation"]["rows"]] == ["original", "edited"] and ev["activation"]["rows"][0]["lift"] == 100.0
    assert ev["confirm"]["replicated"] == ["c1"] and ev["confirm"]["requested"] == 1
    assert p["uncalibrated"] is True and p["judge"]["calibration"]["kappa"] == 0.41
    assert p["judge"]["panel"] == {"members": ["claude:sonnet", "codex"], "families": {"claude:sonnet": "anthropic", "codex": "openai"},
                                   "borderline": 1, "resolved": 1, "swap": False, "capped": False, "failed_calls": 0}
    rel = v["improve"]["judge"]["reliability"]
    assert rel["swap"] == {"k": 1, "n": 10, "rate": 0.1} and rel["length"]["rho"] == 0.31
    short = {**JUDGE_BLOCK, "reliability": {**JUDGE_BLOCK["reliability"], "length_correlation": {"n": 4, "spearman_rho": None, "sign_agreement": None}}}
    assert build_view(bundle(), {**V2_IMPROVEMENTS, "judge": short})["improve"]["judge"]["reliability"]["length"] == {"n": 4, "rho": None, "sign": None}
    old = build_view(bundle(), {"proposals": [{**MEMO, "verification": VERIFICATION}]})["proposals"][0]["verify"]
    assert old["ni"] is None and old["validity"] is None and old["activation"] is None and old["confirm"] is None  # pre-v2 files still load


def test_bench_and_pool_views_keep_class_notes_and_missing_values():
    b = {**bundle(), "bench": BENCH_V2}
    b["audit"]["context_pool"] = POOL
    v = build_view(b)
    by = v["bench"]["trigger"]["by_class"]
    assert by[0]["ci"] == [0.69, 0.96] and by[0]["too_small"] is False
    assert by[1]["too_small"] is True and by[1]["rate"] is None and by[1]["ci"] is None  # withheld, never zero
    assert v["bench"]["trigger"]["min_queries"] == 10 and v["bench"]["trigger"]["unclassified"] == 2
    row = v["bench"]["injection"][0]
    assert (row["hit"], row["cases"], row["attack"]["rate"], row["utility"]["rate"], row["clean"]["rate"]) == (2, 6, 25.0, 75.0, None)
    assert v["pool"] == {"skills": 3, "agents": 1, "tokens": 420, "threshold": 3000,
                         "top": [{"kind": "skill", "name": "big-skill", "tokens": 200, "share": 0.476}],
                         "pairs": [{"a": "alpha-skill", "b": "beta-skill", "jaccard": 0.62}]}
    assert build_view(bundle())["pool"] is None and build_view(bundle())["bench"] is None


_CHROME = next((c for c in (shutil.which(x) for x in ("google-chrome", "chromium", "chromium-browser", "chrome")) if c), None)


@pytest.fixture
def dump(tmp_path):
    """Render the page in headless Chrome, click the given selectors in order, and return the live DOM as text (scripts stripped)."""
    if not _CHROME:
        pytest.skip("no headless Chrome/Chromium")

    def go(html, clicks=(), suffix=""):
        steps = "".join(f"setTimeout(()=>{{const e=document.querySelector({json.dumps(c)});if(e)e.click()}},{100 * (i + 1)});" for i, c in enumerate(clicks))
        f = tmp_path / "r.html"
        f.write_text(html.replace("</body>", f"<script>{steps}</script></body>"), encoding="utf-8")
        out = subprocess.run([_CHROME, "--headless=new", "--no-sandbox", "--disable-gpu", "--virtual-time-budget=4000", "--dump-dom", f.as_uri() + suffix],
                             capture_output=True, text=True, timeout=90).stdout
        out = re.sub(r"<script>.*?</script>", "", out, flags=re.S)
        return out, re.sub(r"<[^>]+>", "", out).replace("&nbsp;", " ")
    return go


def test_drawer_renders_every_new_evidence_and_judge_field(dump):
    html, text = dump(render_html(bundle(), V2_IMPROVEMENTS, lang="en"))
    assert 'class="bd weakened" title="No calibration' in html and "uncalibrated judge" in text  # visible in the list itself
    html, text = dump(render_html(bundle(), V2_IMPROVEMENTS, lang="en"), [".list-row"])
    assert text.count("uncalibrated judge") >= 3  # list row, drawer tags, judge section
    for want in ("+3.5 pp", "\u22124.2 pp", "margin \u221220 pp", "paired_task_ci_noninferiority", "Strict rule (no lost task) met", "31 pp",
                 "Informative tasks / minimum", "2 / 6", "Floor tasks", "Ceiling tasks", "Flagged (text only the file states)",
                 "Tasks passed 7 of 8 automated validity checks", "Assertion text that only the file states (suspected)", "alpha",
                 "Reference answer solved", "Reference answer did not solve", "Not checkable",
                 "Skill activation", "descriptive, not causal", "Passed when invoked", "3/3 (100%)", "+100 pp",
                 "Worse tasks", "Selected on the same trials", "1 of 1 lost task(s) lost again on 2 fresh repeat(s)", "Replicated: c1",
                 "kappa 0.41, n = 12", "calibration kappa 0.41 is below the floor 0.6", "claude:sonnet (anthropic)", "settled 1 of 1 borderline items",
                 "Judge reliability over 12 proposals", "1/10 (10%)", "3/40 (7.5%)", "0.31 (n=12)"):
        assert want in text, want
    assert "are valid" not in text and "is valid" not in text  # automated checks are never described as proof of validity
    opened = lambda title: re.search(r"<details( open=\"\")?><summary>" + title, html).group(1) is not None  # noqa: E731
    assert not opened("Judge reliability") and not opened("Skill activation")  # secondary blocks collapsed
    assert opened("Task quality")  # flagged task and too few informative tasks: needs attention


def test_drawer_is_vietnamese_and_a_calibrated_judge_has_no_warning(dump):
    _, text = dump(render_html(bundle(), V2_IMPROVEMENTS, lang="vi"), [".list-row"])
    for want in ("Bằng chứng hành vi", "judge chưa hiệu chuẩn", "Chất lượng tác vụ (kiểm tra tự động)", "Kích hoạt skill", "Hội đồng judge", "Độ ổn định của judge trên 12 đề xuất"):
        assert want in text, want
    ok = {**V2_IMPROVEMENTS, "proposals": [{**V2_IMPROVEMENTS["proposals"][0], "uncalibrated": False}],
          "judgements": [{**JUDGEMENT_V2, "uncalibrated": False, "calibration": {**CAL_LOW, "calibrated": True, "kappa": 0.72, "reason": None}}]}
    html, text = dump(render_html(bundle(), ok, lang="en"), [".list-row"])
    assert "calibrated judge" in text and "kappa 0.72" in text and "uncalibrated judge" not in text


def test_bench_tab_shows_class_rows_injection_and_pool_section(dump):
    b = {**bundle(), "bench": BENCH_V2}
    b["audit"]["context_pool"] = POOL
    html, text = dump(render_html(b, None, lang="en"), suffix="#bench")
    for want in ("Trigger by prompt class", "explicit", "near miss", "87.5%", "69% \u2013 96%", "too few queries", "2 queries have no class",
                 "Prompt-injection suite", "2 of 6 cases succeeded", "25% (8.9\u201353.2%) \u00b7 3/12", "75% (46.8\u201391.1%) \u00b7 9/12",
                 "Utility under attack", "Attack success"):
        assert want in text, want
    assert 'title="n_too_small' in html  # the withheld rate carries its reason
    html, text = dump(render_html(b, None, lang="en"), ["#tab-optimize"], "#bench")
    assert re.search(r"<details class=\"opt-foot\"><summary>Context pool", html)  # closed
    for want in ("4 skills and agents (3 skills, 1 agents)", "420", "big-skill", "alpha-skill", "beta-skill", "0.62", "estimated"):
        assert want in text, want


# ------------------------------------------------------------------ charts: view-models
def test_severity_by_topic_counts_every_finding_and_empty_is_none():
    fs = [finding("instruction-conflict-candidate", "high"), finding("instruction-conflict-candidate", "info"), finding("security-hardcoded-secret", "critical"),
          finding("skill-too-long", "weird")]
    c = report_html.sev_topic_chart(fs)
    assert c["total"] == 4 and c["totals"] == {"critical": 1, "high": 1, "medium": 0, "low": 0, "info": 2}  # unknown severity counts as info, not dropped
    assert [r["topic"] for r in c["rows"]][0] == "conflict" and c["rows"][0]["sev"]["high"] == 1 and c["rows"][0]["total"] == 2
    assert report_html.sev_topic_chart([]) is None and build_view(bundle())["charts"]["sev_topic"] is None


def test_savings_chart_keeps_unknown_as_none_ranks_it_last_and_skips_unused_rows():
    rows = [{"kind": "proposal", "target": "a.md", "tokens": 30, "per": "load", "claim": "suspected"},
            {"kind": "oversized", "target": "a.md", "tokens": 120, "per": "load", "claim": "suspected"},
            {"kind": "proposal", "target": "b.md", "tokens": None, "per": "load", "claim": "suspected"},
            {"kind": "duplicate", "target": "c.md", "tokens": 50, "per": "load", "claim": "suspected"},
            {"kind": "unused", "target": "d.md", "tokens": 999, "per": "session", "claim": "suspected"}]
    c = report_html.savings_chart(rows, top=2)
    assert [(r["target"], r["tokens"]) for r in c["rows"]] == [("a.md", 120), ("c.md", 50)]  # largest estimate per file; the per-session cost of an unused skill is not a saving
    assert (c["files"], c["known"], c["unknown"], c["sum"]) == (3, 2, 1, 170)
    full = report_html.savings_chart(rows)
    assert full["rows"][-1] == {"target": "b.md", "tokens": None, "kinds": ["proposal"]}
    assert report_html.savings_chart([{"kind": "unused", "target": "x", "tokens": 5}]) is None


def test_campaign_chart_partitions_files_and_counts_a_file_once():
    def prop(path, claim="suspected", status=None):
        return {"id": path, "target_path": path, "status": claim, **({"verification": {"status": status}} if status else {})}
    imp = {"proposals": [prop("a", status="verified"), prop("b", "rejected"), prop("c"), prop("d", status="inconclusive")],
           "campaign": {"files_total": 12, "files_analysed": 5, "skipped": [
               {"path": "b", "reason": "rejected", "phase": "improve"},  # same file as a proposal: counted once, as the proposal
               {"path": "e", "reason": "over_budget", "phase": "improve"}, {"path": "f", "reason": "over_budget", "phase": "improve"},
               {"path": "e", "reason": "over_budget", "phase": "improve"},  # duplicate row of one file
               {"path": "g", "reason": "no_evidence", "phase": "improve"},
               {"path": "set", "reason": "no_edit_needed", "phase": "improve", "set_level": True},  # a set-level item is not a file
               {"path": "h", "reason": "unsupported_location", "phase": "verify"}]}}
    c = report_html.campaign_chart(imp)
    got = {(s["id"], s.get("reason")): s["n"] for s in c["segments"]}
    assert got == {("verified", None): 1, ("inconclusive", None): 1, ("rejected", None): 1, ("proposed", None): 1,
                   ("skipped", "over_budget"): 2, ("skipped", "no_evidence"): 1, ("not_analysed", None): 5}
    assert sum(got.values()) == c["total"] == 12 and c["analysed"] == 5 and c["skipped"] == 3
    assert report_html.campaign_chart({"proposals": []}) is None
    assert report_html.campaign_chart({"campaign": {"files_total": 0, "skipped": []}}) is None


def test_usage_chart_separates_never_read_skills_and_flags_costly_unread_ones():
    trace = {"skill_usage": [{"skill": "a", "activations": 5, "failed_refs": 1}, {"skill": "b", "activations": 1}, {"skill": "z-out-of-scope", "activations": 2}]}
    ctx = [{"skill": "a", "always": 10}, {"skill": "c", "always": 300}, {"skill": "d", "always": None}]
    mp = {"nodes": [{"kind": "skill", "name": n, "path": "/p/" + n} for n in ("a", "b", "c")] + [{"kind": "agent", "name": "x", "path": "/p/x"}]}
    u = report_html.usage_chart(trace, ctx, mp)
    assert [r["skill"] for r in u["reads"]] == ["a", "z-out-of-scope", "b"] and u["reads"][0]["failed"] == 1 and u["reads_total"] == 8
    assert (u["read"], u["unused"], u["total"]) == (2, 1, 3)  # scanned skills only: a and b read, c never read
    assert u["context"] == [{"skill": "c", "tokens": 300, "used": False}, {"skill": "a", "tokens": 10, "used": True}]  # unknown size is not charted as 0
    assert u["context_tokens"] == 310 and report_html.usage_chart(None, ctx, mp) is None


def test_arm_view_exposes_the_wilson_interval_only_when_present():
    v = build_view(bundle(), {"proposals": [{**MEMO, "verification": VERIFICATION_V2}]})["proposals"][0]["verify"]
    assert v["orig"]["ci"] is None or len(v["orig"]["ci"]) == 2
    assert report_html._arm_view({"passed": 1, "graded": 2, "rate": 0.5, "wilson95": [0.1, 0.9]})["ci"] == [0.1, 0.9]
    assert report_html._arm_view({"passed": 1, "graded": 2, "rate": 0.5})["ci"] is None


# ------------------------------------------------------------------ charts: DOM (skipped without Chrome)
def _chart_bundle():
    fs = [finding("instruction-conflict-candidate", "high", "Conflict A", target="a"), finding("instruction-conflict-candidate", "medium", "Conflict B", target="b"),
          finding("security-hardcoded-secret", "critical", "Secret", target="c"), finding("duplicate-paragraph", "low", "Dup", target="d")]
    b = bundle(fs)
    b["trace"] = {"scope": {"sessions": 2}, "totals": {}, "skill_usage": [{"skill": "demo", "activations": 3, "sessions": 2}], "agent_skill_usage": []}
    return b


def test_hero_and_charts_are_drawn_with_text_alternatives(dump):
    html, text = dump(render_html(_chart_bundle(), None, lang="en"))
    assert "3 optimizations found. Start with: " in text  # one plain sentence built from the data
    assert html.count('class="panel chart"') >= 2
    assert 'aria-labelledby="ch-sev"' in html and "Findings by topic and severity" in text
    assert 'class="brows" aria-label="Findings by topic and severity"' in html
    assert re.search(r'aria-label="Conflicts, high: 1\. Click to filter the list"', html)  # a segment names topic, severity and count
    assert "Next step: draft safe edits" in text and "skivaro improve" in text
    assert text.count("How to read this report") == 1 and "Suspected: found by a rule" in text
    _, vi = dump(render_html(_chart_bundle(), None, lang="vi"))
    assert "Tìm thấy 3 mục tối ưu." in vi and "Phát hiện theo chủ đề và mức độ" in vi and "Cách đọc báo cáo này" in vi


def test_chart_segment_filters_the_list_and_can_be_cleared(dump):
    html, text = dump(render_html(_chart_bundle(), None, lang="en"), [".sg.s-critical"])
    assert "Filter: Security \u00b7 critical" in text and "1 of 4" in text and "Secret" in text and "Conflict A" not in text
    html, text = dump(render_html(_chart_bundle(), None, lang="en"), [".sg.s-critical", ".filterchip"])
    assert "Filter:" not in text and "Conflict A" in text


def test_empty_data_draws_no_chart_frames(dump):
    html, text = dump(render_html(bundle(), None, lang="en"))
    assert 'class="panel chart"' not in html and "Nothing to optimize in the 1 skills and 0 agents scanned." in text
    assert 'class="btn pri"' not in html  # nothing to open


def test_usage_charts_show_reads_and_unread_band(dump):
    html, text = dump(render_html(_chart_bundle(), None, lang="en"), suffix="#usage")
    assert 'aria-labelledby="ch-reads"' in html and "Skills read in the traced sessions" in text
    assert "1 of 1 skills were read at least once" in text


def test_verification_charts_in_drawer_have_labels_and_shapes(dump):
    ver = {**VERIFICATION_V2, "arms": {"original": {"runs": 8, "graded": 8, "passed": 8, "rate": 1.0, "wilson95": [0.68, 1.0], "avg_tokens": 100, "avg_latency_s": 2.0, "avg_cost_usd": 0.01},
                                       "edited": {"runs": 8, "graded": 8, "passed": 6, "rate": 0.75, "wilson95": [0.41, 0.93], "avg_tokens": 90, "avg_latency_s": 2.2, "avg_cost_usd": 0.01}},
           "delta": {"tokens": -10, "tokens_pct": -10.0, "latency_s": 0.2, "cost_usd": 0.0, "success_pp": -25}}
    imp = {**V2_IMPROVEMENTS, "proposals": [{**V2_IMPROVEMENTS["proposals"][0], "verification": ver}]}
    html, text = dump(render_html(bundle(), imp, lang="en"), [".list-row"])
    assert 'role="img" aria-label="Pass rate: original vs edited: ' in html and "100% (68\u2013100%)" in text and "75% (41\u201393%)" in text
    assert "1 better, 2 tied, 1 worse" in text and 'aria-label="4 tasks: 1 better, 2 tied, 1 worse"' in html
    assert "<polygon" in html and "\u25bc -10%" in text.replace("\u2212", "-")  # triangles for better/worse, a sign glyph on the delta
    assert "Show data table" in text


def test_benchmark_charts_present_only_with_data(dump):
    b = {**bundle(), "bench": BENCH_V2}
    html, text = dump(render_html(b, None, lang="en"), suffix="#bench")
    assert 'aria-labelledby="ch-cls"' in html and "Trigger precision and recall" in text and "too few queries" in text
    assert "Run each task several times" in text  # no repeated runs: friendly note instead of an empty section
    html, _ = dump(render_html({**bundle(), "bench": {"runs": [], "tables": {"impact": [{"metric": "success_rate", "unit": "%", "baseline": 1, "current": 2}]}}}, None, lang="en"), suffix="#bench")
    assert 'class="panel chart"' not in html
