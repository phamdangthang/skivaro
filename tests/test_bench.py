import copy
import json
import subprocess
import sys
from pathlib import Path

import pytest

from agent_eval.benchmark import bench

FAKE = str(Path(__file__).parents[1] / "examples" / "bench" / "fake_agent.py")


def lines(*objs):
    return "\n".join(json.dumps(o) for o in objs)


def mkskill(d: Path, answer: str) -> str:
    d.mkdir(parents=True, exist_ok=True)
    (d / "SKILL.md").write_text(f"---\nname: {d.name}\ndescription: x\n---\nANSWER: {answer}\n")
    return str(d)


@pytest.fixture
def suite(tmp_path):
    raw = {"name": "t", "skill": mkskill(tmp_path / "sk", "uplift"),
           "runtimes": [{"runtime": "command", "models": ["m1"], "command": [sys.executable, FAKE, "{prompt}"]}],
           "repeat": 1,
           "budget": {"max_usd_per_run": 0.5},
           "cases": [
               {"id": "up", "prompt": "use-skill please", "expect_trigger": True, "assertions": [{"type": "contains", "value": "uplift"}]},
               {"id": "up2", "prompt": "another", "assertions": [{"type": "contains", "value": "uplift"}]},
               {"id": "reg", "prompt": "plain task", "expect_trigger": False, "assertions": [{"type": "contains", "value": "plain"}]},
               {"id": "miss", "prompt": "no activation here", "expect_trigger": True, "assertions": []},
               {"id": "file", "prompt": "write-file", "assertions": [{"type": "file_exists", "value": "out.txt"}, {"type": "tool_called", "value": "write"}, {"type": "max_tokens", "value": 1000}]}]}
    return bench.validate_suite(raw, tmp_path)


def test_validation_errors(tmp_path):
    good = {"name": "n", "runtimes": [{"runtime": "command", "command": ["x"]}], "cases": [{"id": "a", "prompt": "p"}]}
    assert bench.validate_suite(good)["variants"] == ["baseline"]
    bad = [
        ({**good, "bogus": 1}, "unknown suite key"),
        ({**good, "runtimes": [{"runtime": "nope"}]}, "runtime must be one of"),
        ({**good, "runtimes": [{"runtime": "command"}]}, "command must be"),
        ({**good, "variants": ["current"]}, "needs suite.skill"),
        ({**good, "skill": str(tmp_path)}, "no SKILL.md"),
        ({**good, "repeat": 0}, "positive"),
        ({**good, "cases": [{"id": "a", "prompt": "p"}, {"id": "a", "prompt": "q"}]}, "duplicate"),
        ({**good, "cases": [{"id": "a", "prompt": "p", "files": {"../x": "y"}}]}, "relative"),
        ({**good, "cases": [{"id": "a", "prompt": "p", "assertions": [{"type": "contains"}]}]}, "needs a value"),
        ({**good, "cases": [{"id": "a", "prompt": "p", "assertions": [{"type": "regex", "value": "("}]}]}, "invalid regex"),
        ({**good, "cases": [{"id": "a", "prompt": "p", "assertions": [{"type": "command", "value": "true"}]}]}, "allow_commands"),
        ({**good, "cases": [{"id": "a", "prompt": "p", "expect_trigger": "yes"}]}, "expect_trigger"),
    ]
    for spec, msg in bad:
        with pytest.raises(bench.SuiteError, match=msg):
            bench.validate_suite(copy.deepcopy(spec))


def test_dry_run_makes_no_subprocess_calls(suite, tmp_path, monkeypatch, capsys):
    def boom(*a, **k):
        raise AssertionError("subprocess called")
    monkeypatch.setattr(bench.subprocess, "run", boom)
    p = tmp_path / "s.json"
    p.write_text(json.dumps({**suite, "cases": suite["cases"]}))
    import argparse
    ap = argparse.ArgumentParser()
    bench.register(ap.add_subparsers())
    args = ap.parse_args(["bench", str(p)])
    assert args.fn(args) == 0
    out = capsys.readouterr().out
    assert "DRY RUN" in out and "total runs: 10" in out and "max cost bound: $5.00" in out


def test_end_to_end_fake_runtime(suite):
    res = bench.run_suite(suite, max_parallel=2)
    assert res["kind"] == "bench" and len(res["runs"]) == 10
    t = res["tables"]
    imp = {r["metric"]: r for r in t["impact"]}
    assert (imp["success_rate"]["baseline"], imp["success_rate"]["current"]) == (50.0, 75.0)
    assert imp["quality_uplift_pp"]["current"] == 25.0
    cases = {r["case"]: r for r in t["cases"]}
    assert cases["up"]["change"] == "improved"
    assert cases["reg"]["change"] == "regressed"
    assert cases["file"]["current"] == 1.0
    assert t["trigger"]["precision"] == 1.0 and t["trigger"]["recall"] == 0.5 and t["trigger"]["missed_triggers"] == 1
    ids = {f["id"] for f in res["findings"]}
    assert {"impact-regression", "trigger-missed"} <= ids and "trigger-false" not in ids
    assert all(f["evidence"] and f["evidence_type"] == "benchmark" for f in res["findings"])
    assert imp["avg_tokens"]["current"] > imp["avg_tokens"]["baseline"]
    assert imp["token_overhead"]["current"] == imp["avg_tokens"]["current"] - imp["avg_tokens"]["baseline"]
    blob = json.dumps(res)
    assert "use-skill please" not in blob and "SKILLED" not in blob  # no prompt/response text
    mt = {(m["metric"], m["target"]): m for m in res["metrics"]}
    assert mt[("regression_count", "current")]["value"] == 1
    assert "small sample" in mt[("net_value", "current")]["value"]


def test_capture_keeps_answer_text_in_memory_only_and_stop_skips_jobs(suite):
    cap = {}
    res = bench.run_suite(suite, variants=["current"], max_parallel=1, capture=cap)
    assert cap and all(k[1] == "current" for k in cap) and any("SKILLED" in t for t in cap.values())
    assert "SKILLED" not in json.dumps(res)  # results never carry answer text
    stopped = bench.run_suite(suite, variants=["current"], max_parallel=1, stop=lambda: True)
    assert {r["status"] for r in stopped["runs"]} == {"skipped_budget"}


def test_budget_max_runs_and_cost_cap(suite):
    suite["budget"]["max_runs"] = 3
    res = bench.run_suite(suite, max_parallel=1)
    st = [r["status"] for r in res["runs"]]
    assert st.count("skipped_budget") == 7 and st.count("ok") == 3
    # each launch reserves max_usd_per_run: 0.001 spent + 0.002 reserved fits 0.0045; after the 0.002 current run it does not
    suite["budget"] = {"max_usd_per_run": 0.002, "max_total_usd": 0.0045}
    st = [r["status"] for r in bench.run_suite(suite, max_parallel=1)["runs"]]
    assert st.count("ok") == 2 and st.count("skipped_budget") == 8


def test_budget_reserves_per_run_under_concurrency_and_charges_unknown_cost(suite):
    # runtime reports no cost: each run is charged its full reservation, and parallel jobs cannot all start at spent=0
    suite["runtimes"][0]["command"] = [sys.executable, "-c", "import time; time.sleep(0.2); print('ok')"]
    suite["budget"] = {"max_usd_per_run": 1.0, "max_total_usd": 2.0}
    res = bench.run_suite(suite, max_parallel=8)
    st = [r["status"] for r in res["runs"]]
    assert st.count("ok") == 2 and st.count("skipped_budget") == 8
    assert all(r["cost_usd"] is None for r in res["runs"])
    # a reported cost above the per-run cap is flagged (the runtime did not enforce it)
    suite["runtimes"][0]["command"] = [sys.executable, FAKE, "{prompt}"]
    suite["budget"] = {"max_usd_per_run": 0.0005}
    res = bench.run_suite(suite, variants=["baseline"], max_parallel=1)
    assert any(f["id"] == "cost-run-over-budget" for f in res["findings"])


def test_dry_run_states_which_runtimes_enforce_the_per_run_cap(suite):
    suite["runtimes"] = [{"runtime": "claude", "models": [None]}, {"runtime": "omp", "models": [None]}]
    txt = bench.dry_run_text(suite, bench.build_matrix(suite))
    assert "enforced by the CLI for: claude" in txt and "NOT guaranteed for: omp" in txt


def test_global_skill_with_same_name_blocks_real_runs(suite, tmp_path, monkeypatch):
    home = tmp_path / "home"
    mkskill(home / ".claude" / "skills" / "sk", "other")
    assert bench.global_conflicts(suite, ["claude"], home) == [("sk", str(home / ".claude" / "skills" / "sk"))]
    assert bench.global_conflicts(suite, ["command"], home) == []  # fake runtimes do not load user-level skills
    suite["runtimes"] = [{"runtime": "claude", "models": [None]}]
    monkeypatch.setattr(bench, "execute", lambda *a, **k: pytest.fail("must not run any agent"))
    with pytest.raises(bench.SuiteError, match="also installed at"):
        bench.run_suite(suite, home=home)
    assert "WARNING: skill 'sk' is also installed globally" in bench.dry_run_text(suite, bench.build_matrix(suite), home=home)


def test_baseline_activation_or_known_conflict_marks_results_contaminated():
    def run(v, act):
        return {"case": "c", "variant": v, "runtime": "claude", "model": None, "rep": 0, "status": "ok", "passed": True,
                "activated": act, "input_tokens": 1, "output_tokens": 1, "cost_usd": 0.01, "duration_s": 1.0, "tool_calls": 1, "error": None}
    suite = {"name": "s", "variants": ["baseline", "current"], "cases": [{"id": "c", "expect_trigger": True}]}
    clean = bench.summarize([run("baseline", False), run("current", True)], suite)
    assert "impact-contaminated" not in {f["id"] for f in clean["findings"]}
    leaked = bench.summarize([run("baseline", True), run("current", True)], suite)
    f = next(f for f in leaked["findings"] if f["id"] == "impact-contaminated")
    assert f["severity"] == "critical" and "1 baseline run(s) activated" in f["detail"]
    known = bench.summarize([run("baseline", False), run("current", True)],
                            {**suite, "global_skill_conflicts": [{"skill": "sk", "path": "/h/.claude/skills/sk"}]})
    assert any(f["id"] == "impact-contaminated" and "/h/.claude/skills/sk" in f["evidence"] for f in known["findings"])


def test_errors_and_timeout(suite):
    suite["runtimes"][0]["command"] = [sys.executable, "-c", "import sys; sys.exit(3)"]
    res = bench.run_suite(suite, variants=["baseline"])
    assert all(r["status"] == "error" and r["passed"] is None for r in res["runs"])
    assert next(r for r in res["tables"]["impact"] if r["metric"] == "success_rate")["baseline"] is None
    suite["runtimes"][0]["command"] = [sys.executable, "-c", "import time; time.sleep(5)"]
    suite["timeout_s"] = 0.2
    runs = bench.run_suite(suite, variants=["baseline"])["runs"]
    assert {r["error"] for r in runs} == {"timeout"}
    mt = {m["metric"]: m for m in bench.run_suite(suite, variants=["baseline"])["metrics"]}
    assert mt["timeout_rate"]["value"] == 100.0 and mt["task_success_rate"]["status"] == "unavailable"


def test_summarize_edge_and_flaky_and_cross_model():
    def run(case, v, rt, m, ok, act=None, rep=0):
        return {"case": case, "variant": v, "runtime": rt, "model": m, "rep": rep, "status": "ok", "passed": ok, "activated": act,
                "input_tokens": 10, "output_tokens": 5, "cost_usd": 0.01, "duration_s": 1.0, "tool_calls": 2, "error": None}
    suite = {"name": "s", "variants": ["baseline", "current"], "cases": [{"id": "c", "expect_trigger": None}]}
    runs = [run("c", "baseline", "a", "m1", True), run("c", "baseline", "a", "m2", True),
            run("c", "current", "a", "m1", True, rep=0), run("c", "current", "a", "m1", False, rep=1), run("c", "current", "a", "m2", False)]
    res = bench.summarize(runs, suite)
    ids = {f["id"] for f in res["findings"]}
    assert {"reliability-flaky-case", "cross-model-weak", "impact-no-uplift", "impact-regression"} <= ids
    mt = {(m["metric"], m["target"]): m for m in res["metrics"]}
    assert mt[("worst_model_success_rate", "current")]["value"] == 0.0
    assert mt[("cost_per_successful_task", "current")]["value"] == 0.03
    assert res["tables"]["trigger"]["precision"] is None
    empty = bench.summarize([{**run("c", v, "a", None, None), "status": "error"} for v in ("baseline", "current")], suite)
    assert all(r["baseline"] is None for r in empty["tables"]["impact"] if r["metric"] == "success_rate")
    assert empty["findings"] == []


def test_promptfoo_export(suite):
    y = bench.export_promptfoo(suite)
    assert "providers:" in y and "exec:env SKIVARO_SKILL_DIR=" in y and "tests:" in y
    assert "type: contains" in y and "unsupported assertions: file_exists, tool_called, max_tokens" in y and '"{{prompt}}"' in y
    suite["runtimes"] = [{"runtime": "claude", "models": ["opus"]}, {"runtime": "omp", "models": [None]}]
    y = bench.export_promptfoo(suite)
    assert "exec:claude -p --output-format text" in y and "--model opus" in y and "exec:omp -p --no-session --mode text" in y


def test_parse_claude_and_omp_events():
    claude = lines({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Skill", "input": {"skill": "my-skill"}},
                                                                {"type": "tool_use", "name": "Bash", "input": {"command": "ls"}}]}},
                   {"type": "result", "is_error": False, "result": "done", "total_cost_usd": 0.05,
                    "usage": {"input_tokens": 3, "output_tokens": 4, "cache_read_input_tokens": 10, "cache_creation_input_tokens": 5}})
    p = bench.parse_output("claude", claude, "my-skill")
    assert p["activated"] and p["tools"] == ["Skill", "Bash"] and p["text"] == "done" and p["finished"]
    assert (p["input_tokens"], p["output_tokens"], p["cache_tokens"], p["cost_usd"]) == (3, 4, 15, 0.05)
    text_only = lines({"type": "assistant", "message": {"content": [{"type": "text", "text": "use skivaro.py"}]}}, {"type": "result", "is_error": False})
    assert not bench.parse_output("claude", text_only, "my-skill", ["skivaro.py"])["activated"]
    assert not bench.parse_output("claude", lines({"type": "assistant", "message": {"content": []}}), "my-skill")["finished"]
    omp = lines({"type": "tool_execution_start", "toolName": "read", "args": {"path": "skill://my-skill"}},
                {"type": "tool_execution_start", "toolName": "bash", "args": {"command": "python skivaro.py x"}},
                {"type": "message_end", "message": {"role": "assistant", "stopReason": "stop", "content": [{"type": "text", "text": "hi"}],
                                                    "usage": {"input": 4, "output": 14, "cacheRead": 0, "cacheWrite": 100, "cost": {"total": 0.5}}}})
    p = bench.parse_output("omp", omp, "my-skill", ["skivaro.py"])
    assert p["activated"] and p["finished"] and p["text"] == "hi" and (p["input_tokens"], p["cache_tokens"], p["cost_usd"]) == (4, 100, 0.5)
    other = lines({"type": "tool_execution_start", "toolName": "bash", "args": {"command": "ls"}},
                  {"type": "message_end", "message": {"role": "assistant", "content": [{"type": "text", "text": "skivaro.py"}]}})
    assert not bench.parse_output("omp", other, "my-skill", ["skivaro.py"])["activated"]
    assert not bench.parse_output("omp", "garbage", "my-skill")["finished"]


def test_from_results_roundtrip_and_cli(suite, tmp_path, capsys):
    res = bench.run_suite(suite, variants=["baseline", "current"])
    out = tmp_path / "r.json"
    out.write_text(json.dumps(res))
    import argparse
    ap = argparse.ArgumentParser()
    bench.register(ap.add_subparsers())
    a = ap.parse_args(["bench", "--from-results", str(out), "-o", str(tmp_path / "r2.json")])
    assert a.fn(a) == 0 and "impact-regression" in capsys.readouterr().out
    assert json.loads((tmp_path / "r2.json").read_text())["tables"]["cases"] == res["tables"]["cases"]


def test_shipped_suites_load(tmp_path):
    root = Path(__file__).parents[1] / "skills" / "skivaro" / "assets" / "bench"
    s = bench.load_suite(root / "trigger-suite.json")
    assert Path(s["skill"]) == (root / "../..").resolve() and s["variants"] == ["current"] and len(s["cases"]) == 11
    t = json.loads((root / "suite-template.json").read_text())
    t["skill"] = str(root / "../..")
    t["competitors"] = [mkskill(tmp_path / "other-skill", "x")]
    v = bench.validate_suite(t)
    assert "_doc" not in v and v["budget"]["max_runs"] == 10 and [c["expect_trigger"] for c in v["cases"]] == [True, False]
    assert v["objective"]["primary"] == "success_rate" and [c["split"] for c in v["cases"]] == ["dev", "holdout"]
    assert v["verify"] == {"alpha": 0.05, "min_effect_pp": 10} and v["runner_prefix"] == [] and len(v["constraints"]) == 2


# ------------------------------------------------------------------ round 3
def R(case, v, ok, rt="command", m="m", rep=0, split=None, **kw):
    r = {"case": case, "variant": v, "runtime": rt, "model": m, "rep": rep, "status": "ok", "passed": ok, "activated": None,
         "input_tokens": 10, "output_tokens": 5, "cost_usd": 0.01, "duration_s": 1.0, "tool_calls": 1, "error": None, "assertions": []}
    if split:
        r["split"] = split
    return {**r, **kw}


def S(*cids, **kw):
    return {"name": "s", "cases": [{"id": c, "expect_trigger": None} for c in cids], **kw}


def mt(res):
    return {(m["metric"], m["target"]): m for m in res["metrics"]}


def test_stats_tables_verified_and_ci():
    cids = [f"c{i}" for i in range(8)]
    runs = [R(c, "baseline", False) for c in cids] + [R(c, "current", True) for c in cids]
    res = bench.summarize(runs, S(*cids))
    st = res["tables"]["stats"]["current"]
    assert (st["k"], st["n"], st["rate"]) == (8, 8, 100.0) and 60 < st["ci_low"] < 70 and st["ci_high"] == 100.0
    p = res["tables"]["paired"]["current_vs_baseline"]
    assert p["verified"] is True and p["split"] == "all" and p["wins"] == 8 and "candidate_vs_current" not in res["tables"]["paired"]
    m = mt(res)
    assert m[("verified_improvement", "current")]["value"] == 1 and m[("task_success_ci_low", "current")]["group"] == "task_effectiveness"
    assert m[("task_success_ci_high", "baseline")]["value"] == pytest.approx(32.4, abs=0.1)
    assert "impact-not-significant" not in {f["id"] for f in res["findings"]}


def test_unverified_uplift_gets_finding_with_reason_and_config_is_respected():
    runs = [R("a", "baseline", False), R("a", "current", True), R("b", "baseline", True), R("b", "current", True)]
    res = bench.summarize(runs, S("a", "b"))
    f = next(f for f in res["findings"] if f["id"] == "impact-not-significant")
    assert f["status"] == "suspected" and f["severity"] == "info" and "not significant" in f["detail"] and f["target"] == "current"
    assert mt(res)[("verified_improvement", "current")]["value"] == 0
    cids = [f"c{i}" for i in range(6)]
    runs = [R(c, "baseline", i < 5) for i, c in enumerate(cids)] + [R(c, "current", True) for c in cids]  # +16.7pp, 1 win
    assert bench.summarize(runs, S(*cids))["tables"]["paired"]["current_vs_baseline"]["verified"] is False
    strict = bench.summarize(runs, S(*cids, verify={"alpha": 0.5, "min_effect_pp": 20}))["tables"]["paired"]["current_vs_baseline"]
    assert strict["verified"] is False and "20pp" in strict["reason"]
    loose = bench.summarize(runs, S(*cids, verify={"alpha": 1.0, "min_effect_pp": 5}))["tables"]["paired"]["current_vs_baseline"]
    assert loose["verified"] is True


def test_flaky_cells_excluded_from_verified_only_with_three_repeats_and_mid_fraction():
    cids = [f"c{i}" for i in range(8)]
    base = [R(c, "baseline", False) for c in cids]
    cur = [R(c, "current", True) for c in cids]
    flaky = [R("f", "baseline", True, rep=i) for i in range(3)] + [R("f", "current", i == 0, rep=i) for i in range(3)]  # 1/3
    res = bench.summarize(base + cur + flaky, S(*cids, "f"))
    p = res["tables"]["paired"]["current_vs_baseline"]
    assert p["excluded_flaky"] == ["f"] and p["losses"] == 0 and p["verified"] is True
    assert "impact-regression" in {f["id"] for f in res["findings"]}  # regression finding still sees the cell
    two = [R("f", "baseline", True, rep=i) for i in range(2)] + [R("f", "current", i == 0, rep=i) for i in range(2)]
    p2 = bench.summarize(base + cur + two, S(*cids, "f"))["tables"]["paired"]["current_vs_baseline"]
    assert p2["excluded_flaky"] == [] and p2["verified"] is False and "got worse" in p2["reason"]


def test_holdout_runs_decide_verified_and_dev_only_is_labelled():
    cids = [f"d{i}" for i in range(8)]
    dev = [R(c, "baseline", False, split="dev") for c in cids] + [R(c, "current", True, split="dev") for c in cids]
    res = bench.summarize(dev, S(*cids))
    assert res["tables"]["paired"]["current_vs_baseline"]["split"] == "dev" and res["tables"]["paired"]["current_vs_baseline"]["verified"]
    hold = [R("h", "baseline", True, split="holdout"), R("h", "current", True, split="holdout")]
    res = bench.summarize(dev + hold, S(*cids, "h"))
    p = res["tables"]["paired"]["current_vs_baseline"]
    assert p["split"] == "holdout" and p["cells"] == 1 and p["verified"] is False
    assert res["tables"]["splits"] == {"dev": {"baseline": 0.0, "current": 100.0}, "holdout": {"baseline": 100.0, "current": 100.0}}
    assert any("dev" in f["detail"] for f in bench.summarize(dev[:3] + dev[8:11], S(*cids))["findings"] if f["id"] == "impact-not-significant")


def test_split_validation_cli_filter_and_run_records(suite, tmp_path):
    with pytest.raises(bench.SuiteError, match="split"):
        bench.validate_suite({"name": "n", "runtimes": [{"runtime": "command", "command": ["x"]}], "cases": [{"id": "a", "prompt": "p", "split": "test"}]})
    suite["cases"][0]["split"] = "holdout"
    assert {j["split"] for j in bench.build_matrix(suite)} == {"dev", "holdout"}
    assert {j["case"] for j in bench.build_matrix(suite, split="holdout")} == {"up"}
    assert "up" not in {j["case"] for j in bench.build_matrix(suite, split="dev")}
    res = bench.run_suite(suite, variants=["baseline", "current"], split="holdout")
    assert {r["split"] for r in res["runs"]} == {"holdout"} and res["tables"]["splits"].keys() == {"holdout"}
    import argparse
    ap = argparse.ArgumentParser()
    bench.register(ap.add_subparsers())
    assert ap.parse_args(["bench", "x.json", "--split", "holdout"]).split == "holdout"


def test_child_env_allowlist_reaches_the_agent(suite, monkeypatch):
    for k, val in {"AWS_SECRET_ACCESS_KEY": "aws", "GITHUB_TOKEN": "gh", "DB_PASSWORD": "pw", "ANTHROPIC_API_KEY": "ak",
                   "LC_ALL": "C", "MY_EXTRA": "extra"}.items():
        monkeypatch.setenv(k, val)
    env = bench.child_env({"env_allow": ["MY_EXTRA"]})
    assert {"PATH", "ANTHROPIC_API_KEY", "LC_ALL", "MY_EXTRA"} <= env.keys() and not {"AWS_SECRET_ACCESS_KEY", "GITHUB_TOKEN", "DB_PASSWORD"} & env.keys()
    assert "MY_EXTRA" not in bench.child_env({})
    suite["env_allow"] = ["MY_EXTRA"]
    suite["cases"] = [{"id": "env", "prompt": "echo-env:AWS_SECRET_ACCESS_KEY echo-env:GITHUB_TOKEN echo-env:MY_EXTRA echo-env:ANTHROPIC_API_KEY",
                       "expect_trigger": None, "files": {}, "assertions": [
                           {"type": "contains", "value": "ENV:AWS_SECRET_ACCESS_KEY=UNSET"}, {"type": "contains", "value": "ENV:GITHUB_TOKEN=UNSET"},
                           {"type": "contains", "value": "ENV:MY_EXTRA=extra"}, {"type": "contains", "value": "ENV:ANTHROPIC_API_KEY=ak"}]}]
    res = bench.run_suite(suite, variants=["baseline"])
    assert [r["passed"] for r in res["runs"]] == [True]


def test_runner_prefix_validation_dry_run_and_execution(suite):
    for bad in ("bwrap", ["ok", 3], [""]):
        with pytest.raises(bench.SuiteError, match="runner_prefix"):
            bench.validate_suite({"name": "n", "runner_prefix": bad, "runtimes": [{"runtime": "command", "command": ["x"]}], "cases": [{"id": "a", "prompt": "p"}]})
    jobs = bench.build_matrix(suite)
    txt = bench.dry_run_text(suite, jobs)
    assert "no OS sandbox: skill scripts run with your user permissions" in txt and "child env: allowlist only" in txt
    marker = Path(suite["skill"]).parent / "prefix-ran"
    suite["runner_prefix"] = [sys.executable, "-c", f"import subprocess,sys,pathlib; pathlib.Path({str(marker)!r}).write_text('x'); sys.exit(subprocess.call(sys.argv[1:]))"]
    assert "OS sandbox: runner_prefix set" in bench.dry_run_text(suite, jobs) and "no OS sandbox" not in bench.dry_run_text(suite, jobs)
    res = bench.run_suite(suite, variants=["baseline"])
    assert marker.is_file() and res["tables"]["stats"]["baseline"]["n"] == 4


def test_keep_outputs_are_masked(suite, tmp_path):
    secret = "sk-ant-" + "A1b2C3d4" * 4
    suite["cases"] = [{"id": "leak", "prompt": "leak-secret", "expect_trigger": None, "files": {}, "assertions": []}]
    bench.run_suite(suite, variants=["baseline"], keep_outputs=tmp_path / "keep")
    out = next((tmp_path / "keep").iterdir()).read_text()
    assert "SKILLED" not in out and "plain" in out and secret not in out and "[secret" in out


def test_fingerprint_versions_model_and_suite_hash(suite, monkeypatch):
    res = bench.run_suite(suite, variants=["baseline"])
    fp = res["fingerprint"]
    assert fp["runtimes"] == {} and len(fp["suite_sha256"]) == 64 and fp["created"] and {r["model_resolved"] for r in res["runs"]} == {"fake-model-1"}
    assert bench.run_suite(suite, variants=["baseline"])["fingerprint"]["suite_sha256"] == fp["suite_sha256"]
    suite["runtimes"] = [{"runtime": "claude", "models": [None]}]
    monkeypatch.setattr(bench, "_cli_version", lambda cli, env: "1.2.3" if cli == "claude" else None)
    monkeypatch.setattr(bench, "execute", lambda s, c, j, k=None, sample_memory=False: bench._blank(j))
    res = bench.run_suite(suite, variants=["baseline"], max_parallel=1)
    assert res["fingerprint"]["runtimes"] == {"claude": "1.2.3"} and {r["runtime_version"] for r in res["runs"]} == {"1.2.3"}


def test_cli_version_handles_failure(monkeypatch):
    def boom(*a, **k):
        raise FileNotFoundError("no")
    monkeypatch.setattr(bench.subprocess, "run", boom)
    assert bench._cli_version("claude", {}) is None
    monkeypatch.setattr(bench.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, "claude 9.9 (build)\nmore", ""))
    assert bench._cli_version("claude", {}) == "claude 9.9 (build)"
    monkeypatch.setattr(bench.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(subprocess.TimeoutExpired("x", 10)))
    assert bench._cli_version("claude", {}) is None


def test_model_resolved_parsing():
    c = lines({"type": "system", "subtype": "init", "model": "claude-x"}, {"type": "assistant", "message": {"model": "claude-x-20250101", "content": []}},
              {"type": "result", "is_error": False})
    assert bench.parse_output("claude", c)["model"] == "claude-x-20250101"
    o = lines({"type": "message_end", "message": {"role": "assistant", "model": "gpt-z", "content": []}})
    assert bench.parse_output("omp", o)["model"] == "gpt-z"
    assert bench.parse_output("codex", lines({"type": "turn.started", "model": "o9"}))["model"] == "o9"
    assert bench.parse_output("omp", "")["model"] is None


def test_objective_and_constraint_validation(suite):
    good = {"name": "n", "runtimes": [{"runtime": "command", "command": ["x"]}], "cases": [{"id": "a", "prompt": "p"}]}
    v = bench.validate_suite({**good, "objective": {"primary": "avg_tokens"}, "constraints": [{"metric": "avg_cost_usd", "max": 0.5}, {"metric": "success_rate", "min": 0}]})
    assert v["objective"] == {"primary": "avg_tokens", "direction": "min"} and v["constraints"][1] == {"metric": "success_rate", "min": 0}
    for key, val in (("objective", {"primary": "vibes"}), ("objective", {"primary": "success_rate", "direction": "up"}),
                     ("constraints", [{"metric": "success_rate"}]), ("constraints", [{"metric": "success_rate", "max": 1, "min": 0}]),
                     ("constraints", [{"metric": "nope", "max": 1}]), ("constraints", [{"metric": "avg_tokens", "max": "x"}]),
                     ("verify", {"alpha": 2}), ("verify", {"min_effect_pp": -1}), ("env_allow", ["A B"]), ("competitors", ["/nonexistent"])):
        with pytest.raises(bench.SuiteError):
            bench.validate_suite({**good, key: val})


def _verdict_runs(n_up=8, extra=()):
    cids = [f"c{i}" for i in range(n_up)]
    return cids, [R(c, "baseline", False) for c in cids] + [R(c, "current", True) for c in cids] + list(extra)


def test_verdict_pass_fail_inconclusive_no_objective():
    cids, runs = _verdict_runs()
    obj = {"primary": "success_rate", "direction": "max"}
    assert bench.summarize(runs, S(*cids))["tables"]["verdict"] == {"objective": None, "constraints": [], "verdict": "no_objective", "reasons": []}
    ok = bench.summarize(runs, S(*cids, objective=obj, constraints=[{"metric": "avg_cost_usd", "max": 0.05}, {"metric": "regression_count", "max": 0}]))
    v = ok["tables"]["verdict"]
    assert v["verdict"] == "pass" and all(c["ok"] for c in v["constraints"]) and v["objective"]["variant"] == "current"
    assert mt(ok)[("objective_verdict", "current")]["value"] == "pass"
    bad = bench.summarize(runs, S(*cids, objective=obj, constraints=[{"metric": "avg_cost_usd", "max": 0.001}]))["tables"]["verdict"]
    assert bad["verdict"] == "fail" and bad["constraints"][0]["ok"] is False and "violated" in bad["reasons"][0]
    reg = bench.summarize(runs + [R("r", "baseline", True), R("r", "current", False)], S(*cids, "r", objective=obj))["tables"]["verdict"]
    assert reg["verdict"] == "fail" and "regressed" in reg["reasons"][0]
    small = bench.summarize([R("a", "baseline", False), R("a", "current", True)], S("a", objective=obj))["tables"]["verdict"]
    assert small["verdict"] == "inconclusive" and "not verified" in small["reasons"][0]
    nodata = bench.summarize(runs, S(*cids, objective=obj, constraints=[{"metric": "avg_tool_calls", "max": 1}],))
    runs2 = [{**r, "tool_calls": None} for r in runs]
    unk = bench.summarize(runs2, S(*cids, objective=obj, constraints=[{"metric": "avg_tool_calls", "max": 1}]))["tables"]["verdict"]
    assert nodata["tables"]["verdict"]["verdict"] == "pass" and unk["verdict"] == "inconclusive" and unk["constraints"][0]["ok"] is None
    cheaper = [{**r, "input_tokens": 5} if r["variant"] == "current" else r for r in runs]
    tok = bench.summarize(cheaper, S(*cids, objective={"primary": "avg_tokens", "direction": "min"}))["tables"]["verdict"]
    assert tok["verdict"] == "pass" and tok["objective"]["value"] < tok["objective"]["baseline_value"]


def test_verdict_subject_is_candidate_against_current():
    cids = [f"c{i}" for i in range(8)]
    runs = [R(c, v, ok) for c in cids for v, ok in (("baseline", False), ("current", False), ("candidate", True))]
    res = bench.summarize(runs, S(*cids, objective={"primary": "success_rate", "direction": "max"}))
    assert res["tables"]["verdict"]["objective"]["variant"] == "candidate" and res["tables"]["verdict"]["verdict"] == "pass"
    assert res["tables"]["paired"]["candidate_vs_current"]["verified"] and mt(res)[("verified_improvement", "candidate")]["value"] == 1


def test_failure_taxonomy_classes():
    base = {"case": "c", "variant": "current", "status": "ok", "passed": False, "assertions": [{"type": "contains", "passed": False}], "activated": True}
    sk = bench.classify
    assert sk({**base, "passed": True}, None, "t") is None
    assert sk({**base, "status": "skipped_budget", "passed": None}, None, "t") == "budget"
    assert sk({**base, "status": "error", "passed": None, "error": "timeout"}, None, "t") == "timeout"
    assert sk({**base, "status": "error", "passed": None, "error": "cannot start x: nope"}, None, "t") == "env_error"
    assert sk({**base, "status": "error", "passed": None, "error": "exit 2", "exit_code": 2, "output_empty": True}, None, "t") == "env_error"
    assert sk({**base, "status": "error", "passed": None, "error": "exit 2", "exit_code": 2, "output_empty": False}, None, "t") == "did_not_finish"
    assert sk({**base, "status": "error", "passed": None, "error": "run did not finish", "exit_code": 0}, None, "t") == "did_not_finish"
    assert sk({**base, "tool_errors": 1}, "t", "t") == "tool_error"
    assert sk({**base, "tool_errors": 1, "assertions": [{"type": "contains", "passed": True}]}, None, "t") == "skill_or_model"
    assert sk({**base, "activated": False}, "t", "t") == "no_activation"
    assert sk({**base, "activated": False, "variant": "baseline"}, "t", "t") == "no_skill"
    assert sk({**base, "variant": "baseline", "tool_errors": 1}, None, "t") == "tool_error"
    assert sk({**base, "variant": "baseline", "status": "error", "passed": None, "error": "timeout"}, None, "t") == "timeout"
    assert sk({**base, "activated": False, "selected_skill": "rival"}, "t", "t") == "wrong_skill"
    assert sk({**base, "selected_skill": "rival"}, "rival2", "t") == "wrong_skill" and sk({**base, "selected_skill": None}, "rival2", "t") == "no_activation"
    assert sk({**base, "assertions": [{"type": "judge", "passed": False}, {"type": "judge", "passed": True}]}, None, "t") == "judge_fail"
    assert sk({**base, "assertions": [{"type": "judge", "passed": False}, {"type": "contains", "passed": False}]}, None, "t") == "skill_or_model"
    assert sk({**base, "passed": None, "assertions": [{"type": "judge", "passed": None}]}, None, "t") == "undetermined"


def test_failures_table_metrics_and_env_error_finding(suite):
    suite["cases"] = suite["cases"][:3]
    suite["runtimes"][0]["command"] = [sys.executable, "-c", "import sys; sys.exit(3)"]
    res = bench.run_suite(suite, variants=["baseline"])
    assert res["tables"]["failures"] == {"baseline": {"env_error": 3}} and {r["failure_class"] for r in res["runs"]} == {"env_error"}
    assert mt(res)[("failure_env_error_count", "baseline")]["value"] == 3 and mt(res)[("failure_timeout_count", "baseline")]["group"] == "reliability"
    f = next(f for f in res["findings"] if f["id"] == "reliability-env-errors")
    assert f["status"] == "suspected" and f["severity"] == "medium" and "Fix the environment" in f["recommendation"] and "before changing the skill" in f["recommendation"]
    assert "evidence against the skill" in bench.text_summary(res)
    nk = bench.run_suite({**suite, "runtimes": [{**suite["runtimes"][0], "command": [sys.executable, FAKE, "{prompt}"]}]}, variants=["baseline"])
    assert nk["tables"]["failures"]["baseline"] == {"no_skill": 2} and mt(nk)[("failure_no_skill_count", "baseline")]["value"] == 2
    ok = bench.run_suite({**suite, "runtimes": [{**suite["runtimes"][0], "command": [sys.executable, FAKE, "{prompt}"]}]}, variants=["baseline"])
    assert "reliability-env-errors" not in {x["id"] for x in ok["findings"]}


def test_tool_error_run_end_to_end_and_event_parsing(suite):
    suite["cases"] = [{"id": "te", "prompt": "tool-error", "expect_trigger": None, "files": {}, "assertions": [{"type": "contains", "value": "nope"}]}]
    res = bench.run_suite(suite, variants=["baseline"])
    assert res["runs"][0]["tool_errors"] == 1 and res["runs"][0]["failure_class"] == "tool_error"
    cl = lines({"type": "user", "message": {"content": [{"type": "tool_result", "is_error": True}, {"type": "tool_result", "is_error": False}]}})
    assert bench.parse_output("claude", cl)["tool_errors"] == 1
    om = lines({"type": "message_end", "message": {"role": "toolResult", "isError": True}}, {"type": "message_end", "message": {"role": "toolResult", "isError": False}})
    assert bench.parse_output("omp", om)["tool_errors"] == 1


def test_competitors_selection_end_to_end(suite, tmp_path):
    rival = mkskill(tmp_path / "rival", "r")
    suite["competitors"] = [rival]
    suite["cases"] = [
        {"id": "mine", "prompt": "use-skill now", "expect_trigger": True, "expect_skill": "sk", "files": {}, "assertions": [], "split": "dev"},
        {"id": "wrong", "prompt": "pick:rival", "expect_trigger": True, "expect_skill": "sk", "files": {}, "assertions": [{"type": "contains", "value": "never-there"}], "split": "dev"},
        {"id": "theirs", "prompt": "pick:rival", "expect_trigger": False, "expect_skill": "rival", "files": {}, "assertions": [], "split": "dev"}]
    res = bench.run_suite(suite, variants=["baseline", "current"])
    sel = {r["case"]: r for r in res["runs"] if r["variant"] == "current"}
    assert [sel[c]["selected_skill"] for c in ("mine", "wrong", "theirs")] == ["sk", "rival", "rival"]
    assert next(r for r in res["runs"] if r["variant"] == "baseline" and r["case"] == "mine")["selected_skill"] is None
    assert sel["wrong"]["failure_class"] == "wrong_skill" and sel["wrong"]["activated"] is False
    assert res["tables"]["selection"] == [{"case": "mine", "expected": "sk", "chosen": {"sk": 1}},
                                          {"case": "wrong", "expected": "sk", "chosen": {"rival": 1}},
                                          {"case": "theirs", "expected": "rival", "chosen": {"rival": 1}}]
    m = mt(res)
    assert m[("wrong_skill_selections", "current")]["value"] == 1 and m[("selection_accuracy", "current")]["value"] == pytest.approx(66.7, abs=0.1)
    f = [f for f in res["findings"] if f["id"] == "trigger-wrong-skill"]
    assert len(f) == 1 and f[0]["target"] == "wrong" and f[0]["status"] == "confirmed" and f[0]["severity"] == "medium"
    assert "rival" not in json.dumps(res["tables"]["trigger"])


def test_competitor_installed_everywhere_and_not_a_global_conflict(suite, tmp_path):
    rival = mkskill(tmp_path / "rival", "r")
    with pytest.raises(bench.SuiteError, match="competitors"):
        bench.validate_suite({"name": "n", "skill": suite["skill"], "competitors": [suite["skill"]], "runtimes": [{"runtime": "command", "command": ["x"]}], "cases": [{"id": "a", "prompt": "p"}]})
    with pytest.raises(bench.SuiteError, match="expect_skill"):
        bench.validate_suite({"name": "n", "runtimes": [{"runtime": "command", "command": ["x"]}], "cases": [{"id": "a", "prompt": "p", "expect_skill": "ghost"}]})
    suite["competitors"] = [rival]
    home = tmp_path / "home"
    mkskill(home / ".claude" / "skills" / "rival", "r")
    assert bench.global_conflicts({**suite, "runtimes": [{"runtime": "claude", "models": [None]}]}, home=home) == []
    p = bench.parse_output("omp", lines({"type": "tool_execution_start", "toolName": "read", "args": {"path": "skill://rival"}},
                                        {"type": "tool_execution_start", "toolName": "bash", "args": {"command": "python scripts/run-rival.py"}}),
                           "sk", [], {"rival": ["run-rival.py"], "sk-extra": []})
    assert p["skills"] == ["rival"] and p["activated"] is False
    p = bench.parse_output("claude", lines({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Skill", "input": {"skill": "sk-extra"}}]}}), "sk", [], {"sk-extra": []})
    assert p["skills"] == ["sk-extra"] and not p["activated"]


def _fake_judge(monkeypatch, verdicts):
    import types
    mod = types.ModuleType("agent_eval.benchmark.bench_judge")
    mod.calls = []
    mod.validate = lambda raw: mod.calls.append(("validate", sorted(raw))) or (_ for _ in ()).throw(bench.SuiteError("bad judge")) if raw.get("judge") == "bad" else mod.calls.append(("validate", None))
    mod.check = lambda a, text, suite: {"type": "judge", "passed": verdicts[a["rubric"]], "score": 0.5, "error": None if verdicts[a["rubric"]] is not None else "judge down"}
    monkeypatch.setitem(sys.modules, "agent_eval.benchmark.bench_judge", mod)
    monkeypatch.setattr(bench, "bench_judge", mod, raising=False)
    import agent_eval.benchmark
    monkeypatch.setattr(agent_eval.benchmark, "bench_judge", mod, raising=False)
    return mod


def test_judge_hook_validation_and_undetermined(suite, monkeypatch):
    mod = _fake_judge(monkeypatch, {"good": True, "bad": False, "down": None})
    plain = {"name": "n", "runtimes": [{"runtime": "command", "command": ["x"]}], "cases": [{"id": "a", "prompt": "p"}]}
    bench.validate_suite(plain)
    assert mod.calls == []  # no judge in use: the hook is not called
    with_judge = {**plain, "judge": {"runtime": "claude"}}
    bench.validate_suite(with_judge)
    bench.validate_suite({**plain, "cases": [{"id": "a", "prompt": "p", "assertions": [{"type": "judge", "rubric": "good"}]}]})
    assert len(mod.calls) == 2
    with pytest.raises(bench.SuiteError, match="bad judge"):
        bench.validate_suite({**plain, "judge": "bad"})
    suite["cases"] = [{"id": c, "prompt": "x", "expect_trigger": None, "files": {}, "assertions": [{"type": "judge", "rubric": c}]} for c in ("good", "bad", "down")]
    res = bench.run_suite(suite, variants=["current"], max_parallel=1)
    by = {r["case"]: r for r in res["runs"]}
    assert [by[c]["passed"] for c in ("good", "bad", "down")] == [True, False, None]
    assert [by[c]["failure_class"] for c in ("good", "bad", "down")] == [None, "judge_fail", "undetermined"]
    assert by["down"]["assertions"][0]["error"] == "judge down" and res["tables"]["stats"]["current"]["n"] == 2


def _trig_run(case, act, rep=0, passed=True, variant="current"):
    return {"case": case, "variant": variant, "runtime": "a", "model": None, "rep": rep, "status": "ok", "passed": passed, "activated": act,
            "input_tokens": 1, "output_tokens": 1, "cost_usd": 0.0, "duration_s": 1.0, "tool_calls": 0, "error": None, "assertions": []}


def test_trigger_confusion_denominators_and_undefined_as_null():
    suite = {"name": "s", "variants": ["current"], "cases": [{"id": c, "expect_trigger": e} for c, e in
             (("p1", True), ("p2", True), ("p3", True), ("n1", False), ("n2", False), ("u", None))]}
    # the PLAN example: TP=2 FN=1 FP=1 TN=1
    runs = [_trig_run("p1", True), _trig_run("p2", True), _trig_run("p3", False), _trig_run("n1", True), _trig_run("n2", False),
            _trig_run("u", True), _trig_run("p1", None, rep=1)]
    res = bench.summarize(runs, suite)
    t = res["tables"]["trigger"]
    assert (t["true_positives"], t["false_negatives"], t["false_positives"], t["true_negatives"], t["n"], t["excluded_runs"]) == (2, 1, 1, 1, 5, 2)
    assert t["accuracy"] == 0.6 and t["precision"] == t["recall"] == t["f1"] == 0.667
    assert t["false_positive_rate"] == 0.5 and t["false_negative_rate"] == 0.333 and t["status"] == "calculated"
    only_pos = bench.summarize([_trig_run("p1", True)], suite)["tables"]["trigger"]
    assert only_pos["false_positive_rate"] is None and only_pos["false_negative_rate"] == 0.0 and only_pos["f1"] == 1.0
    none = bench.summarize([_trig_run("u", True)], suite)
    m = mt(none)
    assert none["tables"]["trigger"]["f1"] is None and m[("trigger_f1", "current")]["status"] == "not_tested"
    assert m[("trigger_f1", "current")]["value"] is None


def test_observed_pass_at_k_pass_hat_k_and_variance_come_from_repeats():
    from agent_eval import stats as st
    assert st.pass_at_k(5, 3, 2) == 1 - 1 / 10 and st.pass_hat_k(5, 3, 2) == 3 / 10
    assert st.pass_at_k(2, 1, 3) is None and st.pass_hat_k(0, 0, 1) is None
    suite = S("a", "b", variants=["current"])
    runs = [_trig_run("a", None, rep=i, passed=i < 3) for i in range(5)] + [_trig_run("b", None, rep=i) for i in range(2)]
    rel = bench.summarize(runs, suite)["tables"]["reliability"]["current"]
    o = rel["observed"]
    assert o["k"]["1"]["cells"] == 2 and o["k"]["2"]["cells"] == 2 and o["k"]["3"]["cells"] == 1 and o["k"]["5"]["cells"] == 1
    assert o["k"]["2"]["pass_at_k"] == round((0.9 + 1.0) / 2, 4) and o["k"]["2"]["pass_hat_k"] == round((0.3 + 1.0) / 2, 4)
    assert o["k"]["5"]["pass_at_k"] == 1.0 and o["k"]["5"]["pass_hat_k"] == 0.0
    assert o["pass_variance"] == round((0.3 + 0.0) / 2, 4) and o["consistent_cells"] == 0.5
    sim = rel["simulated"]
    assert sim["p"] == round(5 / 7, 4) and sim["k"]["5"]["pass_hat_k"] == round((5 / 7) ** 5, 4)
    m = mt(bench.summarize(runs, suite))
    assert m[("pass_at_5", "current")]["sample_size"] == 1 and m[("pass_hat_2", "current")]["status"] == "calculated"
    single = mt(bench.summarize([_trig_run("a", None)], S("a", variants=["current"])))
    assert single[("pass_at_3", "current")]["status"] == "not_tested" and single[("pass_at_3", "current")]["value"] is None
    assert single[("pass_variance", "current")]["status"] == "not_tested"


def test_ungraded_runs_are_excluded_from_success_and_reliability(suite):
    suite["cases"] = [next(c for c in suite["cases"] if c["id"] == "miss")]
    suite["repeat"] = 3
    res = bench.run_suite(suite)
    assert all(r["passed"] is None for r in res["runs"])
    assert all(x["n"] == 0 and x["rate"] is None for x in res["tables"]["stats"].values())
    assert res["tables"]["paired"]["current_vs_baseline"]["cells"] == 0
    assert mt(res)[("task_success_rate", "current")]["status"] == "not_tested"
    assert mt(res)[("pass_at_1", "current")]["value"] is None


def test_assertion_command_uses_prefix_and_refuses_missing_runner(tmp_path):
    marker = tmp_path / "prefix"
    prefix = [sys.executable, "-c", f"import pathlib,subprocess,sys; pathlib.Path({str(marker)!r}).write_text('yes'); sys.exit(subprocess.call(sys.argv[1:]))"]
    parsed = bench.parse_output("command", "done")
    case = {"assertions": [{"type": "command", "value": "test -f prefix"}]}
    assert bench.check_assertions(case, parsed, tmp_path, True, {"runner_prefix": prefix})[0]["passed"] is True
    marker.unlink()
    result = bench.check_assertions(case, parsed, tmp_path, True, {"runner_prefix": ["/missing/runner"]})[0]
    assert result["passed"] is None and not marker.exists() and "cannot start" in result["error"]


def test_tool_trajectory_assertions_use_observed_arguments_and_order(tmp_path):
    parsed = bench.parse_output("command", lines(
        {"type": "tool", "name": "Read", "args": {"path": "a"}},
        {"type": "tool", "name": "Write", "args": {"path": "b", "content": "x"}}))
    assertions = [{"type": "tool_sequence", "value": ["read", "write"]},
                  {"type": "tool_sequence", "value": ["write", "read"]},
                  {"type": "tool_args", "value": {"tool": "write", "arguments": {"path": "b"}}},
                  {"type": "tool_args", "value": {"tool": "read", "arguments": {"path": "b"}}}]
    assert [a["passed"] for a in bench.check_assertions({"assertions": assertions}, parsed, tmp_path, False)] == [True, False, True, False]


def test_promptfoo_skips_unrepresentable_and_ungraded_cases(suite):
    suite["cases"] = [{"id": "mixed", "prompt": "p", "assertions": [{"type": "contains", "value": "x"}, {"type": "tool_called", "value": "read"}]},
                      {"id": "empty", "prompt": "p", "assertions": []}]
    text = bench.export_promptfoo(suite)
    assert 'skipped case "mixed": unsupported assertions: tool_called' in text
    assert 'skipped case "empty": no assertions' in text
    assert "output.length" not in text and "type: contains" not in text and "not equivalent" in text


def test_optional_peak_memory_is_reported_as_estimate(suite, monkeypatch):
    from agent_eval.benchmark import memory_probe

    class Sampler:
        def __init__(self, pid):
            self.peak_bytes = 12345

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

    monkeypatch.setattr(memory_probe, "PeakMemorySampler", Sampler)
    suite["cases"] = suite["cases"][:1]
    res = bench.run_suite(suite, variants=["baseline"], sample_memory=True)
    assert res["runs"][0]["peak_memory_bytes"] == 12345
    metric = mt(res)[("peak_memory_bytes", "baseline")]
    assert metric["value"] == 12345 and metric["status"] == "estimated"


def test_legacy_results_regrade_from_recorded_assertions(tmp_path, capsys):
    import argparse

    cases = [{"id": name, "expect_trigger": None} for name in ("empty", "graded", "unknown")]
    runs = [R("empty", "baseline", True),
            R("graded", "baseline", True, assertions=[{"type": "contains", "passed": True}]),
            {k: v for k, v in R("unknown", "baseline", True).items() if k != "assertions"}]
    source, output = tmp_path / "old.json", tmp_path / "new.json"
    source.write_text(json.dumps({"kind": "bench", "suite": {"name": "old", "cases": cases}, "runs": runs}))
    parser = argparse.ArgumentParser()
    bench.register(parser.add_subparsers())
    args = parser.parse_args(["bench", "--from-results", str(source), "-o", str(output)])
    assert args.fn(args) == 0
    capsys.readouterr()
    result = json.loads(output.read_text())
    assert [r["passed"] for r in result["runs"]] == [None, True, None]
    assert result["tables"]["stats"]["baseline"]["n"] == 1


def test_result_summary_records_whether_cases_are_graded(suite):
    cases = {c["id"]: c for c in bench.suite_summary(suite)["cases"]}
    assert cases["miss"]["graded"] is False
    assert cases["up"]["graded"] is True
