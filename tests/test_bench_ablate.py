import argparse
import json
import sys
from pathlib import Path

import pytest

from agent_eval.benchmark import bench
from agent_eval.benchmark import bench_ablate

FAKE = str(Path(__file__).parents[1] / "examples" / "bench" / "fake_agent.py")
SKILL = """---
name: sk
description: x ## not a heading
---
# Title
preamble
## Core
ANSWER: alpha
```
## fenced, not a heading
```
### sub
more
## Extra
ANSWER: beta
"""


def test_sections_edge_cases():
    s = bench_ablate.sections(SKILL)
    assert [(x["index"], x["title"], x["start_line"], x["end_line"]) for x in s] == [(1, "Core", 7, 13), (2, "Extra", 14, 15)]
    assert all(x["est_tokens"] > 0 for x in s)
    assert bench_ablate.sections("---\nname: a\n---\njust text\n# H1\n") == []
    assert bench_ablate.sections("```\n## in fence\n```\n") == []


def test_make_variant_keeps_frontmatter_and_removes_section(tmp_path):
    d = tmp_path / "sk"
    (d / "scripts").mkdir(parents=True)
    (d / "SKILL.md").write_text(SKILL)
    (d / "scripts" / "a.sh").write_text("x")
    out = bench_ablate.make_variant(d, 1, tmp_path / "v" / "sk")
    t = (out / "SKILL.md").read_text()
    assert "name: sk" in t and "# Title" in t and "## Extra" in t
    assert "alpha" not in t and "fenced" not in t
    assert (out / "scripts" / "a.sh").is_file() and "alpha" in (d / "SKILL.md").read_text()
    with pytest.raises(bench.SuiteError):
        bench_ablate.make_variant(d, 9, tmp_path / "v2")


@pytest.fixture
def suite(tmp_path):
    d = tmp_path / "sk"
    d.mkdir()
    (d / "SKILL.md").write_text(SKILL)
    cases = [{"id": f"c{i}", "prompt": "do it", "assertions": [{"type": "contains", "value": "alpha"}]} for i in range(3)]
    cases.append({"id": "held", "prompt": "do it", "split": "holdout", "assertions": [{"type": "contains", "value": "alpha"}]})
    raw = {"name": "abl", "skill": str(d), "runtimes": [{"runtime": "command", "models": ["m"], "command": [sys.executable, FAKE, "{prompt}"]}],
           "cases": cases}
    out = bench.validate_suite(raw, tmp_path)
    for c in out["cases"]:  # the normalized suite carries each case's split
        c["split"] = "holdout" if c["id"] == "held" else "dev"
    return out


def test_ablation_classifies_and_skips_holdout(suite, tmp_path):
    res = bench_ablate.run_ablation(suite, max_parallel=2, home=tmp_path / "nohome")
    st = {s["title"]: s for s in res["sections"]}
    assert st["Core"]["status"] == "needed" and st["Core"]["losses"] == 3
    # 3 tied cells cannot rule out a 10pp loss: suspected, not a verified improvement
    assert st["Extra"]["status"] == "likely_removable" and st["Extra"]["cells"] == 3 and st["Extra"]["losses"] == 0
    ids = {f["id"]: f for f in res["findings"]}
    rem = ids["context-removable-section"]
    assert rem["evidence"] == ["SKILL.md:14"] and rem["status"] == "suspected" and rem["verification_status"] == "not_tested"
    assert "(estimated)" in rem["expected_benefit"]
    assert "instruction-needed-section" in ids
    tbl = {t["section"]: (t["removable"], t["likely_removable"]) for t in res["tables"]["ablation"]}
    assert tbl == {"Core": (False, False), "Extra": (False, True)}


def test_too_few_cells_is_inconclusive():
    p = {"cells": 2, "wins": 0, "losses": 0, "ties": 2, "effect_pp": 0.0, "p_value": 1.0}
    assert bench_ablate.classify(p, 10) == "inconclusive"
    assert bench_ablate.classify({**p, "cells": 3}, 10) == "likely_removable"
    # non-inferiority: Wilson upper bound of 0 losses in 35 cells is ~9.9% <= 10pp margin
    assert bench_ablate.classify({**p, "cells": 34}, 10) == "likely_removable"
    assert bench_ablate.classify({**p, "cells": 35}, 10) == "removable"
    assert bench_ablate.classify({**p, "cells": 35, "losses": 1, "p_value": 1.0}, 10) == "inconclusive"
    assert bench_ablate.classify({**p, "cells": 0, "effect_pp": None}, 10) == "inconclusive"


def test_cli_dry_run_and_errors(suite, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(bench.subprocess, "run", lambda *a, **k: pytest.fail("subprocess called"))
    p = tmp_path / "s.json"
    p.write_text(json.dumps(suite))
    monkeypatch.setattr(bench, "load_suite", lambda path: suite)
    ap = argparse.ArgumentParser()
    bench_ablate.register(ap.add_subparsers())
    args = ap.parse_args(["ablate", str(p), "--section", "2"])
    assert args.fn(args) == 0
    out = capsys.readouterr().out
    assert "DRY RUN" in out and "ABLATION TOTAL: 1 sections x 6 runs" in out and "max cost bound" in out
    args = ap.parse_args(["ablate", str(p), "--section", "7"])
    assert args.fn(args) == 2
