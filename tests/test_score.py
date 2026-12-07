import argparse
import json

import pytest

from agent_eval.report import score as S

W = {"task_success": 60, "reliability": 20, "token_cost_efficiency": 20}
BASE = {"task_success": {"value": 0.95, "n": 40}, "reliability": 0.9, "token_cost_efficiency": 0.5}


def cand(**o):
    d = {"task_success": {"value": 0.95, "n": 40}, "reliability": 0.9, "token_cost_efficiency": 0.9}
    d.update(o)
    return d


def test_no_score_without_opt_in():
    r = S.evaluate(BASE, cand(), W)
    assert r["score"] is None and any("opt_in" in x for x in r["withheld_reasons"])
    assert r["gate"]["verdict"] == "pass"


def test_opt_in_score_values():
    r = S.evaluate(BASE, cand(), W, opt_in=True)
    assert r["score"]["baseline"] == 85.0   # .6*.95+.2*.9+.2*.5
    assert r["score"]["candidate"] == 93.0
    assert r["score"]["delta"] == 8.0
    assert r["coverage"]["candidate"] == 1.0


def test_token_savings_cannot_mask_task_regression():
    r = S.evaluate(BASE, cand(task_success={"value": 0.60, "n": 40}, token_cost_efficiency=1.0), W, opt_in=True)
    assert r["gate"]["verdict"] == "fail"
    assert r["score"] is None


def test_tolerance_boundary_passes_and_beyond_fails():
    ok = S.quality_gate({"task_success": 0.95}, {"task_success": 0.90}, max_task_regression=0.05)
    bad = S.quality_gate({"task_success": 0.95}, {"task_success": 0.89}, max_task_regression=0.05)
    assert ok["verdict"] == "pass" and bad["verdict"] == "fail"


def test_missing_task_metric_is_insufficient_not_pass():
    c = cand()
    del c["task_success"]
    r = S.evaluate(BASE, c, W, opt_in=True, min_coverage=0.3)
    assert r["gate"]["verdict"] == "insufficient_data" and r["score"] is None


def test_min_samples_enforced_and_unknown_n_insufficient():
    g = S.quality_gate(BASE, cand(task_success={"value": 0.95, "n": 3}), min_samples=10)
    assert g["verdict"] == "insufficient_data"
    g = S.quality_gate({"task_success": 0.9}, {"task_success": 0.9}, min_samples=10)
    assert g["verdict"] == "insufficient_data"


def test_zero_sample_task_success_is_insufficient():
    r = S.evaluate(BASE, cand(task_success={"value": 1, "n": 0}), W, opt_in=True)
    assert r["gate"]["verdict"] == "insufficient_data"
    assert r["score"] is None
    assert "task_success" in r["coverage"]["missing_candidate"]


def test_zero_sample_weighted_metric_is_missing_not_zero_filled():
    r = S.evaluate(BASE, cand(reliability={"value": 1, "n": 0}), W, opt_in=True)
    assert r["gate"]["verdict"] == "pass"
    assert r["score"] is None
    assert r["coverage"]["candidate"] == pytest.approx(0.8)
    assert r["coverage"]["missing_candidate"] == ["reliability"]


@pytest.mark.parametrize("floor", [0, -1, True, 1.5, "1"])
def test_invalid_min_samples_rejected(floor):
    with pytest.raises(S.ScoreInputError, match="min_samples"):
        S.quality_gate(BASE, cand(), min_samples=floor)


def test_no_zero_fill_and_coverage_reported():
    b = {k: v for k, v in BASE.items() if k != "token_cost_efficiency"}
    c = {k: v for k, v in cand().items() if k != "token_cost_efficiency"}
    strict = S.evaluate(b, c, W, opt_in=True)  # default min_coverage 1.0
    assert strict["score"] is None
    assert strict["coverage"]["candidate"] == pytest.approx(0.8)
    assert strict["coverage"]["missing_candidate"] == ["token_cost_efficiency"]
    loose = S.evaluate(b, c, W, opt_in=True, min_coverage=0.8)
    # renormalized over measured (not zero-filled, which would give 71.2 / 74.8... lower)
    assert loose["score"]["candidate"] == pytest.approx((60 * 0.95 + 20 * 0.9) / 80 * 100, abs=0.05)


def test_delta_withheld_when_metric_sets_differ():
    b = {k: v for k, v in BASE.items() if k != "reliability"}
    r = S.evaluate(b, cand(), W, opt_in=True, min_coverage=0.7)
    assert r["score"]["delta"] is None


@pytest.mark.parametrize("bad", [1.2, -0.1, float("nan"), True, "0.5"])
def test_invalid_metric_rejected(bad):
    with pytest.raises(S.ScoreInputError):
        S.evaluate(BASE, cand(reliability=bad), W)


@pytest.mark.parametrize("w", [None, {}, {"a": 0}, {"a": -1}, {"a": float("inf")}])
def test_weights_required_and_validated(w):
    with pytest.raises(S.ScoreInputError):
        S.evaluate(BASE, cand(), w)


def test_zero_weight_metric_ignored_for_coverage():
    c = S.coverage({"task_success": 0.9}, {"task_success": 1, "static_quality": 0})
    assert c["coverage"] == 1.0 and c["missing"] == []


def test_run_and_register(tmp_path, capsys):
    payload = {"baseline": BASE, "candidate": cand(), "weights": W, "opt_in": True}
    assert S.run(payload)["score"]["candidate"] == 93.0
    with pytest.raises(S.ScoreInputError):
        S.run({**payload, "bogus": 1})
    f = tmp_path / "in.json"
    f.write_text(json.dumps(payload))
    ap = argparse.ArgumentParser()
    S.register(ap.add_subparsers())
    args = ap.parse_args(["score", str(f)])
    assert args.func(args) == 0
    assert json.loads(capsys.readouterr().out)["score"]["scale"] == "0-100"
    f.write_text("{")
    assert args.func(args) == 2


def test_plan_template_is_not_applied_implicitly():
    assert sum(S.PLAN_SUGGESTED_WEIGHTS.values()) == 100
    with pytest.raises(S.ScoreInputError):
        S.evaluate(BASE, cand(), None, opt_in=True)
