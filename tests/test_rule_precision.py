import importlib.util
import json
from pathlib import Path

spec = importlib.util.spec_from_file_location("rule_precision", Path(__file__).parents[1] / "scripts" / "rule_precision.py")
rp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rp)

# every id the static audit can emit from a corpus target (broken-symlink needs scan roots)
STATIC_IDS = """agent-description-missing agent-empty-body agent-name-missing agent-no-frontmatter agent-prompt-large agent-tools-unspecified
agent-unknown-key arch-missing-skill-ref arch-no-failure-propagation arch-no-handoff-contract arch-no-state arch-responsibility-overlap
arch-single-responsibility arch-tool-mismatch broken-link compatibility-too-long context-duplicate-across-files
context-no-progressive-disclosure context-unconditional-reference description-missing description-no-trigger description-overlap
description-short description-too-long duplicate-paragraph duplicate-skill-name frontmatter-unparsed frontmatter-yaml-strict hardcoded-path
instruction-conflict-candidate instruction-no-error-handling instruction-no-output-contract instruction-no-stop-condition
instruction-no-success-criteria instruction-priority-unclear instruction-vague metadata-not-strings name-dir-mismatch name-invalid
name-missing name-too-long no-frontmatter non-spec-keys portability-auth portability-dependency portability-hardcoded-model
portability-no-fallback portability-os-specific portability-runtime-specific reference-chain security-dangerous-command
security-dynamic-exec security-excessive-permissions security-network-access security-no-approval security-no-sandbox
security-prompt-injection-exposure security-remote-exec security-secret security-supply-chain security-unsafe-file-ops skill-body-large
skill-too-long structure-allowed-tools-format structure-circular-reference structure-missing-file structure-script-syntax
structure-unexpected-entry structure-unused-resource""".split()


def test_corpus_meets_precision_and_recall_thresholds():
    res = rp.evaluate()
    assert res["violations"] == [], rp.render(res)
    assert res["corpus"]["skills"] >= 30 and res["corpus"]["agents"] >= 6


def test_every_static_rule_has_a_labeled_positive_and_a_measured_precision():
    res = rp.evaluate()
    labels = json.loads((rp.CORPUS / "labels.json").read_text())
    expected = {i for sec in labels.values() for lab in sec.values() for i in lab["expect"]}
    assert set(STATIC_IDS) <= expected
    assert all(res["rules"][i]["tp"] >= 1 for i in STATIC_IDS)


def test_mislabeled_corpus_is_reported_and_fails(tmp_path, capsys):
    d = tmp_path / "skills" / "demo"
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text("---\nname: demo\ndescription: Use when the user wants a demo of the audit tool.\n---\n# Notes\n\nHi.\n")
    labels = {"skills": {"skills/demo": {"expect": ["security-secret"]}}, "agents": {}, "groups": {}}
    (tmp_path / "labels.json").write_text(json.dumps(labels))
    assert rp.main(["--corpus", str(tmp_path), "--json"]) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["rules"]["security-secret"]["fn"] == 1 and out["targets"][0]["false_negatives"] == ["security-secret"]
    labels["skills"]["skills/demo"]["expect"] = []
    (tmp_path / "labels.json").write_text(json.dumps(labels))
    assert rp.main(["--corpus", str(tmp_path)]) == 0


def test_may_ids_count_neither_way_and_unexpected_ids_are_false_positives(tmp_path):
    d = tmp_path / "skills" / "demo"
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text("---\nname: demo\ndescription: Formats notes.\n---\n# Notes\n")
    base = {"skills": {"skills/demo": {"expect": ["description-short"], "may": ["description-no-trigger"]}}, "agents": {}, "groups": {}}
    (tmp_path / "labels.json").write_text(json.dumps(base))
    res = rp.evaluate(tmp_path)
    assert res["rules"]["description-short"]["tp"] == 1 and "description-no-trigger" not in res["rules"] or res["rules"]["description-no-trigger"]["fp"] == 0
    base["skills"]["skills/demo"]["may"] = []
    (tmp_path / "labels.json").write_text(json.dumps(base))
    assert rp.evaluate(tmp_path)["rules"]["description-no-trigger"]["fp"] == 1
