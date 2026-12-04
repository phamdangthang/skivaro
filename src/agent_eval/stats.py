"""Small, dependency-free statistics for benchmark verdicts.

Agent runs are expensive, so samples are small: every rate comes with a Wilson interval, comparisons are paired
by (case, runtime, model) and tested with an exact two-sided sign test, and an improvement is only called
*verified* when it is both statistically supported and practically large, with no case regressing.
"""

from __future__ import annotations

import math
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
