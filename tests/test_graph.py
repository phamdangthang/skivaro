import json

from agent_eval.report import graph
from agent_eval.cli import main


def agent(path, name, skills="", body=""):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"---\nname: {name}\ndescription: Agent\nskills: {skills}\n---\n{body}\n")
    return path


def skill(path, name):
    path.mkdir(parents=True, exist_ok=True)
    (path / "SKILL.md").write_text(f"---\nname: {name}\ndescription: Skill\n---\nInstructions\n")
    return path


def test_explicit_paths_and_evidence(tmp_path, capsys):
    a = agent(tmp_path / "a.md", "worker", "real, missing", "Use skill://real.")
    s = skill(tmp_path / "real", "real")
    skill(tmp_path / "outside", "outside")
    assert main(["graph", str(a), str(s), "--format", "json"]) == 0
    data = json.loads(capsys.readouterr().out)
    nodes = {n["id"]: n for n in data["nodes"]}
    assert {n["name"] for n in nodes.values()} == {"worker", "real", "missing"}
    assert {(nodes[e["to"]]["name"], e["evidence"]) for e in data["edges"]} == {
        ("real", "declared"), ("real", "referenced"), ("missing", "declared")}
    assert next(n for n in nodes.values() if n["name"] == "missing")["kind"] == "unresolved"


def test_duplicate_names_do_not_misattribute(tmp_path, capsys):
    a = agent(tmp_path / "a.md", "same", "shared")
    b = agent(tmp_path / "b.md", "same", body="Use skill://shared")
    s1 = skill(tmp_path / "one", "shared")
    s2 = skill(tmp_path / "two", "shared")
    assert main(["graph", *map(str, (a, b, s1, s2)), "--format", "json"]) == 0
    data = json.loads(capsys.readouterr().out)
    nodes = {n["id"]: n for n in data["nodes"]}
    assert len([n for n in nodes.values() if n["kind"] == "agent"]) == 2
    assert len([n for n in nodes.values() if n["kind"] == "skill"]) == 2
    assert len({e["from"] for e in data["edges"]}) == 2
    assert all(nodes[e["to"]]["kind"] == "ambiguous" for e in data["edges"])


def test_html_and_mermaid_escape_untrusted_text():
    name = '</script><img src=x onerror="alert(1)">'
    data = {"nodes": [{"id": "n0", "kind": "agent", "name": name, "path": name}], "edges": [], "note": ""}
    page = graph.html(data)
    assert name not in page
    assert "\\u003c/script\\u003e" in page
    assert "textContent" in page
    diagram = graph.mermaid(data)
    assert name not in diagram
    assert "#60;" in diagram and "#34;" in diagram


def test_empty_and_html_output(tmp_path, capsys):
    assert main(["graph", str(tmp_path)]) == 0
    assert "No agents or skills found" in capsys.readouterr().out
    output = tmp_path / "map.html"
    assert main(["graph", str(tmp_path), "--format", "html", "-o", str(output)]) == 0
    assert "No agents or skills found" in output.read_text()
    assert main(["graph", str(tmp_path), "--format", "html"]) == 2
    assert "requires -o" in capsys.readouterr().err
    assert main(["graph", str(tmp_path / "missing")]) == 2


def test_mixed_directory_finds_standalone_agent_not_skill_docs(tmp_path, capsys):
    root = tmp_path / "workspace"
    agent(root / "worker.md", "worker", "real")
    s = skill(root / "real", "real")
    agent(s / "examples" / "example.md", "not-an-agent")
    (root / "notes.md").write_text("---\nname: Notes\n---\nNot an agent.\n")
    assert main(["graph", str(root), "--format", "json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert {(n["kind"], n["name"]) for n in data["nodes"]} == {
        ("agent", "worker"), ("skill", "real")}
    assert main(["graph", str(s), "--format", "json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert [(n["kind"], n["name"]) for n in data["nodes"]] == [("skill", "real")]


def test_declarations_ignore_yaml_comments_and_unsupported_syntax(tmp_path, capsys):
    a = tmp_path / "agent.md"
    a.write_text("---\nname: a\ndescription: Agent\nskills:\n"
                 "  # not-a-skill\n  - real # comment words\n  - 'other'\n---\n")
    assert main(["graph", str(a), "--format", "json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert {n["name"] for n in data["nodes"] if n["kind"] == "unresolved"} == {"real", "other"}
    a.write_text("---\nname: a\ndescription: Agent\nskills: [real, 'other'] # comment words\n---\n")
    assert main(["graph", str(a), "--format", "json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert {n["name"] for n in data["nodes"] if n["kind"] == "unresolved"} == {"real", "other"}
    a.write_text("---\nname: a\ndescription: Agent\nskills: [real, {nested: value}]\n---\n")
    assert main(["graph", str(a), "--format", "json"]) == 0
    assert not json.loads(capsys.readouterr().out)["edges"]


def test_literal_references_without_valid_frontmatter(tmp_path, capsys):
    a = tmp_path / "agent.md"
    for content in ("Use skill://missing.", "---\nname: a\nUse skills/missing."):
        a.write_text(content)
        assert main(["graph", str(a), "--format", "json"]) == 0
        data = json.loads(capsys.readouterr().out)
        assert any(n["name"] == "missing" and n["kind"] == "unresolved" for n in data["nodes"])
        assert [e["evidence"] for e in data["edges"]] == ["referenced"]


def test_html_views_and_static_disclaimer(tmp_path, capsys):
    a = agent(tmp_path / "a.md", "worker", "real, missing, shared")
    s = skill(tmp_path / "real", "real")
    skill(tmp_path / "x1", "shared")
    skill(tmp_path / "x2", "shared")
    skill(tmp_path / "idle", "idle")
    out = tmp_path / "map.html"
    assert main(["graph", *map(str, (a, s, tmp_path / "x1", tmp_path / "x2", tmp_path / "idle")), "--format", "html", "-o", str(out)]) == 0
    page = out.read_text()
    for needle in ("execution was not observed", "unresolved", "ambiguous", "Matrix", "aria-pressed", "Not linked", "prefers-reduced-motion", "viewBox"):
        assert needle in page
    assert "Georgia" not in page and "http://" not in page.replace("http://www.w3.org/2000/svg", "")
    assert "https://" not in page and "innerHTML" not in page


def _observed_graph(tmp_path, agent_names):
    audit = {"agents": [], "skills": []}
    for i, name in enumerate(agent_names):
        p = agent(tmp_path / f"a{i}.md", name, "real")
        audit["agents"].append({"path": str(p), "name": name})
    s = skill(tmp_path / "real", "real")
    audit["skills"].append({"path": str(s / "SKILL.md"), "name": "real"})
    rows = [{"agent": "dup", "skill": "real", "activations": 3, "sessions": 2},
            {"agent": "solo", "skill": "real", "activations": 1, "sessions": 1}]
    return graph.build(audit, rows)


def test_trace_edges_for_duplicate_agent_names_go_to_ambiguous_node(tmp_path):
    data = _observed_graph(tmp_path, ["dup", "dup", "solo"])
    nodes = {n["id"]: n for n in data["nodes"]}
    amb = [n for n in nodes.values() if n.get("ambiguous")]
    assert len(amb) == 1 and amb[0]["name"] == "dup" and amb[0]["path"] == "" and amb[0]["files"] == 2
    observed = [e for e in data["edges"] if e["evidence"] == "observed"]
    by_src = {nodes[e["from"]]["name"]: e for e in observed}
    assert by_src["dup"]["from"] == amb[0]["id"] and by_src["dup"]["count"] == 3
    # neither duplicate file receives the trace edge; the unique agent still does
    files = [n for n in nodes.values() if n["name"] == "dup" and n["path"]]
    assert len(files) == 2 and not any(e["from"] in {f["id"] for f in files} for e in observed)
    solo = next(n for n in nodes.values() if n["name"] == "solo" and n["path"])
    assert by_src["solo"]["from"] == solo["id"]
    # static declared edges of both duplicate files remain
    declared = [e for e in data["edges"] if e["evidence"] == "declared" and e["from"] in {f["id"] for f in files}]
    assert len(declared) == 2
    assert "ambiguous agent#58; dup" in graph.mermaid(data)
