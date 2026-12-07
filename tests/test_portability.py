from agent_eval.audit.portability import RUNTIMES
from agent_eval.audit.portability import scan_agent
from agent_eval.audit.portability import scan_skill


def mk(tmp_path, skill, files=None):
    d = tmp_path / "demo"
    d.mkdir()
    (d / "SKILL.md").write_text(skill)
    for n, c in (files or {}).items():
        (d / n).parent.mkdir(parents=True, exist_ok=True)
        (d / n).write_text(c)
    return d


def run(d, fm=None):
    return scan_skill(d, fm or {}, "")


def ids(fs):
    return {f.id: f for f in fs}


def test_clean_skill_all_compatible(tmp_path):
    d = mk(tmp_path, "---\nname: demo\ndescription: x\n---\n# Demo\nFormat notes.\n", {"scripts/a.py": "import re, json\nfrom . import b\n"})
    compat, fs = run(d, {"name": "demo"})
    assert fs == []
    assert list(compat) == RUNTIMES
    for v in compat.values():
        assert v == {"status": "compatible", "basis": "static", "reasons": ["static: no runtime-specific dependency found"]}


def test_omp_specific_partial_elsewhere(tmp_path):
    d = mk(tmp_path, "# D\nUse `ast_edit` and read skill://other/SKILL.md.\n")
    compat, fs = run(d)
    f = ids(fs)
    assert f["portability-runtime-specific"].severity == "info" and "omp" in f["portability-runtime-specific"].detail
    assert f["portability-no-fallback"].severity == "low"
    assert compat["omp"]["status"] == "compatible"
    for rt in ("claude", "codex", "opencode", "gemini"):
        assert compat[rt]["status"] == "partial" and "omp" in compat[rt]["reasons"][0] and "line 2" in compat[rt]["reasons"][0]


def test_fallback_wording_suppresses_no_fallback(tmp_path):
    d = mk(tmp_path, "# D\nUse the TodoWrite tool to plan. If unavailable, keep a checklist in the reply.\n")
    compat, fs = run(d)
    f = ids(fs)
    assert "portability-runtime-specific" in f and "portability-no-fallback" not in f
    assert compat["claude"]["status"] == "compatible" and compat["codex"]["status"] == "partial"


def test_hard_requirement_without_fallback_incompatible(tmp_path):
    d = mk(tmp_path, "# D\nThis skill requires apply_patch for every edit.\n")
    compat, _ = run(d)
    assert compat["codex"]["status"] == "compatible"
    assert compat["claude"]["status"] == "incompatible" and compat["omp"]["status"] == "incompatible"


def test_claude_frontmatter_and_paths(tmp_path):
    d = mk(tmp_path, "---\nname: demo\ndescription: x\nallowed-tools: Read\nmodel: sonnet\n---\nRun ${CLAUDE_PLUGIN_ROOT}/x and see ~/.claude/settings.json\n")
    _, fs = run(d, {"allowed-tools": "Read", "model": "sonnet"})
    ev = next(f for f in fs if "Runtime: claude" in f.detail).evidence
    assert len(ev) == 2 and any(e.endswith(":5") for e in ev)


def test_hardcoded_model(tmp_path):
    d = mk(tmp_path, "# D\nUse claude-3-5-sonnet-20241022 or gpt-4o, or deepseek-v3, o3.\nThe word kimono is fine.\n")
    f = ids(run(d)[1])["portability-hardcoded-model"]
    assert f.evidence[0].endswith(":2") and len(f.evidence) == 1


def test_os_specific(tmp_path):
    d = mk(tmp_path, "# D\n```powershell\n.\\run.ps1\n```\n```bash\nsed -i 's/a/b/' f\n/usr/bin/python3 x.py\n#!/usr/bin/env python3\nbrew install jq\n```\n")
    f = ids(run(d)[1])["portability-os-specific"]
    assert f.severity == "low" and "brew" in f.detail and "windows" in f.detail
    d2 = tmp_path / "both"
    d2.mkdir()
    (d2 / "SKILL.md").write_text("# D\n```bash\nbrew install x\napt-get install x\n```\n")
    assert "portability-os-specific" not in ids(run(d2)[1])


def test_dependency_python_and_tools(tmp_path):
    d = mk(tmp_path, "# D\n```bash\njq . a.json\n```\n",
           {"scripts/a.py": "import os, requests\nimport helper\nfrom pkg.sub import x\nfrom .rel import y\n",
            "scripts/helper.py": "import yaml\n"})
    f = ids(run(d)[1])["portability-dependency"]
    for name in ("requests", "pkg", "jq", "yaml"):
        assert name in f.detail
    assert "helper" not in f.detail and "os," not in f.detail
    # declared in compatibility -> silent
    compat_fm = {"compatibility": "Needs jq, requests, pkg, yaml"}
    assert "portability-dependency" not in ids(run(d, compat_fm)[1])


def test_auth(tmp_path):
    d = mk(tmp_path, "# D\nRun `gh auth login`. Set OPENAI_API_KEY before use.\n")
    f = ids(run(d)[1])["portability-auth"]
    assert f.severity == "info" and "OPENAI_API_KEY" in f.detail and "documented in the skill" in f.detail
    d2 = tmp_path / "u"
    d2.mkdir()
    (d2 / "SKILL.md").write_text("# D\n```bash\ncurl -H \"x: $FOO_API_KEY\" u\n```\n")
    assert "not documented" in ids(run(d2)[1])["portability-auth"].detail


def test_scan_agent(tmp_path):
    p = tmp_path / "a.md"
    p.write_text("---\nname: a\n---\nLaunch with the Task tool; keep notes in GEMINI.md.\n")
    compat, fs = scan_agent(p, {"name": "a"}, "")
    assert compat["claude"]["status"] == "partial" and "gemini" in compat["claude"]["reasons"][0]
    assert compat["gemini"]["status"] == "partial" and "claude" in compat["gemini"]["reasons"][0]
    assert {"portability-runtime-specific", "portability-no-fallback"} <= set(ids(fs))
    assert sum(f.id == "portability-runtime-specific" for f in fs) == 2


def test_allowed_tools_is_spec_not_claude_specific(tmp_path):
    d = mk(tmp_path, "---\nname: demo\ndescription: x\nallowed-tools: Read\n---\nFormat notes.\n")
    compat, fs = run(d, {"allowed-tools": "Read"})
    assert all(v["status"] == "compatible" for v in compat.values())
    assert [f.id for f in fs] == ["portability-runtime-specific"] and fs[0].severity == "info"
    assert "experimental" in fs[0].detail and fs[0].evidence[0].endswith(":4")


def test_scripts_do_not_trigger_markdown_only_rules(tmp_path):
    d = mk(tmp_path, "# D\nFormat notes.\n", {"scripts/a.py": '# use claude-3-opus, ~/.claude/, TodoWrite, powershell\nX = "gpt-4 apply_patch cmd.exe"\n',
                                               "scripts/b.sh": "powershell -c x\n"})
    _, fs = run(d)
    got = {f.id for f in fs}
    assert got == {"portability-os-specific"} and fs[0].evidence[0].endswith("b.sh:1")


def test_reference_docs_and_warnings_do_not_declare_dependencies(tmp_path):
    d = mk(tmp_path, "# D\nDo not run `npm install` first.\n", {"references/ops.md": "Run `brew install jq` and `docker ps`.\n"})
    assert fs_ids(run(d)) == set()
    d2 = tmp_path / "two"
    d2.mkdir()
    (d2 / "SKILL.md").write_text("# D\nList items with `jq '.items' data.json`.\n")
    assert "portability-dependency" in fs_ids(run(d2))


def fs_ids(r):
    return {f.id for f in r[1]}
