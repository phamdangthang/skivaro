import json

import pytest

from agent_eval.integrations import promptfoo_import as pf


def _data():
    return {"evalId": "e", "results": {"version": 3, "results": [
        {"testIdx": 0, "promptIdx": 0, "prompt": {"raw": "secret prompt", "label": "p1"},
         "provider": {"id": "openai:gpt", "label": "gpt"}, "success": True, "score": 1,
         "response": {"output": "secret out"}, "latencyMs": 120, "cost": 0.01,
         "tokenUsage": {"total": 30, "prompt": 20, "completion": 10},
         "gradingResult": {"pass": True, "reason": "because", "componentResults": [
             {"pass": True, "score": 1, "assertion": {"type": "contains"}},
             {"pass": False, "reason": "x", "assertion": {"type": "llm-rubric"}}]}},
        {"testIdx": 1, "prompt": {"raw": "secret prompt", "label": "p1"}, "provider": "openai:gpt",
         "success": False, "score": 0, "response": {"output": "z", "tokenUsage": {"total": 5}}},
        {"testIdx": 2, "prompt": "q", "provider": {"id": "openai:gpt"}, "error": "boom secret",
         "gradingResult": {"pass": False}},
        {"testIdx": 3, "provider": {"id": "openai:gpt"}, "response": {"output": "no verdict"}},
    ]}}


def test_rows_never_infer_and_do_not_copy_text():
    doc = pf.normalize(_data(), "r.json")
    r0, r1, r2, r3 = doc["rows"]
    assert r0["source_ref"] == "r.json#/results/results/0" and r0["success"] is True
    assert r0["prompt_sha256"] == r1["prompt_sha256"] and r0["latency_ms"] == 120 and r0["cost_usd"] == 0.01
    assert [a["pass"] for a in r0["assertions"]] == [True, False] and r0["assertions"][1]["score"] is None
    assert r0["assertions"][0]["source_ref"].endswith("/0/gradingResult/componentResults/0")
    assert r1["tokens"]["total"] == 5 and r1["latency_ms"] is None and r1["provider"] == "openai:gpt"
    assert r2["has_error"] is True and r3["success"] is None and r3["tokens"]["total"] is None
    text = json.dumps(doc)
    for leaked in ("secret prompt", "secret out", "because", "boom secret"):
        assert leaked not in text


def test_summary_counts_only_explicit_unerrored_rows():
    s = pf.normalize(_data())["summary"]
    assert (s["rows"], s["passed"], s["failed"], s["ungraded"], s["errored"]) == (4, 1, 1, 2, 1)
    assert s["pass_rate"]["value"] == 0.5 and s["pass_rate"]["n"] == 2
    assert s["latency_ms"] == {"value": 120, "coverage": "1/4"} and s["tokens"]["total"]["value"] == 35


def test_bare_results_array_and_strict_errors():
    assert len(pf.normalize({"results": _data()["results"]["results"]})["rows"]) == 4
    for bad in ({"x": 1}, {"results": {"results": "no"}}, {"results": [3]},
                {"results": [{"success": "yes"}]}, {"results": [{"latencyMs": -1}]},
                {"results": [{"gradingResult": {"componentResults": {}}}]}):
        with pytest.raises(ValueError):
            pf.normalize(bad)


def test_cli(tmp_path):
    import argparse
    src, out = tmp_path / "r.json", tmp_path / "o.json"
    src.write_text(json.dumps(_data()))
    ap = argparse.ArgumentParser()
    pf.register(ap.add_subparsers())
    a = ap.parse_args(["promptfoo-import", str(src), "-o", str(out)])
    assert a.fn(a) == 0 and json.loads(out.read_text())["schema"] == pf.SCHEMA_ID
    src.write_text("[NaN]")
    assert a.fn(a) == 2
