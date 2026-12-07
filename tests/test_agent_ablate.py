import argparse
import json
import sys

import pytest

from agent_eval.benchmark import agent_ablate as aa
from agent_eval.benchmark import bench

FAKE_AGENT = """
import json, os, sys
from pathlib import Path
words = ["SKILLED"]
d = Path(os.environ.get("SKIVARO_SKILL_DIR", "")) / "agents"
for p in sorted(d.glob("*.md")) if d.is_dir() else []:
    words += [ln.split(":", 1)[1].strip() for ln in p.read_text().splitlines() if ln.startswith("MARKER:")]
print(json.dumps({"type": "text", "text": " ".join(words)}))
print(json.dumps({"type": "usage", "input": 10, "output": 5, "cache": 0, "cost_usd": 0.001, "model": "m"}))
"""
ALPHA = "---\nname: planner\ndescription: plans\n---\nMARKER: ALPHA\nplan things\n"
BETA = "---\nname: helper\ndescription: helps\n---\nMARKER: BETA\nhelp\n"


@pytest.fixture
def skill(tmp_path):
    d = tmp_path / "sk"
    (d / "agents").mkdir(parents=True)
    (d / "SKILL.md").write_text("---\nname: sk\ndescription: x\n---\n# T\n")
    (d / "agents" / "planner.md").write_text(ALPHA)
    (d / "agents" / "helper.md").write_text(BETA)
    return d


@pytest.fixture
def suite(tmp_path, skill):
    f = tmp_path / "fake.py"
    f.write_text(FAKE_AGENT)
    cases = [{"id": f"c{i}", "prompt": "go", "assertions": [{"type": "contains", "value": "ALPHA"}]} for i in range(3)]
    cases.append({"id": "held", "prompt": "go", "split": "holdout", "assertions": [{"type": "contains", "value": "ALPHA"}]})
    raw = {"name": "agents", "skill": str(skill), "repeat": 2,
           "runtimes": [{"runtime": "command", "models": ["m"], "command": [sys.executable, str(f), "{prompt}"]}], "cases": cases}
    s = bench.validate_suite(raw, tmp_path)
    for c in s["cases"]:
        c["split"] = "holdout" if c["id"] == "held" else "dev"
    return s


def test_discovery_uses_frontmatter_name(skill):
    got = aa.agents(skill)
    assert [(a["index"], a["name"], a["file"]) for a in got] == [(1, "helper", "agents/helper.md"), (2, "planner", "agents/planner.md")]
    assert aa.agents(skill / "nope") == []
    with pytest.raises(bench.SuiteError):
        aa._pick(skill, ["ghost"])


def test_variants_change_only_the_target_file(skill, tmp_path):
    rm = aa.make_variant(skill, "agents/planner.md", "remove", tmp_path / "a" / "sk")
    assert not (rm / "agents" / "planner.md").exists() and (rm / "agents" / "helper.md").read_text() == BETA
    st = aa.make_variant(skill, "agents/planner.md", "replace", tmp_path / "b" / "sk")
    t = (st / "agents" / "planner.md").read_text()
    assert t.startswith("---\nname: planner\ndescription: plans\n---\n") and "ALPHA" not in t and "general-purpose" in t
    assert (skill / "agents" / "planner.md").read_text() == ALPHA  # source untouched
    only = aa.make_variant(skill, "agents/helper.md", "remove", tmp_path / "c" / "sk")
    (only / "agents" / "planner.md").unlink()
    assert not (only / "agents").exists() or not any((only / "agents").iterdir())
    with pytest.raises(bench.SuiteError):
        aa.make_variant(skill, "agents/ghost.md", "remove", tmp_path / "d")
    with pytest.raises(bench.SuiteError):
        aa.make_variant(skill, "SKILL.md", "remove", tmp_path / "e")
    with pytest.raises(bench.SuiteError):
        aa.make_variant(skill, "agents/helper.md", "bogus", tmp_path / "f")


def test_end_to_end_with_matched_settings_and_no_holdout(suite, tmp_path):
    res = aa.run_agent_ablation(suite, modes=["remove", "replace"], max_parallel=2, home=tmp_path / "nohome")
    by = {(a["name"], a["mode"]): a for a in res["agents"]}
    assert set(by) == {(n, m) for n in ("planner", "helper") for m in ("remove", "replace")}
    for m in ("remove", "replace"):
        p = by[("planner", m)]
        assert p["status"] == "inconclusive" and p["losses"] == 3 and p["cells"] == 3
        h = by[("helper", m)]  # BETA is asserted by no case: ties only, 3 cells cannot rule out a loss
        assert h["status"] == "likely_removable" and h["wins"] == h["losses"] == 0 and h["upper_loss_share_pct"] > 10
        assert h["arms"]["full"]["valid"] == h["arms"]["ablated"]["valid"] == 6  # repeat 2 x 3 dev cases, holdout excluded
    st = res["settings"]
    assert st["cases"] == ["c0", "c1", "c2"] and st["repeat"] == 2 and st["split"] == "dev"
    ids = {f["id"] for f in res["findings"]}
    assert ids == {"agent-removable"}
    assert any("repeat" in n or "small sample" in n for n in by[("helper", "remove")]["notes"])
    assert res["kind"] == "agent_ablation" and res["limitations"]
    assert "limitations:" in aa.text_summary(res)


def test_global_skill_conflict_blocks_real_run(suite, tmp_path, skill):
    home = tmp_path / "home"
    (home / ".claude" / "skills" / "sk").mkdir(parents=True)
    (home / ".claude" / "skills" / "sk" / "SKILL.md").write_text("---\nname: sk\n---\n")
    suite["runtimes"][0]["runtime"] = "claude"
    with pytest.raises(bench.SuiteError):
        aa.run_agent_ablation(suite, home=home, run=lambda s, *a, **k: bench.run_suite(s, *a, **k))


def test_classify_boundaries_and_constraints():
    p = {"cells": 35, "wins": 0, "losses": 0, "ties": 35, "effect_pp": 0.0, "p_value": 1.0}
    assert aa.classify(p) == "removable"
    assert aa.classify({**p, "cells": 34}) == "likely_removable"
    assert aa.classify({**p, "cells": 2}) == "inconclusive"
    assert aa.classify({**p, "cells": 0, "effect_pp": None}) == "inconclusive"
    assert aa.classify({**p, "losses": 1, "p_value": 1.0}) == "inconclusive"
    assert aa.classify(p, violated=["avg_cost_usd"]) == "inconclusive"
    assert aa.classify({**p, "cells": 1, "losses": 1, "effect_pp": -100}) == "inconclusive"
    assert aa.classify({**p, "cells": 3, "losses": 3, "effect_pp": -100, "p_value": 0.25}) == "inconclusive"
    assert aa.classify({**p, "cells": 6, "losses": 6, "effect_pp": -100, "p_value": 0.0312}) == "needed"
    assert aa.classify({**p, "cells": 10, "wins": 6, "ties": 4, "effect_pp": 30.0, "p_value": 0.03}) == "removal_improves"
    rows = aa.check_constraints([{"metric": "avg_cost_usd", "max": 0.01}, {"metric": "regression_count", "max": 0},
                                 {"metric": "avg_tokens", "max": 5}], {"cost": 0.02, "tokens": None}, 1)
    assert [r["ok"] for r in rows] == [False, False, None]


def test_constraint_violation_without_agent_is_reported(suite, tmp_path):
    suite["constraints"] = [{"metric": "success_rate", "min": 100}]
    h, = aa.run_agent_ablation(suite, ["helper"], home=tmp_path / "nohome")["agents"]
    assert h["status"] == "likely_removable" and h["constraints"]["ablated"][0]["ok"] is True
    p, = aa.run_agent_ablation(suite, ["planner"], home=tmp_path / "nohome")["agents"]
    assert p["status"] == "inconclusive" and p["constraints"]["full"][0]["ok"] is True and p["constraints"]["ablated"][0]["ok"] is False
    assert any("constraint success_rate" in r for r in p["reasons"])


@pytest.mark.parametrize("conflicts,findings", [
    ([{"skill": "sk", "path": "/home/user/.claude/skills/sk"}], []),
    ([], [{"id": "impact-contaminated"}]),
])
def test_contaminated_comparison_never_verifies(suite, conflicts, findings):
    def run(*args, **kwargs):
        runs = []
        for i in range(35):
            for variant in ("current", "candidate"):
                r = bench._blank({"case": str(i), "runtime": "command", "model": "m", "rep": 0, "variant": variant})
                r.update(status="ok", passed=True)
                runs.append(r)
        return {"runs": runs, "suite": {"global_skill_conflicts": conflicts}, "findings": findings}

    result = aa.run_agent_ablation(suite, ["helper"], allow_global_skill=True, run=run)
    row, = result["agents"]
    assert result["contaminated"] and row["contaminated"]
    assert row["global_skill_conflicts"] == conflicts
    assert row["contamination_findings"] == findings
    assert row["status"] == "inconclusive" and not result["tables"]["agent_ablation"][0]["verified"]
    assert not result["findings"]
    assert "contamination invalidates" in aa.text_summary(result)


def test_project_target_isolated_arms_without_skill(tmp_path):
    target = tmp_path / "external.md"
    target.write_text(ALPHA)
    script = tmp_path / "fake.py"
    script.write_text(
        "import json\nfrom pathlib import Path\n"
        "p=Path('.custom/agents/planner.md')\n"
        "print(json.dumps({'type':'text','text':p.read_text() if p.exists() else 'missing'}))\n"
    )
    suite = bench.validate_suite({
        "name": "project", "repeat": 1, "budget": {"max_runs": 4},
        "runtimes": [{"runtime": "command", "models": ["m"], "command": [sys.executable, str(script)]}],
        "cases": [{"id": str(i), "prompt": "go", "files": {"keep.txt": "keep"},
                   "assertions": [{"type": "contains", "value": "ALPHA"}]} for i in range(2)],
    }, tmp_path)
    result = aa.run_agent_ablation(suite, modes=["remove", "replace"], target=target,
                                   install_path=".custom/agents/planner.md", home=tmp_path / "home")
    for row in result["agents"]:
        assert row["cells"] == row["losses"] == 2
        assert row["status"] == "inconclusive"
        assert row["arms"]["full"]["valid"] == row["arms"]["ablated"]["valid"] == 2
        assert "_text" not in row and "unverified" in " ".join(row["notes"])
    assert target.read_text() == ALPHA and suite["cases"][0]["files"] == {"keep.txt": "keep"}


def test_project_target_validation_and_dry_run(suite, tmp_path, monkeypatch, capsys):
    target = tmp_path / "agent.md"
    target.write_text(ALPHA)
    for path in ("../escape.md", "/tmp/escape.md", ".claude/skills/x/a.md"):
        with pytest.raises(bench.SuiteError):
            aa.project_target(target, path, suite)
    suite["cases"][0]["files"][".custom/agents/a.md"] = "existing"
    with pytest.raises(bench.SuiteError):
        aa.project_target(target, ".custom/agents/a.md", suite)
    with pytest.raises(bench.SuiteError):
        aa._project_budget({"max_runs": 1})
    with pytest.raises(bench.SuiteError):
        aa._project_budget({"max_total_usd": 1, "max_usd_per_run": 1})
    monkeypatch.setattr(bench.subprocess, "run", lambda *a, **k: pytest.fail("subprocess called"))
    monkeypatch.setattr(bench, "load_suite", lambda path: suite)
    ap = argparse.ArgumentParser()
    aa.register(ap.add_subparsers())
    args = ap.parse_args(["ablate-agents", "suite.json", "--target", str(target),
                          "--install-path", ".custom/agents/planner.md"])
    assert args.fn(args) == 0
    out = capsys.readouterr().out
    assert "DRY RUN" in out and ".custom/agents/planner.md" in out and "split equally" in out
    args = ap.parse_args(["ablate-agents", "suite.json", "--target", str(target)])
    assert args.fn(args) == 2


def test_cli_dry_run_never_executes(suite, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(bench.subprocess, "run", lambda *a, **k: pytest.fail("subprocess called"))
    monkeypatch.setattr(bench, "load_suite", lambda path: suite)
    ap = argparse.ArgumentParser()
    aa.register(ap.add_subparsers())
    args = ap.parse_args(["ablate-agents", "s.json", "--mode", "remove", "--mode", "replace"])
    assert args.fn(args) == 0
    out = capsys.readouterr().out
    assert "DRY RUN" in out and "AGENT ABLATION TOTAL: 4 arm(s) x 12 runs = 48 runs" in out and "max cost bound" in out
    args = ap.parse_args(["ablate-agents", "s.json", "--agent", "ghost"])
    assert args.fn(args) == 2
    args = ap.parse_args(["ablate-agents", "s.json", "--split", "holdout", "--agent", "planner"])
    assert args.fn(args) == 0 and "'holdout' split" in capsys.readouterr().out
