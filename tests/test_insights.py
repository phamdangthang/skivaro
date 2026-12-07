from pathlib import Path

from agent_eval.report import insights

DAY = 86400


def _audit(tmp_path, names):
    skills = []
    for n in names:
        d = tmp_path / ".claude" / "skills" / n
        d.mkdir(parents=True)
        skills.append({"name": n, "path": str(d), "est_tokens_body": 400})
    metrics = [{"metric": "always_loaded_tokens", "value": 120, "target": n} for n in names]
    metrics += [{"metric": "skill_md_tokens", "value": 500, "target": n} for n in names]
    return {"skills": skills, "metrics": metrics}


def _trace(days, used=(), runtimes=("claude",)):
    return {"scope": {"first_ts": 0, "last_ts": days * DAY, "runtimes": list(runtimes)},
            "skills_observed": [{"skill": u, "via": "file_read", "count": 3} for u in used], "sessions": []}


def _roots(tmp_path):
    return {"claude": [tmp_path / ".claude" / "skills"], "codex": [tmp_path / ".codex" / "skills"]}


def test_unused_skill_flagged_with_impact_and_metric(tmp_path):
    f, m = insights.unused_skills(_audit(tmp_path, ["a", "b"]), _trace(10, used=["a"]), _roots(tmp_path))
    assert [x["target"] for x in f] == ["b"]
    assert f[0]["id"] == "context-unused-skill" and f[0]["status"] == "suspected" and f[0]["severity"] == "low"
    assert f[0]["estimated_impact"] == "~120 tokens of metadata per session" and f[0]["evidence"][0].endswith("/b")
    assert m[0]["metric"] == "unused_skills_count" and m[0]["value"] == 1


def test_short_window_or_other_runtime_is_not_judged(tmp_path):
    audit = _audit(tmp_path, ["a"])
    f, m = insights.unused_skills(audit, _trace(3), _roots(tmp_path))
    assert f == [] and m[0]["value"] is None and m[0]["status"] == "unavailable"
    assert insights.unused_skills(audit, _trace(10, runtimes=("codex",)), _roots(tmp_path))[0] == []
    assert insights.unused_skills(audit, _trace(10), {"claude": []})[0] == []  # not under an analysed root


def test_window_falls_back_to_session_file_mtimes(tmp_path):
    import os
    a, b = tmp_path / "a.jsonl", tmp_path / "b.jsonl"
    a.write_text("x"), b.write_text("x")
    os.utime(a, (0, 0)), os.utime(b, (9 * DAY, 9 * DAY))
    assert insights.window_days({"scope": {}, "sessions": [{"path": str(a)}, {"path": str(b)}]}) == 9
    assert insights.window_days({"scope": {}, "sessions": []}) is None


def test_skill_costs_multiply_activations_by_tokens(tmp_path):
    audit = _audit(tmp_path, ["a", "b", "c"])
    trace = {**_trace(10, used=["a"]), "skill_usage": [{"skill": "b", "activations": 4, "tokens_after_activation": 9000,
                                                        "cost_after_activation_usd": 0.5, "status": "inferred"}]}
    rows = insights.skill_costs(audit, trace)
    assert [r["skill"] for r in rows] == ["b", "a"]
    assert rows[0]["context_tokens"] == 2000 and rows[0]["tokens_after"] == 9000 and rows[1]["context_tokens"] == 1500
    assert insights.skill_costs(audit, None) == []


def test_apply_attaches_insights_to_bundle(tmp_path):
    b = insights.apply({"audit": _audit(tmp_path, ["a"]), "trace": _trace(10, used=["a"])})
    assert b["insights"]["skill_costs"][0]["skill"] == "a"
    assert insights.apply({"audit": None, "trace": None})["insights"] is None


def test_skill_costs_aggregate_copies_by_name(tmp_path):
    audit = _audit(tmp_path, ["a"])
    other = tmp_path / ".omp" / "a"
    audit["skills"].append({"name": "a", "path": str(other), "est_tokens_body": 400})
    audit["metrics"].append({"metric": "skill_md_tokens", "value": 900, "target": "a"})
    rows = insights.skill_costs(audit, _trace(10, used=["a"]))
    assert len(rows) == 1 and rows[0]["copies"] == 2 and rows[0]["skill_tokens"] == 900
    assert rows[0]["activations"] == 3 and rows[0]["context_tokens"] == 2700
