import random

from agent_eval import stats


def test_paired_interval_is_deterministic_and_uses_tasks():
    d = [-0.5, 0.5] + [0.0] * 10
    first = stats.paired_noninferiority(d, 0.2)
    assert first == stats.paired_noninferiority(d, 0.2)
    assert first['n'] == 12 and first['mean_diff'] == 0
    assert first['ci_lower'] < 0 and first['noninferior']
    assert stats.min_detectable_loss(12, 2)['approximate']


def _simulate(p_before, p_after, tasks=12, runs=200, gated=False, seed=721):
    """Share of simulated verifications (2 repeats per task, paired by task) that pass the non-inferiority check at margin 0.2."""
    rng = random.Random(seed)
    accepted = 0
    for _ in range(runs):
        ds, informative = [], 0
        for _ in range(tasks):
            a = sum(rng.random() < p_before for _ in range(2))
            b = sum(rng.random() < p_after for _ in range(2))
            ds.append((b - a) / 2)
            informative += not (a == b == 0 or a == b == 2)
        ok = stats.paired_noninferiority(ds, .2)['noninferior']
        if gated:  # verify's extra gates: >= 6 informative tasks and no task that lost every repeat
            ok = ok and informative >= 6 and not any(d == -1 for d in ds)
        accepted += ok
    return accepted / runs


def test_twenty_point_harm_rarely_verifies_at_default_margin():
    # Type-I property of a NON-inferiority test: an edit whose true harm is >= the margin (0.9 -> 0.7 per-task pass)
    # must verify in at most 5% of simulations. An unchanged edit is NOT expected to stay below 5%: it should verify often.
    assert _simulate(.9, .7, gated=True) <= .05


def test_unchanged_edit_verifies_in_most_simulations_with_twelve_tasks():
    # Power statement (not a false-positive rate): non-inferiority is supposed to accept a genuinely unchanged edit.
    assert _simulate(.9, .9) >= .5
