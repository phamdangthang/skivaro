"""Small, dependency-free statistics for benchmark verdicts.

Agent runs are expensive, so samples are small: every rate comes with a Wilson interval, comparisons are paired
by (case, runtime, model) and tested with an exact two-sided sign test, and an improvement is only called
*verified* when it is both statistically supported and practically large, with no case regressing.
"""

from __future__ import annotations

import hashlib
import math
import random
from collections import defaultdict

Z95 = 1.959963984540054


def wilson(k: int, n: int, z: float = Z95) -> tuple[float, float] | None:
    """Wilson score interval for k successes in n trials, as fractions; None when n == 0."""
    if n <= 0:
        return None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


def sign_test(wins: int, losses: int) -> float:
    """Exact two-sided binomial sign test p-value (ties excluded); 1.0 when there is nothing to compare."""
    n = wins + losses
    if n == 0:
        return 1.0
    k = min(wins, losses)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n
    return min(1.0, 2 * tail)


def _pass_fraction(runs: list[dict]) -> dict[tuple, float]:
    by: dict[tuple, list[bool]] = defaultdict(list)
    for r in runs:
        if r.get("status") == "ok" and r.get("passed") is not None:
            by[(r.get("case"), r.get("runtime"), r.get("model"))].append(bool(r["passed"]))
    return {k: sum(v) / len(v) for k, v in by.items()}


def paired(a_runs: list[dict], b_runs: list[dict]) -> dict:
    """Compare variant B against variant A on the cells (case, runtime, model) both have results for.

    A cell is a win for B when its pass fraction is higher, a loss when lower, a tie otherwise."""
    a, b = _pass_fraction(a_runs), _pass_fraction(b_runs)
    cells = sorted(set(a) & set(b), key=str)
    wins = [c for c in cells if b[c] > a[c]]
    losses = [c for c in cells if b[c] < a[c]]
    ties = len(cells) - len(wins) - len(losses)
    mean_a = sum(a[c] for c in cells) / len(cells) if cells else None
    mean_b = sum(b[c] for c in cells) / len(cells) if cells else None
    return {"cells": len(cells), "wins": len(wins), "losses": len(losses), "ties": ties,
            "loss_cases": sorted({c[0] for c in losses}),
            "effect_pp": None if mean_a is None else round(100 * (mean_b - mean_a), 1),
            "p_value": round(sign_test(len(wins), len(losses)), 4)}


def verified(p: dict, alpha: float = 0.05, min_effect_pp: float = 10.0) -> tuple[bool, str]:
    """Decision rule for "verified improvement" of B over A (from :func:`paired`)."""
    if not p.get("cells"):
        return False, "no paired cases"
    if p["losses"]:
        return False, f"{p['losses']} case(s) got worse"
    if p["effect_pp"] is None or p["effect_pp"] < min_effect_pp:
        return False, f"effect {p['effect_pp']}pp below the {min_effect_pp:g}pp minimum"
    if p["p_value"] > alpha:
        return False, f"not significant (sign test p={p['p_value']}, need <= {alpha}); add cases or repeats"
    return True, f"+{p['effect_pp']}pp over {p['cells']} paired case(s), {p['wins']} better, 0 worse, p={p['p_value']}"


def kappa(pairs: list[tuple[bool, bool]]) -> float | None:
    """Cohen's kappa for two binary raters; None when undefined."""
    n = len(pairs)
    if not n:
        return None
    po = sum(1 for x, y in pairs if x == y) / n
    px, py = sum(1 for x, _ in pairs if x) / n, sum(1 for _, y in pairs if y) / n
    pe = px * py + (1 - px) * (1 - py)
    return None if pe == 1 else round((po - pe) / (1 - pe), 3)


def _div(a: int | float, b: int | float, nd: int = 3) -> float | None:
    return round(a / b, nd) if b else None


def confusion(tp: int, fp: int, tn: int, fn: int) -> dict:
    """Binary trigger confusion metrics as fractions; each is None when its own denominator is zero.

    precision=tp/(tp+fp), recall=tp/(tp+fn), false_positive_rate=fp/(fp+tn), false_negative_rate=fn/(fn+tp),
    accuracy=(tp+tn)/all, f1=2tp/(2tp+fp+fn)."""
    return {"tp": tp, "fp": fp, "tn": tn, "fn": fn, "n": tp + fp + tn + fn,
            "positives": tp + fn, "negatives": fp + tn,
            "accuracy": _div(tp + tn, tp + fp + tn + fn), "precision": _div(tp, tp + fp), "recall": _div(tp, tp + fn),
            "f1": _div(2 * tp, 2 * tp + fp + fn),
            "false_positive_rate": _div(fp, fp + tn), "false_negative_rate": _div(fn, fn + tp)}


def pass_at_k(n: int, c: int, k: int) -> float | None:
    """Observed (unbiased) pass@k from c passes in n real runs: 1 - C(n-c,k)/C(n,k); None unless n >= k >= 1."""
    if k < 1 or n < k:
        return None
    return 1.0 - math.comb(n - c, k) / math.comb(n, k)


def pass_hat_k(n: int, c: int, k: int) -> float | None:
    """Observed pass^k (every one of k runs passes) from c passes in n real runs: C(c,k)/C(n,k); None unless n >= k >= 1."""
    if k < 1 or n < k:
        return None
    return math.comb(c, k) / math.comb(n, k)


def bernoulli_variance(n: int, c: int) -> float | None:
    """Sample (n-1) variance of n pass/fail observations with c passes; None when n < 2."""
    if n < 2:
        return None
    return c * (n - c) / (n * (n - 1))


def reliability(cells: dict, ks: list[int]) -> dict:
    """Observed repeat reliability from ``{cell: (n_judged_runs, n_passed)}``.

    For each k, pass@k / pass^k are averaged over the cells with at least k runs (``cells`` says how many);
    None when no cell qualifies. Variance is the mean per-cell sample variance of pass/fail over cells with >= 2 runs."""
    out: dict = {"k": {}, "cells": len(cells), "repeated_cells": sum(1 for n, _ in cells.values() if n >= 2),
                 "max_repeats": max((n for n, _ in cells.values()), default=0)}
    for k in ks:
        elig = [(n, c) for n, c in cells.values() if n >= k]
        out["k"][str(k)] = {"cells": len(elig),
                            "pass_at_k": _div(sum(pass_at_k(n, c, k) for n, c in elig), len(elig), 4),
                            "pass_hat_k": _div(sum(pass_hat_k(n, c, k) for n, c in elig), len(elig), 4)}
    var = [bernoulli_variance(n, c) for n, c in cells.values() if n >= 2]
    out["pass_variance"] = _div(sum(var), len(var), 4)
    out["pass_stddev"] = None if out["pass_variance"] is None else round(math.sqrt(sum(var) / len(var)), 4)
    out["consistent_cells"] = _div(sum(1 for n, c in cells.values() if n >= 2 and c in (0, n)), out["repeated_cells"], 4)
    return out


def simulate_reliability(p: float | None, k: int) -> dict:
    """THEORETICAL pass@k / pass^k assuming k independent runs with constant success probability p.
    Not an observation: use :func:`reliability` for measured values."""
    if p is None or not 0 <= p <= 1 or k < 1:
        return {"p": p, "k": k, "pass_at_k": None, "pass_hat_k": None}
    return {"p": p, "k": k, "pass_at_k": round(1 - (1 - p) ** k, 4), "pass_hat_k": round(p ** k, 4)}


# ------------------------------------------------------------------ paired, task-clustered non-inferiority
Z80 = 0.8416212335729143
_T95 = (6.314, 2.920, 2.353, 2.132, 2.015, 1.943, 1.895, 1.860, 1.833, 1.812, 1.796, 1.782, 1.771, 1.761, 1.753,
        1.746, 1.740, 1.734, 1.729, 1.725, 1.721, 1.717, 1.714, 1.711, 1.708, 1.706, 1.703, 1.701, 1.699, 1.697)
BOOTSTRAP_RESAMPLES = 1000


def t95(df: int) -> float:
    """One-sided 95% Student-t critical value (table to 30 df, then shrunk toward the normal 1.645)."""
    if df < 1:
        raise ValueError("df must be >= 1")
    return _T95[df - 1] if df <= 30 else 1.6448536269514722 + (_T95[-1] - 1.6448536269514722) * 30 / df


def paired_noninferiority(diffs: list[float], margin: float, *, resamples: int = BOOTSTRAP_RESAMPLES) -> dict:
    """One-sided 95% lower confidence bound of the mean of per-TASK paired differences ``diffs`` (edited rate - original rate).

    The cluster is the task: repeats are already averaged inside each ``d_i``. The bound is the SMALLER of the Student-t bound and
    a percentile-bootstrap bound over tasks (the bootstrap alone is anticonservative with ~12 tasks). The bootstrap is deterministic
    (seeded from the data). It is only computed when the t bound already clears ``-margin``; otherwise the t bound is reported and the
    verdict is the same. ``noninferior`` is lower >= -margin (``margin`` is a fraction). Approximate: independent tasks assumed."""
    n = len(diffs)
    if n < 2:
        return {"n": n, "mean_diff": None if not n else round(diffs[0], 6), "sd": None, "ci_lower": None, "ci_lower_t": None,
                "ci_lower_bootstrap": None, "noninferior": None, "ci_method": "none"}
    mean = sum(diffs) / n
    sd = math.sqrt(sum((d - mean) ** 2 for d in diffs) / (n - 1))
    t_low = mean - t95(n - 1) * sd / math.sqrt(n) if sd > 0 else mean
    boot_low, low, how = None, t_low, "t"
    if sd > 0 and t_low >= -margin:
        seed = int(hashlib.sha256(repr(sorted(diffs)).encode()).hexdigest()[:12], 16)
        rng = random.Random(seed)
        means = sorted(sum(rng.choices(diffs, k=n)) / n for _ in range(resamples))
        boot_low = means[int(0.05 * resamples)]
        low, how = min(t_low, boot_low), "min(t, task-bootstrap)"
    return {"n": n, "mean_diff": round(mean, 6), "sd": round(sd, 6), "ci_lower": round(low, 6), "ci_lower_t": round(t_low, 6),
            "ci_lower_bootstrap": None if boot_low is None else round(boot_low, 6), "noninferior": low >= -margin, "ci_method": how}


def min_detectable_loss(n_tasks: int, repeats: int, observed_sd: float | None = None) -> dict:
    """APPROXIMATE smallest true mean loss (fraction) a one-sided 5% test over ``n_tasks`` tasks would catch with 80% power.

    ``worst_case`` assumes two independent arms at p=0.5 per task (sd of a task difference = sqrt(0.5/repeats)); ``observed`` uses the
    measured sd of task differences and is None when that sd is 0 or unavailable. Planning numbers, not guarantees."""
    if n_tasks < 2 or repeats < 1:
        return {"worst_case": None, "observed": None, "approximate": True}
    k = (t95(n_tasks - 1) + Z80) / math.sqrt(n_tasks)
    return {"worst_case": round(k * math.sqrt(0.5 / repeats), 4),
            "observed": round(k * observed_sd, 4) if observed_sd else None, "approximate": True}


def activation_table(rows: list[tuple[bool, bool]]) -> dict:
    """Invoked x pass/fail from ``rows`` of (invoked, passed). DESCRIPTIVE ONLY: activation happens after treatment, so the
    difference between strata is not a causal effect of the skill."""
    def cell(sel: list[bool]) -> dict:
        k, m = sum(sel), len(sel)
        w = wilson(k, m)
        return {"n": m, "passed": k, "failed": m - k, "rate": None if not m else round(k / m, 4),
                "wilson95": None if w is None else [round(w[0], 4), round(w[1], 4)]}

    inv, non = cell([p for i, p in rows if i]), cell([p for i, p in rows if not i])
    aw = wilson(inv["n"], len(rows))
    return {"invoked": inv, "not_invoked": non, "n": len(rows),
            "activation_rate": None if not rows else round(inv["n"] / len(rows), 4),
            "activation_wilson95": None if aw is None else [round(aw[0], 4), round(aw[1], 4)],
            "lift_when_invoked_pp": None if inv["rate"] is None or non["rate"] is None else round(100 * (inv["rate"] - non["rate"]), 1),
            "descriptive_only": True, "causal": False}
