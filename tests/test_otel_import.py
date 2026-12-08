import copy
import json

import pytest

from agent_eval.integrations import otel_import
from agent_eval.schema import ModelCall, Session, SkillRead, ToolCall
from agent_eval.trace import telemetry


def _doc():
    root = Session(id="root", runtime="x", path="/l/root.jsonl", start=100.0, end=110.0)
    root.tool_calls = [ToolCall("root", "/l/root.jsonl:2", "Read", call_id="c1", ts=101.25, duration_ms=500.0, is_error=False),
                       ToolCall("root", "/l/root.jsonl:3", "Bash", call_id=None, ts=None, is_error=True)]
    root.model_calls = [ModelCall("root", "/l/root.jsonl:1", model="m", input=10, output=5, cache_read=2, cache_write=1,
                                  ts=100.5, duration_ms=250.0)]
    root.skill_reads = [SkillRead("root", "/l/root.jsonl:2", "demo", call_id="c1")]
    sub = Session(id="sub", runtime="x", path="/l/sub.jsonl", is_subagent=True, parent_id="root", agent_name="Helper")
    return telemetry.normalize([root, sub])


def _convert(otlp):
    return otel_import.convert([(otlp, "f.json")])


def test_round_trip_with_skivaro_export():
    src = _doc()
    out, skipped = _convert(telemetry.export_otlp(src))
    assert skipped == [] and telemetry.validate(out) == []
    a, b = ({e["event_id"]: e for e in d["events"]} for d in (src, out))
    assert a.keys() == b.keys()
    for k, e in a.items():
        o = b[k]
        for f in ("type", "session_id", "trace_id", "span_id", "parent_event_id", "parent_relation", "status",
                  "is_subagent", "ts", "end_ts"):
            assert o[f] == e[f], (k, f)
        if e["duration_ms"] is not None:
            assert o["duration_ms"] == pytest.approx(e["duration_ms"])
        if e["type"] != "session":
            assert o["name"] == e["name"]
    model = next(e for e in out["events"] if e["type"] == "model_call")["attributes"]
    assert model["input_tokens"] == 10 and model["cache_read_tokens"] == 2 and model["otel_input_tokens_total"] == 13
    bash = next(e for e in out["events"] if e["name"] == "Bash")
    assert bash["ts"] is None and bash["status"] == "error"


def test_foreign_sdk_span_keeps_unknowns_and_source_ref():
    otlp = {"resourceSpans": [{"scopeSpans": [{"spans": [
        {"traceId": "a" * 32, "spanId": "b" * 16, "name": "chat gpt", "startTimeUnixNano": "1700000000000000000",
         "endTimeUnixNano": "1700000001000000000",
         "attributes": [{"key": "gen_ai.operation.name", "value": {"stringValue": "chat"}},
                        {"key": "gen_ai.response.model", "value": {"stringValue": "gpt"}},
                        {"key": "gen_ai.usage.input_tokens", "value": {"intValue": "100"}},
                        {"key": "gen_ai.prompt", "value": {"stringValue": "SECRET PROMPT"}}]},
        {"traceId": "a" * 32, "spanId": "c" * 16, "parentSpanId": "d" * 16, "name": "http"}]}]}]}
    doc, skipped = _convert(otlp)
    (ev,) = doc["events"]
    assert skipped == ["f.json#/resourceSpans/0/scopeSpans/0/spans/1"]
    assert ev["source_ref"] == "f.json#/resourceSpans/0/scopeSpans/0/spans/0"
    assert ev["status"] is None and ev["duration_ms"] == 1000.0 and ev["parent_event_id"] is None
    a = ev["attributes"]
    assert a["input_tokens"] is None and a["otel_input_tokens_total"] == 100 and a["output_tokens"] is None
    assert a["cost_usd"] is None and "SECRET PROMPT" not in json.dumps(doc)


@pytest.mark.parametrize("mutate,msg", [
    (lambda s: s.update(traceId="xyz"), "traceId"),
    (lambda s: s.update(spanId="0" * 16), "spanId"),
    (lambda s: s.update(endTimeUnixNano="1"), "precedes"),
    (lambda s: s.update(status={"code": 9}), "status code"),
    (lambda s: s.update(attributes=[{"key": "gen_ai.usage.output_tokens", "value": {"intValue": "-3"}}]), "non-negative"),
    (lambda s: s.update(attributes=[{"value": {}}]), "key"),
])
def test_strict_validation(mutate, msg):
    span = {"traceId": "a" * 32, "spanId": "b" * 16, "startTimeUnixNano": "5",
            "attributes": [{"key": "gen_ai.operation.name", "value": {"stringValue": "chat"}}]}
    mutate(span)
    if "attributes" in span and span["attributes"] and "key" in span["attributes"][0]:
        span["attributes"].append({"key": "gen_ai.operation.name", "value": {"stringValue": "chat"}})
    with pytest.raises(ValueError, match=msg):
        _convert({"resourceSpans": [{"scopeSpans": [{"spans": [span]}]}]})
    with pytest.raises(ValueError):
        _convert({"nope": []})


def test_cli_jsonl_and_errors(tmp_path, capsys):
    otlp = telemetry.export_otlp(_doc())
    p = tmp_path / "t.jsonl"
    p.write_text(json.dumps(otlp) + "\n" + json.dumps(copy.deepcopy(otlp)).replace('"spanId"', '"spanId"') + "\n")
    out = tmp_path / "o.json"
    ap = __import__("argparse").ArgumentParser()
    otel_import.register(ap.add_subparsers())
    args = ap.parse_args(["otel-import", str(p), "-o", str(out)])
    assert args.fn(args) == 2  # same spans repeated -> duplicate ids, rejected
    p.write_text(json.dumps(otlp))
    assert args.fn(ap.parse_args(["otel-import", str(p), "-o", str(out)])) == 0
    assert telemetry.validate(json.loads(out.read_text())) == []
    p.write_text("{bad")
    assert ap.parse_args(["otel-import", str(p)]).fn(ap.parse_args(["otel-import", str(p)])) == 2
