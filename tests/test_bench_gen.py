import argparse
import json

import pytest

from agent_eval.benchmark import bench
from agent_eval.benchmark import bench_gen
from agent_eval import cache
from agent_eval.trace.adapters import OmpAdapter


@pytest.fixture(autouse=True)
def _no_cache(tmp_path):
    cache.configure(True, tmp_path / "cache")
    yield
    cache.configure(True, None)


def session(root, name, prompt, skill=None, cwd="/work/p"):
    rows = [{"type": "session", "version": 3, "id": name, "cwd": cwd, "timestamp": "2026-01-01T00:00:00Z"},
            {"type": "message", "timestamp": "2026-01-01T00:00:01Z",
             "message": {"role": "user", "content": [{"type": "text", "text": prompt}]}}]
    if skill:
        rows.append({"type": "message", "timestamp": "2026-01-01T00:00:02Z", "message": {
            "role": "assistant", "usage": {"input": 1, "output": 1}, "content": [
                {"type": "toolCall", "id": "t", "name": "read", "arguments": {"path": f"/s/{skill}/SKILL.md"}}]}})
    (root / f"{name}.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")


class FakeOmp(OmpAdapter):
    def __init__(self, root):
        self.root = root

    def trace_roots(self):
        return [self.root]


@pytest.fixture
def logs(tmp_path):
    root = tmp_path / "logs"
    root.mkdir()
    for i in range(4):
        session(root, f"pos{i}", f"please run the demo workflow number {i}", "demo")
    for i in range(3):
        session(root, f"neg{i}", f"unrelated question {i}")
    session(root, "secret", "use password hunter2 to log in", "demo")
    session(root, "blob", "token " + "a1b2c3d4" * 6, "demo")
    session(root, "other", "different project", "demo", cwd="/elsewhere")
    session(root, "long", "x " * 3000 + "mail me at bob@example.com", "demo")
    return {"omp": FakeOmp(root)}


def test_positive_and_negative_cases_with_privacy_filters(logs):
    suite, st = bench_gen.build_suite("demo", cwd="/work/p", adapters=logs)
    pos = [c for c in suite["cases"] if c["_observed_trigger"]]
    neg = [c for c in suite["cases"] if not c["_observed_trigger"]]
    assert all(c["expect_trigger"] is None for c in suite["cases"])
    assert len(pos) == 5 and len(neg) == 3  # 4 normal + the long one; password/blob sessions skipped
    assert st["skipped_sensitive_or_empty"] == 2
    assert all(len(c["prompt"]) <= bench_gen.PROMPT_MAX and c["assertions"] == [] for c in suite["cases"])
    assert not any("hunter2" in c["prompt"] or "@example.com" in c["prompt"] for c in suite["cases"])
    assert {c["split"] for c in suite["cases"]} <= {"dev", "holdout"}
    assert "assertions" in suite["_doc"] and len({c["id"] for c in suite["cases"]}) == 8


def test_selection_is_deterministic_and_capped(logs):
    a, _ = bench_gen.build_suite("demo", max_cases=2, negatives=1, adapters=logs)
    b, _ = bench_gen.build_suite("demo", max_cases=2, negatives=1, adapters=logs)
    assert a == b
    assert [c["_observed_trigger"] for c in a["cases"]].count(True) == 2 and len(a["cases"]) == 3


def test_suite_validates_with_bench_and_split_is_mixed(logs, tmp_path):
    skill = tmp_path / "demo"
    skill.mkdir()
    (skill / "SKILL.md").write_text("---\nname: demo\ndescription: d\n---\n")
    suite, _ = bench_gen.build_suite("demo", skill_dir=str(skill), adapters=logs)
    s = bench.validate_suite(suite)
    assert s["skill"] == str(skill.resolve()) and len(s["cases"]) == len(suite["cases"])
    assert all(c["expect_trigger"] is None for c in s["cases"])
    case_id = s["cases"][0]["id"]
    observed = {"case": case_id, "variant": "current", "runtime": "omp", "model": None, "rep": 0,
                "status": "ok", "passed": None, "activated": True}
    assert bench.summarize([observed], s)["tables"]["trigger"]["n"] == 0
    suite["cases"][0]["expect_trigger"] = True
    assert bench.validate_suite(suite)["cases"][0]["expect_trigger"] is True
    reviewed = bench.validate_suite(suite)
    assert bench.summarize([observed], reviewed)["tables"]["trigger"]["n"] == 1
    assert {c["split"] for c in suite["cases"]} == {"dev", "holdout"}


def test_command_writes_file_and_warns(logs, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(bench_gen, "builtin_adapters", lambda: logs)
    p = argparse.ArgumentParser()
    bench_gen.register(p.add_subparsers(dest="cmd"))
    out = tmp_path / "suite.json"
    args = p.parse_args(["bench-gen", "--skill", "demo", "--since", "30d", "-o", str(out)])
    # log files are older than 30d only if mtime is old; here they are fresh
    assert args.fn(args) == 0
    err = capsys.readouterr().err
    assert "your own" in err and "skill directory not found" in err
    cases = json.loads(out.read_text())["cases"]
    assert any(c["_observed_trigger"] for c in cases)
    assert all(c["expect_trigger"] is None for c in cases)
    bad = p.parse_args(["bench-gen", "--skill", "nope", "-o", str(out)])
    assert bad.fn(bad) == 2


def test_paths_are_kept_but_blobs_and_secrets_are_dropped():
    long_path = "/var/www/Project_Goobike/goobike-web-docs/requirements/GOOBIKE-5497/design.md"
    assert bench_gen.clean_prompt(f"read {long_path} please") is not None
    assert bench_gen.clean_prompt("key QWxhZGRpbjpvcGVuIHNlc2FtZTEyMzQ1Njc4OTBhYmNkZWZnaGlqa2xtbm9w") is None
    assert bench_gen.clean_prompt("-----BEGIN RSA----- x") is None
    assert bench_gen.clean_prompt("   ") is None
