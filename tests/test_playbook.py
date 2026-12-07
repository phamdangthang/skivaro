import re
from pathlib import Path

from agent_eval.report import playbook

SRC = Path(__file__).resolve().parents[1] / "src" / "agent_eval"
ROOT = Path(__file__).resolve().parents[1]
ID_RE = re.compile(r"""["']((?:security|portability|context|instruction|arch|structure|tool|cost|reliability|adherence|task|trigger|impact|cross-model|frontmatter|name|description|compatibility|metadata|agent)-[a-z0-9-]*[a-z0-9]|broken-link|broken-symlink|reference-chain|duplicate-skill-name|duplicate-paragraph|skill-too-long|skill-body-large|no-frontmatter|non-spec-keys|hardcoded-path|repeated-tool-call|tool-failure-rate|failed-model-calls|cache-not-reused|parser-notes|subagent-logs-missing)["']""")


def _emitted_ids() -> set[str]:
    ids: set[str] = set()
    for p in SRC.rglob("*.py"):
        if p.name != "playbook.py":
            ids |= set(ID_RE.findall(p.read_text(encoding="utf-8")))
    return ids - {"skivaro"}  # the CLI name, not a finding


def test_every_emitted_id_has_an_entry_with_all_fields():
    ids = _emitted_ids()
    assert len(ids) > 60
    for i in ids:
        e = playbook.lookup(i)
        assert e and all(e[k] for k in ("fix", "root_cause", "effort", "regression_risk", "verify", "outcome_metric")), i
        assert e["effort"] in playbook.EFFORT_WEIGHT and e["regression_risk"] in playbook.RISK_PENALTY
        assert e["verify"] in (playbook.AUDIT, playbook.TRACE, playbook.BENCH, playbook.ABLATE)


def test_every_emitted_id_is_exact_not_only_prefix():
    assert sorted(i for i in _emitted_ids() if i not in playbook.PLAYBOOK) == []


def test_reference_table_lists_every_playbook_id():
    ref = (ROOT / "skills" / "skivaro" / "references" / "improvement-loop.md").read_text(encoding="utf-8")
    assert [i for i in playbook.PLAYBOOK if f"`{i}`" not in ref] == []


def test_user_examples_map_to_the_expected_fixes():
    assert "script" in playbook.lookup("repeated-tool-call")["fix"]
    assert "description" in playbook.lookup("trigger-missed")["fix"]
    assert "mandatory" in playbook.lookup("adherence-no-verification")["fix"]
    assert "on-demand" in playbook.lookup("cost-high-context")["fix"] or "references" in playbook.lookup("cost-high-context")["fix"]
    assert "responsibilit" in playbook.lookup("arch-responsibility-overlap")["fix"]


def test_enrich_fills_only_missing_fields():
    f = playbook.enrich({"id": "trigger-missed", "recommendation": "mine", "effort": "high"})
    assert f["recommendation"] == "mine" and f["effort"] == "high" and f["regression_risk"] and f["root_cause"]
    assert playbook.enrich({"id": "zzz-unknown"}) == {"id": "zzz-unknown"}


def test_priority_weights_severity_confidence_impact_effort_and_risk():
    base = {"id": "x", "severity": "high", "status": "confirmed", "effort": "low", "regression_risk": "low"}
    p = playbook.priority
    assert p(base) > p({**base, "status": "suspected"})
    assert p({**base, "estimated_impact": "~100 tokens"}) > p(base)
    assert p(base) > p({**base, "effort": "high"})
    assert p(base) > p({**base, "regression_risk": "high"})
    assert p(base) > p({**base, "severity": "low"})


def test_ranked_orders_by_priority_not_raw_severity():
    cheap = {"id": "description-no-trigger", "severity": "medium", "status": "confirmed", "title": "cheap"}
    costly = {"id": "arch-single-responsibility", "severity": "high", "status": "suspected", "title": "costly"}
    out = playbook.ranked([costly, cheap])
    assert [f["title"] for f in out] == ["cheap", "costly"] and out[0]["priority"] > out[1]["priority"]
