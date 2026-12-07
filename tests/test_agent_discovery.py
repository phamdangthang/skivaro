from argparse import Namespace
from pathlib import Path

import pytest

from agent_eval import cli
from agent_eval.audit import static_audit


def _agent(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"---\nname: {path.stem}\ndescription: Test agent\n---\nDo the task.\n", encoding="utf-8")
    return path


def _args(*paths, skills=False, agents=False):
    return Namespace(paths=list(map(str, paths)), skills=skills, agents=agents, deep=False)


def _paths(result, kind):
    return {Path(item["path"]).resolve() for item in result[kind]}


@pytest.mark.parametrize("runtime", [".omp", ".claude", ".codex", ".agent", ".agents"])
def test_nested_workspace_agent_directories(tmp_path, runtime):
    agent = _agent(tmp_path / "packages" / "project" / runtime / "agents" / "team" / "worker.md")
    assert static_audit.find_workspace_agents(tmp_path) == [agent]


def test_plain_nested_agent_directories_require_frontmatter(tmp_path):
    agents = tmp_path / "packages" / "foo" / "agents"
    agent = _agent(agents / "team" / "reviewer.md")
    (agents / "notes.md").write_text("# Notes\n", encoding="utf-8")
    (agents / "incomplete.md").write_text("---\nname: incomplete\n---\n", encoding="utf-8")
    (agents / "empty.md").write_text("---\nname: empty\ndescription: ''\n---\n", encoding="utf-8")
    runtime_doc = agents / ".agent" / "agents" / "legacy.md"
    runtime_doc.parent.mkdir(parents=True)
    runtime_doc.write_text("# Legacy definition\n", encoding="utf-8")
    _agent(agents / "node_modules" / "ignored.md")
    (agents / "loop").symlink_to(tmp_path, target_is_directory=True)
    (agents / "linked.md").symlink_to(agent)
    assert static_audit.find_workspace_agents(tmp_path) == sorted([agent, runtime_doc])


def test_explicit_agent_file_does_not_require_frontmatter(tmp_path):
    path = tmp_path / "notes.md"
    path.write_text("# Agent instructions\n", encoding="utf-8")
    assert _paths(cli.run_audit(_args(path)), "agents") == {path.resolve()}


def test_explicit_workspace_includes_skills_and_agents(tmp_path, monkeypatch):
    workspace = tmp_path / "workspace"
    skill = workspace / "skills" / "demo"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: demo\ndescription: Test skill\n---\nInstructions.\n", encoding="utf-8")
    agent = _agent(workspace / "nested" / ".claude" / "agents" / "worker.md")
    _agent(workspace / "docs" / "not-an-agent.md")
    monkeypatch.chdir(tmp_path)
    result = cli.run_audit(_args(workspace))
    assert _paths(result, "skills") == {skill.resolve()}
    assert _paths(result, "agents") == {agent.resolve()}


def test_default_roots_include_home_and_workspace_without_duplicates(tmp_path, monkeypatch):
    home = tmp_path / "home"
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(workspace)
    monkeypatch.delenv("OMP_FORK_ROOT", raising=False)
    home_agent = _agent(home / ".omp" / "agent" / "agents" / "home.md")
    root_agent = _agent(workspace / ".omp" / "agents" / "root.md")
    nested_agent = _agent(workspace / "project" / ".codex" / "agents" / "nested.md")
    result = cli.run_audit(_args(agents=True))
    assert _paths(result, "agents") == {home_agent.resolve(), root_agent.resolve(), nested_agent.resolve()}
    assert len(result["agents"]) == 3


def test_workspace_skips_irrelevant_excluded_and_symlinked_directories(tmp_path, monkeypatch):
    workspace = tmp_path / "workspace"
    agent = _agent(workspace / ".omp" / "agents" / "worker.md")
    _agent(workspace / "node_modules" / ".claude" / "agents" / "ignored.md")
    _agent(workspace / ".git" / ".omp" / "agents" / "ignored.md")
    _agent(workspace / ".omp" / "agents" / "node_modules" / "ignored.md")
    _agent(workspace / "notes" / "ignored.md")
    _agent(workspace / ".claude" / "projects" / "session.md")
    outside = tmp_path / "outside"
    _agent(outside / ".claude" / "agents" / "outside.md")
    (workspace / "outside-link").symlink_to(outside, target_is_directory=True)
    (workspace / "loop").symlink_to(workspace, target_is_directory=True)
    monkeypatch.chdir(workspace)
    monkeypatch.setenv("HOME", str(tmp_path / "empty-home"))
    monkeypatch.delenv("OMP_FORK_ROOT", raising=False)
    result = cli.run_audit(_args(agents=True))
    assert _paths(result, "agents") == {agent.resolve()}


def test_explicit_workspace_skill_scan_and_broken_link_scan_handle_symlink_loop(tmp_path):
    skill = tmp_path / "skills" / "demo"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: demo\ndescription: Test skill\n---\nInstructions.\n", encoding="utf-8")
    (tmp_path / "loop").symlink_to(tmp_path, target_is_directory=True)
    result = cli.run_audit(_args(tmp_path))
    assert _paths(result, "skills") == {skill.resolve()}


def test_default_discovery_orders_home_fork_then_nested_workspace(tmp_path, monkeypatch):
    home, workspace, fork = (tmp_path / name for name in ("home", "workspace", "fork"))
    workspace.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("OMP_FORK_ROOT", str(fork))
    monkeypatch.chdir(workspace)
    home_agent = _agent(home / ".claude" / "agents" / "home.md")
    fork_agent = _agent(fork / ".omp" / "agents" / "fork.md")
    workspace_agent = _agent(workspace / "project" / ".omp" / "agents" / "project.md")
    skill_dirs = [home / ".claude" / "skills" / "home",
                  home / ".agent" / "skills" / "agent-home",
                  home / ".agents" / "skills" / "agents-home",
                  fork / ".claude" / "skills" / "fork",
                  workspace / ".agent" / "skills" / "agent-project",
                  workspace / "project" / ".omp" / "skills" / "project"]
    for skill in skill_dirs:
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text(
            f"---\nname: {skill.name}\ndescription: Test skill\n---\nInstructions.\n", encoding="utf-8"
        )
    result = cli.run_audit(_args())
    assert [Path(item["path"]).resolve() for item in result["agents"]] == [
        home_agent.resolve(), fork_agent.resolve(), workspace_agent.resolve()
    ]
    assert [Path(item["path"]).resolve() for item in result["skills"]] == [
        skill.resolve() for skill in skill_dirs
    ]


def test_trash_directories_are_not_live(tmp_path):
    live = tmp_path / "skills" / "live"
    live.mkdir(parents=True)
    (live / "SKILL.md").write_text("---\nname: live\ndescription: d\n---\n", encoding="utf-8")
    dead = tmp_path / "skills" / ".trash" / "abc123" / "artifact-emulator"
    dead.mkdir(parents=True)
    (dead / "SKILL.md").write_text("---\nname: dead\ndescription: d\n---\n", encoding="utf-8")
    _agent(tmp_path / "skills" / ".trash" / "abc123" / "agents" / "ghost.md")
    live_agent = _agent(tmp_path / "agents" / "worker.md")
    _agent(tmp_path / "agents" / ".trash" / "old.md")
    assert static_audit.find_skills(tmp_path) == [live]
    assert static_audit.find_workspace_skills(tmp_path) == [live]
    assert static_audit.find_agent_files(tmp_path / "agents") == [live_agent]
    assert static_audit.find_workspace_agents(tmp_path) == [live_agent]
