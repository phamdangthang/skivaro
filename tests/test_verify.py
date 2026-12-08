import hashlib
import json
import re
import sys
import tempfile
from pathlib import Path

import pytest

from agent_eval.benchmark import bench
from agent_eval.cli import main
from agent_eval.improve import improve_gates as g
from agent_eval.improve import improve_judge as j
from agent_eval.improve import verify as V

FAKE = str(Path(__file__).parents[1] / "examples" / "bench" / "fake_agent.py")
TEXT = """---
name: demo
description: Use when demoing verify.
---
# Demo
You MUST read the config before editing.
NEVER delete user files.
ALWAYS run the tests after a change.
ANSWER: alpha
"""
EDIT_OLD = "ALWAYS run the tests after a change.\nANSWER: alpha"


def sha(t):
    return hashlib.sha256(t.encode()).hexdigest()


def make_doc(tmp, answer="alpha", status="judge_supported", gates=()):
    d = tmp / "skills" / "demo"
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(TEXT, encoding="utf-8")
    edits, errs = g.build_edits(TEXT, [{"old_text": EDIT_OLD, "new_text": f"Always run the tests after a change.\nANSWER: {answer}"}])
    assert not errs
    new = g.apply_edits(TEXT, edits)
    items = [{"id": r["id"], "text": r["text"], "source": "deterministic", "final": "preserved", "start_line": r["old_span"]["start_line"]}
             for r in j.det_requirements(TEXT)]
    p = {"id": "p_test1", "target_path": str(d / "SKILL.md"), "base_sha256": sha(TEXT), "target": {"path": str(d / "SKILL.md"), "kind": "skill"},
         "kind": "compress", "edits": edits, "result_sha256": sha(new), "patch": {"diff": g.unified_diff(TEXT, new, "SKILL.md")},
         "requirements": {"items": items}, "status": status, "claim_level": status, "status_reasons": [], "gates": list(gates),
         "token_delta": {"tokens_saved": 3}, "apply": {"allowed": True, "requires_review": status != "judge_supported"}}
    return {"kind": "improvements", "schema_version": 1, "proposals": [p], "judgements": []}, d / "SKILL.md"


def case(cid, ex, *, asserts=("alpha",), rubric=(), trigger_word="use-skill", declare=True):
    ask = f" Your answer must contain: {', '.join(asserts)}." if declare and asserts else ""
    return {"id": cid, "prompt": f"{trigger_word} task {cid}.{ask}", "exercises": ex,
            "assertions": [{"type": "contains", "value": a} for a in asserts], "rubric": [{"id": f"r{i}", "text": t} for i, t in enumerate(rubric, 1)]}


TWELVE = [case(f"c{i}", ["D3"]) for i in range(1, 7)] + [case(f"c{i}", ["D1"], asserts=("SKILLED",)) for i in (7, 9, 10, 11)]
TWELVE[3] = case("c4", ["D3"], rubric=("Does the answer say alpha?",))  # rubric tasks: c4, c8, c12
TWELVE.insert(7, case("c8", ["D1"], asserts=("SKILLED",), rubric=("Does the answer say alpha?",)))
TWELVE.append(case("c12", ["D1"], asserts=("SKILLED",), rubric=("Does the answer say alpha?",)))
TWELVE.sort(key=lambda c: int(c["id"][1:]))
assert [c["id"] for c in TWELVE] == [f"c{i}" for i in range(1, 13)]


class Gen:
    def __init__(self, cases, usd=0.01):
        self.cases, self.usd, self.calls = cases, usd, []

    def __call__(self, role, prompt):
        self.calls.append((role, prompt))
        return json.dumps({"type": "result", "result": json.dumps({"cases": self.cases}), "total_cost_usd": self.usd})


class Judge:
    """Rubric passes for a response iff it says 'alpha'. Remembers every prompt it was given."""

    def __init__(self):
        self.prompts = []

    def verdict(self, prompt):
        ids = re.findall(r"^(r\d+): ", prompt, re.M)
        body = {}
        for k in ("X", "Y"):
            resp = re.search(rf'<response id="{k}">\n(.*?)\n</response>', prompt, re.S).group(1)
            body[k] = {i: "alpha" in resp for i in ids}
        return body

    def __call__(self, role, prompt):
        self.prompts.append(prompt)
        return json.dumps({"type": "result", "result": json.dumps(self.verdict(prompt)), "total_cost_usd": 0.01})


def run(doc, tasks=TWELVE, judge=None, gen=None, **kw):
    gen = gen or Gen(tasks)
    judge = judge or Judge()
    args = dict(runtime="command", command=[sys.executable, FAKE, "{prompt}"], runner=gen, judge_runner=judge, yes=True, cases=12, repeat=2,
                max_parallel=4, call_cap=100, min_informative=0)
    args.update(kw)
    return V.verify_improvements(doc, **args), gen, judge


def test_verified_path_updates_claim_and_reports_measured_deltas(tmp_path):
    doc, md = make_doc(tmp_path)
    res, gen, judge = run(doc)
    p = res["proposals"][0]
    v = p["verification"]
    assert v["status"] == "verified", v["reasons"]
    assert p["status"] == p["claim_level"] == "verified" and p["apply"]["requires_review"] is False and p["apply"]["allowed"] is True
    t = v["tasks"]
    assert (t["unit"], t["n_tasks"], t["losses"], t["wins"], t["ties"], t["repeats"], t["min_tasks"]) == ("task", 12, 0, 0, 12, 2, 11)
    assert t["method"] == "wilson_task_loss_rate_upper95" and t["margin_pp"] == 20 and t["loss_rate_upper95"] < 0.2 and "pairs" not in v
    assert v["arms"]["original"]["passed"] == v["arms"]["original"]["graded"] == 24
    assert v["arms"]["edited"]["rate"] == 1.0 and v["arms"]["edited"]["wilson95"][0] > 0.7
    assert {t["id"]: t["exercised_by"] for t in v["touched_requirements"]} == {"D3": ["c1", "c2", "c3", "c4", "c5", "c6"]}
    assert set(v["delta"]) == {"tokens", "tokens_pct", "cost_usd", "latency_s", "success_pp"} and v["delta"]["tokens"] == 0.0
    assert v["delta"]["latency_s"] is not None
    assert [c["id"] for c in v["cases"]] == [f"c{i}" for i in range(1, 13)] and v["cases"][3]["rubric"][0]["text"]  # saved for review
    assert v["calls"] == {"generation": 1, "runs": 48, "judge": 6}
    assert res["verify"]["calls"]["used"] == 55 and res["verify"]["outcomes"] == {"verified": 1}
    assert "Apply is still required" in p["status_reasons"][-1]
    assert "SKILLED alpha" not in json.dumps(v)  # numbers and pass/fail only: no answer text is kept


def test_regression_path_blocks_apply(tmp_path):
    doc, _ = make_doc(tmp_path, answer="beta")
    res, *_ = run(doc, [case(f"c{i}", ["D3" if i < 7 else "D1"]) for i in range(1, 13)])
    p = res["proposals"][0]
    v = p["verification"]
    assert v["status"] == "regression" and v["tasks"]["losses"] == 12 and v["tasks"]["wins"] == 0
    assert v["tasks"]["sign_test_p"] < 0.01 and "sign test" in v["reason"]
    assert p["status"] == "rejected" and p["apply"]["allowed"] is False
    assert v["arms"]["original"]["rate"] == 1.0 and v["arms"]["edited"]["rate"] == 0.0 and v["delta"]["success_pp"] == -100.0


def test_small_sample_is_inconclusive_and_claim_unchanged(tmp_path):
    doc, _ = make_doc(tmp_path)
    res, *_ = run(doc, cases=2, repeat=2)
    p = res["proposals"][0]
    v = p["verification"]
    assert v["status"] == "inconclusive" and "small sample" in v["reason"] and "at least 11" in v["reason"]
    assert p["status"] == "judge_supported" and p["apply"]["requires_review"] is False and p["apply"]["allowed"] is True
    assert v["tasks"]["n_tasks"] == 2 and v["tasks"]["graded_runs"] == 4 and v["arms"]["edited"]["graded"] == 4


def test_original_file_and_directory_are_never_written(tmp_path, monkeypatch):
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))
    doc, md = make_doc(tmp_path, answer="beta")
    before = {f: f.read_bytes() for f in md.parent.rglob("*") if f.is_file()}
    mtimes = {f: f.stat().st_mtime_ns for f in before}
    res, *_ = run(doc)
    assert {f: f.read_bytes() for f in md.parent.rglob("*") if f.is_file()} == before
    assert {f: f.stat().st_mtime_ns for f in before} == mtimes and md.read_text() == TEXT
    assert res["proposals"][0]["verification"]["arms"]["edited"]["rate"] < 1  # the edit really ran, but only in a copy
    assert list(scratch.iterdir()) == []  # temp copies and sandboxes are removed
    assert res["proposals"][0]["verification"]["isolation"]["original_untouched"] is True


def test_judge_is_blinded_swapped_and_deterministic_checks_come_first(tmp_path):
    doc, _ = make_doc(tmp_path, answer="beta")
    cases = [case("c1", ["D3"], asserts=("SKILLED",)), case("c2", ["D1"], asserts=("zzz-never",), rubric=("Does it say alpha?",)),
             case("c3", ["D3"], asserts=(), rubric=("Does it say alpha?",))]
    res, _, judge = run(doc, cases, cases=3, repeat=4)
    v = res["proposals"][0]["verification"]
    # c2 fails its deterministic assertion in both arms: no judge call; only c3 (4 repeats) reaches the judge
    assert len(judge.prompts) == 4 and v["calls"]["judge"] == 4
    for pr in judge.prompts:
        assert not re.search(r"baseline|candidate|current|original|edited|variant", pr, re.I)
        assert pr.count('<response id="X">') == 1 and pr.count('<response id="Y">') == 1
    first = ["alpha" in re.search(r'<response id="X">\n(.*?)\n</response>', pr, re.S).group(1) for pr in judge.prompts]
    assert first == [True, False, True, False]  # the edited (beta) answer alternates between X and Y
    assert v["grading"]["edited_first"] == 2 and v["grading"]["original_first"] == 2 and v["grading"]["variant_names_hidden"] is True
    assert v["arms"]["original"]["passed"] == 8 and v["arms"]["edited"]["passed"] == 4  # c1 both, c3 only the original, c2 neither
    assert v["status"] == "inconclusive" and v["tasks"]["loss_cases"] == ["c3"]


def test_one_partial_loss_can_verify_but_not_strictly(tmp_path):
    doc, _ = make_doc(tmp_path)

    class EditedFailsOnce(Judge):
        def __call__(self, role, prompt):
            body = self.verdict(prompt)
            if not self.prompts:  # first call: X is the original, Y the edited answer
                body["Y"] = {k: False for k in body["Y"]}
            self.prompts.append(prompt)
            return json.dumps({"type": "result", "result": json.dumps(body), "total_cost_usd": 0.01})

    res, *_ = run(doc, judge=EditedFailsOnce())
    v = res["proposals"][0]["verification"]
    assert v["status"] == "verified" and v["tasks"]["n_tasks"] == 12 and v["tasks"]["losses"] == 1
    assert len(v["tasks"]["loss_cases"]) == 1 and v["tasks"]["loss_cases"][0] in ("c4", "c8", "c12")  # the judged tasks
    assert v["noninferiority"]["strict_verified"] is False
    assert any("selected_on_same_trials" in r for r in v["notes"])
    assert res["proposals"][0]["status"] == "verified"


def test_touched_requirement_must_be_exercised(tmp_path):
    doc, _ = make_doc(tmp_path)
    res, *_ = run(doc, [case(f"c{i}", ["D1" if i % 2 else "D2"]) for i in range(1, 13)])
    v = res["proposals"][0]["verification"]
    assert v["status"] == "inconclusive" and v["tasks"]["n_tasks"] == 12
    assert any("no gradable task exercised the edited requirement D3" in r for r in v["reasons"])
    assert v["touched_requirements"] == [{"id": "D3", "text": "ALWAYS run the tests after a change.", "exercised_by": []}]


def test_skill_not_activated_does_not_count_as_exercised(tmp_path):
    doc, _ = make_doc(tmp_path)
    cs = [case(f"c{i}", ["D3"], trigger_word="plain") for i in range(1, 13)]  # the fake agent activates the skill only on "use-skill"
    res, *_ = run(doc, cs)
    v = res["proposals"][0]["verification"]
    assert v["status"] == "inconclusive" and any("skill active" in r for r in v["reasons"])


def test_dry_run_plans_calls_and_calls_nothing(tmp_path):
    doc, _ = make_doc(tmp_path)
    res, gen, judge = run(doc, yes=False)
    plan = res["verify"]["plan"]
    row = plan["proposals"][0]
    assert res["verify"]["dry_run"] is True and not gen.calls and not judge.prompts
    assert (row["cases"], row["run_calls"], row["judge_calls_max"], row["max_calls"]) == (12, 48, 24, 73) and plan["max_calls"] == 73
    assert "verification" not in res["proposals"][0] and res["proposals"][0]["status"] == "judge_supported"
    assert "DRY RUN" in V.summary_text(res) and "73 model calls" in V.summary_text(res) and "model-written" in V.summary_text(res) or "written by a model" in V.summary_text(res)


def test_call_cap_is_hard(tmp_path):
    doc, _ = make_doc(tmp_path)
    res, gen, _ = run(doc, call_cap=5)
    v = res["proposals"][0]["verification"]
    assert v["status"] == "inconclusive" and "call cap" in v["reason"] and not gen.calls and res["verify"]["calls"]["used"] == 0
    # a cap that fits fewer tasks shrinks the suite instead of overrunning it
    res, gen, _ = run(doc, call_cap=19)
    assert len(res["proposals"][0]["verification"]["cases"]) == 3 and res["verify"]["calls"]["used"] <= 19


def test_cost_runaway_aborts_before_any_agent_run(tmp_path):
    doc, _ = make_doc(tmp_path)
    res, *_ = run(doc, gen=Gen(TWELVE, usd=0.9))
    v = res["proposals"][0]["verification"]
    assert v["status"] == "inconclusive" and v["reason"].startswith("aborted") and v["calls"]["runs"] == 0
    assert res["verify"]["aborted"] and res["proposals"][0]["status"] == "judge_supported"


def test_stale_or_inconsistent_proposal_runs_nothing(tmp_path):
    doc, md = make_doc(tmp_path)
    md.write_text(TEXT + "\nextra\n")
    res, gen, _ = run(doc)
    v = res["proposals"][0]["verification"]
    assert v["status"] == "inconclusive" and "changed since" in v["reason"] and not gen.calls
    doc2, _ = make_doc(tmp_path / "b")
    doc2["proposals"][0]["result_sha256"] = "0" * 64
    res, gen, _ = run(doc2)
    assert "result_sha256" in res["proposals"][0]["verification"]["reason"] and not gen.calls


def test_agent_files_and_rejected_proposals(tmp_path):
    doc, _ = make_doc(tmp_path)
    doc["proposals"][0]["target"]["kind"] = "agent"
    res, gen, _ = run(doc)
    assert res["proposals"][0]["verification"]["status"] == "unsupported" and not gen.calls
    doc, _ = make_doc(tmp_path / "r", status="rejected")
    res, gen, _ = run(doc)
    assert "verification" not in res["proposals"][0] and not gen.calls
    assert res["verify"]["plan"]["skipped"][0]["reason"].startswith("rejected")


def test_global_same_name_skill_is_isolated_by_renaming_both_arms(tmp_path):
    doc, _ = make_doc(tmp_path)
    home = tmp_path / "home"
    (home / ".claude" / "skills" / "demo").mkdir(parents=True)
    (home / ".claude" / "skills" / "demo" / "SKILL.md").write_text(TEXT)
    seen = {}

    def fake_suite(suite, **kw):
        seen["skill"], seen["cand"] = Path(suite["skill"]), Path(suite["candidate"])
        seen["names"] = [(d / "SKILL.md").read_text().split("\n")[1] for d in (seen["skill"], seen["cand"])]
        seen["prompt"] = suite["cases"][0]["prompt"]
        seen["cand_text"] = (seen["cand"] / "SKILL.md").read_text()
        seen["orig_text"] = (seen["skill"] / "SKILL.md").read_text()
        runs = [{**jb, "status": "ok", "assertions": [{"type": "contains", "passed": True}], "activated": True, "input_tokens": 10,
                 "output_tokens": 5, "cost_usd": 0.01, "duration_s": 1.0} for jb in bench.build_matrix(suite)]
        return {"runs": runs}

    res, *_ = run(doc, runtime="claude", command=None, run_suite_fn=fake_suite, home=home, cases=2, repeat=2)
    assert seen["skill"].name.startswith("skv-") and seen["skill"].name == seen["cand"].name
    assert all(n.startswith("name: skv-") for n in seen["names"]) and seen["skill"].name in seen["prompt"]
    assert "Always run the tests" in seen["cand_text"] and "ALWAYS run the tests" in seen["orig_text"]
    assert res["proposals"][0]["verification"]["isolation"]["renamed_for_global_conflict"] is True


def test_description_edit_is_verified_with_trigger_tasks(tmp_path):
    doc, md = make_doc(tmp_path)
    p = doc["proposals"][0]
    edits, errs = g.build_edits(TEXT, [{"old_text": "description: Use when demoing verify.", "new_text": "description: Use when demoing the verify flow."}])
    assert not errs
    p.update(kind="description", edits=edits, result_sha256=sha(g.apply_edits(TEXT, edits)))
    trig = lambda cid, word, want: {"id": cid, "prompt": f"{word} task {cid}", "expect_trigger": want, "exercises": ["DESC"]}  # noqa: E731
    cases = [trig(f"t{i}", "use-skill", True) for i in range(1, 7)] + [trig(f"n{i}", "plain", False) for i in range(1, 7)]
    res, gen, _ = run(doc, cases)
    v = res["proposals"][0]["verification"]
    assert v["status"] == "verified", v["reasons"]
    assert [t["id"] for t in v["touched_requirements"]] == ["DESC"] and v["touched_requirements"][0]["exercised_by"] == [c["id"] for c in cases]
    assert "should NOT activate" in gen.calls[0][1] or "should not activate" in gen.calls[0][1]


def test_validate_cases_drops_unsafe_and_unchecked_tasks():
    raw = [{"id": "ok", "prompt": "p", "exercises": ["D1"], "assertions": [{"type": "contains", "value": "x"}, {"type": "command", "value": "rm -rf /"},
                                                                         {"type": "regex", "value": "("}, {"type": "tool_called", "value": "bash"}]},
           {"id": "abs", "prompt": "p", "exercises": ["D1"], "files": {"/etc/passwd": "x"}, "assertions": [{"type": "contains", "value": "x"}]},
           {"id": "dots", "prompt": "p", "exercises": ["D1"], "files": {"../x": "x"}, "assertions": [{"type": "contains", "value": "x"}]},
           {"id": "none", "prompt": "p", "exercises": ["D1"]},
           {"id": "noex", "prompt": "p", "exercises": ["ZZ"], "assertions": [{"type": "contains", "value": "x"}]},
           {"id": "fe", "prompt": "p", "exercises": ["D1"], "assertions": [{"type": "file_exists", "value": "/abs"}, {"type": "file_contains", "value": "a/b.txt:hi"}]}]
    cases, dropped = V.validate_cases(raw, {"D1"}, "compress", 8)
    assert [c["id"] for c in cases] == ["ok", "fe"]
    assert cases[0]["assertions"] == [{"type": "contains", "value": "x"}] and cases[1]["assertions"] == [{"type": "file_contains", "value": "a/b.txt:hi"}]
    assert len(dropped) == 4
    desc, _ = V.validate_cases([{"id": "t", "prompt": "p", "expect_trigger": False, "exercises": []}, {"id": "u", "prompt": "p"}], {"DESC"}, "description", 8)
    assert [(c["id"], c["expect_trigger"], c["exercises"]) for c in desc] == [("t", False, ["DESC"])]


def synthetic(pairs):
    """graded + runs for decide(): pairs = [(case, rep, original_ok, edited_ok)]"""
    cells, runs = {}, []
    for cid, rep, a, b in pairs:
        cells[(cid, "claude", None, rep)] = {"current": a, "candidate": b}
        for arm in V.ARMS:
            runs.append({"case": cid, "runtime": "claude", "model": None, "rep": rep, "variant": arm, "status": "ok", "activated": True})
    return {"cells": cells, "judge": {}}, runs


IDS = [f"t{i}" for i in range(12)]
CASES = {c: {"id": c, "exercises": ["D1"], "expect_trigger": None, "rubric": []} for c in IDS}
TOUCHED = [{"id": "D1", "text": "t"}]


def decide(pairs, planned=12, repeats=2, **kw):
    g_, runs = synthetic(pairs)
    kw.setdefault("min_informative", 0)
    return V.decide(g_, CASES, runs, TOUCHED, "compress", planned_tasks=planned, repeats=repeats, margin_pp=20, **kw)


def per_task(spec, reps=2):
    """spec: {task: (original_outcomes, edited_outcomes)} each a list of bool|None per repeat"""
    return [(t, i, a, b) for t, (oa, ob) in spec.items() for i, (a, b) in enumerate(zip(oa, ob))]


def test_decision_thresholds():
    ok = [(c, r, True, True) for c in IDS for r in range(2)]
    assert decide(ok)["status"] == "verified"
    # 4 of 12 tasks lost and no win is not significant (p=0.125): inconclusive, not regression
    v = decide([(c, r, True, c not in IDS[:4]) for c in IDS for r in range(2)])
    assert v["status"] == "inconclusive" and v["tasks"]["losses"] == 4 and v["tasks"]["sign_test_p"] == 0.125
    assert decide([(c, r, True, False) for c in IDS for r in range(2)])["status"] == "regression"
    v = decide([(c, r, False, False) for c in IDS for r in range(2)])  # the original fails everything: tasks say nothing
    assert v["status"] == "inconclusive" and "original passes only" in " ".join(v["reasons"])
    v = decide(ok[:12] + [(c, r, None, True) for c, r, *_ in ok[12:]])  # errors leave 6 gradable tasks of 12 planned
    assert "could be graded" in " ".join(v["reasons"]) and v["tasks"]["n_tasks"] == 6
    assert V.min_tasks(10) > V.min_tasks(20) == 11


def test_repeats_never_count_as_extra_tasks():
    # 3 tasks x 10 repeats = 30 runs, none lost: 30 runs would pass a run-level Wilson bound, 3 tasks cannot
    v = decide([(t, r, True, True) for t in IDS[:3] for r in range(10)], planned=3, repeats=10)
    t = v["tasks"]
    assert v["status"] == "inconclusive" and (t["n_tasks"], t["graded_runs"], t["losses"], t["min_tasks"]) == (3, 30, 0, 11)
    assert "small sample" in v["reasons"][0] and "3 gradable task" in v["reasons"][0]
    assert V.stats.wilson(0, 30, V.Z_ONE_SIDED_95)[1] < 0.2 < V.stats.wilson(0, 3, V.Z_ONE_SIDED_95)[1]
    # one task lost on every one of its 10 repeats is ONE lost task, not 10 losses
    v = decide([("t0", r, True, False) for r in range(10)] + [(t, 0, True, True) for t in IDS[1:]], planned=12, repeats=10)
    assert (v["tasks"]["losses"], v["tasks"]["n_tasks"], v["tasks"]["loss_cases"]) == (1, 12, ["t0"])


def test_eleven_tasks_without_a_loss_are_verified_and_ten_are_not():
    v = decide([(t, r, True, True) for t in IDS[:11] for r in range(2)], planned=11)
    assert v["status"] == "verified" and (v["tasks"]["n_tasks"], v["tasks"]["ties"], v["tasks"]["min_tasks"]) == (11, 11, 11)
    assert v["tasks"]["loss_rate_upper95"] <= 0.2 and v["tasks"]["unit"] == "task"
    v = decide([(t, r, True, True) for t in IDS[:10] for r in range(2)], planned=10)
    assert v["status"] == "inconclusive" and "at least 11" in v["reason"]


def test_mixed_repeat_outcomes_are_compared_by_task_pass_rate():
    spec = {"t0": ([True, False], [False, True]),    # 1/2 vs 1/2 on different repeats: tie, not a loss
            "t1": ([True, True], [True, False]),     # 2/2 -> 1/2: lost
            "t2": ([False, True], [True, True]),     # 1/2 -> 2/2: won
            "t3": ([True, True], [True, True])}
    spec.update({t: ([True, True], [True, True]) for t in IDS[4:12]})
    v = decide(per_task(spec))
    assert (v["tasks"]["wins"], v["tasks"]["losses"], v["tasks"]["ties"], v["tasks"]["loss_cases"]) == (1, 1, 10, ["t1"])
    assert v["status"] == "verified" and not v["noninferiority"]["strict_verified"]
    # without the lost task, a tie and a win on mixed repeats verify
    spec["t1"] = ([True, True], [True, True])
    v = decide(per_task(spec))
    assert v["status"] == "verified" and (v["tasks"]["wins"], v["tasks"]["losses"], v["tasks"]["ties"]) == (1, 0, 11)
    # repeats that errored in one arm are left out of that task's comparison
    v = decide(per_task({**spec, "t0": ([True, True], [True, None])}))
    assert v["tasks"]["graded_runs"] == 23 and v["tasks"]["losses"] == 0


def test_wins_never_offset_losses():
    # 6 won tasks + 6 lost tasks: a net-deficit rule would turn this into 0 losses
    v = decide([(t, r, True, False) for t in IDS[:6] for r in range(2)] + [(t, r, False, True) for t in IDS[6:] for r in range(2)])
    assert v["status"] == "inconclusive" and (v["tasks"]["wins"], v["tasks"]["losses"], v["tasks"]["n_tasks"]) == (6, 6, 12)
    assert v["tasks"]["loss_rate"] == 0.5 and v["tasks"]["loss_rate_upper95"] > 0.2 and any("non-inferiority not shown" in r for r in v["reasons"])
    # losses concentrated in one task are not offset by wins elsewhere
    many = [("t0", r, True, r != 0) for r in range(10)] + [(t, r, False, True) for t in IDS[1:] for r in range(2)]
    v = decide(many, repeats=10)
    assert v["status"] == "inconclusive" and v["tasks"]["loss_cases"] == ["t0"] and any("did worse on task(s): t0" in r for r in v["reasons"])
    # the bound itself: 1 lost task of 12 is above 20pp, of 30 below
    assert V.stats.wilson(1, 12, V.Z_ONE_SIDED_95)[1] > 0.2 > V.stats.wilson(1, 30, V.Z_ONE_SIDED_95)[1]


def test_gate_flag_keeps_review_after_verification():
    p = {"status": "needs_human_review", "status_reasons": [], "apply": {"allowed": True, "requires_review": True},
         "gates": [{"id": "x", "passed": False, "level": "review", "detail": "d"}]}
    V.apply_verdict(p, {"status": "verified", "reason": "ok"})
    assert p["status"] == "verified" and p["apply"]["requires_review"] is True


def test_eligibility_filters(tmp_path):
    doc, _ = make_doc(tmp_path)
    p = doc["proposals"][0]
    assert V.eligible(doc)[0] == [p]
    assert V.eligible(doc, only=["nope"])[0] == []
    assert V.eligible(doc, skill_dir=tmp_path / "elsewhere")[1][0]["reason"] == "outside --skill-dir"
    p["verification"] = {"status": "inconclusive"}
    assert V.eligible(doc)[0] == [] and V.eligible(doc, reverify=True)[0] == [p]


def test_bad_inputs_are_refused(tmp_path):
    doc, _ = make_doc(tmp_path)
    with pytest.raises(ValueError, match="repeat"):
        V.verify_improvements(doc, repeat=1)
    with pytest.raises(ValueError, match="improvements JSON"):
        V.verify_improvements({"kind": "report"})


def test_cli_dry_run_prints_plan_and_writes_nothing(tmp_path, capsys):
    doc, _ = make_doc(tmp_path)
    f = tmp_path / "improvements.json"
    f.write_text(json.dumps(doc))
    assert main(["verify", str(f)]) == 0
    out = capsys.readouterr().out
    assert "DRY RUN" in out and "73 model calls" in out and "not an OS sandbox" in out
    assert json.loads(f.read_text()) == doc
    assert main(["verify", str(f), "--repeat", "1"]) == 2


def test_default_informative_gate_and_leak_detection():
    pairs = [(c, r, True, True) for c in IDS for r in range(2)]
    v = decide(pairs, min_informative=6)
    assert v["status"] == "inconclusive"
    assert v["validity"]["ceiling"] == 12 and v["validity"]["informative"] == 0
    raw = [case("leak", ["D1"], asserts=("secret",), declare=False),
           case("declared", ["D1"], asserts=("secret",))]
    cases, _ = V.validate_cases(raw, {"D1"}, "compress", 2)
    assert V.undeclared_requirements(cases, "Use SECRET in your answer") == {"leak": ["secret"]}


def test_activation_table_is_descriptive_and_handles_unknowns():
    t = V.stats.activation_table([(True, True), (True, False), (False, False)])
    assert (t["invoked"]["passed"], t["invoked"]["failed"]) == (1, 1)
    assert t["not_invoked"]["failed"] == 1 and t["lift_when_invoked_pp"] == 50
    assert t["descriptive_only"] and not t["causal"]


def test_extra_checks_are_in_dry_run_budget(tmp_path):
    doc, _ = make_doc(tmp_path)
    res, gen, judge = run(doc, yes=False, reference_check=True, confirm_losses=True, call_cap=200)
    row = res["verify"]["plan"]["proposals"][0]
    assert row["reference_calls"] == 12 and row["confirm_calls_max"] == 72
    assert row["max_calls"] == 157 and not gen.calls and not judge.prompts


def test_reference_check_grades_files_and_hides_skill():
    prompts = []
    def runner(role, prompt):
        prompts.append(prompt)
        return json.dumps({"answer": "done", "files": {"out.txt": "hello"}})
    raw = [{"id": "f", "prompt": "create out.txt with hello", "exercises": ["D1"],
            "assertions": [{"type": "file_contains", "value": "out.txt:hello"}]}]
    cases, _ = V.validate_cases(raw, {"D1"}, "compress", 1)
    result = V.reference_check(cases, j.Caller(runner, j.Budget(1), []))
    assert result["solvable"] == ["f"] and result["calls"] == 1
    assert "create out.txt with hello" in prompts[0] and TEXT not in prompts[0]


def test_confirm_losses_uses_fresh_runs_and_call_cap(tmp_path):
    doc, _ = make_doc(tmp_path)
    calls = []
    def fake_suite(suite, **kwargs):
        calls.append([c["id"] for c in suite["cases"]])
        runs = []
        for row in bench.build_matrix(suite):
            fail = len(calls) == 1 and row["case"] == "c1" and row["variant"] == "candidate"
            runs.append({**row, "status": "ok", "assertions": [{"passed": not fail}], "activated": True})
        return {"runs": runs}
    cases = [case(f"c{i}", ["D3"], asserts=("SKILLED",)) for i in range(1, 13)]
    res, *_ = run(doc, cases, run_suite_fn=fake_suite, confirm_losses=True, call_cap=200)
    v = res["proposals"][0]["verification"]
    assert calls[1] == ["c1"]
    assert v["confirm_losses"]["not_replicated"] == ["c1"]
    assert v["confirm_losses"]["calls"] == 4 and res["verify"]["calls"]["used"] <= 200


# ------------------------------------------------------------------ undeclared literals are informational; budget planning; reference files
def test_file_only_literals_are_kept_and_verified(tmp_path):
    doc, _ = make_doc(tmp_path)
    hidden = [case(f"c{i}", ["D3"], declare=False) for i in range(1, 13)]  # prompts never mention "alpha": only the file states it
    res, *_ = run(doc, hidden)
    v = res["proposals"][0]["verification"]
    assert v["status"] == "verified", v["reasons"]
    assert v["tasks"]["n_tasks"] == 12 and v["validity"]["flagged_undeclared"] == 12 and len(v["validity"]["undeclared_requirement"]) == 12
    assert "excluded_undeclared_requirement" not in v["validity"] and "excluded_from_decision" not in v["validity"]
    assert "12 flagged" in V.summary_text(res) and "excluded" not in V.summary_text(res).split("tasks:")[1].split("\n")[0]


def test_informative_gate_still_applies_to_file_only_tasks(tmp_path):
    doc, _ = make_doc(tmp_path)
    hidden = [case(f"c{i}", ["D3"], declare=False) for i in range(1, 13)]
    res, *_ = run(doc, hidden, min_informative=6)  # every task passes in both arms: all ceiling, none informative
    v = res["proposals"][0]["verification"]
    assert v["status"] == "inconclusive" and "informative" in v["reason"] and v["validity"]["flagged_undeclared"] == 12


def _three(doc):
    base = doc["proposals"][0]
    for pid, saved in (("p_small", 5), ("p_big", 900), ("p_mid", 120)):
        doc["proposals"].append({**base, "id": pid, "token_delta": {"tokens_saved": saved}})
    doc["proposals"].pop(0)
    return doc


def test_plan_orders_by_token_saving_and_states_the_cap_that_covers_all(tmp_path):
    doc, _ = make_doc(tmp_path)
    doc = _three(doc)
    res, gen, _ = run(doc, yes=False, call_cap=80)
    plan = res["verify"]["plan"]
    assert [r["id"] for r in plan["proposals"]] == ["p_big", "p_mid", "p_small"]
    assert plan["call_cap_total_needed"] == 3 * 73 and plan["covers_all"] is False and plan["proposals_full"] == 1
    text = V.summary_text(res)
    assert "--call-cap-total 219" in text and "verifies only 1 of 3" in text and "needs 73 calls" in text and not gen.calls
    res, *_ = run(doc, yes=False, call_cap=219)
    assert res["verify"]["plan"]["covers_all"] is True and "--call-cap-total" not in V.summary_text(res)


def test_default_cap_covers_up_to_five_proposals_and_respects_the_usd_cap(tmp_path):
    doc, _ = make_doc(tmp_path)
    doc = _three(doc)
    res, *_ = run(doc, yes=False, call_cap=None)
    assert res["verify"]["plan"]["call_cap"] == 219 and res["verify"]["plan"]["covers_all"] is True
    res1, *_ = run(make_doc(tmp_path / "one")[0], yes=False, call_cap=None)
    assert res1["verify"]["plan"]["call_cap"] == V.DEFAULT_CALL_CAP  # never below the old default
    doc["verify"] = {"calls": {"used": 50, "cap": 80, "log": []}, "usd": {"reported_total": 5.0}}  # $0.10 per call observed
    res, *_ = run(doc, yes=False, call_cap=None, max_total_usd=10.0)
    plan = res["verify"]["plan"]
    assert plan["call_cap"] == 100 and plan["usd_per_call_observed"] == 0.1
    assert plan["estimated_usd"] == round(plan["max_calls"] * 0.1, 2) and "estimate $" in V.summary_text(res)


def _reference_doc(tmp_path, tasks_text):
    doc, md = make_doc(tmp_path)
    ref = md.parent / "references" / "api.md"
    ref.parent.mkdir()
    old = "# API\nMUST send header X-Token: zeta9.\nALWAYS retry twice.\n"
    ref.write_text(old, encoding="utf-8")
    edits, errs = g.build_edits(old, [{"old_text": "ALWAYS retry twice.", "new_text": "Always retry twice."}])
    assert not errs
    new = g.apply_edits(old, edits)
    p = doc["proposals"][0]
    items = [{"id": r["id"], "text": r["text"], "source": "deterministic", "final": "preserved", "start_line": r["old_span"]["start_line"]}
             for r in j.det_requirements(old)]
    p.update(target_path=str(ref), target={"path": str(ref), "kind": "skill"}, base_sha256=sha(old), edits=edits, result_sha256=sha(new),
             patch={"diff": g.unified_diff(old, new, "api.md")}, requirements={"items": items})
    return doc, items


def test_reference_file_tasks_that_never_need_the_file_are_skipped_before_arms(tmp_path):
    doc, items = _reference_doc(tmp_path, None)
    ids = [r["id"] for r in items]
    tasks = [case(f"c{i}", ids[:1], asserts=("unrelated-word",)) for i in range(1, 13)]
    res, gen, _ = run(doc, tasks)
    v = res["proposals"][0]["verification"]
    assert v["status"] == "unsupported" and v["reason_code"] == "reference_not_exercised" and v["reason"].startswith("reference_not_exercised")
    assert v["calls"]["runs"] == 0 and res["verify"]["calls"]["used"] == 1 and len(gen.calls) == 1 and "reference file" in gen.calls[0][1].lower()
    assert res["proposals"][0]["status"] == "judge_supported"  # claim untouched
    tasks = [case(f"c{i}", ids[:1], asserts=("zeta9",), declare=False) for i in range(1, 13)]
    res, *_ = run(doc, tasks)
    v = res["proposals"][0]["verification"]
    assert v.get("reason_code") != "reference_not_exercised" and v["calls"]["runs"] == 48 and v["validity"]["flagged_undeclared"] == 12
