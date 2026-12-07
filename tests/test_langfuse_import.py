import argparse
import json

import pytest

from agent_eval.integrations import langfuse_import


def test_trace_history_preserves_grounded_fields_and_unknowns():
    data = {"data": [{"id": "trace-1", "timestamp": "2026-01-01T00:00:00Z", "sessionId": "session-1",
                      "observations": [
                          {"id": "parent", "type": "SPAN", "name": "work", "level": "DEFAULT",
                           "startTime": "2026-01-01T00:00:01Z", "endTime": "2026-01-01T00:00:02Z",
                           "metadata": {"secret": "do-not-copy"}},
                          {"id": "child", "traceId": "trace-1", "type": "GENERATION",
                           "parentObservationId": "parent", "model": "example", "level": "ERROR",
                           "usageDetails": {"input": 5}, "input": "private prompt"}]}]}
    doc = langfuse_import.normalize(data, "export.json")
    parent, child = doc["observations"]
    assert doc["traces"][0]["source_ref"] == "export.json#/data/0"
    assert parent["type"] == "span" and parent["status"] is None and parent["usage"] is None
    assert parent["start_time"] == "2026-01-01T00:00:01Z"
    assert child["parent_id"] == "parent" and child["trace_id"] == "trace-1"
    assert child["status"] == "error" and child["usage"] == {"input": 5}
    assert child["source_ref"] == "export.json#/data/0/observations/1"
    assert "private prompt" not in json.dumps(doc) and "do-not-copy" not in json.dumps(doc)


def test_ingestion_batch_supports_out_of_order_observations_without_invented_times():
    batch = {"batch": [
        {"type": "generation-create", "timestamp": "2026-01-01T00:00:00Z",
         "body": {"id": "child", "traceId": "trace", "parentObservationId": "missing"}},
        {"type": "trace-create", "body": {"id": "trace"}},
    ]}
    doc = langfuse_import.normalize(batch)
    obs = doc["observations"][0]
    assert obs["parent_id"] == "missing" and obs["start_time"] is None
    assert obs["status"] is None and obs["usage"] is None
    assert doc["traces"][0]["id"] == "trace"


@pytest.mark.parametrize("data", [
    {"data": {}},
    {"id": "t", "observations": ["not an object"]},
    {"id": "t", "observations": [{"id": "o", "type": "GENERATION", "traceId": "other"}]},
    {"id": "t", "observations": [{"id": "o", "type": "SPAN", "startTime": "not a timestamp"}]},
    {"id": "t", "observations": [{"id": "o", "type": "SPAN", "startTime": "2026-01-02T00:00:00Z", "endTime": "2026-01-01T00:00:00Z"}]},
    {"id": "t", "observations": [{"id": "o", "type": "GENERATION", "usageDetails": {"input": -1}}]},
    {"batch": [{"type": "span-update", "body": {"id": "o"}}]},
    [{"id": "same"}, {"id": "same"}],
    {"id": "t", "observations": [{"id": "o", "type": "EVENT"}, {"id": "o", "type": "EVENT"}]},
])
def test_malformed_data_rejected(data):
    with pytest.raises(ValueError):
        langfuse_import.normalize(data)


def test_cli_reads_only_explicit_file_and_reports_invalid_json(tmp_path, capsys):
    parser = argparse.ArgumentParser()
    langfuse_import.register(parser.add_subparsers(required=True))
    path = tmp_path / "export.json"
    path.write_text('{"id": "trace"}', encoding="utf-8")
    args = parser.parse_args(["langfuse-import", str(path)])
    assert args.fn(args) == 0
    assert json.loads(capsys.readouterr().out)["traces"][0]["id"] == "trace"
    path.write_text('{"id": NaN}', encoding="utf-8")
    assert args.fn(args) == 2
    assert "error:" in capsys.readouterr().err


def test_cli_report_keeps_unknowns_and_evidence(tmp_path, capsys):
    parser = argparse.ArgumentParser()
    langfuse_import.register(parser.add_subparsers(required=True))
    path = tmp_path / "history.json"
    path.write_text(json.dumps({"id": "trace", "observations": [
        {"id": "span", "type": "SPAN", "name": "unclassified"},
        {"id": "g1", "type": "GENERATION", "usageDetails": {"input": 8}},
        {"id": "g2", "type": "GENERATION", "level": "ERROR", "parentObservationId": "span"},
    ]}), encoding="utf-8")
    args = parser.parse_args(["langfuse-import", str(path), "--format", "report"])
    assert args.fn(args) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["scope"]["completeness"] == "unknown"
    assert report["observation_counts"] == {"generation": 2, "span": 1, "event": 0}
    assert report["generation_usage"]["input"]["value"] == 8
    assert report["generation_usage"]["input"]["coverage"] == "1/2"
    assert report["generation_usage"]["output"]["value"] is None
    assert report["error_observations"]["value"] == 1
    assert report["observations"][0]["status"] is None
    assert report["observations"][2]["parent_id"] == "span"
    assert report["generation_usage"]["input"]["source_refs"] == [f"{path}#/observations/1"]
    assert "tools_by_category" not in report
