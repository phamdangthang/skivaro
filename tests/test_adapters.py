import json
from pathlib import Path

import pytest

from agent_eval import cache
from agent_eval import cli
from agent_eval.trace.adapters import GenericAdapter
from agent_eval.trace.adapters import builtin_adapters
from agent_eval.trace.adapters import sniff_adapter
from agent_eval.trace.trace_analysis import analyze

FX = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def _cache_in_tmp(tmp_path):
    cache.configure(True, tmp_path / "parse-cache")
    yield
    cache.configure(True, None)


def tot(calls, attr):
    return sum(getattr(c, attr) or 0 for c in calls)


def test_omp_counts_main_side_and_subagent_separately():
    ad = builtin_adapters()["omp"]
    main, sub = ad.parse(FX / "omp_main.jsonl"), ad.parse(FX / "omp_main" / "Helper.jsonl")
    assert (len(main.model_calls), tot(main.model_calls, "input"), tot(main.model_calls, "output")) == (3, 111, 25)
    assert [c.kind for c in main.model_calls] == ["main", "side", "main"]
    assert tot(main.model_calls, "cache_read") == 1000
    assert round(tot(main.model_calls, "cost_usd"), 4) == 0.011
    assert main.model_calls[2].is_error is True and main.model_calls[0].is_error is False
    assert sub.is_subagent and sub.parent_id == "omp_main" and tot(sub.model_calls, "input") == 7
    assert [t.is_error for t in main.tool_calls] == [False, True]
    assert [r.skill for r in main.skill_reads] == ["demo-skill"]


def test_claude_split_response_counted_once_and_cost_is_na():
    s = builtin_adapters()["claude"].parse(FX / "claude_main.jsonl")
    assert len(s.model_calls) == 2
    assert (tot(s.model_calls, "input"), tot(s.model_calls, "output")) == (10, 80)
    assert tot(s.model_calls, "cache_read") == 1800 and tot(s.model_calls, "cache_write") == 120
    assert all(c.cost_usd is None and c.duration_ms is None for c in s.model_calls)
    assert [t.is_error for t in s.tool_calls] == [True, None]
    assert [(r.skill, r.via) for r in s.skill_reads] == [("demo-skill", "skill_tool")]


def test_claude_dedupe_spans_files_when_adapter_is_reused():
    ad = builtin_adapters()["claude"]
    first, second = ad.parse(FX / "claude_main.jsonl"), ad.parse(FX / "claude_main.jsonl")
    assert len(first.model_calls) == 2 and len(second.model_calls) == 0


def test_codex_skips_repeated_events_handles_reset_and_cache_split():
    s = builtin_adapters()["codex"].parse(FX / "codex_main.jsonl")
    assert len(s.model_calls) == 3
    assert tot(s.model_calls, "input") == 150  # uncached = input - cached
    assert tot(s.model_calls, "cache_read") == 200 and tot(s.model_calls, "output") == 35
    assert tot(s.model_calls, "reasoning") == 5
    assert s.model_calls[0].model == "gpt-x" and s.model_calls[0].cost_usd is None
    assert [t.is_error for t in s.tool_calls] == [True]
    assert [r.skill for r in s.skill_reads] == ["demo-skill"]


def test_sniff_picks_right_adapter():
    ads = builtin_adapters()
    assert sniff_adapter(FX / "omp_main.jsonl", ads).name == "omp"
    assert sniff_adapter(FX / "codex_main.jsonl", ads).name == "codex"
    assert sniff_adapter(FX / "claude_main.jsonl", ads).name == "claude"


def test_generic_adapter_maps_declared_fields_and_leaves_rest_na(tmp_path):
    spec = {"runtime": "custom", "session": {"id": "sid"}, "rules": [
        {"when": {"kind": "llm"}, "emit": "model_call", "map": {"model": "m", "input": "u.in", "output": "u.out"}},
        {"when": {"kind": "tool"}, "emit": "tool_call", "map": {"name": "n", "call_id": "id", "args": "a"}},
        {"when": {"kind": "res"}, "emit": "tool_result", "map": {"call_id": "id", "is_error": "err"}}]}
    log = tmp_path / "x.jsonl"
    log.write_text("\n".join(json.dumps(r) for r in [
        {"sid": "S", "kind": "llm", "m": "foo", "u": {"in": 3, "out": 4}},
        {"kind": "tool", "n": "grep", "id": "1", "a": {"q": 1}}, {"kind": "res", "id": "1", "err": True}, "garbage"]) + "\nnot json\n")
    s = GenericAdapter(spec).parse(log)
    assert s.id == "S" and s.model_calls[0].input == 3 and s.model_calls[0].cost_usd is None
    assert s.tool_calls[0].is_error is True and s.bad_lines == 1


def test_generic_adapter_rejects_bad_spec():
    import pytest
    with pytest.raises(ValueError):
        GenericAdapter({"runtime": "x", "rules": [{"emit": "run_shell"}]})


def test_analysis_marks_missing_metrics_na_and_report_hides_content(capsys):
    ads = builtin_adapters()
    sessions = [ads["claude"].parse(FX / "claude_main.jsonl"), ads["omp"].parse(FX / "omp_main.jsonl")]
    a = analyze(sessions)
    assert a["by_runtime"]["claude"]["cost_usd"]["value"] is None
    assert a["by_runtime"]["omp"]["cost_usd"]["value"] is not None
    assert a["totals"]["cost_usd"]["coverage"] == "3/5"  # partial coverage is visible, not hidden
    assert cli.main(["trace", "--path", str(FX), "--format", "json"]) == 0
    out = capsys.readouterr().out
    assert "SECRET" not in out
    assert cli.main(["trace", "--path", str(FX)]) == 0
    md = capsys.readouterr().out
    assert "N/A" in md and "SECRET" not in md


def test_generic_dedupe_counts_streamed_response_once(tmp_path):
    spec = {"runtime": "c", "rules": [{"when": {"k": "a"}, "emit": "model_call", "dedupe": "id", "map": {"input": "u"}}]}
    log = tmp_path / "x.jsonl"
    log.write_text("\n".join(json.dumps(r) for r in [{"k": "a", "id": "1", "u": 5}] * 3 + [{"k": "a", "id": "2", "u": 7}]))
    assert tot(GenericAdapter(spec).parse(log).model_calls, "input") == 12


def _json_trace(capsys, *argv):
    assert cli.main(["trace", "--format", "json", *argv]) == 0
    return json.loads(capsys.readouterr().out)


def test_selecting_parent_file_brings_subagent_logs(capsys):
    a = _json_trace(capsys, "--runtime", "omp", "--path", str(FX / "omp_main.jsonl"))
    assert a["scope"]["sessions"] == 2 and a["scope"]["subagent_sessions"] == 1
    assert a["totals"]["input_tokens"]["value"] == 118  # 111 parent + 7 child
    assert a["scope"]["totals_complete"] is True


def test_excluding_subagents_marks_totals_incomplete(capsys):
    a = _json_trace(capsys, "--runtime", "omp", "--path", str(FX / "omp_main.jsonl"), "--no-include-subagents")
    assert a["totals"]["input_tokens"]["value"] == 111
    assert a["scope"]["totals_complete"] is False and a["scope"]["subagents_excluded"] is True
    assert cli.main(["trace", "--runtime", "omp", "--path", str(FX / "omp_main.jsonl"), "--no-include-subagents"]) == 0
    assert "lower bound" in capsys.readouterr().out


def test_limit_does_not_drop_children_of_selected_parent(tmp_path, capsys):
    import os, shutil
    base = tmp_path / "s"
    (base / "omp_main").mkdir(parents=True)
    shutil.copy(FX / "omp_main.jsonl", base)
    shutil.copy(FX / "omp_main" / "Helper.jsonl", base / "omp_main")
    os.utime(base / "omp_main" / "Helper.jsonl", (1, 1))  # child is oldest: --limit 1 alone would drop it
    a = _json_trace(capsys, "--runtime", "omp", "--path", str(base), "--limit", "1")
    assert a["scope"]["subagent_sessions"] == 1 and a["totals"]["input_tokens"]["value"] == 118


def test_parent_that_spawned_tasks_without_child_logs_is_flagged(tmp_path, capsys):
    p = tmp_path / "solo.jsonl"
    rows = [{"type": "session", "version": 3, "id": "solo", "timestamp": "2026-01-01T00:00:00Z"},
            {"type": "message", "id": "1", "timestamp": "2026-01-01T00:00:01Z", "message": {
                "role": "assistant", "model": "m", "stopReason": "toolUse",
                "usage": {"input": 5, "output": 1, "cacheRead": 0, "cacheWrite": 0, "cost": {"total": 0.1}},
                "content": [{"type": "toolCall", "id": "t", "name": "task", "arguments": {}}]}}]
    p.write_text("\n".join(json.dumps(r) for r in rows))
    a = _json_trace(capsys, "--runtime", "omp", "--path", str(p))
    assert a["scope"]["totals_complete"] is False and a["scope"]["sessions_missing_subagent_logs"] == 1
    assert "subagent-logs-missing" in {f["id"] for f in a["findings"]}


def test_bundled_skill_copy_is_current_and_runs_standalone(tmp_path):
    import shutil, subprocess, sys
    root = Path(__file__).parents[1]
    chk = subprocess.run([sys.executable, str(root / "scripts" / "build_skill.py"), "--check"], capture_output=True, text=True)
    assert chk.returncode == 0, chk.stdout  # run `python scripts/build_skill.py` after editing src/
    lone = tmp_path / "skivaro"
    shutil.copytree(root / "skills" / "skivaro", lone)
    r = subprocess.run([sys.executable, str(lone / "scripts" / "skivaro.py"), "trace", "--runtime", "omp",
                        "--path", str(FX / "omp_main.jsonl"), "--format", "json"],
                       capture_output=True, text=True, env={"PATH": "/usr/bin"}, cwd=tmp_path)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["totals"]["input_tokens"]["value"] == 118
    assert not list(lone.rglob("__pycache__"))  # nothing written into the skill folder


def _write(tmp_path, name, rows):
    p = tmp_path / name
    p.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    return p


def test_tool_duration_target_and_command_on_fixtures():
    ads = builtin_adapters()
    omp = ads["omp"].parse(FX / "omp_main.jsonl")
    assert [t.duration_ms for t in omp.tool_calls] == [1000.0, 1500.0]
    assert omp.tool_calls[0].target == "/home/u/.skills/demo-skill/SKILL.md" and omp.tool_calls[0].command is None
    assert omp.tool_calls[1].command == "false" and omp.tool_calls[1].target is None
    cl = ads["claude"].parse(FX / "claude_main.jsonl")
    assert round(cl.tool_calls[0].duration_ms) == 800 and cl.tool_calls[1].duration_ms is None
    assert cl.tool_calls[1].command == "ls"
    cx = ads["codex"].parse(FX / "codex_main.jsonl")
    assert cx.tool_calls[0].duration_ms == 500.0 and cx.tool_calls[0].command == "cat /s/demo-skill/SKILL.md"


def test_command_is_capped_and_exec_cmd_key_is_read(tmp_path):
    p = _write(tmp_path, "rollout.jsonl", [
        {"timestamp": "2026-01-01T00:00:00Z", "type": "response_item", "payload": {
            "type": "function_call", "name": "exec_command", "call_id": "a",
            "arguments": json.dumps({"cmd": "x" * 500})}},
        {"timestamp": "2026-01-01T00:00:01Z", "type": "response_item", "payload": {
            "type": "custom_tool_call", "name": "apply_patch", "call_id": "b",
            "input": "*** Begin Patch\n*** Update File: src/a.py\n@@\n-x\n+y\n*** End Patch"}}])
    s = builtin_adapters()["codex"].parse(p)
    assert len(s.tool_calls[0].command) == 300 and s.tool_calls[0].target is None
    assert s.tool_calls[1].target == "src/a.py" and s.tool_calls[1].command is None


def test_compactions_counted_per_runtime(tmp_path):
    ads = builtin_adapters()
    cl = _write(tmp_path, "c.jsonl", [
        {"type": "summary", "summary": "s", "leafUuid": "1"},
        {"type": "user", "isCompactSummary": True, "timestamp": "2026-01-01T00:00:00Z", "message": {"role": "user", "content": "x"}},
        {"type": "user", "timestamp": "2026-01-01T00:00:01Z", "message": {"role": "user", "content": "y"}}])
    assert ads["claude"].parse(cl).compactions == 2
    assert ads["claude"].parse(FX / "claude_main.jsonl").compactions == 0
    om = _write(tmp_path, "o.jsonl", [{"type": "session", "version": 3, "id": "x"}, {"type": "compaction", "id": "c"},
                                      {"type": "compaction", "id": "d"}])
    assert ads["omp"].parse(om).compactions == 2
    cx = _write(tmp_path, "r.jsonl", [{"type": "compacted", "payload": {}}, {"type": "event_msg", "payload": {"type": "context_compacted"}}])
    assert ads["codex"].parse(cx).compactions == 1  # the two events mark one compaction
    assert ads["codex"].parse(FX / "codex_main.jsonl").compactions == 0


def test_reference_reads_collect_skill_relative_paths(tmp_path):
    p = _write(tmp_path, "o.jsonl", [
        {"type": "session", "version": 3, "id": "x"},
        {"type": "message", "timestamp": "2026-01-01T00:00:01Z", "message": {"role": "assistant", "content": [
            {"type": "toolCall", "id": "1", "name": "read", "arguments": {"path": "/h/.skills/demo/references/a.md"}},
            {"type": "toolCall", "id": "2", "name": "bash", "arguments": {"command": "python /h/.skills/demo/scripts/run.py --x"}},
            {"type": "toolCall", "id": "3", "name": "read", "arguments": {"path": "/h/.skills/demo/references/a.md"}}]}}])
    s = builtin_adapters()["omp"].parse(p)
    assert s.reference_reads == ["demo/references/a.md", "demo/scripts/run.py"]


def test_generic_adapter_maps_duration_target_command_and_compaction(tmp_path):
    spec = {"runtime": "custom", "rules": [
        {"when": {"k": "t"}, "emit": "tool_call",
         "map": {"name": "n", "call_id": "id", "args": "a", "duration_ms": "d", "target": "f", "command": "c"}},
        {"when": {"k": "z"}, "emit": "compaction"}]}
    p = _write(tmp_path, "g.jsonl", [{"k": "t", "n": "run", "id": "1", "a": {}, "d": 12, "f": "x.py", "c": "make"}, {"k": "z"}])
    ad = GenericAdapter(spec)
    s = ad.parse(p)
    t = s.tool_calls[0]
    assert (t.duration_ms, t.target, t.command, s.compactions) == (12.0, "x.py", "make", 1)
    assert ad.capabilities["compaction"] is True
    assert GenericAdapter({"runtime": "x", "rules": []}).parse(p).compactions is None


def test_codex_code_mode_exec_wrapper_yields_command(tmp_path):
    p = _write(tmp_path, "rollout.jsonl", [{"timestamp": "2026-01-01T00:00:00Z", "type": "response_item", "payload": {
        "type": "custom_tool_call", "name": "exec", "call_id": "a",
        "input": 'const r = await tools.exec_command({cmd:"pytest -q && echo \\"ok\\"", yield_time_ms: 1});'}}])
    assert builtin_adapters()["codex"].parse(p).tool_calls[0].command == 'pytest -q && echo "ok"'


def test_codex_tool_results_codemode_fixture():
    ad = builtin_adapters()["codex"]
    s = ad.parse(FX / "codex_codemode.jsonl")
    assert [(t.name, t.is_error) for t in s.tool_calls] == [
        ("exec", False), ("exec", True), ("exec_command", True), ("shell_command", False),
        ("write_stdin", None), ("web_search", None)]
    assert s.tool_calls[0].command == "pytest -q" and s.tool_calls[2].command == "cat /s/demo-skill/SKILL.md"
    assert s.tool_calls[0].duration_ms == 1000.0
    assert [r.skill for r in s.skill_reads] == ["demo-skill"]
    assert (len(s.model_calls), s.compactions) == (1, 1)
    assert (s.model_calls[0].input, s.model_calls[0].cache_read) == (60, 40)


def test_first_user_prompt_per_runtime(tmp_path):
    ad = builtin_adapters()
    assert ad["codex"].first_user_prompt(FX / "codex_codemode.jsonl") == "refactor the parser"
    c = _write(tmp_path, "c.jsonl", [
        {"type": "user", "isMeta": True, "message": {"role": "user", "content": "<local-command-caveat>x"}},
        {"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "content": "r"}]}},
        {"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": "fix the bug"}]}}])
    assert ad["claude"].first_user_prompt(c) == "fix the bug"
    o = _write(tmp_path, "o.jsonl", [
        {"type": "session", "version": 3, "id": "x"},
        {"type": "message", "message": {"role": "assistant", "content": []}},
        {"type": "message", "message": {"role": "user", "content": [{"type": "text", "text": "hello omp"}]}}])
    assert ad["omp"].first_user_prompt(o) == "hello omp"
    assert ad["omp"].first_user_prompt(FX / "claude_main.jsonl") is None
