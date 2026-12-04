import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("review_coverage", Path(__file__).parents[1] / "scripts" / "review_coverage.py")
rc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rc)


def _setup(tmp_path, names):
    for n in names:
        (tmp_path / n).mkdir()
        (tmp_path / n / "SKILL.md").write_text("x")
    return [str(tmp_path / n) for n in names]


def cls(tmp_path, paths, calls, audit_md=None):
    return rc.classify(calls, paths, audit_md, tmp_path)


def test_only_successful_whole_file_reads_count_as_full(tmp_path):
    paths = _setup(tmp_path, list("abcdefgh"))
    f = lambda n: str(tmp_path / n / "SKILL.md")
    calls = [
        ("read", {"file_path": f("a")}, True),                          # a: full
        ("read", {"file_path": f("b"), "limit": 5}, True),              # b: partial
        ("bash", {"command": f"cat {f('c')}"}, True),                   # c: full
        ("bash", {"command": f"ls {f('d')}; wc -l {f('d')}"}, True),    # d: only touched
        ("bash", {"command": f"cat {f('e')}"}, False),                  # e: failed cat -> nothing
        ("bash", {"command": f"cat {f('f')} | head -3"}, True),         # f: partial (pipe)
        ("read", {"file_path": f("g")}, False),                         # g: failed read -> nothing
        ("bash", {"command": f"stat {f('h')}"}, None),                  # h: no result logged -> touched
    ]
    got = cls(tmp_path, paths, calls)
    assert [got[p] for p in paths] == ["full", "partial", "full", "touched", "none", "partial", "none", "touched"]


def test_glob_loops_partial_and_outline_report(tmp_path):
    paths = _setup(tmp_path, ["a", "b", "c"])
    md = str(tmp_path / "audit.md")
    calls = [("bash", {"command": f"cd {tmp_path}; for f in a/SKILL.md; do sed -n 1,8p $f; done"}, True),
             ("bash", {"command": f"cat {tmp_path}/b/SKILL.md {tmp_path}/c/SKILL.md"}, True),
             ("read", {"file_path": md}, True)]
    got = cls(tmp_path, paths, calls, md)
    assert [got[p] for p in paths] == ["partial", "full", "full"]
    got2 = cls(tmp_path, paths, calls[:1] + calls[2:], md)
    assert got2[paths[1]] == "outline" and got2[paths[0]] == "partial"  # outline never downgrades a real read


def test_cat_with_other_commands_in_segment_is_not_whole(tmp_path):
    paths = _setup(tmp_path, ["a"])
    got = cls(tmp_path, paths, [("bash", {"command": f"cat {tmp_path}/a/SKILL.md | wc -c"}, True)])
    assert got[paths[0]] == "partial"
