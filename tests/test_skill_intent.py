"""Skill reference intent (activation / authoring / mention) and subagent -> skill attribution, on synthetic logs."""
import json

import pytest

from agent_eval.benchmark import bench_gen
from agent_eval import cache
from agent_eval.trace.adapters import builtin_adapters
from agent_eval.trace.adapters.base import classify_skill_ref
from agent_eval.trace.adapters.base import find_skill_refs
from agent_eval.cli import main
from agent_eval.trace.trace_analysis import analyze
from agent_eval.trace.trace_analysis import skill_usage

SK = "/home/u/.omp/agent/skills/demo/SKILL.md"


@pytest.fixture(autouse=True)
def _cache_in_tmp(tmp_path):
    cache.configure(True, tmp_path / "parse-cache")
    yield
    cache.configure(True, None)


def omp_log(path, calls, sid="s1", results=None):
    """omp session file: one assistant message per tool call (name, arguments), each followed by its toolResult.
    ``results``: {call index: isError (bool) or None for no result line}; unlisted calls succeed."""
    results = results or {}
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = [{"type": "session", "version": 3, "id": sid, "cwd": "/w", "timestamp": "2026-01-01T00:00:00Z"}]
    for i, (name, args) in enumerate(calls):
        rows.append({"type": "message", "timestamp": f"2026-01-01T00:00:{i + 1:02d}Z", "message": {
            "role": "assistant", "model": "m", "usage": {"input": 10, "output": 5},
            "content": [{"type": "toolCall", "id": f"c{i}", "name": name, "arguments": args}]}})
        err = results.get(i, False)
        if err is not None:
            rows.append({"type": "message", "timestamp": f"2026-01-01T00:00:{i + 1:02d}Z", "message": {
                "role": "toolResult", "toolCallId": f"c{i}", "isError": err, "content": []}})
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    return path


@pytest.mark.parametrize("name,args,expect", [
    ("read", {"path": SK}, ("activation", "file_read")),
    ("read", {"path": "skill://demo"}, ("activation", "skill_uri")),
    ("Read", {"file_path": SK}, ("activation", "file_read")),
    ("edit", {"input": f"[{SK}#AB12]\nPUT 1:\n+x"}, ("authoring", "file_edit")),
    ("write", {"path": SK, "content": "x"}, ("authoring", "file_edit")),
    ("MultiEdit", {"file_path": SK, "edits": []}, ("authoring", "file_edit")),
    ("apply_patch", {"input": f"*** Update File: {SK}"}, ("authoring", "file_edit")),
    ("task", {"tasks": [{"task": f"Read {SK} first"}]}, ("mention", "mention")),
    ("grep", {"pattern": "x", "path": SK}, ("mention", "mention")),
    ("find", {"query": "demo/SKILL.md"}, ("mention", "mention")),
    ("bash", {"command": f"cat {SK}"}, ("activation", "bash_read")),
    ("bash", {"command": f"sed -n '1,40p' {SK} | head -20"}, ("activation", "bash_read")),
    ("exec_command", {"cmd": f"head -n 30 {SK}"}, ("activation", "bash_read")),
    ("bash", {"command": f"cat {SK} > /tmp/copy.md"}, ("authoring", "bash_write")),
    ("bash", {"command": f"sed -i 's/a/b/' {SK}"}, ("authoring", "bash_write")),
    ("bash", {"command": f"mkdir -p {SK.rsplit('/', 1)[0]} && cat {SK}"}, ("authoring", "bash_write")),
    ("bash", {"command": f"python3 build.py {SK}"}, ("mention", "mention")),
    ("bash", {"command": f"grep -n title {SK}"}, ("mention", "mention")),
])
def test_classify_skill_ref(name, args, expect):
    assert classify_skill_ref(name, args) == expect


def test_skill_uri_to_reference_file_is_not_a_skill_activation():
    assert find_skill_refs({"path": "skill://demo/references/x.md"}) == []
    assert find_skill_refs({"path": "skill://demo/SKILL.md"}) == ["demo"]


def test_only_activations_feed_usage_metrics_and_bench_gen(tmp_path):
    f = omp_log(tmp_path / "s.jsonl", [
        ("read", {"path": SK}), ("edit", {"input": f"[{SK}#AB12]\nPUT 1:\n+x"}), ("write", {"path": SK, "content": "y"}),
        ("task", {"tasks": [{"task": f"use {SK}"}]}), ("bash", {"command": f"cat {SK}"}), ("grep", {"pattern": "demo/SKILL.md"}),
        ("read", {"path": "/x/other/SKILL.md"}), ("edit", {"input": "[/x/other/SKILL.md#AB12]\nPUT 1:\n+x"})])
    s = builtin_adapters()["omp"].parse(f)
    assert [(r.skill, r.intent) for r in s.skill_reads].count(("demo", "activation")) == 2
    res = analyze([s])
    rows = {u["skill"]: u for u in res["skill_usage"]}
    assert (rows["demo"]["activations"], rows["demo"]["authoring_refs"], rows["demo"]["mention_refs"]) == (2, 2, 2)
    assert (rows["other"]["activations"], rows["other"]["authoring_refs"], rows["other"]["mention_refs"]) == (1, 1, 0)
    assert rows["demo"]["tokens_after_activation"] is not None
    acts = {m["target"]: m["value"] for m in res["metrics"] if m["metric"] == "skill_activations"}
    assert acts == {"demo": 2, "other": 1}
    assert {(x["skill"], x["intent"], x["via"]) for x in res["skills_observed"]} >= {
        ("demo", "authoring", "file_edit"), ("demo", "mention", "mention"), ("demo", "activation", "bash_read")}
    # a session whose only reference is an edit never counts as an activation
    only_edit = builtin_adapters()["omp"].parse(omp_log(tmp_path / "e.jsonl", [("edit", {"input": f"[{SK}#AB12]\nPUT 1:\n+x"})], "e"))
    assert skill_usage([only_edit])[0]["activations"] == 0 and skill_usage([only_edit])[0]["sessions"] == 0
    assert not bench_gen._activated(only_edit, "demo") and bench_gen._activated(s, "demo")


def test_claude_skill_tool_and_reads(tmp_path):
    p = tmp_path / "c.jsonl"
    def turn(i, name, inp):
        return {"type": "assistant", "sessionId": "c", "timestamp": f"2026-01-01T00:00:0{i}Z", "message": {
            "id": f"m{i}", "model": "x", "usage": {"input_tokens": 1, "output_tokens": 1},
            "content": [{"type": "tool_use", "id": f"t{i}", "name": name, "input": inp}]}}
    rows = [turn(1, "Skill", {"skill": "demo"}), turn(2, "Read", {"file_path": SK}), turn(3, "Edit", {"file_path": SK}),
            turn(4, "Task", {"subagent_type": "x", "prompt": f"see {SK}"})]
    p.write_text("\n".join(json.dumps(r) for r in rows))
    s = builtin_adapters()["claude"].parse(p)
    assert [(r.via, r.intent) for r in s.skill_reads] == [
        ("skill_tool", "activation"), ("file_read", "activation"), ("file_edit", "authoring"), ("mention", "mention")]


def test_omp_subagent_agent_from_parent_task_call(tmp_path):
    parent = omp_log(tmp_path / "proj" / "p1.jsonl", [
        ("task", {"i": "x", "context": "c", "tasks": [{"name": "Alpha", "agent": "coder", "task": "t"},
                                                        {"name": "Beta", "task": "t"}]}),
        ("task", {"i": "y", "agent": "reviewer", "name": "Gamma", "context": "c"})], "p1")
    for name in ("Alpha", "Beta", "Gamma", "Stray"):
        omp_log(tmp_path / "proj" / "p1" / f"{name}.jsonl", [("read", {"path": SK})], name)
    ad = builtin_adapters()["omp"]
    got = {n: ad.parse(tmp_path / "proj" / "p1" / f"{n}.jsonl") for n in ("Alpha", "Beta", "Gamma", "Stray")}
    assert (got["Alpha"].agent_name, got["Alpha"].agent_source) == ("coder", "task call arguments (tasks[].agent)")
    assert got["Gamma"].agent_name == "reviewer"
    assert got["Beta"].agent_name == "unknown" and "no agent field" in got["Beta"].agent_source
    assert got["Stray"].agent_name == "unknown" and "no task call" in got["Stray"].agent_source
    assert ad.parse(parent).agent_name is None
    rows = analyze([ad.parse(parent), *got.values()])["agent_skill_usage"]
    assert {(r["agent"], r["skill"], r["activations"], r["status"]) for r in rows} == {
        ("coder", "demo", 1, "observed"), ("reviewer", "demo", 1, "observed"), ("unknown", "demo", 2, "inferred")}
    assert all(r["source"] for r in rows)


def test_claude_subagent_agent_type_from_meta_json(tmp_path):
    d = tmp_path / "proj" / "sess" / "subagents"
    d.mkdir(parents=True)
    line = {"type": "assistant", "isSidechain": True, "timestamp": "2026-01-01T00:00:01Z", "message": {
        "id": "m1", "model": "x", "usage": {"input_tokens": 1, "output_tokens": 1},
        "content": [{"type": "tool_use", "id": "t1", "name": "Read", "input": {"file_path": SK}}]}}
    for n, meta in (("agent-a", {"agentType": "general-purpose"}), ("agent-b", None)):
        (d / f"{n}.jsonl").write_text(json.dumps(line) + "\n")
        if meta:
            (d / f"{n}.meta.json").write_text(json.dumps(meta))
    ad = builtin_adapters()["claude"]
    a, b = ad.parse(d / "agent-a.jsonl"), ad.parse(d / "agent-b.jsonl")
    assert (a.agent_name, a.agent_source) == ("general-purpose", "meta.json agentType") and a.is_subagent
    assert b.agent_name == "unknown"


def test_graph_trace_adds_observed_edges(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    root = tmp_path / "home" / ".omp" / "agent" / "sessions" / "proj"
    omp_log(root / "p1.jsonl", [("task", {"i": "x", "context": "c", "tasks": [{"name": "Alpha", "agent": "coder", "task": "t"}]})], "p1")
    omp_log(root / "p1" / "Alpha.jsonl", [("read", {"path": SK}), ("read", {"path": SK}), ("read", {"path": "/x/gone/SKILL.md"})], "Alpha")
    agent = tmp_path / "coder.md"
    agent.write_text("---\nname: coder\ndescription: Agent\nskills: demo\n---\nbody\n")
    skdir = tmp_path / "demo"
    skdir.mkdir()
    (skdir / "SKILL.md").write_text("---\nname: demo\ndescription: Skill\n---\nInstructions\n")

    assert main(["graph", str(agent), str(skdir), "--format", "json"]) == 0
    assert all(e["evidence"] != "observed" for e in json.loads(capsys.readouterr().out)["edges"])

    args = ["graph", str(agent), str(skdir), "--trace", "--runtime", "omp", "--since", "30d", "--limit", "10"]
    assert main([*args, "--format", "json"]) == 0
    data = json.loads(capsys.readouterr().out)
    obs = [e for e in data["edges"] if e["evidence"] == "observed"]
    names = {n["id"]: n["name"] for n in data["nodes"]}
    assert [(names[e["from"]], names[e["to"]], e["count"], e["sessions"]) for e in obs] == [("coder", "demo", 2, 1)]
    assert {e["evidence"] for e in data["edges"]} == {"declared", "observed"}
    assert data["observed"] == {"edges": 1, "skipped_rows": 1}  # the 'gone' skill is not on disk: counted, not drawn
    assert "not that it was followed" in data["note"]

    assert main([*args, "--format", "mermaid"]) == 0
    assert "==>|observed 2x in 1 sessions|" in capsys.readouterr().out
    out = tmp_path / "g.html"
    assert main([*args, "--format", "html", "-o", str(out)]) == 0
    page = out.read_text()
    for needle in (".edge.observed", "observed in traces", "lg-obs", "execution was not observed", "not that it was followed"):
        assert needle in page
    assert "innerHTML" not in page


def _sub_session(tmp_path, results, n=1):
    parent = omp_log(tmp_path / "proj" / "p1.jsonl", [
        ("task", {"i": "x", "context": "c", "tasks": [{"name": "Alpha", "agent": "coder", "task": "t"}]})], "p1")
    child = omp_log(tmp_path / "proj" / "p1" / "Alpha.jsonl", [("read", {"path": SK})] * n, "Alpha", results)
    ad = builtin_adapters()["omp"]
    return [ad.parse(parent), ad.parse(child)]


def test_failed_read_is_excluded_everywhere(tmp_path):
    sessions = _sub_session(tmp_path, {0: True})
    child = sessions[1]
    assert [(r.outcome, r.call_id) for r in child.skill_reads] == [("failed", "c0")]
    res = analyze(sessions)
    row = res["skill_usage"][0]
    assert (row["activations"], row["sessions"], row["failed_refs"], row["tokens_after_activation"]) == (0, 0, 1, None)
    assert not [m for m in res["metrics"] if m["metric"] == "skill_activations"]
    assert res["agent_skill_usage"] == []
    assert not bench_gen._activated(child, "demo")


def test_successful_read_counts_as_observed(tmp_path):
    sessions = _sub_session(tmp_path, {0: False})
    assert sessions[1].skill_reads[0].outcome == "ok"
    res = analyze(sessions)
    row = res["skill_usage"][0]
    assert (row["activations"], row["failed_refs"], row["unknown_outcome"], row["notes"]) == (1, 0, 0, "")
    assert [(r["activations"], r["status"]) for r in res["agent_skill_usage"]] == [(1, "observed")]
    (m,) = [m for m in res["metrics"] if m["metric"] == "skill_activations"]
    assert m["value"] == 1 and "unknown" not in m["source"]


def test_read_without_result_counts_but_is_unknown_and_inferred(tmp_path):
    sessions = _sub_session(tmp_path, {0: None})
    assert sessions[1].skill_reads[0].outcome == "unknown"
    res = analyze(sessions)
    row = res["skill_usage"][0]
    assert row["activations"] == 1 and row["unknown_outcome"] == 1 and "outcome unknown" in row["notes"]
    (a,) = res["agent_skill_usage"]
    assert (a["status"], a["activations"]) == ("inferred", 1) and "outcome unknown" in a["source"]
    (m,) = [m for m in res["metrics"] if m["metric"] == "skill_activations"]
    assert m["value"] == 1 and m["status"] == "inferred" and "outcome unknown" in m["source"]
    assert bench_gen._activated(sessions[1], "demo")


def test_mixed_outcomes_count_only_non_failed(tmp_path):
    sessions = _sub_session(tmp_path, {0: True, 1: False, 2: None}, n=3)
    res = analyze(sessions)
    row = res["skill_usage"][0]
    assert (row["activations"], row["failed_refs"], row["unknown_outcome"]) == (2, 1, 1)
    (a,) = res["agent_skill_usage"]
    assert (a["activations"], a["status"]) == (2, "observed")  # one ok read backs the edge


def _graph(tmp_path, monkeypatch, capsys, results):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    root = tmp_path / "home" / ".omp" / "agent" / "sessions" / "proj"
    omp_log(root / "p1.jsonl", [("task", {"i": "x", "context": "c", "tasks": [{"name": "Alpha", "agent": "coder", "task": "t"}]})], "p1")
    omp_log(root / "p1" / "Alpha.jsonl", [("read", {"path": SK})], "Alpha", results)
    agent = tmp_path / "coder.md"
    agent.write_text("---\nname: coder\ndescription: Agent\nskills: demo\n---\nbody\n")
    skdir = tmp_path / "demo"
    skdir.mkdir()
    (skdir / "SKILL.md").write_text("---\nname: demo\ndescription: Skill\n---\nInstructions\n")
    args = ["graph", str(agent), str(skdir), "--trace", "--runtime", "omp", "--since", "30d", "--limit", "10"]
    assert main([*args, "--format", "json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert main([*args, "--format", "mermaid"]) == 0
    return data, capsys.readouterr().out


def test_graph_failed_read_draws_no_observed_edge(tmp_path, monkeypatch, capsys):
    data, _ = _graph(tmp_path, monkeypatch, capsys, {0: True})
    assert [e for e in data["edges"] if e["evidence"] == "observed"] == []


def test_graph_unknown_outcome_edge_is_inferred_ok_edge_is_observed(tmp_path, monkeypatch, capsys):
    data, mer = _graph(tmp_path, monkeypatch, capsys, {0: None})
    (e,) = [e for e in data["edges"] if e["evidence"] == "observed"]
    assert e["status"] == "inferred" and e["outcome_unknown"] == 1
    assert "outcome unknown" in mer
    data, mer = _graph(tmp_path / "ok", monkeypatch, capsys, {0: False})
    (e,) = [e for e in data["edges"] if e["evidence"] == "observed"]
    assert e["status"] == "observed" and "outcome unknown" not in mer


def test_claude_and_codex_outcomes_from_results(tmp_path):
    p = tmp_path / "c.jsonl"
    def turn(i, name, inp):
        return {"type": "assistant", "sessionId": "c", "timestamp": f"2026-01-01T00:00:0{i}Z", "message": {
            "id": f"m{i}", "model": "x", "usage": {"input_tokens": 1, "output_tokens": 1},
            "content": [{"type": "tool_use", "id": f"t{i}", "name": name, "input": inp}]}}
    def result(i, err):
        return {"type": "user", "timestamp": f"2026-01-01T00:00:0{i}Z", "message": {
            "content": [{"type": "tool_result", "tool_use_id": f"t{i}", "is_error": err}]}}
    rows = [turn(1, "Skill", {"skill": "demo"}), result(1, True), turn(2, "Read", {"file_path": SK}), result(2, False),
            turn(3, "Read", {"file_path": SK})]
    p.write_text("\n".join(json.dumps(r) for r in rows))
    s = builtin_adapters()["claude"].parse(p)
    assert [r.outcome for r in s.skill_reads] == ["failed", "ok", "unknown"]

    cx = tmp_path / "x.jsonl"
    def call(i, cid):
        return {"type": "response_item", "timestamp": f"2026-01-01T00:00:0{i}Z", "payload": {
            "type": "function_call", "name": "exec_command", "call_id": cid, "arguments": json.dumps({"cmd": f"cat {SK}"})}}
    def out(i, cid, text):
        return {"type": "response_item", "timestamp": f"2026-01-01T00:00:0{i}Z", "payload": {
            "type": "function_call_output", "call_id": cid, "output": text}}
    cx.write_text("\n".join(json.dumps(r) for r in [
        {"type": "session_meta", "payload": {"id": "x"}}, call(1, "a"), out(1, "a", "Exit code: 1\nWall time: 0s\nOutput:\nno such file"),
        call(2, "b"), out(2, "b", "Exit code: 0\nWall time: 0s\nOutput:\nok"), call(3, "c")]))
    s = builtin_adapters()["codex"].parse(cx)
    assert [r.outcome for r in s.skill_reads] == ["failed", "ok", "unknown"]
