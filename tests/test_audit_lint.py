from pathlib import Path

from agent_eval.audit import static_audit as sa

GOOD = "Formats release notes from commit logs. Use when the user asks for a changelog."


def mk(tmp_path: Path, body: str = "# Notes\n\nDo the work.\n", name: str = "demo", desc: str = GOOD, files: dict | None = None) -> Path:
    d = tmp_path / name
    d.mkdir()
    (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {desc}\n---\n{body}")
    for n, c in (files or {}).items():
        (d / n).parent.mkdir(parents=True, exist_ok=True)
        (d / n).write_text(c)
    return d


def ids(d: Path) -> dict:
    return {f["id"]: f for f in sa.audit_paths([d], [])["findings"]}


def test_third_person_positive_and_negative(tmp_path):
    for i, desc in enumerate(("I can help you write changelogs. Use when asked.", "You can use this to write changelogs when asked.",
                              "We format changelogs. Use when the user asks for release notes.")):
        f = ids(mk(tmp_path / str(i) if (tmp_path / str(i)).mkdir() is None else tmp_path, desc=desc))["description-not-third-person"]
        assert f["status"] == "suspected" and f["severity"] == "info"
    clean = tmp_path / "c"
    clean.mkdir()
    assert "description-not-third-person" not in ids(mk(clean))


def test_reserved_word_and_xml_tags(tmp_path):
    a = tmp_path / "a"
    a.mkdir()
    f = ids(mk(a, name="claude-notes"))
    assert f["name-reserved-word"]["status"] == "suspected"
    b = tmp_path / "b"
    b.mkdir()
    f = ids(mk(b, desc="Formats <b>notes</b>. Use when the user asks for a changelog."))
    assert f["structure-xml-tags-in-metadata"]["status"] == "suspected"
    c = tmp_path / "c"
    c.mkdir()
    f = ids(mk(c, name="notes-claudia-free"))
    assert "name-reserved-word" not in f and "structure-xml-tags-in-metadata" not in f
    d = tmp_path / "d"
    d.mkdir()
    assert "name-reserved-word" not in ids(mk(d, name="release-notes"))


def test_name_as_heading(tmp_path):
    a = tmp_path / "a"
    a.mkdir()
    assert ids(mk(a, name="demo", body="# demo\n\nText.\n"))["structure-name-as-heading"]["severity"] == "info"
    b = tmp_path / "b"
    b.mkdir()
    assert "structure-name-as-heading" not in ids(mk(b, name="demo", body="# Release note writer\n\nText.\n"))


def test_placeholder_markers_and_empty_files(tmp_path):
    a = tmp_path / "a"
    a.mkdir()
    f = ids(mk(a, body="# T\n\nTODO: implement this section\n", files={"references/empty.md": ""}))["structure-placeholder-content"]
    assert f["status"] == "suspected" and len(f["evidence"]) == 2
    b = tmp_path / "b"
    b.mkdir()
    # an example inside a fence, a scaffold generator script and an empty __init__.py are not placeholders
    f = ids(mk(b, body="# T\n\n```\nTODO: implement\n```\n", files={"scripts/new.py": "print('TODO: implement')\n", "scripts/__init__.py": ""}))
    assert "structure-placeholder-content" not in f
    # the TodoWrite tool name is not a TODO marker
    c = tmp_path / "c"
    c.mkdir()
    assert "structure-placeholder-content" not in ids(mk(c, body="# T\n\nUse the TodoWrite tool to track each step.\n"))


def test_time_sensitive(tmp_path):
    a = tmp_path / "a"
    a.mkdir()
    assert "instruction-time-sensitive" in ids(mk(a, body="# T\n\nIf before August 2025 use the old API.\nAs of 2024 this is required.\n"))
    b = tmp_path / "b"
    b.mkdir()
    assert "instruction-time-sensitive" not in ids(mk(b, body="# T\n\nUse the v2 API.\nThe year 2024 release added it.\n"))


def test_windows_path(tmp_path):
    a = tmp_path / "a"
    a.mkdir()
    assert "portability-windows-path" in ids(mk(a, body="# T\n\nRun `scripts\\build.py` then read references\\guide.md.\n"))
    b = tmp_path / "b"
    b.mkdir()
    assert "portability-windows-path" not in ids(mk(b, body="# T\n\nRun `scripts/build.py` and match `\\d+\\s` in logs.\n"))


def test_mcp_tool_unqualified(tmp_path):
    a = tmp_path / "a"
    a.mkdir()
    assert "instruction-mcp-tool-unqualified" in ids(mk(a, body="# T\n\nCall the MCP tool `create_issue` to file it.\n"))
    b = tmp_path / "b"
    b.mkdir()
    assert "instruction-mcp-tool-unqualified" not in ids(mk(b, body="# T\n\nCall the MCP tool `GitHub:create_issue` to file it.\n"
                                                                    "Use MCP tool `mcp__github__create_issue` too.\nThe `create_issue` helper is local.\n"))


def test_emphasis_density_is_info_advisory_only(tmp_path):
    a = tmp_path / "a"
    a.mkdir()
    body = "# T\n\n" + "\n".join(f"Step {i}: you MUST do it and NEVER skip it." for i in range(6)) + "\n"
    f = ids(mk(a, body=body))["instruction-emphasis-density"]
    assert f["severity"] == "info" and f["status"] == "suspected" and "do not remove" in f["detail"]
    b = tmp_path / "b"
    b.mkdir()
    sparse = "# T\n\nYou MUST confirm.\n" + "\n".join(f"Plain line {i}." for i in range(60)) + "\n"
    assert "instruction-emphasis-density" not in ids(mk(b, body=sparse))


def test_context_pool_metrics_and_pairs(tmp_path):
    ds = [mk(tmp_path, name="alpha", desc="Formats release notes from commit logs. Use when asked for a changelog."),
          ]
    for n, desc in (("beta", "Formats release notes from commit logs. Use when asked for a changelog today."),
                    ("gamma", "Converts spreadsheets to charts. Use when the user wants a graph of table data.")):
        ds.append(mk(tmp_path / ".." / tmp_path.name, name=n, desc=desc))
    res = sa.audit_paths(ds, [])
    pool = res["context_pool"]
    assert pool["skills"] == 3 and pool["agents"] == 0 and pool["token_status"] == "estimated"
    assert pool["always_loaded_tokens"] == sum(x["tokens"] for x in pool["per_item"])
    assert abs(sum(x["share"] for x in pool["per_item"]) - 1) < 0.01
    top = pool["similar_pairs"][0]
    assert {top["a"], top["b"]} == {"alpha", "beta"} and 0.5 < top["jaccard"] < 1
    assert "context-pool-large" not in {f["id"] for f in res["findings"]}
    assert res == sa.audit_paths(ds, [])  # deterministic


def test_context_pool_large_only_above_configurable_threshold(tmp_path):
    d = mk(tmp_path)
    low = sa.audit_paths([d], [], pool_threshold=5)
    f = [x for x in low["findings"] if x["id"] == "context-pool-large"]
    assert len(f) == 1 and f[0]["severity"] == "info" and f[0]["status"] == "suspected" and "heuristic" in f[0]["detail"]
    assert low["context_pool"]["threshold_tokens"] == 5
    assert not [x for x in sa.audit_paths([d], [], pool_threshold=10_000)["findings"] if x["id"] == "context-pool-large"]
