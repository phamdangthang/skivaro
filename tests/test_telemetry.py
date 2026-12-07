import argparse
import copy
import json
from pathlib import Path

import pytest

from agent_eval import cache
from agent_eval.trace import telemetry
from agent_eval.trace.adapters import builtin_adapters
from agent_eval.schema import ModelCall
from agent_eval.schema import Session
from agent_eval.schema import SkillRead
from agent_eval.schema import ToolCall

FX = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def _cache_in_tmp(tmp_path):
    cache.configure(True, tmp_path / "parse-cache")
    yield
    cache.configure(True, None)


def _sessions():
    root = Session(id="root", runtime="x", path="/l/root.jsonl", start=100.0, end=110.0)
    root.tool_calls = [ToolCall("root", "/l/root.jsonl:2", "Read", call_id="c1", ts=101.0, duration_ms=500.0, is_error=False),
                       ToolCall("root", "/l/root.jsonl:3", "Bash", call_id=None, ts=None)]
    root.model_calls = [ModelCall("root", "/l/root.jsonl:1", model="m", input=10, output=5, cache_read=2, cache_write=0)]
    root.skill_reads = [SkillRead("root", "/l/root.jsonl:2", "demo", call_id="c1"),
                        SkillRead("root", "/l/root.jsonl:9", "other", call_id="missing")]
    sub = Session(id="sub", runtime="x", path="/l/sub.jsonl", is_subagent=True, parent_id="root", agent_name="Helper")
    orphan = Session(id="o", runtime="x", path="/l/o.jsonl", is_subagent=True, parent_id="gone")
    return [sub, root, orphan]  # child first: parent link must not depend on order


def test_normalize_links_nulls_and_validates():
    doc = telemetry.normalize(_sessions())
    assert telemetry.validate(doc) == []
    ev = {(e["type"], e["source_ref"]): e for e in doc["events"]}
    sess = {e["session_id"]: e for e in doc["events"] if e["type"] == "session"}
    assert sess["sub"]["parent_event_id"] == sess["root"]["event_id"] and sess["sub"]["parent_relation"] == "parent_session"
    assert sess["sub"]["trace_id"] == sess["root"]["trace_id"]
    assert sess["o"]["parent_event_id"] is None and sess["o"]["attributes"]["parent_session_id"] == "gone"
    tool = ev[("tool_call", "/l/root.jsonl:2")]
    assert ev[("skill_read", "/l/root.jsonl:2")]["parent_event_id"] == tool["event_id"]
    assert ev[("skill_read", "/l/root.jsonl:9")]["parent_relation"] == "session"
    bash = ev[("tool_call", "/l/root.jsonl:3")]
    assert bash["ts"] is None and bash["status"] is None and bash["duration_ms"] is None
    m = ev[("model_call", "/l/root.jsonl:1")]["attributes"]
    assert m["reasoning_tokens"] is None and m["cost_usd"] is None and m["cache_write_tokens"] == 0
    assert telemetry.normalize(_sessions()) == doc  # deterministic


def test_validate_rejects_bad_documents():
    doc = telemetry.normalize(_sessions())
    bad = copy.deepcopy(doc)
    bad["events"][1]["parent_event_id"] = "evt_nope"
    bad["events"][1]["parent_relation"] = "session"
    assert any("not in document" in e for e in telemetry.validate(bad))
    bad = copy.deepcopy(doc)
    del bad["events"][0]["attributes"]["runtime"]
    assert any("missing" in e for e in telemetry.validate(bad))
    bad = copy.deepcopy(doc)
    bad["events"][0]["type"] = "bogus"
    assert telemetry.validate(bad)
    bad = copy.deepcopy(doc)
    bad["events"][1]["extra"] = 1
    assert telemetry.validate(bad)


def _attrs(span):
    return {a["key"]: next(iter(a["value"].values())) for a in span["attributes"]}


def test_otlp_semantics_and_unknowns():
    doc = telemetry.normalize(_sessions())
    spans = telemetry.export_otlp(doc)["resourceSpans"][0]["scopeSpans"][0]["spans"]
    by = {s["name"]: s for s in spans}
    ids = {s["spanId"] for s in spans}
    chat = _attrs(by["chat m"])
    assert chat["gen_ai.operation.name"] == "chat" and chat["gen_ai.usage.output_tokens"] == "5"
    assert chat["gen_ai.usage.input_tokens"] == "12"  # 10 uncached + 2 read + 0 write
    assert "gen_ai.usage.reasoning.output_tokens" not in chat  # unknown stays absent, not 0
    read = by["execute_tool Read"]
    assert read["status"]["code"] == 1 and read["endTimeUnixNano"] == "101500000000"
    assert read["parentSpanId"] in ids
    bash = by["execute_tool Bash"]
    assert bash["status"]["code"] == 0 and bash["startTimeUnixNano"] == "0"
    assert _attrs(bash)["skivaro.start_time_known"] is False
    assert _attrs(by["invoke_agent Helper"])["gen_ai.agent.name"] == "Helper"
    assert all(len(s["traceId"]) == 32 and len(s["spanId"]) == 16 for s in spans)


def test_otlp_input_tokens_omitted_when_cache_unknown():
    s = Session(id="a", runtime="x", path="/p", start=1.0)
    s.model_calls = [ModelCall("a", "/p:1", model="m", input=10, output=1, cache_read=None)]
    span = telemetry.export_otlp(telemetry.normalize([s]))["resourceSpans"][0]["scopeSpans"][0]["spans"][1]
    a = _attrs(span)
    assert "gen_ai.usage.input_tokens" not in a and a["skivaro.usage.input_uncached_tokens"] == "10"


def test_langfuse_batch():
    out = telemetry.export_langfuse(telemetry.normalize(_sessions()), exported_at="2026-01-01T00:00:00Z")["batch"]
    types = [b["type"] for b in out]
    assert types.count("trace-create") == 2 and "generation-create" in types and "event-create" in types
    gen = next(b for b in out if b["type"] == "generation-create")["body"]
    assert gen["model"] == "m" and gen["usageDetails"] == {"input": 10, "output": 5, "cache_read_input_tokens": 2,
                                                           "cache_creation_input_tokens": 0}
    assert "costDetails" not in gen


def test_real_fixture_end_to_end():
    ad = builtin_adapters()["omp"]
    sess = [ad.parse(FX / "omp_main.jsonl"), ad.parse(FX / "omp_main" / "Helper.jsonl")]
    doc = telemetry.normalize(sess)
    assert telemetry.validate(doc) == []
    kinds = {e["type"] for e in doc["events"]}
    assert {"session", "model_call", "tool_call"} <= kinds
    assert all(e["source_ref"] for e in doc["events"])
    helper = next(e for e in doc["events"] if e["type"] == "session" and e["is_subagent"])
    assert helper["parent_event_id"] is not None
    telemetry.export_otlp(doc)


def test_repeated_omp_subagent_names_keep_distinct_parent_traces(tmp_path):
    ad = builtin_adapters()["omp"]
    paths = []
    for parent in ("first", "second"):
        root = tmp_path / f"{parent}.jsonl"
        child = tmp_path / parent / "Helper.jsonl"
        child.parent.mkdir()
        # No session ID: the adapter uses the repeated child filename stem.
        root.write_text('{"type":"session","version":3}\n')
        child.write_text('{"type":"session","version":3}\n')
        paths.extend((root, child))
    sessions = [ad.parse(p) for p in paths]
    doc = telemetry.normalize(sessions)
    assert telemetry.validate(doc) == []
    events = {e["source_ref"]: e for e in doc["events"] if e["type"] == "session"}
    first, helper1, second, helper2 = (events[str(p)] for p in paths)
    assert helper1["session_id"] == helper2["session_id"] == "Helper"
    assert helper1["parent_event_id"] == first["event_id"]
    assert helper2["parent_event_id"] == second["event_id"]
    assert helper1["trace_id"] == first["trace_id"]
    assert helper2["trace_id"] == second["trace_id"]
    assert first["trace_id"] != second["trace_id"]
    assert telemetry.validate(telemetry.normalize([sessions[1], sessions[2]])) == []
    missing = telemetry.normalize([sessions[1], sessions[2]])["events"][0]
    assert missing["parent_event_id"] is None
    assert missing["trace_id"] != telemetry.normalize([sessions[1], sessions[2]])["events"][1]["trace_id"]


def test_ambiguous_parent_id_does_not_link():
    parents = [Session(id="same", runtime="custom", path=f"/logs/{n}.jsonl") for n in ("a", "b")]
    child = Session(id="child", runtime="custom", path="/logs/child.jsonl", is_subagent=True, parent_id="same")
    doc = telemetry.normalize([*parents, child])
    assert telemetry.validate(doc) == []
    assert doc["events"][2]["parent_event_id"] is None
    assert len({e["trace_id"] for e in doc["events"]}) == 3


def test_cli_register_and_roundtrip(tmp_path, capsys):
    ap = argparse.ArgumentParser()
    telemetry.register(ap.add_subparsers(dest="cmd"))
    out = tmp_path / "n.json"
    a = ap.parse_args(["telemetry", "--runtime", "omp", "--path", str(FX / "omp_main.jsonl"), "-o", str(out)])
    assert a.fn(a) == 0
    assert telemetry.validate(json.loads(out.read_text())) == []
    a = ap.parse_args(["telemetry", "--from-normalized", str(out), "--format", "otlp"])
    assert a.fn(a) == 0 and "resourceSpans" in capsys.readouterr().out
    out.write_text(json.dumps({"schema": "x"}))
    a = ap.parse_args(["telemetry", "--from-normalized", str(out), "--validate"])
    assert a.fn(a) == 1
    a = ap.parse_args(["telemetry", "--print-schema"])
    assert a.fn(a) == 0 and json.loads(capsys.readouterr().out)["title"]
