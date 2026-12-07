"""skivaro agent ablation (PLAN §4, "Agent Ablation"): measure what each sub-agent definition contributes.

Skill definitions under `<skill>/agents/*.md` are compared using bench's skill variants. Alternatively, an explicit
agent file can be placed at a caller-specified project-relative path in each fresh benchmark sandbox. Both arms use
the same suite settings and differ only in that file. Runtime discovery and user-level agent isolation are not
guaranteed by this tool; project-file comparisons remain inconclusive unless independently validated.

Dry run unless --yes. Nothing here calls a model on its own.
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

AGENTS_DIR = "agents"
MODES = ("remove", "replace")
MIN_CELLS = 3  # below this nothing is said at all
STUB_BODY = ("You are a general-purpose assistant. Handle the delegated task directly with the tools you have; "
             "no specialised role, procedure or output format is defined.\n")
LIMITATIONS = (
    "Skill mode changes only <skill>/agents/*.md; project mode changes only the explicitly supplied sandbox file.",
    "Project-file runtime discovery and user-level agent isolation are not verified; project comparisons are inconclusive.",
    "Each agent is tested alone: interactions between agents (redundancy, one covering for another) are not measured.",
    "'replace' keeps the frontmatter, so it measures the body's instructions, not the existence of the agent; 'remove' also removes its name from delegation.",
    "Conclusions hold only for the suite's cases, models and repeat count; a tie means 'no measurable effect here', not 'no effect'.",
    "Runs are stochastic: with few cells or repeat=1 a difference can be noise. Wins/losses are paired by (case, runtime, model) and the sign test ignores effect size.",
)


# ------------------------------------------------------------------ discovery / variants
def _frontmatter(text: str) -> tuple[dict, int]:
    """({key: value} of simple `key: value` lines, index of the first body line)."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, 0
    meta = {}
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            return meta, i + 1
        m = re.match(r"([A-Za-z_][\w-]*)\s*:\s*(.*)$", lines[i])
        if m:
            meta[m[1]] = m[2].strip().strip("'\"")
    return {}, 0  # unterminated frontmatter: treat the whole file as body


def agents(skill_dir: str | Path) -> list[dict]:
    """Agent definitions of a skill: [{index (1-based), name, file, est_tokens, description}] sorted by file name."""
    d = Path(skill_dir) / AGENTS_DIR
    out = []
    for p in sorted(d.glob("*.md")) if d.is_dir() else []:
        text = p.read_text(encoding="utf-8")
        meta, _ = _frontmatter(text)
        out.append({"index": len(out) + 1, "name": meta.get("name") or p.stem, "file": f"{AGENTS_DIR}/{p.name}",
                    "est_tokens": est_tokens(text), "description": meta.get("description", "")})
    return out


def _pick(skill_dir: str | Path, wanted: list[str] | None) -> list[dict]:
    found = agents(skill_dir)
    if not found:
        raise bench.SuiteError(f"{skill_dir} has no {AGENTS_DIR}/*.md agent definitions to ablate")
    names = {a["name"] for a in found} | {Path(a["file"]).stem for a in found}
    bad = sorted(set(wanted or []) - names)
    if bad:
        raise bench.SuiteError(f"no such agent(s) {bad}; available: {sorted(a['name'] for a in found)}")
    return [a for a in found if not wanted or a["name"] in wanted or Path(a["file"]).stem in wanted]


def project_target(target: str | Path, install_path: str, suite: dict) -> dict:
    """Read one explicit UTF-8 definition and validate its sandbox-relative destination."""
    src, dest = Path(target), Path(install_path)
    if not dest.parts or dest.is_absolute() or ".." in dest.parts or dest.name in ("", "."):
        raise bench.SuiteError("install path must be a relative file path inside the sandbox")
    dest = Path(*dest.parts)
    for c in suite["cases"]:
        for name in c["files"]:
            other = Path(name)
            if dest == other or dest in other.parents or other in dest.parents:
                raise bench.SuiteError(f"install path conflicts with case '{c['id']}' file {name}")
    for root in bench.SKILL_DIRS.values():
        root = Path(root)
        if dest == root or root in dest.parents or dest in root.parents:
            raise bench.SuiteError("install path overlaps a benchmark skill installation directory")
    text = src.read_text(encoding="utf-8")
    meta, _ = _frontmatter(text)
    return {"index": 1, "name": meta.get("name") or src.stem, "file": str(src),
            "install_path": dest.as_posix(), "est_tokens": est_tokens(text),
            "description": meta.get("description", ""), "_text": text}


def _project_budget(budget: dict) -> dict:
    """Reserve half of each comparison's aggregate cap for each separately executed arm."""
    b = dict(budget)
    if "max_runs" in b:
        b["max_runs"] //= 2
        if not b["max_runs"]:
            raise bench.SuiteError("project ablation needs budget.max_runs >= 2")
    if "max_total_usd" in b:
        b["max_total_usd"] /= 2
        if b["max_total_usd"] < b.get("max_usd_per_run", 1.0):
            raise bench.SuiteError("project ablation needs max_total_usd >= 2 * max_usd_per_run")
    return b


def _project_run(base: dict, target: dict, mode: str, runtimes, max_parallel, allow_global_skill, home, run) -> dict:
    if mode not in MODES:
        raise bench.SuiteError(f"mode must be one of {MODES}, got {mode!r}")
    text = target["_text"]
    _, body = _frontmatter(text)
    replacement = "".join(text.splitlines(keepends=True)[:body]) + STUB_BODY
    variant = "current" if base.get("skill") else "baseline"
    results = []
    for label, content in (("current", text), ("candidate", replacement if mode == "replace" else None)):
        cases = []
        for case in base["cases"]:
            files = dict(case["files"])
            if content is not None:
                files[target["install_path"]] = content
            cases.append({**case, "files": files})
        arm = {**base, "cases": cases, "variants": [variant], "budget": _project_budget(base["budget"])}
        result = run(arm, runtimes, None, max_parallel, allow_global_skill=allow_global_skill, home=home)
        results.append(result)
        result["runs"] = [{**r, "variant": label} for r in result["runs"]]
    return {"runs": results[0]["runs"] + results[1]["runs"],
            "suite": {"global_skill_conflicts": [c for r in results for c in r.get("suite", {}).get("global_skill_conflicts", [])]},
            "findings": [f for r in results for f in r.get("findings", [])]}


def make_variant(skill_dir: str | Path, agent_file: str, mode: str, dest: str | Path) -> Path:
    """Copy `skill_dir` to `dest` with one agent file (e.g. 'agents/x.md') removed or replaced by a neutral stub."""
    if mode not in MODES:
        raise bench.SuiteError(f"mode must be one of {MODES}, got {mode!r}")
    src, dest = Path(skill_dir), Path(dest)
    target = src / agent_file
    if Path(agent_file).parent.as_posix() != AGENTS_DIR or not target.is_file():
        raise bench.SuiteError(f"{src} has no agent file {agent_file}")
    shutil.copytree(src, dest, ignore=shutil.ignore_patterns("__pycache__", ".git"))
    out = dest / agent_file
    if mode == "remove":
        out.unlink()
        if not any((dest / AGENTS_DIR).iterdir()):
            (dest / AGENTS_DIR).rmdir()
    else:
        text = target.read_text(encoding="utf-8")
        _, body = _frontmatter(text)
        out.write_text("".join(text.splitlines(keepends=True)[:body]) + STUB_BODY, encoding="utf-8")
    return dest


# ------------------------------------------------------------------ metrics / classification
def aggregate(runs: list[dict]) -> dict:
    """Arm-level numbers over valid runs; a metric is None unless every valid run reported it."""
    rate, n = bench._rate(runs)
    ok = [r for r in runs if r["status"] == "ok"]
    toks = [bench._tokens(r) for r in ok]
    cost = bench._tot(runs, "cost_usd")
    passed = sum(1 for r in ok if r.get("passed"))
    return {"runs": len(runs), "valid": n, "errors": sum(1 for r in runs if r["status"] == "error"),
            "skipped": sum(1 for r in runs if r["status"] == "skipped_budget"), "rate": rate,
            "tokens": sum(toks) / len(toks) if toks and None not in toks else None,
            "cost": cost, "latency": bench._tot(runs, "duration_s"), "tools": bench._tot(runs, "tool_calls"),
            "cps": cost * len(ok) / passed if cost is not None and passed else None}


def check_constraints(constraints: list[dict], agg: dict, regressions: int | None = None) -> list[dict]:
    rows = []
    for c in constraints:
        op, limit = ("<=", c["max"]) if "max" in c else (">=", c["min"])
        val = regressions if c["metric"] == "regression_count" else agg.get(bench.METRIC_KEY[c["metric"]])
        ok = None if val is None else (val <= limit if op == "<=" else val >= limit)
        rows.append({"metric": c["metric"], "op": op, "limit": limit, "value": bench._round(val), "ok": ok})
    return rows


def classify(paired: dict, violated: list[str] | None = None, min_effect_pp: float = 10.0, min_cells: int = MIN_CELLS,
             alpha: float = 0.05) -> str:
    """needed | removal_improves | removable | likely_removable | inconclusive, from the ablated-vs-full paired comparison.

    `violated`: suite constraints the ablated arm breaks while the full arm does not."""
    eff, cells = paired["effect_pp"], paired["cells"]
    if cells < min_cells or eff is None:
        return "inconclusive"
    if paired["losses"] and eff <= -min_effect_pp and paired["p_value"] <= alpha:
        return "needed"
    if violated or paired["losses"]:
        return "inconclusive"
    if stats.verified(paired, alpha, min_effect_pp)[0]:
        return "removal_improves"
    upper = stats.wilson(paired["losses"], cells)[1] * 100  # worst plausible share of cells the removal hurts
    return "removable" if upper <= min_effect_pp else "likely_removable"


def _notes(row: dict, expected_cells: int, repeat: int) -> list[str]:
    n = []
    if row["cells"] < expected_cells:
        n.append(f"only {row['cells']} of {expected_cells} expected paired cell(s) have valid results (errors, unfinished or budget-skipped runs)")
    if repeat < 2:
        n.append("repeat=1: run-to-run noise cannot be separated from the agent's effect")
    if row["cells"] < bench.SMALL_SAMPLE:
        n.append(f"small sample ({row['cells']} cell(s) < {bench.SMALL_SAMPLE}): treat as indicative")
    if row.get("contaminated"):
        n.append("global skill contamination invalidates the comparison; remove the conflict and rerun")
    for arm in ("full", "ablated"):
        a = row["arms"][arm]
        if a["skipped"]:
            n.append(f"{a['skipped']} {arm}-arm run(s) skipped by the budget cap")
    if row["status"] in ("removable", "likely_removable"):
        n.append("no loss observed is not proof of no effect; the Wilson bound above is the plausible worst case")
    return n


def _finding(row: dict, suite_name: str) -> dict | None:
    ref = row["file"]
    label = f"Agent '{row['name']}' ({row['mode']})"
    if row["status"] in ("removable", "likely_removable", "removal_improves"):
        verified = row["status"] != "likely_removable"
        return {"id": "agent-removable", "title": label + (" is not contributing on this suite" if verified else " may not contribute"),
                "status": "confirmed" if verified else "suspected", "severity": "low",
                "detail": f"Without it: {row['wins']} better / {row['losses']} worse over {row['cells']} paired cell(s), "
                          f"effect {row['effect_pp']:+}pp (p={row['p_value']}).",
                "evidence": [ref], "target": suite_name, "evidence_type": "benchmark", "verification_method": "agent_ablation",
                "verification_status": "verified" if verified else "not_tested",
                "recommendation": "Remove or simplify the agent and re-run the suite, including holdout cases."}
    if row["status"] == "needed":
        why = "; ".join(row["reasons"]) or f"lost {row['losses']} of {row['cells']} paired cell(s) (effect {row['effect_pp']:+}pp, p={row['p_value']})"
        return {"id": "agent-needed", "title": label + " is needed", "status": "confirmed", "severity": "info",
                "detail": why, "evidence": [ref], "target": suite_name, "evidence_type": "benchmark",
                "verification_method": "agent_ablation", "verification_status": "verified"}
    return None


# ------------------------------------------------------------------ plan / run
def _plan(suite: dict, runtimes: list[str] | None, split: str, project: bool = False) -> tuple[dict, list[dict]]:
    """Suite and comparison matrix; project mode uses the same matrix for estimating two runs."""
    if not project and not suite.get("skill"):
        raise bench.SuiteError("agent ablation needs suite.skill (the skill folder holding agents/*.md)")
    if split not in bench.SPLITS + ("all",):
        raise bench.SuiteError(f"split must be one of {bench.SPLITS + ('all',)}")
    cases = [c for c in suite["cases"] if split == "all" or c.get("split", "dev") == split]
    if not cases:
        raise bench.SuiteError(f"suite has no '{split}' cases to ablate on")
    s = {**suite, "cases": cases, "variants": ["current", "candidate"], "candidate": suite.get("skill")}
    return s, bench.build_matrix(s, runtimes)


def settings(base: dict, runtimes: list[str] | None, split: str) -> dict:
    """The matched settings both arms ran under (recorded in results)."""
    return {"split": split, "cases": [c["id"] for c in base["cases"]], "repeat": base["repeat"], "timeout_s": base["timeout_s"],
            "budget": base["budget"], "allowed_tools": base.get("allowed_tools"), "sandboxed": bool(base.get("runner_prefix")),
            "runtimes": [{"runtime": r["runtime"], "models": r["models"]} for r in base["runtimes"]
                         if not runtimes or r["runtime"] in runtimes],
            "objective": base.get("objective"), "constraints": base.get("constraints") or []}


def run_agent_ablation(suite: dict, agent_names: list[str] | None = None, modes: list[str] | None = None,
                       runtimes: list[str] | None = None, max_parallel: int = 4, split: str = "dev",
                       allow_global_skill: bool = False, min_effect_pp: float | None = None, min_cells: int = MIN_CELLS,
                       home: Path | None = None, run=None, target: str | Path | None = None,
                       install_path: str | None = None) -> dict:
    """Run one full-vs-ablated comparison per (agent, mode). `run` replaces bench.run_suite (tests only)."""
    run = run or bench.run_suite
    skill = Path(suite["skill"]) if suite.get("skill") else None
    if (target is None) != (install_path is None):
        raise bench.SuiteError("project ablation requires both target and install_path")
    if target is not None and agent_names:
        raise bench.SuiteError("agent_names cannot be combined with an explicit target")
    base, jobs = _plan(suite, runtimes, split, project=target is not None)
    picked = [project_target(target, install_path, base)] if target is not None else _pick(skill, agent_names)
    if target is not None:
        _project_budget(base["budget"])
    modes = list(dict.fromkeys(modes or ["remove"]))
    eff = suite.get("verify", {}).get("min_effect_pp", 10.0) if min_effect_pp is None else min_effect_pp
    alpha = suite.get("verify", {}).get("alpha", 0.05)
    cons = base.get("constraints") or []
    expected = len({(j["case"], j["runtime"], j["model"]) for j in jobs})
    out, findings = [], []
    with tempfile.TemporaryDirectory(prefix="agent-ablate-") as tmp:
        for a in picked:
            for mode in modes:
                if target is not None:
                    res = _project_run(base, a, mode, runtimes, max_parallel, allow_global_skill, home, run)
                else:
                    variant = make_variant(skill, a["file"], mode, Path(tmp) / f"{a['index']}-{mode}" / skill.name)
                    res = run({**base, "candidate": str(variant)}, runtimes, None, max_parallel,
                              allow_global_skill=allow_global_skill, home=home)
                conflicts = res.get("suite", {}).get("global_skill_conflicts") or []
                contamination_findings = [f for f in res.get("findings", []) if f.get("id") == "impact-contaminated"]
                contaminated = bool(conflicts or contamination_findings)
                full = [r for r in res["runs"] if r["variant"] == "current"]
                abl = [r for r in res["runs"] if r["variant"] == "candidate"]
                p = stats.paired(full, abl)
                fa, aa = aggregate(full), aggregate(abl)
                crow_f, crow_a = check_constraints(cons, fa, 0), check_constraints(cons, aa, p["losses"])
                violated = [r["metric"] for r, f in zip(crow_a, crow_f) if r["ok"] is False and f["ok"] is not False]
                status = "inconclusive" if contaminated or target is not None else classify(p, violated, eff, min_cells, alpha)
                reasons = [f"constraint {r['metric']} {r['op']} {r['limit']} violated without the agent (value {r['value']})"
                           for r in crow_a if r["metric"] in violated]
                if paired_losses := p["loss_cases"]:
                    reasons.append(f"worse without it on: {', '.join(map(str, paired_losses[:5]))}")
                row = {**{k: v for k, v in a.items() if k != "_text"}, "mode": mode, "status": status, "effect_pp": p["effect_pp"], "p_value": p["p_value"],
                       "wins": p["wins"], "losses": p["losses"], "ties": p["ties"], "cells": p["cells"], "loss_cases": p["loss_cases"],
                       "upper_loss_share_pct": None if not p["cells"] else round(stats.wilson(p["losses"], p["cells"])[1] * 100, 1),
                       "tokens_saved_per_run": None if fa["tokens"] is None or aa["tokens"] is None else round(fa["tokens"] - aa["tokens"], 1),
                       "cost_saved_per_run": None if fa["cost"] is None or aa["cost"] is None else round(fa["cost"] - aa["cost"], 6),
                       "arms": {"full": fa, "ablated": aa}, "constraints": {"full": crow_f, "ablated": crow_a},
                       "contaminated": contaminated, "global_skill_conflicts": conflicts,
                       "contamination_findings": contamination_findings, "reasons": reasons}
                row["notes"] = _notes(row, expected, base["repeat"])
                if target is not None:
                    row["notes"].append("runtime discovery and user-level agent isolation are unverified; result cannot verify agent contribution")
                out.append(row)
                f = _finding(row, base["name"])
                if f:
                    findings.append(f)
    table = [{"agent": r["name"], "mode": r["mode"], "verified": r["status"] in ("needed", "removable", "removal_improves"),
              "removable": r["status"] in ("removable", "removal_improves"), "likely_removable": r["status"] == "likely_removable",
              "token_saving": r["est_tokens"] if r["status"] in ("removable", "likely_removable", "removal_improves") else None,
              "reason": f"{r['wins']} better / {r['losses']} worse over {r['cells']} paired cell(s), effect {r['effect_pp']}pp, p={r['p_value']}"}
             for r in out]
    return {"kind": "agent_ablation", "suite": base["name"], "split": split, "settings": settings(base, runtimes, split),
            "agents": out, "findings": findings, "contaminated": any(r["contaminated"] for r in out),
            "limitations": list(LIMITATIONS), "tables": {"agent_ablation": table}}


# ------------------------------------------------------------------ dry run / text / CLI
def dry_run_text(suite: dict, picked: list[dict], modes: list[str], runtimes: list[str] | None, split: str) -> str:
    project = bool(picked and "install_path" in picked[0])
    base, jobs = _plan(suite, runtimes, split, project=project)
    b = base["budget"]
    per = b.get("max_usd_per_run", 1.0)
    n = min(len(jobs), b["max_runs"]) if b.get("max_runs") else len(jobs)
    one = min(n * per, b["max_total_usd"]) if b.get("max_total_usd") else n * per
    dry_base, dry_jobs = base, jobs
    if project:
        half = _project_budget(b)
        variant = "current" if base.get("skill") else "baseline"
        dry_base = {**base, "variants": [variant], "budget": half}
        dry_jobs = bench.build_matrix(dry_base, runtimes)
        arm_n = min(len(dry_jobs), half["max_runs"]) if half.get("max_runs") else len(dry_jobs)
        n = 2 * arm_n
        one = 2 * min(arm_n * per, half.get("max_total_usd", arm_n * per))
    arms = len(picked) * len(modes)
    head = [f"agent ablation of {len(picked)} agent(s) x mode(s) {','.join(modes)}: "
            + ", ".join(f"{a['index']}:{a['name']} ({a['file']}, ~{a['est_tokens']} tok)" for a in picked),
            f"  each arm = one separate run of the '{split}' split: full skill (current) vs the skill with that one agent altered; "
            "same cases, runtimes, models, repeat, timeout and budget caps in both (caps apply per arm)"]
    if project:
        head[1] = (f"  project file -> {picked[0]['install_path']}; two separately sandboxed arms share settings; "
                   "max_runs and max_total_usd are split equally between them per comparison")
    if base.get("constraints"):
        head.append("  constraints checked on every arm: " + "; ".join(
            f"{c['metric']} {'<=' if 'max' in c else '>='} {c.get('max', c.get('min'))}" for c in base["constraints"]))
    tail = [f"  AGENT ABLATION TOTAL: {arms} arm(s) x {n} runs = {arms * n} runs; max cost bound ${arms * one:.2f}",
            "  limitations: " + " | ".join(LIMITATIONS[:2])]
    return "\n".join(head + [bench.dry_run_text(dry_base, dry_jobs)] + tail)


def text_summary(res: dict) -> str:
    L = [f"agent ablation {res['suite']} ({res['split']} split)",
         f"  {'agent':20} {'mode':8} {'status':17} {'cells':>5} {'effect':>8} {'W/L':>5} {'tok/run':>8}"]
    for a in res["agents"]:
        e = "n/a" if a["effect_pp"] is None else f"{a['effect_pp']:+.1f}pp"
        t = "n/a" if a["tokens_saved_per_run"] is None else f"{a['tokens_saved_per_run']:.0f}"
        L.append(f"  {a['name'][:20]:20} {a['mode']:8} {a['status']:17} {a['cells']:>5} {e:>8} {a['wins']}/{a['losses']:<3} {t:>8}")
        L += [f"      ! {n}" for n in a["notes"]] + [f"      - {r}" for r in a["reasons"]]
    L.append("limitations:")
    L += [f"  - {x}" for x in res["limitations"]]
    return "\n".join(L)


def cmd_ablate_agents(args) -> int:
    try:
        suite = bench.load_suite(args.suite)
        if (args.target is None) != (args.install_path is None):
            raise bench.SuiteError("--target and --install-path must be supplied together")
        if args.target and args.agent:
            raise bench.SuiteError("--target cannot be combined with --agent")
        if args.target:
            picked = [project_target(args.target, args.install_path, suite)]
        else:
            if not suite.get("skill"):
                raise bench.SuiteError("agent ablation needs suite.skill or --target and --install-path")
            picked = _pick(suite["skill"], args.agent)
        modes = args.mode or ["remove"]
        if not args.yes or args.dry_run:
            print(dry_run_text(suite, picked, modes, args.runtime, args.split) + "\n(DRY RUN: pass --yes to execute)")
            return 0
        res = run_agent_ablation(suite, None if args.target else [a["name"] for a in picked], modes, args.runtime,
                                 args.max_parallel, args.split, args.allow_global_skill, args.min_effect_pp,
                                 target=args.target, install_path=args.install_path)
    except (bench.SuiteError, OSError, ValueError, KeyError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    if args.output:
        Path(args.output).write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"wrote {args.output}", file=sys.stderr)
    print(text_summary(res))
    return 0


def register(subparsers) -> None:
    p = subparsers.add_parser("ablate-agents", help="compare agent definitions by removing or neutralising them "
                                                    "(costs tokens; dry run unless --yes)")
    p.add_argument("suite", help="suite spec JSON")
    p.add_argument("--agent", action="append", help="agent name or file stem (repeatable; default all)")
    p.add_argument("--target", help="explicit UTF-8 agent definition file, independent of suite.skill")
    p.add_argument("--install-path", help="project-relative sandbox path for --target; runtime discovery is not verified")
    p.add_argument("--mode", action="append", choices=MODES,
                   help="remove the agent file, or replace its body with a neutral stub (repeatable; default remove)")
    p.add_argument("--split", choices=bench.SPLITS + ("all",), default="dev",
                   help="cases to run (default dev: holdout is kept for the final check)")
    p.add_argument("--min-effect-pp", type=float, help="effect size treated as material (default suite.verify.min_effect_pp, 10)")
    p.add_argument("--yes", action="store_true", help="really run the agents (otherwise dry run)")
    p.add_argument("--dry-run", action="store_true", help="print agents, runs and cost bound only (default without --yes)")
    p.add_argument("--max-parallel", type=int, default=4)
    p.add_argument("--runtime", action="append", help="only this runtime (repeatable)")
    p.add_argument("-o", "--output", help="write JSON results here")
    p.add_argument("--allow-global-skill", action="store_true",
                   help="run even when a same-named skill is installed in a user-level skill folder")
    p.set_defaults(fn=cmd_ablate_agents)
