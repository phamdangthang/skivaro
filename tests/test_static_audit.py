from pathlib import Path

from agent_eval import cli
from agent_eval.audit.static_audit import audit_agent
from agent_eval.audit.static_audit import audit_paths
from agent_eval.audit.static_audit import audit_skill
from agent_eval.audit.static_audit import parse_frontmatter

GOOD = """---
name: demo-skill
description: Does a demo thing for tests. Use when the user asks for a demo of the evaluator.
metadata:
  version: "1.0"
---
# Demo

See [ref](references/a.md).
"""


def mk(root: Path, name: str, text: str) -> Path:
    d = root / name
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(text)
    return d


def ids(findings):
    return {f.id for f in findings}


def test_parse_frontmatter_block_scalar_and_mapping():
    fm, body, warns = parse_frontmatter("---\nname: x\ndescription: >\n  one\n  two\nmetadata:\n  a: \"1\"\n---\nbody")
    assert fm == {"name": "x", "description": "one two", "metadata": {"a": "1"}} and body == "body" and not warns


def test_unquoted_colon_in_description_is_flagged_as_invalid_strict_yaml(tmp_path):
    d = mk(tmp_path, "demo-skill", GOOD.replace("Use when", "Note: use when"))
    got = {f.id: f for f in audit_skill(d)[1]}
    assert got["frontmatter-yaml-strict"].severity == "high" and got["frontmatter-yaml-strict"].status == "confirmed"
    quoted = GOOD.replace("description: ", 'description: "').replace("evaluator.\n", 'evaluator."\n').replace("Use when", "Note: use when")
    assert "frontmatter-yaml-strict" not in ids(audit_skill(mk(tmp_path / "q", "demo-skill", quoted))[1])


def test_valid_skill_only_reports_missing_reference(tmp_path):
    d = mk(tmp_path, "demo-skill", GOOD)
    _, f = audit_skill(d)
    assert ids(f) == {"broken-link"}
    (d / "references").mkdir()
    (d / "references" / "a.md").write_text("ok")
    assert ids(audit_skill(d)[1]) == set()


def test_spec_violations_are_confirmed_high(tmp_path):
    d = mk(tmp_path, "Bad_Dir", "---\nname: Bad--Name\ndescription: hi\n---\nx")
    _, f = audit_skill(d)
    got = {x.id: x for x in f}
    assert {"name-invalid", "name-dir-mismatch", "description-short"} <= set(got)
    assert got["name-invalid"].status == "confirmed" and got["description-short"].status == "suspected"
    _, f2 = audit_skill(mk(tmp_path, "nofm", "# nothing"))
    assert ids(f2) == {"no-frontmatter"}


def test_long_skill_and_duplicate_paragraph(tmp_path):
    para = "This paragraph is intentionally long so that the duplicate detector will consider it relevant text.\n\n"
    d = mk(tmp_path, "demo-skill", GOOD.split("# Demo")[0] + para * 2 + "line\n" * 520)
    assert {"skill-too-long", "duplicate-paragraph"} <= ids(audit_skill(d)[1])


def test_cross_skill_overlap_and_duplicate_names(tmp_path):
    a = mk(tmp_path / "r1", "alpha", GOOD.replace("demo-skill", "alpha"))
    b = mk(tmp_path / "r2", "beta", GOOD.replace("demo-skill", "beta"))
    c = mk(tmp_path / "r3", "alpha", GOOD.replace("demo-skill", "alpha"))
    res = audit_paths([a, b, c], [])
    got = {f["id"] for f in res["findings"]}
    assert {"description-overlap", "duplicate-skill-name"} <= got


def test_agent_audit(tmp_path):
    p = tmp_path / "agent.md"
    p.write_text("---\nname: rev\n---\n")
    assert {"agent-description-missing", "agent-empty-body"} <= ids(audit_agent(p)[1])


def test_cli_audit_exit_codes(tmp_path, capsys):
    mk(tmp_path, "nofm", "# nothing")
    assert cli.main(["audit", str(tmp_path)]) == 0
    assert cli.main(["audit", str(tmp_path), "--fail-on-high"]) == 1
    assert cli.main(["audit", str(tmp_path / "missing")]) == 2


def test_broken_symlink_and_review_queue(tmp_path):
    import os
    mk(tmp_path, "demo-skill", GOOD)
    mk(tmp_path, "bad", "---\nname: Bad--Name\ndescription: hi\n---\nx")
    os.symlink(tmp_path / "does-not-exist", tmp_path / "ghost")
    from agent_eval.audit.static_audit import find_skills
    res = audit_paths(find_skills(tmp_path), [], [tmp_path])
    f = {x["id"]: x for x in res["findings"]}
    assert f["broken-symlink"]["status"] == "confirmed" and f["broken-symlink"]["evidence"] == [str(tmp_path / "ghost")]
    q = res["review_queue"]
    assert q[0]["name"] == "Bad--Name" and "name-invalid" in q[0]["reasons"]
    assert [x["name"] for x in q].count("demo-skill") == 1  # has a broken-link finding


def test_links_in_reference_files_and_hardcoded_paths(tmp_path):
    d = mk(tmp_path, "demo-skill", GOOD)
    (d / "references").mkdir()
    (d / "references" / "a.md").write_text("[gone](nope.md) and /var/www/proj/x\n")
    (d / "rules").mkdir()
    (d / "rules" / "r.md").write_text("see [ok](../references/a.md)\n")
    got = {}
    for f in audit_skill(d)[1]:
        got.setdefault(f.id, []).append(f)
    assert any(e.endswith("a.md:1") for f in got["broken-link"] for e in f.evidence)
    assert not any("r.md" in e for f in got["broken-link"] for e in f.evidence)  # valid ../ link is fine
    assert got["hardcoded-path"][0].status == "suspected" and got["hardcoded-path"][0].evidence[0].endswith("a.md:1")


def test_deep_audit_outline_has_headings_directives_files_and_is_opt_in(tmp_path):
    d = mk(tmp_path, "demo-skill", GOOD.replace("# Demo", "# Demo\n\n## Rules\n\nAlways run the tests.\n\n```\nNever inside code\n```\n"))
    (d / "references").mkdir()
    (d / "references" / "a.md").write_text("ref")
    assert "outline" not in audit_paths([d], [])["skills"][0]
    o = audit_paths([d], [], deep=True)["skills"][0]["outline"]
    assert [h["title"] for h in o["headings"]] == ["Demo", "Rules"]
    assert [x["text"] for x in o["directives"]] == ["Always run the tests."]  # code fences ignored
    assert o["directives"][0]["line"] == 11 and o["files"][0]["path"] == "references/a.md"


def _skill(tmp_path, body="", files=None, front=None):
    d = mk(tmp_path, "demo-skill", (front or GOOD.split("# Demo")[0]) + "# Demo\n\n" + body)
    for rel, content in (files or {}).items():
        (d / rel).parent.mkdir(parents=True, exist_ok=True)
        (d / rel).write_text(content)
    return d


def _by_id(findings):
    got = {}
    for x in findings:
        got.setdefault(x.id, []).append(x)
    return got


def test_script_syntax_errors_are_confirmed_and_valid_scripts_pass(tmp_path):
    bad = _skill(tmp_path / "a", "[x](scripts/bad.py) [y](scripts/c.json)",
                 {"scripts/bad.py": "def f(:\n", "scripts/c.json": "{nope", "scripts/ok.py": "x = 1\n"})
    got = _by_id(audit_skill(bad)[1])["structure-script-syntax"]
    assert {Path(x.evidence[0].split(":")[0]).name for x in got} == {"bad.py", "c.json"}
    assert all(x.status == "confirmed" and x.severity == "high" for x in got) and got[0].evidence[0].endswith(":1")
    good = _skill(tmp_path / "b", "scripts/ok.py", {"scripts/ok.py": "x = 1\n", "scripts/c.json": "{}"})
    assert "structure-script-syntax" not in ids(audit_skill(good)[1])


def test_missing_file_circular_unused_and_unexpected_entry(tmp_path):
    d = _skill(tmp_path, "Run `scripts/gone.py` then read [a](references/a.md).\n",
               {"references/a.md": "back to [b](b.md)\n", "references/b.md": "see [a](a.md)\n",
                "assets/orphan.txt": "x", "stray/file.txt": "x"})
    got = _by_id(audit_skill(d)[1])
    miss = got["structure-missing-file"][0]
    assert miss.status == "confirmed" and miss.severity == "medium" and miss.evidence[0].endswith("SKILL.md:" + miss.evidence[0].rsplit(":", 1)[1])
    assert "scripts/gone.py" in miss.title
    assert got["structure-circular-reference"][0].status == "confirmed"
    assert "assets/orphan.txt" in got["structure-unused-resource"][0].detail
    assert "references/b.md" not in got["structure-unused-resource"][0].detail  # reached through a.md
    assert got["structure-unexpected-entry"][0].severity == "info" and "stray" in got["structure-unexpected-entry"][0].title


def test_structure_negative_case_is_clean(tmp_path):
    d = _skill(tmp_path, "Read [a](references/a.md) and run scripts/run.py.\n",
               {"references/a.md": "ok\n", "scripts/run.py": "print(1)\n", "LICENSE": "x"})
    got = ids(audit_skill(d)[1])
    assert not {"structure-missing-file", "structure-circular-reference", "structure-unused-resource",
                "structure-unexpected-entry"} & got


def test_allowed_tools_must_be_a_string(tmp_path):
    lst = GOOD.replace("metadata:", "allowed-tools:\n  - Read\nmetadata:")
    got = _by_id(audit_skill(_skill(tmp_path / "a", front=lst.split("# Demo")[0]))[1])
    assert got["structure-allowed-tools-format"][0].severity == "low"
    ok = GOOD.replace("metadata:", "allowed-tools: Read Grep\nmetadata:")
    assert "structure-allowed-tools-format" not in ids(audit_skill(_skill(tmp_path / "b", front=ok.split("# Demo")[0]))[1])


def test_context_metrics_and_totals(tmp_path):
    d = _skill(tmp_path, "See [a](references/a.md).\n", {"references/a.md": "x" * 400})
    res = audit_paths([d], [])
    m = {x["metric"]: x for x in res["metrics"] if x["target"] in (None, "demo-skill")}
    assert m["skill_md_bytes"]["status"] == "measured" and m["skill_md_lines"]["unit"] == "lines"
    assert m["reference_tokens"]["value"] == 100 and m["reference_tokens"]["status"] == "estimated"
    assert m["on_demand_tokens"]["value"] > m["reference_tokens"]["value"]
    assert m["always_loaded_tokens"]["value"] > m["description_tokens"]["value"] - 1
    assert m["always_loaded_tokens_total"]["value"] == m["always_loaded_tokens"]["value"]
    assert all(x["group"] == "context_efficiency" for x in res["metrics"])


def test_duplicate_paragraph_across_files_and_skills(tmp_path):
    para = "This shared paragraph is long enough to be treated as a copied block of instructions across files."
    d = _skill(tmp_path / "a", f"{para}\n\nSee [r](references/r.md).\n", {"references/r.md": f"{para}\n"})
    got = _by_id(audit_skill(d)[1])["context-duplicate-across-files"][0]
    assert got.status == "confirmed" and len(got.evidence) == 2 and got.evidence[1].endswith("r.md:1")
    e = mk(tmp_path / "b", "other-skill", GOOD.replace("demo-skill", "other-skill").replace("# Demo", f"# Demo\n\n{para}"))
    (e / "references").mkdir()
    (e / "references" / "a.md").write_text("ok")
    res = audit_paths([d, e], [])
    assert any(f["id"] == "context-duplicate-across-files" and len(f["evidence"]) >= 2 for f in res["findings"])
    assert any(m["metric"] == "duplicate_tokens" and m["target"] is None and m["value"] > 0 for m in res["metrics"])


def test_progressive_disclosure_and_unconditional_reference(tmp_path):
    big = _skill(tmp_path / "a", "word " * 2100)
    assert "context-no-progressive-disclosure" in ids(audit_skill(big)[1])
    d = _skill(tmp_path / "b", "word " * 2100, {"references/big.md": "y" * 7000})
    assert "context-no-progressive-disclosure" not in ids(audit_skill(d)[1])
    d2 = _skill(tmp_path / "c", "Always read [big](references/big.md) first.\n", {"references/big.md": "y" * 7000})
    assert "context-unconditional-reference" in ids(audit_skill(d2)[1])
    d3 = _skill(tmp_path / "d", "If asked about X, read [big](references/big.md).\n", {"references/big.md": "y" * 7000})
    assert "context-unconditional-reference" not in ids(audit_skill(d3)[1])


def test_audit_result_has_new_keys_and_critical_weight(tmp_path):
    d = _skill(tmp_path, "[a](references/a.md)\n", {"references/a.md": "ok"})
    res = audit_paths([d], [])
    assert res["kind"] == "audit" and {"metrics", "compatibility", "graph"} <= set(res)
    assert "demo-skill" in res["compatibility"] and res["graph"] == {"edges": []}
    assert not any(k.startswith("_") for k in res["skills"][0])
    from agent_eval.audit.static_audit import _review_queue
    from agent_eval.schema import Finding
    q = _review_queue([{"path": "p", "name": "n", "est_tokens_total": 1}],
                      [Finding("security-x", "t", "confirmed", "critical", "", ["p"])])
    assert q[0]["score"] == 5


def test_unused_resource_uses_reference_closure(tmp_path):
    d = _skill(tmp_path, "Run scripts/tool.py for the job.\n", {
        "scripts/tool.py": "from pkg_core import cli\nfrom .adapters import base\n",
        "scripts/pkg_core/__init__.py": "", "scripts/pkg_core/cli.py": "import pkg_core.adapters\n",
        "scripts/pkg_core/adapters/base.py": "x = 1\n", "assets/orphan.txt": "x"})
    detail = _by_id(audit_skill(d)[1])["structure-unused-resource"][0].detail
    assert "assets/orphan.txt" in detail and "pkg_core" not in detail


def test_links_and_paths_inside_fences_or_examples_are_not_missing(tmp_path):
    d = mk(tmp_path, "demo-skill", GOOD.replace("See [ref](references/a.md).", "```md\nSee [x](references/gone.md) and `scripts/gone.py`.\n```\n"
                                          "Typical files, e.g. `assets/logo.png`, are optional.\n"))
    assert not ids(audit_skill(d)[1]) & {"broken-link", "structure-missing-file", "hardcoded-path"}
    d2 = mk(tmp_path / "b", "demo-skill", GOOD.replace("See [ref](references/a.md).", "Use `references/gone.md` first.\n"))
    assert "structure-missing-file" in ids(audit_skill(d2)[1])


def test_identical_copies_are_info_not_duplicated_content(tmp_path):
    para = "Every release summary starts with the version number and the date, followed by the biggest changes in order."
    text = GOOD.replace("See [ref](references/a.md).", para)
    a, b = mk(tmp_path / "x", "demo-skill", text), mk(tmp_path / "y", "demo-skill", text)
    res = audit_paths([a, b], [])
    dup = [f for f in res["findings"] if f["id"] == "duplicate-skill-name"]
    assert len(dup) == 1 and dup[0]["severity"] == "info"
    assert "context-duplicate-across-files" not in {f["id"] for f in res["findings"]}
    (b / "SKILL.md").write_text(text + "\nExtra.\n")
    assert [f["severity"] for f in audit_paths([a, b], [])["findings"] if f["id"] == "duplicate-skill-name"] == ["low"]


def test_runtime_files_are_not_unused_or_unexpected(tmp_path):
    d = mk(tmp_path, "demo-skill", GOOD.replace("See [ref](references/a.md).", "Hi."))
    (d / "requirements.txt").write_text("pyyaml==6.0\n")
    (d / "metadata.json").write_text("{}\n")
    (d / "agents").mkdir()
    (d / "agents" / "openai.yaml").write_text("interface: {}\n")
    assert not ids(audit_skill(d)[1]) & {"structure-unused-resource", "structure-unexpected-entry"}
