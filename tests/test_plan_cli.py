import json
import subprocess
import sys
from pathlib import Path

import pytest

from agent_eval import cli


def _skill(tmp_path):
    d = tmp_path / "demo"
    d.mkdir()
    (d / "SKILL.md").write_text("---\nname: demo\ndescription: Use when demoing things.\n---\n# Demo\nDo it.\n", encoding="utf-8")
    return d


def _semantic(tmp_path, **over):
    findings = [
        {"id": "instruction-semantic-conflict", "title": f"Conflict {i}", "status": "confirmed",
         "severity": "medium", "detail": f"Conflicting instructions {i}, quoted from the files.",
         "evidence": [f"skill{i}.md:5", f"agent{i}.md:9"], "verification_status": "verified"}
        for i in range(7)
    ]
    doc = {"kind": "semantic_review", "dry_run": False, "findings": findings, **over}
    p = tmp_path / "sem.json"
    p.write_text(json.dumps(doc))
    return p


@pytest.mark.parametrize("cmd", ["telemetry", "semantic", "ablate-agents", "score",
                                 "behavior", "case-candidates", "langfuse-import"])
def test_new_commands_are_wired(cmd, capsys):
    with pytest.raises(SystemExit) as e:
        cli.main([cmd, "--help"])
    assert e.value.code == 0
    assert cmd in capsys.readouterr().out


def test_score_dispatches_through_main(tmp_path, capsys):
    f = tmp_path / "bad.json"
    f.write_text("not json")
    assert cli.main(["score", str(f)]) == 2


def test_semantic_dry_run_via_main(tmp_path, capsys):
    d = _skill(tmp_path)
    assert cli.main(["semantic", str(d)]) == 0
    assert "DRY RUN" in capsys.readouterr().out


@pytest.mark.parametrize("fmt", ["md", "json", "text"])
def test_semantic_json_findings_in_report_as_suspected(tmp_path, capsys, fmt):
    d = _skill(tmp_path)
    assert cli.main(["report", str(d), "--no-trace", "--format", fmt, "--semantic-json", str(_semantic(tmp_path))]) == 0
    out = capsys.readouterr().out
    for i in range(7):
        assert f"Conflict {i}" in out
        assert f"skill{i}.md:5" in out
        assert f"agent{i}.md:9" in out
    if fmt == "json":
        findings = [x for x in json.loads(out)["audit"]["findings"] if x["id"] == "instruction-semantic-conflict"]
        assert len(findings) == 7
        assert all(f["status"] == "suspected" and f["verification_status"] == "not_tested" for f in findings)


def test_semantic_json_in_html_and_without_audit(tmp_path, capsys):
    out = tmp_path / "r.html"
    assert cli.main(["report", "--no-audit", "--no-trace", "--format", "html", "-o", str(out),
                     "--semantic-json", str(_semantic(tmp_path))]) == 0
    html = out.read_text(encoding="utf-8")
    for i in range(7):
        assert f"Conflict {i}" in html
        assert f"skill{i}.md:5" in html
        assert f"agent{i}.md:9" in html


@pytest.mark.parametrize("doc", [
    "not json", "[]", {"kind": "audit", "findings": []},
    {"kind": "semantic_review", "dry_run": True, "findings": []},
    {"kind": "semantic_review", "dry_run": False, "findings": [{"id": "x"}]},
    {"kind": "semantic_review", "dry_run": False, "findings": [{"id": "instruction-semantic-unclear", "title": "t", "severity": "critical", "detail": "d", "evidence": ["a:1"]}]},
    {"kind": "semantic_review", "dry_run": False, "findings": [{"id": "instruction-semantic-unclear", "title": "t", "severity": "low", "detail": "d", "evidence": []}]},
    {"kind": "semantic_review", "dry_run": False, "findings": [{"id": "instruction-semantic-unclear", "title": "t", "severity": [], "detail": "d", "evidence": ["a:1"]}]},
])
def test_semantic_json_bad_input_fails_loudly(tmp_path, capsys, doc):
    p = tmp_path / "s.json"
    p.write_text(doc if isinstance(doc, str) else json.dumps(doc))
    assert cli.main(["report", str(_skill(tmp_path)), "--no-trace", "--semantic-json", str(p)]) == 2
    assert "--semantic-json" in capsys.readouterr().err


def test_semantic_json_missing_file(tmp_path, capsys):
    assert cli.main(["report", str(_skill(tmp_path)), "--no-trace", "--semantic-json", str(tmp_path / "nope.json")]) == 2
    assert "cannot read" in capsys.readouterr().err


@pytest.mark.parametrize("fmt", ["json", "md", "text", "html"])
def test_behavior_report_preserves_suspected_cited_results(tmp_path, capsys, fmt):
    source = tmp_path / "behavior.json"
    source.write_text(json.dumps({"kind": "behavior_review", "dry_run": False, "status": "complete",
                                  "results": [
                                      {"id": "handoff", "verdict": "violated", "status": "suspected",
                                       "evidence": [{"event_id": "event-1"}, {"event_id": "event-2"}]},
                                      {"id": "safe", "verdict": "not_tested", "status": "not_tested", "evidence": []}
                                  ]}))
    args = ["report", "--no-audit", "--no-trace", "--behavior-json", str(source), "--format", fmt]
    out_file = tmp_path / "out.html"
    if fmt == "html":
        args += ["-o", str(out_file)]
    assert cli.main(args) == 0
    output = out_file.read_text() if fmt == "html" else capsys.readouterr().out
    for text in ("handoff", "suspected", "event-1", "event-2"):
        assert text in output
    if fmt == "json":
        findings = json.loads(output)["audit"]["findings"]
        assert len(findings) == 1
        assert findings[0]["verification_status"] == "not_tested"


@pytest.mark.parametrize("doc", [
    {}, {"kind": "behavior_review", "dry_run": True, "status": "dry_run", "results": []},
    {"kind": "behavior_review", "dry_run": False, "status": "failed", "results": []},
    {"kind": "behavior_review", "dry_run": False, "status": "complete",
     "results": [{"id": "x", "verdict": "violated", "status": "suspected", "evidence": []}]},
    {"kind": "behavior_review", "dry_run": False, "status": "complete",
     "results": [{"id": "x", "verdict": "violated", "status": "suspected",
                  "evidence": [{"event_id": "e1", "quote": "raw trace"}]}]},
])
def test_behavior_report_rejects_bad_input(tmp_path, capsys, doc):
    source = tmp_path / "behavior.json"
    source.write_text(json.dumps(doc))
    assert cli.main(["report", "--no-audit", "--no-trace", "--behavior-json", str(source)]) == 2
    assert "--behavior-json" in capsys.readouterr().err


def test_behavior_partial_review_warns(tmp_path, capsys):
    source = tmp_path / "behavior.json"
    source.write_text(json.dumps({"kind": "behavior_review", "dry_run": False, "status": "partial", "results": []}))
    assert cli.main(["report", "--no-audit", "--no-trace", "--behavior-json", str(source), "--format", "json"]) == 0
    assert "partial" in capsys.readouterr().err


def test_bundled_skill_help_lists_new_commands():
    root = Path(__file__).resolve().parents[1]
    launcher = root / "skills" / "skivaro" / "scripts" / "skivaro.py"
    # The parent rebuilds the bundle after all source changes land.
    r = subprocess.run([sys.executable, str(launcher), "--help"], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0
    for c in ("telemetry", "semantic", "ablate-agents", "score", "behavior", "case-candidates", "langfuse-import"):
        assert c in r.stdout
