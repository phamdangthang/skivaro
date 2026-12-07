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
    assert p["judge"] == {"model": "m", "same_family": True, "canary": {"passed": 8, "total": 8, "lower": 0.676}}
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
