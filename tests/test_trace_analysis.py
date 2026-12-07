import json

from agent_eval.trace.pricing import AS_OF
from agent_eval.trace.pricing import estimate
from agent_eval.trace.pricing import load
from agent_eval.trace.pricing import normalize
from agent_eval.schema import ModelCall
from agent_eval.schema import Session
from agent_eval.schema import SkillRead
from agent_eval.schema import ToolCall
from agent_eval.trace.trace_analysis import analyze


def tc(name, i, target=None, command=None, err=None, h=None, dur=None):
    return ToolCall("s", f"log:{i}", name, call_id=str(i), ts=float(i), args_hash=h or f"{name}{target}{command}{i}",
                    is_error=err, target=target, command=command, duration_ms=dur)


def sess(tools=(), calls=(), **kw):
    return Session(id=kw.pop("id", "s"), runtime="omp", path="/x/s.jsonl", model_calls=list(calls), tool_calls=list(tools), **kw)


def mc(i=0, **kw):
    kw.setdefault("input", 10)
    kw.setdefault("output", 5)
    return ModelCall("s", f"log:m{i}", model=kw.pop("model", "m-unknown"), **kw)


def run(*sessions, **kw):
    r = analyze(list(sessions), **kw)
    json.dumps(r)
    return r, {(m["metric"], m["target"]): m for m in r["metrics"]}


def fids(r):
    return [f["id"] for f in r["findings"]]


def test_empty_log_data_is_unavailable_never_zero():
    r, m = run(sess([tc("read", 1, "a")], [mc(input=None, output=None)]))
    assert r["kind"] == "trace"
    assert m["input_tokens", None]["status"] == "unavailable" and m["input_tokens", None]["value"] is None
    assert m["estimated_cost_usd", None]["status"] == "unavailable"
    assert m["compactions", None]["status"] == "unavailable"
    assert m["tool_failure_rate", None]["value"] is None and m["tool_time_s", None]["status"] == "unavailable"
    assert m["retry_success_rate", None]["status"] == "not_applicable"
    assert m["verification_after_edit_rate", None]["status"] == "not_applicable"
    t = m["task_success_rate", None]
    assert t["value"] is None and t["status"] == "not_tested" and t["source"] == "needs bench ground truth"


def test_token_cost_metrics_and_log_cost_stays_measured():
    s = sess(calls=[mc(0, input=100, output=10, cache_read=1000, cache_write=50, cost_usd=0.5, ttft_ms=200, duration_ms=1000),
                    mc(1, input=300, output=20, cost_usd=0.25, ttft_ms=400, duration_ms=3000)],
             start=0.0, end=60.0, compactions=2)
    s2 = sess(calls=[mc(2, input=10, output=1)], start=0.0, end=40.0, compactions=1, id="s2")
    r, m = run(s, s2)
    assert m["input_tokens", None]["value"] == 410 and m["cache_read_tokens", None]["value"] == 1000
    assert m["cache_read_tokens", None]["coverage"] == "1/3"
    c = m["estimated_cost_usd", None]
    assert (c["value"], c["status"], c["source"]) == (0.75, "measured", "runtime log, list-price estimate")
    assert m["peak_context_tokens", None]["value"] == 1150 and m["peak_context_tokens", None]["status"] == "calculated"
    assert m["avg_peak_context_tokens", None]["value"] == round((1150 + 10) / 2)
    assert m["compactions", None]["value"] == 3 and m["compactions", None]["status"] == "measured"
    assert m["avg_ttft_ms", None]["value"] == 300.0
    assert m["total_execution_s", None]["value"] == 100.0 and m["model_time_s", None]["value"] == 4.0
    assert m["tokens_per_session", None]["value"] == round((100 + 10 + 1000 + 50 + 300 + 20 + 11) / 2)


def test_pricing_estimate_only_where_log_has_no_cost():
    s = sess(calls=[mc(0, model="claude-sonnet-4-5-20250929", input=1_000_000, output=1_000_000),
                    mc(1, model="anthropic/claude-sonnet-4.5", input=0, output=0, cost_usd=1.0)])
    r, m = run(s)
    c = m["estimated_cost_usd", None]
    assert c["status"] == "estimated" and round(c["value"], 4) == 19.0  # 3 + 15 estimated, 1.0 logged
    assert AS_OF in c["source"] and c["coverage"] == "2/2"
    r2, m2 = run(s, pricing={})  # empty table: nothing to estimate, only the logged cost remains
    assert m2["estimated_cost_usd", None]["status"] == "measured" and m2["estimated_cost_usd", None]["value"] == 1.0
    # per-runtime / per-model / totals tables use the same estimate and say how many calls were estimated
    for row in (r["totals"], *r["by_runtime"].values()):
        assert round(row["cost_usd"]["value"], 4) == 19.0 and row["cost_usd"]["estimated"] == 1
    assert r2["totals"]["cost_usd"] == {"value": 1.0, "coverage": "1/2", "estimated": 0}


def test_pricing_table_lookup_override_and_unknowns(tmp_path):
    t = load(None)
    assert estimate(mc(model="gpt-5-mini-2025-08-07", input=1_000_000, output=1_000_000), t) == 2.25
    assert estimate(mc(model="gpt-5-codex", input=1_000_000, output=0, cache_read=1_000_000), t) == 1.25 + 0.125
    assert estimate(mc(model="o3-mini", input=1_000_000, output=0), t) is None  # not priced as o3
    assert estimate(mc(model="gpt-5.5-pro", input=1_000_000, output=0), t) is None  # not priced as gpt-5.5
    assert estimate(mc(model="claude-opus-4-6[1m]", input=1_000_000, output=0), t) == 5.0
    assert estimate(mc(model="my-private-model"), t) is None
    assert estimate(mc(model="gpt-5", input=None), t) is None
    assert normalize("Anthropic/Claude-Opus-4.5-20251101") == "claude-opus-4-5"
    p = tmp_path / "p.json"
    p.write_text(json.dumps({"my-private": {"input": 1, "output": 2}, "gpt-5": {"input": 10, "output": 10, "cache_read": 0}}))
    t2 = load(str(p))
    assert estimate(mc(model="my-private", input=1_000_000, output=1_000_000), t2) == 3.0
    assert estimate(mc(model="my-private-v2", input=1_000_000, output=1_000_000), t2) is None
    assert estimate(mc(model="gpt-5", input=1_000_000, output=0, cache_read=5_000_000), t2) == 10.0


def test_tool_counts_failure_rate_and_categories():
    tools = [tc("read", 1, "a", err=False), tc("bash", 2, command="ls", err=True), tc("edit", 3, "a", err=False),
             tc("grep", 4, err=None, dur=500)]
    r, m = run(sess(tools))
    assert m["total_tool_calls", None]["value"] == 4 and m["successful_tool_calls", None]["value"] == 2
    assert m["failed_tool_calls", None]["value"] == 1 and m["tool_failure_rate", None]["value"] == 33.3
    assert m["tool_failure_rate", None]["coverage"] == "3/4"
    assert m["tool_time_s", None]["value"] == 0.5 and m["tool_time_s", None]["coverage"] == "1/4"
    assert r["tools_by_category"]["exec"] == {"calls": 1, "failures": 1}
    assert r["tools_by_category"]["search"] == {"calls": 1, "failures": None}
    assert m["calls_per_category", "read"]["value"] == 1


def test_duplicates_reads_respect_edits_and_searches():
    tools = [tc("read", 1, "a", h="r"), tc("read", 2, "a", h="r"),  # duplicate read
             tc("edit", 3, "a"), tc("read", 4, "a", h="r2"),  # after an edit: not a duplicate
             tc("read", 5, "b", h="rb"), tc("edit", 6, None), tc("read", 7, "b", h="rb"),  # unknown edit target resets
             tc("grep", 8, h="g"), tc("grep", 9, h="g"), tc("grep", 10, h="g")]
    r, m = run(sess(tools))
    assert m["duplicate_file_reads", None]["value"] == 1
    assert m["duplicate_searches", None]["value"] == 2
    assert m["duplicate_tool_calls", None]["value"] == 1 + 2 + 1  # read x3 'r', grep x3 'g' -> (2+2); r:'a' twice only
    assert "tool-duplicate-file-read" not in fids(r)  # needs >= 3 occurrences


def test_duplicate_file_read_finding_aggregates_without_paths():
    tools = [tc("read", i, "secret/path.py", h="r") for i in range(1, 6)]
    r, _ = run(sess(tools))
    f = next(f for f in r["findings"] if f["id"] == "tool-duplicate-file-read")
    assert (f["status"], f["severity"], f["evidence_type"]) == ("suspected", "low", "trace")
    assert f["evidence"][0] == "log:2" and "secret" not in json.dumps(f)


def test_retry_count_success_and_retry_loop_finding():
    tools = [tc("bash", 1, command="a", err=True), tc("bash", 2, command="b", err=True),
             tc("bash", 3, command="c", err=True), tc("bash", 4, command="d", err=False),
             tc("read", 5, "x", err=True), tc("grep", 6), tc("grep", 7), tc("grep", 8), tc("read", 9, "x", err=False)]
    r, m = run(sess(tools))
    assert m["retry_count", None]["value"] == 3  # bash1->2, bash2->3, bash3->4 ; read5 retry is 4 calls away
    assert m["retry_success_rate", None]["value"] == 33.3
    f = [f for f in r["findings"] if f["id"] == "tool-retry-loop"]
    assert len(f) == 1 and f[0]["severity"] == "medium" and f[0]["status"] == "suspected" and f[0]["evidence"] == ["log:3"]


def test_loop_stuck_and_interrupted():
    loop = [tc("bash", i, command="x", h="same") for i in range(1, 6)]
    r, m = run(sess(loop))
    assert m["loop_incidents", None]["value"] == 1 and m["loop_incidents", None]["status"] == "inferred"
    assert "reliability-loop" in fids(r)
    four = [tc("bash", i, command="x", h="same") for i in range(1, 5)]
    assert "reliability-loop" not in fids(run(sess(four))[0])
    stuck = [tc("read", i, "same.py", h=f"h{i}") for i in range(1, 16)]
    r, m = run(sess(stuck))
    assert m["stuck_sessions", None]["value"] == 1
    r, m = run(sess(stuck[:14]))
    assert m["stuck_sessions", None]["value"] == 0
    r, m = run(sess(stuck[:14] + [tc("edit", 15, "same.py"), *[tc("read", i, "same.py", h=f"h{i}") for i in range(16, 30)]]))
    assert m["stuck_sessions", None]["value"] == 0  # edits break the run
    ended = [tc("bash", 1, command="a", err=False), tc("bash", 2, command="b", err=None)]
    r, m = run(sess(ended))
    assert m["interrupted_sessions", None]["value"] == 1 and "reliability-interrupted" in fids(r)
    # a runtime that never reports results for that tool is not flagged
    assert run(sess([tc("update_plan", 1)]))[1]["interrupted_sessions", None]["value"] == 0


def test_verification_after_edit_rate_and_finding():
    ok = sess([tc("edit", 1, "a"), tc("bash", 2, command="pytest -q", err=False)], id="ok")
    bad = sess([tc("edit", 1, "a"), tc("bash", 2, command="ls", err=False), tc("bash", 3, command="echo", err=False)], id="bad")
    early = sess([tc("bash", 1, command="pytest"), tc("edit", 2, "a")], id="early")  # check BEFORE the edit does not count
    r, m = run(ok, bad, early)
    v = m["verification_after_edit_rate", None]
    assert (v["value"], v["status"], v["sample_size"]) == (33.3, "inferred", 3)
    f = [f for f in r["findings"] if f["id"] == "adherence-no-verification"]
    assert len(f) == 1 and f[0]["severity"] == "low" and "pytest" not in json.dumps(f)
    # edits but no command text in the log -> unavailable, no finding
    r2, m2 = run(sess([tc("edit", 1, "a")]))
    assert m2["verification_after_edit_rate", None]["status"] == "unavailable" and "adherence-no-verification" not in fids(r2)


def test_high_context_finding_threshold():
    r, m = run(sess(calls=[mc(0, input=1000, cache_read=149_000)]))
    assert "cost-high-context" not in fids(r)
    r, m = run(sess(calls=[mc(0, input=1000, cache_read=100_000, cache_write=50_001)]))
    f = next(f for f in r["findings"] if f["id"] == "cost-high-context")
    assert f["severity"] == "low" and f["status"] == "suspected" and f["evidence"] == ["/x/s.jsonl"]
    assert m["peak_context_tokens", None]["value"] == 151_001


def test_reliability_dict_failed_model_calls_and_partial_coverage():
    s = sess([tc("bash", 1, command="a", err=True), tc("read", 2, "a", err=None)],
             [mc(0, is_error=True), mc(1, is_error=False)], bad_lines=2)
    r, m = run(s)
    assert r["reliability"]["failed_model_calls"] == 1 and r["reliability"]["sessions_with_errors"] == 1
    notes = " ".join(r["reliability"]["partial_coverage"])
    assert "1/2 calls" in notes and "2 malformed" in notes
    assert m["failed_model_calls", None]["value"] == 1


def test_skill_activation_and_reference_loading_frequency():
    a = sess(id="a", skill_reads=[SkillRead("a", "l:1", "demo", "skill_tool")], reference_reads=["demo/references/x.md"])
    b = sess(id="b", skill_reads=[SkillRead("b", "l:1", "demo", "file_read")])
    c = sess(id="c", reference_reads=["demo/references/y.md"])  # reads references but never activated: not counted
    r, m = run(a, b, c)
    assert m["skill_activations", "demo"]["value"] == 2 and m["skill_activations", "demo"]["status"] == "inferred"
    f = m["reference_loading_frequency", "demo"]
    assert (f["value"], f["sample_size"], f["group"]) == (50.0, 2, "context_efficiency")
    assert m["reference_reads", None]["value"] == 2


def test_skill_usage_counts_tokens_after_first_activation_and_scope_window():
    calls = [mc(0), mc(1), mc(2, input=1, output=2, cache_read=3, cache_write=4)]
    calls[0].source_ref, calls[1].source_ref, calls[2].source_ref = "/x/s.jsonl:2", "/x/s.jsonl:6", "/x/s.jsonl:9"
    reads = [SkillRead("s", "/x/s.jsonl:4", "alpha", "skill_tool"), SkillRead("s", "/x/s.jsonl:7", "alpha", "file_read"),
             SkillRead("s", "/x/s.jsonl:8", "beta", "file_read")]
    a = sess(calls=calls, start=1_800_000_000.0, end=1_800_000_100.0)
    a.skill_reads, a.reference_reads = reads, ["alpha/references/x.md"]
    b = sess(id="t", calls=[], start=1_800_000_200.0, end=1_800_000_300.0)
    b.path = "/x/t.jsonl"
    b.skill_reads = [SkillRead("t", "/x/t.jsonl:1", "alpha", "skill_tool")]
    r, _ = run(a, b, pricing={})
    u = {x["skill"]: x for x in r["skill_usage"]}
    assert (u["alpha"]["activations"], u["alpha"]["sessions"], u["alpha"]["reference_reads"]) == (3, 2, 1)
    assert u["alpha"]["tokens_after_activation"] == 15 + 10  # calls at lines 6 and 9 follow line 4
    assert u["beta"]["tokens_after_activation"] == 10 and u["alpha"]["cost_after_activation_usd"] is None
    assert u["alpha"]["status"] == "inferred"
    m = [x for x in r["metrics"] if x["metric"] == "skill_tokens_after_activation" and x["target"] == "alpha"]
    assert m and m[0]["value"] == 25 and m[0]["status"] == "inferred"
    assert r["scope"]["first_ts"] == 1_800_000_000.0 and r["scope"]["last_ts"] == 1_800_000_300.0
    assert r["scope"]["window"] == {"start": "2027-01-15T08:00:00Z", "end": "2027-01-15T08:05:00Z"}


def test_skill_usage_cost_prefers_log_then_none_without_pricing():
    c = mc(0, cost_usd=0.5)
    c.source_ref = "/x/s.jsonl:5"
    s = sess(calls=[c])
    s.skill_reads = [SkillRead("s", "/x/s.jsonl:1", "alpha")]
    assert run(s, pricing={})[0]["skill_usage"][0]["cost_after_activation_usd"] == 0.5
    assert run(sess(), pricing={})[0]["scope"]["window"] == {"start": None, "end": None}


def test_percentiles_steps_and_throughput_from_logged_durations():
    s = sess([tc("read", i, "a", dur=d) for i, d in enumerate([10, 20, 30, 40, 1000], 1)] + [tc("bash", 9, command="x")],
             [mc(i, duration_ms=100.0 * (i + 1)) for i in range(4)], start=0.0, end=1800.0)
    s2 = sess(calls=[mc(9)], id="s2", start=0.0, end=1800.0)
    _, m = run(s, s2)
    assert m["p50_tool_duration_ms", None]["value"] == 30 and m["p95_tool_duration_ms", None]["value"] == 1000
    assert m["p50_tool_duration_ms", None]["coverage"] == "5/6"
    assert m["p50_model_latency_ms", None]["value"] == 200 and m["p95_model_latency_ms", None]["value"] == 400
    assert m["p95_model_latency_ms", None]["coverage"] == "4/5"
    assert m["p95_session_duration_s", None]["value"] == 1800
    assert m["execution_steps", None]["value"] == 5 + 6 and m["execution_steps", None]["status"] == "calculated"
    assert m["session_throughput_per_hour", None]["value"] == 2.0  # 2 sessions / 1 active hour


def test_performance_metrics_unavailable_not_zero_and_memory_not_tested():
    _, m = run(sess([tc("read", 1, "a")], [mc()]))
    for k in ("p50_model_latency_ms", "p95_tool_duration_ms", "p50_session_duration_s", "session_throughput_per_hour"):
        assert m[k, None]["value"] is None and m[k, None]["status"] == "unavailable", k
    assert m["peak_memory_mb", None]["value"] is None and m["peak_memory_mb", None]["status"] == "not_tested"
    r, m = run(sess())
    assert m["execution_steps", None]["value"] is None and m["execution_steps", None]["status"] == "unavailable"


def test_subagent_only_sessions_have_no_throughput():
    _, m = run(sess(is_subagent=True, start=0.0, end=60.0))
    assert m["session_throughput_per_hour", None]["status"] == "unavailable"


def test_repeated_read_rate_invalidated_by_edits_and_distinct_ranges():
    tools = [tc("read", 1, "a", h="r"), tc("read", 2, "a", h="r"),  # repeat
             tc("read", 3, "a", h="r-range2"),  # other range: not a repeat
             tc("edit", 4, "a"), tc("read", 5, "a", h="r"),  # after edit of a: fresh
             tc("read", 6, "b", h="b"), tc("edit", 7, "a"), tc("read", 8, "b", h="b"),  # edit of a does not reset b
             tc("read", 9, "c", h="c", err=True), tc("read", 10, "c", h="c", err=True)]  # failed reads ignored
    _, m = run(sess(tools))
    rr = m["repeated_read_rate", None]
    assert rr["status"] == "calculated" and rr["sample_size"] == 6 and rr["value"] == round(100 * 2 / 6, 1)
    # targetless edit invalidates every file
    _, m = run(sess([tc("read", 1, "a", h="r"), tc("edit", 2), tc("read", 3, "a", h="r")]))
    assert m["repeated_read_rate", None]["value"] == 0.0


def test_repeated_read_rate_states_without_reads_or_paths():
    _, m = run(sess([tc("bash", 1, command="ls")]))
    assert m["repeated_read_rate", None]["status"] == "not_applicable" and m["repeated_read_rate", None]["value"] is None
    _, m = run(sess([tc("read", 1)]))
    assert m["repeated_read_rate", None]["status"] == "unavailable" and m["repeated_read_rate", None]["value"] is None


def test_per_agent_totals_and_unattributed_subagents():
    a1 = sess([tc("read", 1, "a")], [mc(0, input=100, output=10, cost_usd=0.5)], id="a1", is_subagent=True,
              agent_name="explorer", start=0.0, end=30.0)
    a2 = sess([], [mc(1, input=50, output=5, cache_read=45, cost_usd=0.25)], id="a2", is_subagent=True,
              agent_name="explorer", start=0.0)
    a3 = sess([], [mc(2)], id="a3", is_subagent=True)  # no agent name
    _, m = run(sess(calls=[mc(3)]), a1, a2, a3)
    assert m["agent_total_tokens", "explorer"]["value"] == 210 and m["agent_sessions", "explorer"]["value"] == 2
    assert m["agent_model_requests", "explorer"]["value"] == 2 and m["agent_tool_calls", "explorer"]["value"] == 1
    assert (m["agent_cost_usd", "explorer"]["value"], m["agent_cost_usd", "explorer"]["status"]) == (0.75, "measured")
    assert m["agent_time_s", "explorer"]["value"] == 30.0 and m["agent_time_s", "explorer"]["coverage"] == "1/2"
    assert m["subagent_sessions_unattributed", None]["value"] == 1
    assert not any(k[1] is None and k[0].startswith("agent_") and k[0] != "agent_selection_accuracy" for k in m)


def test_no_agent_totals_without_subagents_and_semantic_metrics_not_tested():
    _, m = run(sess(calls=[mc()]))
    assert not any(k[0].startswith("agent_") and k[1] for k in m) and ("subagent_sessions_unattributed", None) not in m
    for k in ("unnecessary_delegation", "agent_selection_accuracy", "delegation_accuracy", "handoff_quality",
              "information_loss", "responsibility_overlap", "tool_selection_accuracy"):
        assert m[k, None]["value"] is None and m[k, None]["status"] == "not_tested", k
