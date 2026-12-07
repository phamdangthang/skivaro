"""Optional, explicit-opt-in weighted score with a mandatory quality gate (PLAN §8).

The product deliberately has no default 0-100 headline number. This module is a standalone helper for users who
*choose* a weighting. Nothing here supplies data or weights for you:

* **Inputs** are normalized evidence metrics in ``[0, 1]`` (higher is better), each optionally carrying a sample
  size ``n``. A metric that was not measured is simply absent; it is never zero-filled.
* **Weights** are user-defined, non-negative and supplied explicitly. ``PLAN_SUGGESTED_WEIGHTS`` is only a template
  the caller may copy; it is never applied implicitly.
* **Coverage** (share of supplied weight whose metric was measured) is always reported. The score is withheld
  below ``min_coverage`` (default 1.0) and, when released with partial coverage, is renormalized over measured
  metrics only and labelled with that coverage.
* **Quality gate** compares candidate to baseline on the task-success metric. A regression beyond
  ``max_task_regression`` (default 0) fails the gate; missing/too-small evidence gives ``insufficient_data``.
  The score is released only when ``opt_in=True`` AND the gate passes AND coverage is sufficient. Otherwise
  ``score`` is ``None`` with ``withheld_reasons``. A high score never overrides a failed gate.

Limitations: the score is a user-weighted reference figure, not an industry standard; it is only as good as the
normalization the caller applied to each metric; sample sizes are checked against a floor, not tested
statistically (use ``stats.py`` for that); metrics are assumed independent and comparable across configurations.
"""

from __future__ import annotations

import json
import math
from typing import Any, Mapping

TASK_METRIC = "task_success"

# Design suggestion from PLAN §8, NOT an industry standard and NOT applied unless the caller passes it.
PLAN_SUGGESTED_WEIGHTS: dict[str, float] = {
    "task_success": 30,
    "reliability": 15,
    "instruction_adherence": 15,
    "tool_efficiency": 10,
    "token_cost_efficiency": 10,
    "performance": 5,
    "static_quality": 5,
    "safety_security": 10,
}


class ScoreInputError(ValueError):
    """Malformed metrics/weights/config (a caller bug, distinct from insufficient evidence)."""


def _num(x: Any, what: str) -> float:
    if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x):
        raise ScoreInputError(f"{what} must be a finite number, got {x!r}")
    return float(x)


def _norm_metrics(metrics: Mapping[str, Any] | None, label: str) -> dict[str, dict[str, Any]]:
    """Accept normalized values with optional n; missing values and zero samples are not measured."""
    out: dict[str, dict[str, Any]] = {}
    for name, raw in (metrics or {}).items():
        n = None
        if isinstance(raw, Mapping):
            value, n = raw.get("value"), raw.get("n")
        else:
            value = raw
        if value is None:
            continue
        v = _num(value, f"{label} metric {name!r}")
        if not 0.0 <= v <= 1.0:
            raise ScoreInputError(f"{label} metric {name!r} must be normalized to [0,1], got {v}")
        if n is not None:
            if isinstance(n, bool) or not isinstance(n, int) or n < 0:
                raise ScoreInputError(f"{label} metric {name!r} n must be a non-negative int, got {n!r}")
            if n == 0:
                continue
        out[name] = {"value": v, "n": n}
    return out


def _norm_weights(weights: Mapping[str, Any] | None) -> dict[str, float]:
    if not weights:
        raise ScoreInputError("weights are required: supply explicit user-defined weights (no default is applied)")
    out: dict[str, float] = {}
    for name, w in weights.items():
        f = _num(w, f"weight {name!r}")
        if f < 0:
            raise ScoreInputError(f"weight {name!r} must be >= 0, got {f}")
        out[name] = f
    if sum(out.values()) <= 0:
        raise ScoreInputError("weights must have a positive sum")
    return out


def coverage(metrics: Mapping[str, Any] | None, weights: Mapping[str, Any]) -> dict[str, Any]:
    """Weight-share of measured metrics. Zero-weight metrics are ignored; extra metrics are listed, not scored."""
    m, w = _norm_metrics(metrics, "candidate"), _norm_weights(weights)
    total = sum(w.values())
    measured = [k for k, v in w.items() if v > 0 and k in m]
    missing = [k for k, v in w.items() if v > 0 and k not in m]
    return {
        "coverage": sum(w[k] for k in measured) / total,
        "measured": measured,
        "missing": missing,
        "unweighted_ignored": sorted(k for k in m if w.get(k, 0) <= 0),
    }


def _score(m: dict[str, dict[str, Any]], w: dict[str, float], min_coverage: float) -> dict[str, Any]:
    cov = coverage(m, w)
    res: dict[str, Any] = {**cov, "min_coverage": min_coverage, "value": None, "points": None}
    if cov["measured"] and cov["coverage"] >= min_coverage:
        den = sum(w[k] for k in cov["measured"])
        val = sum(w[k] * m[k]["value"] for k in cov["measured"]) / den
        res["value"] = val
        res["points"] = round(val * 100, 1)
        res["renormalized_over_measured"] = bool(cov["missing"])
    return res


def quality_gate(
    baseline: Mapping[str, Any] | None,
    candidate: Mapping[str, Any] | None,
    *,
    task_metric: str = TASK_METRIC,
    max_task_regression: float = 0.0,
    min_samples: int | None = None,
) -> dict[str, Any]:
    """Verdict ``pass`` | ``fail`` | ``insufficient_data`` on the task-success metric.

    ``min_samples`` (if set) requires each side to declare ``n`` >= that floor. Both sides must have the metric.
    """
    mt = _num(max_task_regression, "max_task_regression")
    if mt < 0:
        raise ScoreInputError("max_task_regression must be >= 0")
    if min_samples is not None and (
        isinstance(min_samples, bool) or not isinstance(min_samples, int) or min_samples < 1
    ):
        raise ScoreInputError("min_samples must be a positive integer")
    b, c = _norm_metrics(baseline, "baseline"), _norm_metrics(candidate, "candidate")
    gate: dict[str, Any] = {"metric": task_metric, "max_regression": mt, "verdict": "insufficient_data",
                            "baseline": None, "candidate": None, "delta": None, "reasons": []}
    for side, mm in (("baseline", b), ("candidate", c)):
        if task_metric not in mm:
            gate["reasons"].append(f"{side} lacks required metric {task_metric!r}")
            continue
        gate[side] = mm[task_metric]["value"]
        n = mm[task_metric]["n"]
        if min_samples is not None and (n is None or n < min_samples):
            gate["reasons"].append(f"{side} {task_metric!r} has n={n}, need >= {min_samples}")
    if gate["reasons"]:
        return gate
    gate["delta"] = gate["candidate"] - gate["baseline"]
    # tiny epsilon so float noise (0.95 - 0.9) never flips an exact-tolerance boundary
    if gate["delta"] < -mt - 1e-12:
        gate["verdict"] = "fail"
        gate["reasons"].append(
            f"{task_metric} regressed {gate['baseline']:.3f} -> {gate['candidate']:.3f} (allowed drop {mt:.3f})")
    else:
        gate["verdict"] = "pass"
    return gate


def evaluate(
    baseline: Mapping[str, Any] | None,
    candidate: Mapping[str, Any] | None,
    weights: Mapping[str, Any] | None,
    *,
    opt_in: bool = False,
    min_coverage: float = 1.0,
    task_metric: str = TASK_METRIC,
    max_task_regression: float = 0.0,
    min_samples: int | None = None,
) -> dict[str, Any]:
    """Coverage + gate + (only if explicitly opted in and every requirement holds) a weighted 0-100 score."""
    w = _norm_weights(weights)
    mc = _num(min_coverage, "min_coverage")
    if not 0.0 < mc <= 1.0:
        raise ScoreInputError("min_coverage must be in (0, 1]")
    b, c = _norm_metrics(baseline, "baseline"), _norm_metrics(candidate, "candidate")
    gate = quality_gate(b, c, task_metric=task_metric, max_task_regression=max_task_regression,
                        min_samples=min_samples)
    sb, sc = _score(b, w, mc), _score(c, w, mc)

    reasons: list[str] = []
    if not opt_in:
        reasons.append("score not requested (opt_in=False)")
    if gate["verdict"] != "pass":
        reasons.append(f"quality gate {gate['verdict']}: " + "; ".join(gate["reasons"]))
    for side, s in (("baseline", sb), ("candidate", sc)):
        if s["value"] is None:
            reasons.append(f"{side} coverage {s['coverage']:.0%} below required {mc:.0%} "
                           f"(missing: {', '.join(s['missing']) or 'none'})")
    released = not reasons
    comparable = sb["measured"] == sc["measured"]
    out: dict[str, Any] = {
        "kind": "user_weighted_score",
        "disclaimer": "User-defined weights; a reference figure only, not an industry standard or a verdict. "
                      "The quality gate decides whether a change is an improvement.",
        "weights": w,
        "gate": gate,
        "coverage": {"baseline": sb["coverage"], "candidate": sc["coverage"], "min_required": mc,
                     "missing_baseline": sb["missing"], "missing_candidate": sc["missing"]},
        "score": None,
        "withheld_reasons": reasons,
    }
    if released:
        out["score"] = {
            "baseline": sb["points"], "candidate": sc["points"],
            "delta": round(sc["points"] - sb["points"], 1) if comparable else None,
            "delta_note": None if comparable else "metric sets differ; delta withheld",
            "scale": "0-100",
        }
    return out


def run(payload: Mapping[str, Any]) -> dict[str, Any]:
    """JSON-friendly entry point. Keys: ``baseline``, ``candidate``, ``weights`` plus optional ``opt_in``,
    ``min_coverage``, ``task_metric``, ``max_task_regression``, ``min_samples``."""
    known = {"baseline", "candidate", "weights", "opt_in", "min_coverage", "task_metric",
             "max_task_regression", "min_samples"}
    extra = set(payload) - known
    if extra:
        raise ScoreInputError(f"unknown keys: {sorted(extra)}")
    kw = {k: payload[k] for k in known - {"baseline", "candidate", "weights"} if k in payload}
    return evaluate(payload.get("baseline"), payload.get("candidate"), payload.get("weights"), **kw)


def register(subparsers: Any, name: str = "score") -> Any:
    """Integration hook: add an opt-in ``score`` subcommand to a parent argparse ``subparsers``.

    Reads a JSON payload (see :func:`run`) from a file and prints the result; exits 2 on input errors.
    """
    p = subparsers.add_parser(name, help="optional user-weighted score with quality gate (explicit opt-in)")
    p.add_argument("input", help="JSON file: baseline, candidate, weights, opt_in, ...")
    p.set_defaults(func=_cli)
    return p


def _cli(args: Any) -> int:
    try:
        with open(args.input, encoding="utf-8") as fh:
            result = run(json.load(fh))
    except (OSError, json.JSONDecodeError, ScoreInputError) as e:
        print(f"score: {e}")
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0
