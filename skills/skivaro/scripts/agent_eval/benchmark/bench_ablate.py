"""Ablation: turn "suspected dead weight" in a SKILL.md into a measured fact.

Each `## ` section is removed in turn (frontmatter and the H1 preamble are never touched) and the suite is run with
the full skill (`current`) against the ablated copy (`candidate`) on the dev split only.

"No case got worse" is not proof that a section is unnecessary: with few cells it is what you would see by chance.
A section is `removable` (verified) only under a non-inferiority test: the 95% Wilson upper bound of the share of
paired cells that got worse stays within the margin (`min_effect_pp`, default 10pp), which needs roughly 35+ cells
with no loss. With fewer cells and no loss it is `likely_removable` (suspected, not a verified improvement).
`needed` = removing it lost cases. Token savings are static estimates unless the runtime reported usage.
"""

from __future__ import annotations

import json
import re
import shutil
import sys
import tempfile
from pathlib import Path

from agent_eval.benchmark import bench
from agent_eval import stats
from agent_eval.audit.static_audit import est_tokens

FENCE_RE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")
MIN_CELLS = 3  # below this nothing is said at all


def _body_start(lines: list[str]) -> int:
    """Index of the first body line (after the YAML frontmatter, if any)."""
    if lines and lines[0].strip() == "---":
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                return i + 1
    return 0


def sections(text: str) -> list[dict]:
    """`## ` sections of a SKILL.md body: 1-based `index`, `title`, 1-based inclusive line range, `est_tokens`.

    A section runs to the next `#`/`##` heading; `###` and deeper stay inside it. Headings inside fenced code
    do not count. Frontmatter and everything before the first `## ` heading are never part of a section."""
    lines = text.splitlines()
    out, fence, cur = [], None, None
    for i in range(_body_start(lines), len(lines)):
        ln = lines[i]
        m = FENCE_RE.match(ln)
        if m:
            tok = m.group(1)
            if fence is None:
                fence = tok[0]
            elif tok[0] == fence:
                fence = None
            continue
        if fence:
            continue
        h = re.match(r"(#{1,2})\s+(.*\S)\s*$", ln)
        if not h:
            continue
        if cur:
            cur["end_line"] = i
        cur = None
        if len(h.group(1)) == 2:
            cur = {"index": len(out) + 1, "title": h.group(2), "start_line": i + 1, "end_line": len(lines)}
            out.append(cur)
    for s in out:
        s["est_tokens"] = est_tokens("\n".join(lines[s["start_line"] - 1:s["end_line"]]))
    return out


def make_variant(skill_dir: str | Path, section_index: int, dest: str | Path) -> Path:
    """Copy `skill_dir` to `dest` with section `section_index` (1-based, see :func:`sections`) removed."""
    src, dest = Path(skill_dir), Path(dest)
    md = src / "SKILL.md"
    text = md.read_text(encoding="utf-8")
    pick = [s for s in sections(text) if s["index"] == section_index]
    if not pick:
        raise bench.SuiteError(f"{md} has no section {section_index}")
    s = pick[0]
    shutil.copytree(src, dest, ignore=shutil.ignore_patterns("__pycache__", ".git"))
    lines = text.splitlines(keepends=True)
    (dest / "SKILL.md").write_text("".join(lines[:s["start_line"] - 1] + lines[s["end_line"]:]), encoding="utf-8")
    return dest


def _avg_tokens(runs: list[dict]) -> float | None:
    v = [bench._tokens(r) for r in runs if r["status"] == "ok"]
    return sum(v) / len(v) if v and None not in v else None


def classify(paired: dict, est: int, min_effect_pp: float = 10.0, min_cells: int = MIN_CELLS) -> str:
    """removable | likely_removable | needed | inconclusive from a candidate-vs-current paired comparison."""
    eff, cells = paired["effect_pp"], paired["cells"]
    if not cells or eff is None:
        return "inconclusive"
    if (paired["losses"] and paired["p_value"] <= 0.1) or eff <= -min_effect_pp:
        return "needed"
    if cells < min_cells or paired["losses"] or est <= 0:
        return "inconclusive"
    upper = stats.wilson(paired["losses"], cells)[1] * 100  # worst plausible share of cells hurt by the removal
    return "removable" if upper <= min_effect_pp else "likely_removable"


def _finding(s: dict, suite_name: str) -> dict | None:
    ref = f"SKILL.md:{s['start_line']}"
    if s["status"] in ("removable", "likely_removable"):
        verified = s["status"] == "removable"
        saved = f"; measured {s['tokens_saved_per_run']:.0f} tokens/run" if s["tokens_saved_per_run"] else ""
        return {"id": "context-removable-section",
                "title": f"Section '{s['title']}' " + ("can be removed (non-inferior)" if verified else "may be removable"),
                "status": "confirmed" if verified else "suspected", "severity": "low",
                "detail": f"Removing it left {s['wins']} better / {s['losses']} worse over {s['cells']} paired dev cell(s) "
                          f"(effect {s['effect_pp']:+}pp)" + ("." if verified else
                          "; too few cells to rule out a loss within the margin: add cases or repeats."),
                "evidence": [ref], "target": suite_name, "expected_benefit": f"~{s['est_tokens']} tokens of context (estimated){saved}",
                "evidence_type": "benchmark", "verification_method": "ablation_benchmark",
                "verification_status": "verified" if verified else "not_tested",
                "recommendation": f"Remove or shorten the section (lines {s['start_line']}-{s['end_line']}) and re-run the suite."}
    if s["status"] == "needed":
        return {"id": "instruction-needed-section", "title": f"Section '{s['title']}' is needed",
                "status": "confirmed", "severity": "info",
                "detail": f"Removing it lost {s['losses']} of {s['cells']} paired dev cell(s) (effect {s['effect_pp']:+}pp, p={s['p_value']}).",
                "evidence": [ref], "target": suite_name, "evidence_type": "benchmark",
                "verification_method": "ablation_benchmark", "verification_status": "verified"}
    return None


def _plan(suite: dict, runtimes: list[str] | None, split: str) -> tuple[dict, list[dict]]:
    """Suite used for ablation runs (dev cases, current vs candidate) and its one-section job matrix."""
    if not suite.get("skill"):
        raise bench.SuiteError("ablation needs suite.skill (the skill whose sections are removed)")
    cases = [c for c in suite["cases"] if split == "all" or c.get("split", "dev") == split]
    if not cases:
        raise bench.SuiteError(f"suite has no '{split}' cases to ablate on")
    s = {**suite, "cases": cases, "variants": ["current", "candidate"], "candidate": suite["skill"]}
    return s, bench.build_matrix(s, runtimes)


def _pick(text: str, wanted: list[int] | None) -> list[dict]:
    secs = sections(text)
    if not secs:
        raise bench.SuiteError("SKILL.md has no '## ' sections to ablate")
    bad = sorted(set(wanted or []) - {s["index"] for s in secs})
    if bad:
        raise bench.SuiteError(f"no such section(s) {bad}; sections are 1..{len(secs)}")
    return [s for s in secs if not wanted or s["index"] in wanted]


def run_ablation(suite: dict, sections: list[int] | None = None, runtimes: list[str] | None = None, max_parallel: int = 4,
                 split: str = "dev", allow_global_skill: bool = False, min_effect_pp: float = 10.0,
                 min_cells: int = MIN_CELLS, home: Path | None = None) -> dict:
    """Run the ablation for the selected sections (1-based indices; default all). Holdout cases are never run."""
    skill = Path(suite["skill"]) if suite.get("skill") else None
    base, _ = _plan(suite, runtimes, split)
    picked = _pick((skill / "SKILL.md").read_text(encoding="utf-8"), sections)
    out, findings = [], []
    with tempfile.TemporaryDirectory(prefix="ablate-") as tmp:
        for s in picked:
            variant = make_variant(skill, s["index"], Path(tmp) / str(s["index"]) / skill.name)
            res = bench.run_suite({**base, "candidate": str(variant)}, runtimes, None, max_parallel,
                                  allow_global_skill=allow_global_skill, home=home)
            cur = [r for r in res["runs"] if r["variant"] == "current"]
            cand = [r for r in res["runs"] if r["variant"] == "candidate"]
            p = stats.paired(cur, cand)
            a, b = _avg_tokens(cur), _avg_tokens(cand)
            row = {**s, "status": classify(p, s["est_tokens"], min_effect_pp, min_cells), "effect_pp": p["effect_pp"],
                   "p_value": p["p_value"], "wins": p["wins"], "losses": p["losses"], "cells": p["cells"],
                   "tokens_saved_per_run": None if a is None or b is None else round(a - b, 1)}
            out.append(row)
            f = _finding(row, base["name"])
            if f:
                findings.append(f)
    table = [{"section": r["title"], "verified": r["status"] in ("removable", "needed"),
              "removable": r["status"] == "removable", "likely_removable": r["status"] == "likely_removable",
              "token_saving": r["est_tokens"] if r["status"] in ("removable", "likely_removable") else None,
              "reason": f"{r['wins']} better / {r['losses']} worse over {r['cells']} paired dev cell(s), effect {r['effect_pp']}pp, p={r['p_value']}"}
             for r in out]
    return {"kind": "ablation", "suite": base["name"], "split": split, "sections": out, "findings": findings,
            "tables": {"ablation": table}}


def dry_run_text(suite: dict, picked: list[dict], runtimes: list[str] | None, split: str) -> str:
    base, jobs = _plan(suite, runtimes, split)
    b = base["budget"]
    per = b.get("max_usd_per_run", 1.0)
    n = min(len(jobs), b["max_runs"]) if b.get("max_runs") else len(jobs)
    one = min(n * per, b["max_total_usd"]) if b.get("max_total_usd") else n * per
    head = [f"ablation of {len(picked)} section(s): " + ", ".join(f"{s['index']}:{s['title']}" for s in picked),
            f"  each section = one separate run of the '{split}' split, current vs ablated copy (budget caps apply per section)"]
    tail = f"  ABLATION TOTAL: {len(picked)} sections x {n} runs = {len(picked) * n} runs; max cost bound ${len(picked) * one:.2f}"
    return "\n".join(head + [bench.dry_run_text(base, jobs), tail])


def text_summary(res: dict) -> str:
    L = [f"ablation {res['suite']} ({res['split']} split)",
         f"  {'#':>2} {'status':12} {'cells':>5} {'effect':>8} {'W/L':>5} {'tok/run':>8}  section"]
    for s in res["sections"]:
        e = "n/a" if s["effect_pp"] is None else f"{s['effect_pp']:+.1f}pp"
        t = "n/a" if s["tokens_saved_per_run"] is None else f"{s['tokens_saved_per_run']:.0f}"
        L.append(f"  {s['index']:>2} {s['status']:12} {s['cells']:>5} {e:>8} {s['wins']}/{s['losses']:<3} {t:>8}  {s['title']} (L{s['start_line']}-{s['end_line']}, ~{s['est_tokens']} tok)")
    return "\n".join(L)


def cmd_ablate(args) -> int:
    try:
        suite = bench.load_suite(args.suite)
        skill = Path(suite["skill"]) if suite.get("skill") else None
        if not skill:
            raise bench.SuiteError("ablation needs suite.skill")
        picked = _pick((skill / "SKILL.md").read_text(encoding="utf-8"), args.section)
        if not args.yes or args.dry_run:
            print(dry_run_text(suite, picked, args.runtime, "dev") + "\n(DRY RUN: pass --yes to execute)")
            return 0
        res = run_ablation(suite, [s["index"] for s in picked], args.runtime, args.max_parallel,
                           allow_global_skill=args.allow_global_skill)
    except (bench.SuiteError, OSError, ValueError, KeyError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    if args.output:
        Path(args.output).write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"wrote {args.output}", file=sys.stderr)
    print(text_summary(res))
    return 0


def register(subparsers) -> None:
    p = subparsers.add_parser("ablate", help="measure which SKILL.md sections can be removed without losing benchmark cases "
                                             "(costs tokens; dry run unless --yes)")
    p.add_argument("suite", help="suite spec JSON (needs `skill`)")
    p.add_argument("--section", type=int, action="append", help="1-based section number (repeatable; default all)")
    p.add_argument("--yes", action="store_true", help="really run the agents (otherwise dry run)")
    p.add_argument("--dry-run", action="store_true", help="print sections, runs and cost bound only (default without --yes)")
    p.add_argument("--max-parallel", type=int, default=4)
    p.add_argument("--runtime", action="append", help="only this runtime (repeatable)")
    p.add_argument("-o", "--output", help="write JSON results here")
    p.add_argument("--allow-global-skill", action="store_true",
                   help="run even when a same-named skill is installed in a user-level skill folder")
    p.set_defaults(fn=cmd_ablate)
