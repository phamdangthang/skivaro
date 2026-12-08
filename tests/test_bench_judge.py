import argparse
import json
import sys

import pytest

from agent_eval.benchmark import bench
from agent_eval.benchmark import bench_judge

SCRIPT = ("import sys,json;p=sys.argv[1];o=p.split('<agent_output>')[1];"
          "print('noise', json.dumps({'score': 0.9 if 'GOOD' in o else 0.1, 'pass': True, 'reason': 'secret reason'}))")
JUDGE = {"runtime": "command", "command": [sys.executable, "-c", SCRIPT, "{prompt}"]}


def suite(**kw):
    return {"name": "j", "runtimes": [{"runtime": "claude", "models": ["sonnet"]}], "judge": JUDGE,
            "cases": [{"id": "a", "prompt": "p", "assertions": [{"type": "judge", "rubric": "be good", "threshold": 0.5}]}], **kw}


def test_validate_errors():
    bench_judge.validate(suite())
    bench_judge.validate({"name": "x", "cases": [{"id": "a", "prompt": "p"}]})
    cases = lambda a: [{"id": "a", "prompt": "p", "assertions": [a]}]  # noqa: E731
    bad = [
        ({**suite(), "judge": None}, "needs suite.judge"),
        ({**suite(), "judge": {"runtime": "gpt"}}, "runtime must be"),
        ({**suite(), "judge": {"runtime": "command", "command": ["x"]}}, "{prompt}"),
        ({**suite(), "judge": {**JUDGE, "bogus": 1}}, "unknown suite.judge key"),
        ({**suite(), "cases": cases({"type": "judge", "rubric": " "})}, "rubric"),
        ({**suite(), "cases": cases({"type": "judge", "rubric": "r", "threshold": 2})}, "threshold"),
        ({**suite(), "judge": {"runtime": "claude", "model": "sonnet"}}, "self-grading"),
    ]
    for spec, msg in bad:
        with pytest.raises(bench.SuiteError, match=msg):
            bench_judge.validate(spec)
    bench_judge.validate({**suite(), "judge": {"runtime": "claude", "model": "sonnet", "allow_same_model": True}})
    bench_judge.validate({**suite(), "judge": {"runtime": "claude", "model": "opus"}})


def test_check_scores_masks_and_hides_reason():
    a = {"type": "judge", "rubric": "be good", "threshold": 0.5}
    ok = bench_judge.check(a, "GOOD answer", suite())
    assert ok == {"type": "judge", "passed": True, "score": 0.9, "error": None}
    assert bench_judge.check(a, "meh", suite())["passed"] is False
    assert "reason" not in json.dumps(ok)
    p = bench_judge.build_prompt("r", "key sk-ant-api03-" + "a" * 40 + " " + "x" * 30000)
    assert "sk-ant-api03-" + "a" * 40 not in p and len(p) < 21000


def test_check_errors():
    a = {"rubric": "r"}
    bad = {**suite(), "judge": {"runtime": "command", "command": [sys.executable, "-c", "print('no json')", "{prompt}"]}}
    assert bench_judge.check(a, "t", bad)["error"] == "judge output has no valid verdict"
    gone = {**suite(), "judge": {"runtime": "command", "command": ["/nonexistent-judge", "{prompt}"]}}
    r = bench_judge.check(a, "t", gone)
    assert r["passed"] is None and "cannot start" in r["error"]


def test_parse_verdict_nested():
    assert bench_judge.parse_verdict(json.dumps({"result": 'ok {"score": 0.7, "pass": true}'}))["score"] == 0.7
    assert bench_judge.parse_verdict("nothing") is None


def test_build_command_has_no_tools():
    c = bench_judge.build_command({"runtime": "claude", "model": "m"}, "P")
    assert c[:2] == ["claude", "-p"] and c[-2:] == ["--tools", ""] and "--no-session-persistence" in c and "0.2" in c
    assert "--no-tools" in bench_judge.build_command({"runtime": "omp"}, "P")


def labels(tmp_path, rows):
    p = tmp_path / "l.jsonl"
    p.write_text("\n".join(json.dumps({"rubric": "be good", **r}) for r in rows))
    return p


def test_calibrate_verdicts(tmp_path):
    G, B = "GOOD", "bad"
    good = labels(tmp_path, [{"text": G, "human_pass": True}] * 15 + [{"text": B, "human_pass": False}] * 15)
    r = bench_judge.calibrate(good, suite())
    assert (r["n"], r["agreement_pct"], r["kappa"], r["bias_pp"], r["verdict"]) == (30, 100.0, 1.0, 0.0, "usable")
    assert r["agreement_ci95"][1] == 100.0 and 85 < r["agreement_ci95"][0] < 95 and r["message"] is None
    # judge is too lenient: passes 10 of 25 cases humans reject
    lenient = labels(tmp_path, [{"text": G, "human_pass": True}] * 15 + [{"text": G, "human_pass": False}] * 10
                     + [{"text": B, "human_pass": False}] * 15)
    r = bench_judge.calibrate(lenient, suite())
    assert r["bias_pp"] == 25.0 and r["verdict"] == "weak" and r["judge_pass_rate"] == 62.5
    rand = labels(tmp_path, [{"text": G, "human_pass": False}, {"text": B, "human_pass": True}] * 15)
    assert bench_judge.calibrate(rand, suite())["verdict"] == "unusable"


def test_calibrate_small_sample_is_insufficient(tmp_path):
    r = bench_judge.calibrate(labels(tmp_path, [{"text": "GOOD", "human_pass": True}, {"text": "bad", "human_pass": False}]), suite())
    assert r["kappa"] == 1.0 and r["verdict"] == "insufficient_sample"
    assert "28 more labelled" in r["message"] and "4 more human-pass" in r["message"] and "4 more human-fail" in r["message"]
    skew = labels(tmp_path, [{"text": "GOOD", "human_pass": True}] * 28 + [{"text": "bad", "human_pass": False}] * 2)
    assert "3 more human-fail" in bench_judge.calibrate(skew, suite())["message"]


def test_calibrate_with_many_judge_errors_is_insufficient(tmp_path):
    # the judge crashes on 5 of 35 rows (14% > 10%): agreement on the rest would look better than it is
    crash = SCRIPT.replace("print(", "sys.exit(1) if 'CRASH' in o else print(", 1)
    s = suite(judge={"runtime": "command", "command": [sys.executable, "-c", crash, "{prompt}"]})
    rows = [{"text": "GOOD", "human_pass": True}] * 15 + [{"text": "bad", "human_pass": False}] * 15 \
        + [{"text": "CRASH", "human_pass": False}] * 5
    r = bench_judge.calibrate(labels(tmp_path, rows), s)
    assert (r["n"], r["errors"]) == (30, 5) and r["verdict"] == "insufficient_sample"
    assert "judge errors on at most 10% of rows (got 5 of 35)" in r["message"]


def test_cli(tmp_path, monkeypatch, capsys):
    s = tmp_path / "s.json"
    s.write_text(json.dumps(suite()))
    lab = labels(tmp_path, [{"text": "GOOD", "human_pass": True}, {"text": "bad", "human_pass": False}])
    ap = argparse.ArgumentParser()
    bench_judge.register(ap.add_subparsers())
    monkeypatch.setattr(bench_judge.subprocess, "run", lambda *a, **k: pytest.fail("ran judge without --yes"))
    args = ap.parse_args(["judge-calibrate", str(lab), "--suite", str(s)])
    assert args.fn(args) == 0 and "DRY RUN" in capsys.readouterr().out
    monkeypatch.undo()
    out = tmp_path / "o.json"
    args = ap.parse_args(["judge-calibrate", str(lab), "--suite", str(s), "--yes", "-o", str(out)])
    assert args.fn(args) == 0 and json.loads(out.read_text())["verdict"] == "insufficient_sample"
    assert "95% CI" in capsys.readouterr().out


# ------------------------------------------------------------------ calibration as a gate
def test_calibration_result_records_judge_identity_and_date(tmp_path):
    rows = [{"text": "GOOD" if i % 2 else "bad", "rubric": "be good", "human_pass": bool(i % 2)} for i in range(40)]
    lab = tmp_path / "l.jsonl"
    lab.write_text("\n".join(json.dumps(r) for r in rows))
    res = bench_judge.calibrate(lab, suite())
    assert res["judge"] == {"runtime": "command", "model": None} and len(res["created"]) == 10 and res["kappa"] == 1.0
    out = tmp_path / "cal.json"
    out.write_text(json.dumps(res))
    cals, src = bench_judge.load_calibration(out)
    assert src == str(out) and cals[0]["kind"] == "judge-calibration"
    rec = bench_judge.calibration_record(cals, "command", None)
    assert rec["calibrated"] is True and rec["n"] == 40 and rec["labels_date"] == res["created"]
    assert bench_judge.calibration_record(cals, "claude", None)["calibrated"] is False  # another judge identity


def test_calibration_record_floor_and_prevalence():
    cal = {"kind": "judge-calibration", "created": "2026-12-01", "judge": {"runtime": "claude", "model": "m"}, "n": 35, "kappa": 0.7,
           "agreement_ci95": [60, 90], "human_pass_rate": 90.0, "verdict": "usable"}
    rec = bench_judge.calibration_record(cal, "claude", "m")
    assert rec["calibrated"] and "imbalanced" in rec["prevalence_warning"]
    assert not bench_judge.calibration_record(cal, "claude", "m", floor=0.75)["calibrated"]
    assert not bench_judge.calibration_record({**cal, "n": 20}, "claude", "m")["calibrated"]
    assert bench_judge.calibration_record(None, "claude", "m")["reason"] == "no calibration supplied"


def test_load_calibration_defaults_and_errors(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    assert bench_judge.load_calibration() == ([], None)
    (tmp_path / "home" / ".skivaro").mkdir(parents=True)
    f = tmp_path / "home" / ".skivaro" / "calibration.json"
    f.write_text(json.dumps({"calibrations": [{"kind": "judge-calibration", "n": 1}]}))
    assert bench_judge.load_calibration()[0][0]["n"] == 1
    bad = tmp_path / "bad.json"
    bad.write_text("{}")
    with pytest.raises(bench.SuiteError, match="no judge-calibration"):
        bench_judge.load_calibration(bad)
    with pytest.raises(bench.SuiteError, match="cannot read"):
        bench_judge.load_calibration(tmp_path / "nope.json")
