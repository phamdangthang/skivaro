import json

import pytest

from agent_eval import config


def _f(i, path="a/SKILL.md:3", **kw):
    return {"id": i, "severity": "low", "evidence": [path], **kw}


def test_load_default_missing_and_validation(tmp_path):
    assert config.load(cwd=tmp_path) == {"ignore": [], "fail_on": None, "objective": None}
    p = tmp_path / "c.json"
    for bad in ('{"nope": 1}', '{"ignore": [{"path": "x"}]}', '{"fail_on": "bad"}', "[]", "{x"):
        p.write_text(bad)
        with pytest.raises(config.ConfigError):
            config.load(str(p))
    p.write_text(json.dumps({"ignore": [{"id": "a-*", "reason": "r"}], "fail_on": "high", "objective": {"primary": "success_rate"}}))
    assert config.load(str(p))["fail_on"] == "high"


def test_ignore_by_id_prefix_and_path_reports_reasons():
    audit = {"findings": [_f("context-a"), _f("context-b", "other/SKILL.md:1"), _f("security-secret")]}
    cfg = {"ignore": [{"id": "context-*", "path": "a/*", "reason": "accepted"}, {"id": "security-secret"}]}
    out = config.apply([audit, None], cfg)
    assert [f["id"] for f in audit["findings"]] == ["context-b"]
    assert {(s["id"], s["reason"], s["count"]) for s in out["suppressed"]} == {("context-*", "accepted", 1), ("security-secret", "no reason given", 1)}


def test_baseline_hides_known_findings_and_marks_new():
    old = {"kind": "audit", "skills": [], "findings": [_f("x"), _f("y")]}
    audit = {"findings": [_f("x"), _f("z")]}
    out = config.apply([audit], {"ignore": []}, config.baseline_keys(old))
    assert [f["id"] for f in audit["findings"]] == ["z"] and audit["findings"][0]["new"] is True and out["baseline_hidden"] == 1
