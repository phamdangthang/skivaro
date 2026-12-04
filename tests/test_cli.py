import json

from agent_eval import cli


def _skill(tmp_path):
    d = tmp_path / "demo"
    d.mkdir()
    (d / "SKILL.md").write_text("---\nname: demo\ndescription: Use when demoing things.\n---\n# Demo\nDo it.\n", encoding="utf-8")
    return d


def test_report_md_and_json(tmp_path, capsys):
    d = _skill(tmp_path)
    assert cli.main(["report", str(d), "--no-trace", "--format", "md"]) == 0
    out = capsys.readouterr().out
    assert "Evaluation coverage" in out and "Task Effectiveness" in out and "\x1b[" not in out
    assert cli.main(["report", str(d), "--no-trace", "--format", "json"]) == 0
    b = json.loads(capsys.readouterr().out)
    assert b["kind"] == "report" and b["trace"] is None and len(b["audit"]["skills"]) == 1


def test_auto_format_non_tty_is_markdown(tmp_path, capsys):
    d = _skill(tmp_path)
    assert cli.main(["report", str(d), "--no-trace"]) == 0
    out = capsys.readouterr().out
    assert out.lstrip().startswith("## ") and "|---|" in out


def test_report_text_color_always_and_output_file(tmp_path, capsys):
    d = _skill(tmp_path)
    assert cli.main(["report", str(d), "--no-trace", "--format", "text", "--color", "always"]) == 0
    assert "\x1b[" in capsys.readouterr().out
    f = tmp_path / "dash.md"
    assert cli.main(["report", str(d), "--no-trace", "-o", str(f)]) == 0
    assert "Diagnostics" in f.read_text(encoding="utf-8")


def test_compare_shows_delta(tmp_path, capsys):
    def bundle(v):
        return {"kind": "report", "audit": None, "bench": None, "trace": {"kind": "trace", "findings": [], "metrics": [
            {"metric": "total_tokens", "label": "Total tokens", "value": v, "unit": "tokens", "status": "measured",
             "group": "token_cost"}]}}
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    a.write_text(json.dumps(bundle(1000)))
    b.write_text(json.dumps(bundle(800)))
    assert cli.main(["compare", str(a), str(b), "--format", "md"]) == 0
    out = capsys.readouterr().out
    assert "Total tokens" in out and "-200" in out


def test_fail_on_threshold(tmp_path, capsys):
    d = _skill(tmp_path)
    (d / "SKILL.md").write_text("---\nname: wrong-name\ndescription: x\n---\nbody\n", encoding="utf-8")
    assert cli.main(["audit", str(d), "--fail-on", "info"]) == 1
    assert cli.main(["audit", str(d), "--fail-on", "critical"]) == 0


def _bundle_with_tokens(v):
    return {"kind": "report", "audit": None, "bench": None, "trace": {"kind": "trace", "findings": [], "metrics": [
        {"metric": "total_tokens", "label": "Total tokens", "value": v, "unit": "tokens", "status": "measured", "group": "token_cost"}]}}


def test_compare_fail_on_regression_and_tolerance(tmp_path, capsys):
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    a.write_text(json.dumps(_bundle_with_tokens(1000)))
    b.write_text(json.dumps(_bundle_with_tokens(1200)))
    assert cli.main(["compare", str(a), str(b), "--format", "md"]) == 0
    assert cli.main(["compare", str(a), str(b), "--format", "md", "--fail-on-regression"]) == 1
    assert cli.main(["compare", str(a), str(b), "--format", "md", "--fail-on-regression", "--tolerance", "0.5"]) == 0
    assert cli.main(["compare", str(b), str(a), "--format", "md", "--fail-on-regression"]) == 0


def test_config_suppression_baseline_and_fail_on(tmp_path, capsys, monkeypatch):
    d = _skill(tmp_path)
    (d / "SKILL.md").write_text("---\nname: wrong-name\ndescription: x\n---\nbody\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert cli.main(["audit", str(d), "--fail-on", "medium"]) == 1
    cfg = tmp_path / "ac.json"
    cfg.write_text(json.dumps({"ignore": [{"id": "*", "reason": "legacy skill"}], "fail_on": "info"}))
    capsys.readouterr()
    assert cli.main(["audit", str(d), "--config", str(cfg)]) == 0
    assert "suppressed: * (legacy skill)" in capsys.readouterr().out
    # baseline: the same findings are not new
    base = tmp_path / "base.json"
    assert cli.main(["audit", str(d), "--format", "json", "-o", str(base)]) == 0
    assert cli.main(["audit", str(d), "--baseline", str(base), "--fail-on", "info"]) == 0
    (tmp_path / ".skivaro.json").write_text(json.dumps({"fail_on": "info"}))
    assert cli.main(["audit", str(d)]) == 1  # config default picked up from cwd
    (tmp_path / ".skivaro.json").write_text("{bad")
    assert cli.main(["audit", str(d)]) == 2


def test_report_redact_history_and_detail(tmp_path, capsys, monkeypatch):
    d = _skill(tmp_path)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.chdir(tmp_path)
    assert cli.main(["report", str(d), "--no-trace", "--format", "json", "--redact", "--history"]) == 0
    out = capsys.readouterr().out
    assert str(tmp_path) not in out and "project-" in out
    assert (tmp_path / "state" / "skivaro" / "history.jsonl").is_file()
    assert cli.main(["history", "--metric", "findings_total", "--format", "md"]) == 0
    assert "findings_total" in capsys.readouterr().out
    assert cli.main(["report", str(d), "--no-trace", "--detail", "full", "--format", "md"]) == 0
    assert "Compatibility matrix" in capsys.readouterr().out


def test_history_empty_is_reported(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "none"))
    assert cli.main(["history"]) == 2
