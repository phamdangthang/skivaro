from agent_eval.report import dashboard
from agent_eval.report import report


def _sections(**parts):
    return {s.get("id"): s for s in dashboard.sections({"kind": "report", **parts}, "full")[1] if s.get("id")}


def test_trigger_rates_preserve_missing_denominators_and_coverage():
    bench = {"tables": {"trigger": {"n": 2, "status": "calculated", "precision": 1.0, "recall": 1.0,
        "accuracy": 1.0, "f1": 1.0, "false_positive_rate": None, "false_negative_rate": 0.0,
        "true_positives": 2, "false_positives": 0, "true_negatives": 0, "false_negatives": 0,
        "positives": 2, "negatives": 0, "excluded_runs": 1}}}
    sec = _sections(bench=bench)["trigger"]
    rows = {r[0]: r for r in sec["rows"]}
    assert rows["False positive rate"][1:4] == ["N/A (no negative (should-not-trigger) cases)", "unavailable", "n=2"]
    assert rows["False negative rate"][1] == "0.0%"
    assert "1 run(s) excluded" in sec["notes"][0]
    assert next(r for r in sec["records"] if r["metric"] == "trigger_false_positive_rate")["value"] is None


def test_observed_and_theoretical_reliability_are_distinct():
    bench = {"tables": {"reliability": {"current": {
        "observed": {"k": {"3": {"cells": 0, "pass_at_k": None, "pass_hat_k": None}},
                     "cells": 1, "repeated_cells": 0, "max_repeats": 1, "pass_variance": None},
        "simulated": {"assumption": "independent runs", "p": 0.5,
                      "k": {"3": {"pass_at_k": 0.875, "pass_hat_k": 0.125}}}}}}}
    secs = _sections(bench=bench)
    observed, simulated = secs["reliability_observed"], secs["reliability_simulated"]
    assert observed["records"][0]["status"] == "not_tested"
    assert observed["rows"][0][3:6] == ["N/A", "N/A", "not_tested"]
    assert simulated["rows"][0][3:6] == ["87.5%", "12.5%", "simulated"]
    assert "NOT observed" in simulated["title"] and "independent runs" in simulated["notes"][0]


def test_trace_metric_provenance_and_unavailable_values():
    trace = {"metrics": [
        {"metric": "latency_p50", "label": "Latency p50", "value": 10, "unit": "ms", "status": "measured", "coverage": "2/3", "source": "trace timestamps"},
        {"metric": "latency_p95", "label": "Latency p95", "value": None, "unit": "ms", "status": "unavailable", "coverage": "2/3", "source": "trace timestamps"},
        {"metric": "repeated_read_rate", "label": "Repeated read rate", "value": None, "unit": "%", "status": "unavailable", "sample_size": 3, "source": "missing paths"},
        {"metric": "agent_total_tokens", "label": "Agent tokens", "value": None, "unit": "tokens", "status": "unavailable", "target": "worker", "sample_size": 1, "source": "trace"},
    ]}
    secs = _sections(trace=trace)
    assert secs["trace_percentiles"]["rows"][0][1:3] == ["10 ms", "N/A"]
    assert secs["trace_behavior"]["rows"][0][1:] == ["N/A", "unavailable", "n=3", "missing paths"]
    assert secs["trace_agents"]["records"][0]["agent_total_tokens"]["status"] == "unavailable"
    md = report.metrics_md(trace["metrics"])
    assert "| Source |" in md and "missing paths" in md and "unavailable" in md


def test_semantic_findings_and_all_citations_survive_both_renderers():
    findings = [{"id": "instruction-semantic-conflict", "title": f"Conflict {i}", "status": "suspected",
                 "severity": "medium", "detail": f"Conflicting directions {i}",
                 "evidence": [f"first-{i}.md:1", f"second-{i}.md:2"]} for i in range(7)]
    bundle = {"audit": {"findings": findings}}
    for text in (dashboard.render_md(bundle), dashboard.render_text(bundle, width=100, unicode=False)):
        for i in range(7):
            assert f"Conflict {i}" in text and f"Conflicting directions {i}" in text
            assert f"first-{i}.md:1" in text and f"second-{i}.md:2" in text
