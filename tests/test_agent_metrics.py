import pytest

from agent_eval.trace import agent_metrics
from agent_eval.trace import telemetry
from agent_eval.schema import ModelCall
from agent_eval.schema import Session
from agent_eval.schema import ToolCall


def test_path_qualified_parents_and_observed_contributions():
    roots = [Session(id="same", runtime="omp", path=f"/logs/{n}/same.jsonl") for n in ("a", "b")]
    child = Session(id="worker", runtime="omp", path="/logs/b/same/worker.jsonl",
                    parent_id="same", is_subagent=True, agent_name="coder", start=1, end=4)
    child.tool_calls = [ToolCall("worker", "x:1", "read", is_error=True)]
    child.model_calls = [ModelCall("worker", "x:2", input=0, output=12), ModelCall("worker", "x:3")]
    result = agent_metrics.analyze([child, *roots])
    by_path = {row["path"]: row for row in result["agents"]}
    row = by_path[child.path]
    assert row["parent_session_event_id"] == by_path[roots[1].path]["session_event_id"]
    assert row["parent_session_event_id"] != by_path[roots[0].path]["session_event_id"]
    assert row["tool_calls"] == 1 and row["model_calls"] == 2
    assert row["tokens"]["input_tokens"] == {"value": 0, "coverage": "1/2"}
    assert row["tokens"]["output_tokens"] == {"value": 12, "coverage": "1/2"}
    assert row["tokens"]["reasoning_tokens"] == {"value": None, "coverage": "0/2"}
    assert row["duration_ms"] == 3000
    assert all(metric["value"] is None and metric["status"] == "not_tested" for metric in result["metrics"])


def test_parallel_overlap_uses_only_known_direct_sibling_intervals():
    root = Session("root", "x", "/root", start=0, end=10)
    def child(name, start, end):
        return Session(name, "x", "/" + name, parent_id="root", is_subagent=True, start=start, end=end)
    sessions = [root, child("a", 1, 5), child("b", 3, 7), child("c", 7, 9), child("d", None, None)]
    overlap = agent_metrics.analyze(sessions)["parallel_overlap"][0]
    assert overlap["sibling_pairs"] == 6
    assert overlap["known_interval_pairs"] == 3
    assert overlap["overlapping_pairs"] == 1
    assert overlap["pairwise_overlap_ms"] == 2000
    assert overlap["coverage"] == "3/6"
    sessions[1].end = None
    sessions[2].end = None
    overlap = agent_metrics.analyze(sessions)["parallel_overlap"][0]
    assert overlap["status"] == "unavailable" and overlap["pairwise_overlap_ms"] is None


def test_ambiguous_parent_not_guessed_and_invalid_document_rejected():
    roots = [Session("root", "custom", f"/{n}") for n in ("a", "b")]
    child = Session("child", "custom", "/c", is_subagent=True, parent_id="root")
    result = agent_metrics.analyze([*roots, child])
    row = result["agents"][-1]
    assert row["parent_session_event_id"] is None
    assert row["parent_session_id_reported"] == "root"
    assert not result["parallel_overlap"]
    doc = telemetry.normalize([child])
    doc["events"][0]["parent_event_id"] = "missing"
    with pytest.raises(ValueError, match="invalid normalized telemetry"):
        agent_metrics.analyze_events(doc)


def test_trace_dashboard_and_html_keep_coverage_and_unsupported_status():
    from agent_eval.report import dashboard
    from agent_eval.report import i18n
    from agent_eval.report import report_html
    from agent_eval.trace import trace_analysis

    root = Session("root", "x", "/root", start=0, end=10)
    a = Session("a", "x", "/a", is_subagent=True, parent_id="root", start=1, end=5)
    b = Session("b", "x", "/b", is_subagent=True, parent_id="root", start=3, end=7)
    a.model_calls = [ModelCall("a", "/a:1", input=10), ModelCall("a", "/a:2")]
    trace = trace_analysis.analyze([root, a, b])
    bundle = {"kind": "report", "trace": trace}
    sections = {s.get("id"): s for s in dashboard.sections(bundle)[1]}
    rows = sections["multi_agent_observations"]["rows"]
    assert ["/a", "/root", "input tokens", "10", "measured", "1/2"] in rows
    assert sections["multi_agent_overlap"]["rows"][0][1:] == ["1", "2,000", "calculated", "1/1"]
    assert ["information loss", "not_tested"] in sections["multi_agent_untested"]["rows"]
    view = report_html.build_view(bundle, lang="vi")["usage"]["multi_agent"]
    assert next(r for r in view["observations"] if r["path"] == "/a" and r["k"] == "input_tokens")["coverage"] == "1/2"
    assert view["overlap"][0]["value"] == 2000
    assert next(m for m in view["untested"] if m["id"] == "information_loss")["status"] == "not_tested"
    assert i18n.t("multi.information_loss", "vi") != i18n.t("multi.information_loss", "en")


def test_reversed_logged_interval_is_unavailable_in_trace():
    from agent_eval.trace import trace_analysis

    session = Session("root", "x", "/root", start=5, end=1)
    result = trace_analysis.analyze([session])
    assert result["multi_agent"]["agents"][0]["duration_ms"] is None


def test_many_sibling_pairs_count_partial_coverage_and_overlap():
    root = Session("root", "x", "/root")
    siblings = [Session(f"child{i}", "x", f"/{i}", is_subagent=True, parent_id="root",
                        start=0 if i < 80 else None, end=2 if i < 80 else None)
                for i in range(100)]
    overlap = agent_metrics.analyze([root, *siblings])["parallel_overlap"][0]
    assert overlap["sibling_pairs"] == 4950
    assert overlap["known_interval_pairs"] == overlap["overlapping_pairs"] == 3160
    assert overlap["pairwise_overlap_ms"] == 6_320_000
    assert overlap["coverage"] == "3160/4950"
