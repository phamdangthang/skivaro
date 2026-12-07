from pathlib import Path

from agent_eval.audit.architecture import analyze_agents
from agent_eval.audit.static_audit import audit_paths
from agent_eval.audit.static_audit import parse_frontmatter


def agent(tmp_path, name, fm_extra="", body="Do the work.", desc="Handles things.", root="agents"):
    p = tmp_path / root / f"{name}.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(f"---\nname: {name}\ndescription: {desc}\n{fm_extra}---\n{body}\n")
    return p


def run(paths, skills=()):
    infos, texts = [], {}
    for p in paths:
        fm, body, _ = parse_frontmatter(p.read_text())
        infos.append({"path": str(p), "name": fm.get("name")})
        texts[str(p)] = (fm, body)
    return analyze_agents(infos, texts, list(skills))


def ids(res):
    return {f.id for f in res[0]}


def test_overlap_by_description_and_negative(tmp_path):
    d = "Reviews pull requests for security bugs and style problems"
    a, b = agent(tmp_path, "a", desc=d), agent(tmp_path, "b", desc=d + " quickly")
    got = [f for f in run([a, b])[0] if f.id == "arch-responsibility-overlap"]
    assert got and got[0].severity == "medium" and got[0].status == "suspected" and len(got[0].evidence) == 2
    assert "arch-responsibility-overlap" not in ids(run([a, agent(tmp_path, "c", desc="Plans database migrations")]))


def test_missing_skill_reference_confirmed_only_with_scanned_skills(tmp_path):
    a = agent(tmp_path, "a", body="Use skill://ghost and skills/real.")
    scanned = run([a], [{"name": "real", "path": str(tmp_path / "nope")}])
    f = [x for x in scanned[0] if x.id == "arch-missing-skill-ref"]
    assert len(f) == 1 and "ghost" in f[0].title and f[0].status == "confirmed"
    assert ["a", "real", "uses_skill"] in scanned[1]["edges"]
    unscanned = [x for x in run([a])[0] if x.id == "arch-missing-skill-ref"]
    assert {x.status for x in unscanned} == {"suspected"}


def test_delegation_contract_failure_and_state(tmp_path):
    bare = agent(tmp_path, "boss", body="Delegate to a subagent. Spawn another subagent. Then hand off.")
    got = ids(run([bare]))
    assert {"arch-no-handoff-contract", "arch-no-failure-propagation", "arch-no-state"} <= got
    ok = agent(tmp_path, "boss2", body="Delegate to a subagent; it must return a report. If it fails or is blocked, "
                                       "stop. Spawn a second subagent. Save artifacts in a state file; hand off.")
    assert not ids(run([ok])) & {"arch-no-handoff-contract", "arch-no-failure-propagation", "arch-no-state"}
    assert "arch-no-handoff-contract" not in ids(run([agent(tmp_path, "solo", body="Just write code.")]))


def test_delegates_to_edge(tmp_path):
    a = agent(tmp_path, "lead", body="Delegate to worker and return a report; handle errors.")
    w = agent(tmp_path, "worker")
    assert ["lead", "worker", "delegates_to"] in run([a, w])[1]["edges"]


def test_tool_mismatch(tmp_path):
    a = agent(tmp_path, "impl", "tools: Read, Grep\n", "Implement the feature and edit files.")
    assert "arch-tool-mismatch" in ids(run([a]))
    ok = agent(tmp_path, "impl2", "tools: Read, Edit\n", "Implement the feature and edit files.")
    assert "arch-tool-mismatch" not in ids(run([ok]))
    ro = agent(tmp_path, "code-reviewer", "tools: Read, Bash\n", "Review the diff.")
    assert "arch-tool-mismatch" in ids(run([ro]))
    assert "arch-tool-mismatch" not in ids(run([agent(tmp_path, "code-reviewer2", "tools: Read, Grep\n", "Review the diff.")]))


def test_single_responsibility(tmp_path):
    many = agent(tmp_path, "all", desc="Plans, designs, implements, tests and deploys features")
    f = [x for x in run([many])[0] if x.id == "arch-single-responsibility"]
    assert f and f[0].severity == "info"
    assert "arch-single-responsibility" not in ids(run([agent(tmp_path, "one", desc="Reviews code and explains findings")]))


def test_unknown_keys_are_runtime_aware(tmp_path):
    cl = agent(tmp_path, "c", "spawns: x\nthinking-level: high\n", root=".claude/agents")
    om = agent(tmp_path, "o", "spawns: x\nthinking-level: high\ncolor: red\n", root=".omp/agent/agents")
    anywhere = agent(tmp_path, "z", "bogus: 1\n")
    c = [f for f in run([cl])[0] if f.id == "agent-unknown-key"]
    assert c and "spawns" in c[0].title and "color" not in c[0].title and c[0].severity == "info"
    o = [f for f in run([om])[0] if f.id == "agent-unknown-key"]
    assert o and "color" in o[0].title and "spawns" not in o[0].title
    assert "agent-unknown-key" not in ids(run([anywhere]))


def test_audit_paths_wires_architecture_and_graph(tmp_path):
    a = agent(tmp_path, "lead", body="Delegate to a subagent.\n" * 3)
    res = audit_paths([], [a])
    assert any(f["id"] == "arch-no-handoff-contract" for f in res["findings"])
    assert res["graph"] == {"edges": []} and "lead" in res["compatibility"]
    assert not any(k.startswith("_") for k in res["agents"][0])


def test_writing_prose_is_not_a_file_edit(tmp_path):
    a = agent(tmp_path, "scribe", fm_extra="tools: Read, Grep\n", body="Write release notes from the changelog.")
    assert "arch-tool-mismatch" not in ids(run([a]))
    b = agent(tmp_path, "fixer", fm_extra="tools: Read, Grep\n", body="Edit the failing test file.")
    assert "arch-tool-mismatch" in ids(run([b]))
