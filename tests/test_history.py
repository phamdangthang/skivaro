import json

from agent_eval.report import history

B = {"kind": "report", "created": "2026-12-01T10:00:00", "audit": {"findings": [{"id": "x", "severity": "high"}, {"id": "y", "severity": "low"}], "metrics": []},
     "trace": {"metrics": [{"metric": "total_tokens", "value": 1000, "unit": "tokens", "status": "measured", "group": "token_cost"},
                           {"metric": "total_tokens", "value": 5, "target": "skill", "unit": "tokens", "status": "measured", "group": "token_cost"}],
               "findings": []},
     "bench": {"runs": [], "fingerprint": {"suite_sha256": "ab", "runtimes": {"claude": "1.0"}, "created": "2026-12-01"},
               "tables": {"verdict": {"verdict": "pass"}, "stats": {"current": {"k": 4, "n": 5, "rate": 80.0}}}}}


def test_record_is_compact_and_has_no_targeted_metrics():
    r = history.record(B)
    assert r["metrics"]["total_tokens"] == 1000 and r["metrics"]["findings_total"] == 2 and r["metrics"]["findings_high"] == 1
    assert r["findings"] == {"high": 1, "low": 1} and r["bench"] == {"verdict": "pass", "success_rate": 80.0}
    assert r["fingerprint"]["runtimes"] == {"claude": "1.0"} and "audit" not in r


def test_append_uses_xdg_state_and_trend_shows_deltas(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    p = history.append(B)
    assert p == tmp_path / "skivaro" / "history.jsonl"
    history.append({**B, "created": "2026-12-02T10:00:00", "trace": {"metrics": [{**B["trace"]["metrics"][0], "value": 800}], "findings": []}})
    p.write_text(p.read_text() + "not json\n")
    recs = history.load()
    assert len(recs) == 2
    header, rows = history.trend(recs, ["total_tokens", "findings_high", "tool_failure_rate"])
    assert header == ["Run", "total_tokens", "findings_high", "tool_failure_rate"]
    assert rows[0][1] == "1,000" and rows[1][1] == "800 (-200)" and rows[1][2] == "1" and rows[1][3] == "N/A"
    assert history.trend(recs, ["total_tokens"], last=1)[1][0][1] == "800 (-200)"
    assert json.loads(p.read_text().splitlines()[0])["created"].startswith("2026-12-01")
