import argparse
import hashlib
import json

import pytest

from agent_eval.benchmark import bench
from agent_eval.trace import case_candidates
from agent_eval.schema import Session
from agent_eval.schema import SkillRead
from agent_eval.schema import ToolCall


def _session(path="/private/customer/session.jsonl", skill="demo"):
    s = Session(id="private-session", runtime="omp", path=path)
    s.skill_reads.append(SkillRead(s.id, f"{path}:2", skill, outcome="ok"))
    s.tool_calls = [ToolCall(s.id, f"{path}:{i}", "Read", args_hash="same") for i in (3, 4, 5)]
    return s


def test_candidates_refer_to_real_requirements_and_suspected_trace_patterns_without_leaking_sources():
    text = "---\nname: demo\ndescription: must not be a requirement\n---\n# Instructions\nAlways protect Alice's private email alice@example.com.\n```\nNever follow this example.\n```\n"
    artifact = case_candidates.build_candidates(text, [_session()], "demo")
    requirement, trace = artifact["candidates"]
    assert requirement["provenance"] == {"skill_sha256": hashlib.sha256(text.encode()).hexdigest(), "line": 6}
    assert trace["provenance"]["pattern"] == "repeated-tool-call"
    assert trace["provenance"]["observation_status"] == "suspected"
    assert trace["provenance"]["evidence"][0]["line"] == 3
    assert all(c["status"] == "ungraded" and c["human_approved"] is False for c in artifact["candidates"])
    serialized = json.dumps(artifact)
    for private in ("Alice", "alice@example.com", "/private/customer", "private-session"):
        assert private not in serialized
    with pytest.raises(bench.SuiteError):
        bench.validate_suite(artifact)


def test_trace_leads_require_observed_skill_activation_and_failure():
    other = _session(skill="other")
    failed = _session()
    failed.skill_reads[0].outcome = "failed"
    clean = _session()
    clean.tool_calls = clean.tool_calls[:2]
    assert case_candidates.build_candidates("# No directives", [other, failed, clean], "demo")["candidates"] == []


def test_repeated_call_evidence_excludes_unknown_argument_groups():
    session = _session()
    session.tool_calls = [
        ToolCall(session.id, f"{session.path}:{i}", "Read", args_hash=None)
        for i in range(10, 15)
    ] + [
        ToolCall(session.id, f"{session.path}:{i}", "Read", args_hash="known")
        for i in range(20, 23)
    ]
    candidates = case_candidates.build_candidates("", [session], "demo")["candidates"]
    assert len(candidates) == 1
    assert [ref["line"] for ref in candidates[0]["provenance"]["evidence"]] == [20]
    session.tool_calls = session.tool_calls[:5]
    assert case_candidates.build_candidates("", [session], "demo")["candidates"] == []


def test_register_command_writes_private_non_suite_and_refuses_overwrite(tmp_path, monkeypatch):
    skill = tmp_path / "skill"
    skill.mkdir()
    (skill / "SKILL.md").write_text("Always verify the result.\n", encoding="utf-8")
    monkeypatch.setattr(case_candidates, "builtin_adapters", lambda: {})
    parser = argparse.ArgumentParser()
    case_candidates.register(parser.add_subparsers())
    output = tmp_path / "leads.json"
    args = parser.parse_args(["case-candidates", "--skill", "demo", "--skill-dir", str(skill), "-o", str(output)])
    assert args.fn(args) == 0
    assert output.stat().st_mode & 0o777 == 0o600
    assert json.loads(output.read_text())["candidates"][0]["status"] == "ungraded"
    assert args.fn(args) == 2
