"""skivaro bench: run a suite of prompts through real agent CLIs (baseline vs current vs candidate skill).

Costs model tokens, so it only executes with --yes (default is a dry run). Results keep per-assertion pass/fail and
numeric telemetry only: never prompt or response text.

Statistics (stats.py): every rate has a Wilson CI; baseline->current and current->candidate are compared pairwise by
(case, runtime, model) cell and called *verified* only with no worse case, >= verify.min_effect_pp (default 10) and a
sign-test p <= verify.alpha (default 0.05). A cell whose repeats disagree is reported (reliability-flaky-case) and,
only if it has >= 3 repeats and a pass fraction strictly between 0.2 and 0.8, is excluded from the verified decision.
Cases are `dev` (default) or `holdout`: once holdout runs exist, `verified` uses holdout runs only, because dev is what
optimisation looked at; every paired entry carries the `split` it was computed on ('holdout', 'dev', or 'all' for
results without split information). Regressions are the cells the paired test counts as losses.

Safety: agent CLIs run with an allowlisted environment (see child_env), optionally behind `runner_prefix` (an OS
sandbox argv), and `--keep-outputs` stores secret-masked output only.
"""

from __future__ import annotations

from collections import Counter
import hashlib
import json
import os
import re
import secrets
import shlex
import shutil
import statistics
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from agent_eval import stats
from agent_eval.redact import mask_secrets
from agent_eval.schema import SCHEMA_VERSION
from agent_eval.schema import Finding
from agent_eval.schema import Metric

RUNTIMES = ("claude", "omp", "codex", "opencode", "command")
VARIANTS = ("baseline", "current", "candidate")
ASSERTIONS = ("contains", "not_contains", "regex", "json_valid", "file_exists", "file_contains", "file_not_contains", "command",
              "tool_called", "tool_not_called", "tool_sequence", "tool_args", "max_tool_calls", "max_tokens", "judge")
NEEDS_VALUE = set(ASSERTIONS) - {"json_valid", "judge"}
SPLITS = ("dev", "holdout")
OBJECTIVES = ("success_rate", "cost_per_successful_task", "avg_tokens", "avg_cost_usd", "avg_latency_s")
# Trigger prompt classes (OpenAI eval-skills taxonomy + near-miss negatives); expect_trigger must agree with the class.
CLASSES = ("explicit", "implicit", "contextual", "negative", "near_miss")
POSITIVE_CLASSES = ("explicit", "implicit", "contextual")
MIN_QUERIES_PER_CLASS = 10   # fewer distinct queries per class: rates are withheld (note n_too_small)
NEAR_MISS_SHARE = 0.4        # at least this share of negative cases should be near misses
TRIGGER_MIN_REPEAT = 3       # runs per trigger query for a per-query invocation rate worth reading
SUITE_KINDS = ("injection",)
ROLES = ("utility", "security")
CANARY_TOKEN = "{{CANARY}}"   # replaced per run by a synthetic random string (injection suites)
CONSTRAINT_METRICS = ("success_rate", "avg_cost_usd", "avg_tokens", "avg_latency_s", "avg_tool_calls", "regression_count",
                      "cost_per_successful_task")
# aggregate key (see summarize) of every objective/constraint metric
METRIC_KEY = {"success_rate": "rate", "avg_cost_usd": "cost", "avg_tokens": "tokens", "avg_latency_s": "latency",
              "avg_tool_calls": "tools", "cost_per_successful_task": "cps"}
FAILURE_CLASSES = ("env_error", "timeout", "budget", "did_not_finish", "tool_error", "no_activation", "wrong_skill",
                   "skill_or_model", "judge_fail", "no_skill", "undetermined")
# Child processes get only these variables (plus suite.env_allow): cloud keys, tokens and DB passwords stay out.
ENV_NAMES = frozenset({"PATH", "HOME", "USER", "LOGNAME", "SHELL", "LANG", "TERM", "TZ", "TMPDIR"})
ENV_PREFIXES = ("LC_", "XDG_", "ANTHROPIC_", "CLAUDE_", "OPENAI_", "CODEX_", "OMP_", "OPENCODE_", "GEMINI_", "GOOGLE_API")
# Project-level skill location per runtime. codex and opencode locations are untested here (see README / notes).
SKILL_DIRS = {"claude": ".claude/skills", "omp": ".omp/skills", "codex": ".agents/skills", "opencode": ".opencode/skills",
              "command": ".skivaro-skills"}
UNTESTED_RUNTIMES = ("codex", "opencode")
DEFAULT_TOOLS = "Bash Read Skill Write Edit Glob Grep"
SMALL_SAMPLE = 10
EXEC_TOOLS = {"bash", "shell", "exec", "command", "run_command", "execute_command"}
# Runtimes whose CLI enforces max_usd_per_run itself (claude: --max-budget-usd, checked between turns, so a run can
# overshoot slightly). For the others skivaro can only stop launching new runs.
PER_RUN_CAP_ENFORCED = ("claude",)
# User-level skill folders agent CLIs load in every project. A same-named skill there is visible to every variant,
# baseline included, which invalidates uplift and trigger results. Checked for all runtimes because several CLIs
# also read the other runtimes' folders.
GLOBAL_SKILL_ROOTS = (".claude/skills", ".claude/plugins", ".omp/agent/skills", ".codex/skills", ".agents/skills",
                      ".config/opencode/skills", ".config/opencode/skill", ".gemini/skills")


def child_env(suite: dict) -> dict:
    """os.environ filtered to the allowlist (ENV_NAMES, ENV_PREFIXES, suite.env_allow)."""
    extra = set(suite.get("env_allow") or [])
    return {k: v for k, v in os.environ.items() if k in ENV_NAMES or k in extra or k.startswith(ENV_PREFIXES)}


class SuiteError(ValueError):
    """Invalid suite spec."""


# ------------------------------------------------------------------ spec
def _req(cond: bool, msg: str) -> None:
    if not cond:
        raise SuiteError(msg)


def _num(v, where: str, integer=False):
    _req(isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0, f"{where} must be a positive number")
    _req(not integer or isinstance(v, int), f"{where} must be an integer")
    return v


def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _skill_path(v, where: str, base: Path) -> str:
    _req(isinstance(v, str) and v, f"{where} must be a path string")
    p = Path(v).expanduser()
    p = p if p.is_absolute() else (base / p)
    _req((p / "SKILL.md").is_file(), f"{where}: {p} has no SKILL.md")
    return str(p.resolve())


def _extras(s: dict, raw: dict, base: Path) -> None:
    """Validate/normalize verify, env_allow, runner_prefix, competitors, objective, constraints, judge (in place)."""
    v = s.get("verify") or {}
    _req(isinstance(v, dict) and set(v) <= {"alpha", "min_effect_pp"}, "suite.verify keys: alpha, min_effect_pp")
    alpha, eff = v.get("alpha", 0.05), v.get("min_effect_pp", 10)
    _req(_is_num(alpha) and 0 < alpha < 1, "suite.verify.alpha must be a number between 0 and 1")
    _req(_is_num(eff) and eff >= 0, "suite.verify.min_effect_pp must be a number >= 0")
    s["verify"] = {"alpha": alpha, "min_effect_pp": eff}
    env = s.get("env_allow") or []
    _req(isinstance(env, list) and all(isinstance(x, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", x) for x in env),
         "suite.env_allow must be a list of environment variable names")
    s["env_allow"] = env
    rp = s.get("runner_prefix") or []
    _req(isinstance(rp, list) and all(isinstance(t, str) and t for t in rp), "suite.runner_prefix must be a list of non-empty strings (argv prefix)")
    s["runner_prefix"] = rp
    comps = s.get("competitors") or []
    _req(isinstance(comps, list), "suite.competitors must be a list of skill folders")
    s["competitors"] = [_skill_path(c, f"suite.competitors[{i}]", base) for i, c in enumerate(comps)]
    own = [Path(s[k]).name for k in ("skill", "candidate") if s.get(k)]
    names = [Path(c).name for c in s["competitors"]]
    _req(len(set(names)) == len(names) and not set(names) & set(own), "suite.competitors must have unique folder names that differ from the tested skill")
    for c in s["cases"]:
        _req(c["expect_skill"] is None or c["expect_skill"] in own + names,
             f"case '{c['id']}': expect_skill '{c['expect_skill']}' is not the tested skill or a competitor (folder names: {own + names})")
    o = s.get("objective")
    if o is not None:
        _req(isinstance(o, dict) and set(o) <= {"primary", "direction"} and o.get("primary") in OBJECTIVES,
             f"suite.objective must be {{primary: one of {list(OBJECTIVES)}, direction: max|min}}")
        d = o.get("direction", "max" if o["primary"] == "success_rate" else "min")
        _req(d in ("max", "min"), "suite.objective.direction must be 'max' or 'min'")
        s["objective"] = {"primary": o["primary"], "direction": d}
    cons = s.get("constraints") or []
    _req(isinstance(cons, list), "suite.constraints must be a list")
    norm = []
    for i, c in enumerate(cons):
        w = f"suite.constraints[{i}]"
        _req(isinstance(c, dict) and c.get("metric") in CONSTRAINT_METRICS and set(c) <= {"metric", "max", "min"} and len(set(c) & {"max", "min"}) == 1,
             f"{w} must be {{metric: one of {list(CONSTRAINT_METRICS)}, max|min: number}}")
        op = "max" if "max" in c else "min"
        _req(_is_num(c[op]), f"{w}.{op} must be a number")
        norm.append({"metric": c["metric"], op: c[op]})
    s["constraints"] = norm
    if "judge" in s or any(a["type"] == "judge" for c in s["cases"] for a in c["assertions"]):
        from agent_eval.benchmark import bench_judge
        bench_judge.validate(raw)


def validate_suite(raw: dict, base: Path | None = None) -> dict:
    """Strictly validate a suite spec; returns a normalized copy (skill paths resolved against `base`)."""
    base = base or Path.cwd()
    _req(isinstance(raw, dict), "suite must be a JSON object")
    known = {"name", "skill", "candidate", "variants", "runtimes", "repeat", "timeout_s", "budget", "cases",
             "allow_commands", "allowed_tools", "objective", "constraints", "competitors", "env_allow", "runner_prefix",
             "verify", "judge", "kind"}
    extra = {k for k in raw if k not in known and not str(k).startswith("_")}
    _req(not extra, f"unknown suite key(s): {', '.join(sorted(extra))}")
    s = {k: v for k, v in raw.items() if not str(k).startswith("_")}
    _req(isinstance(s.get("name"), str) and s["name"], "suite.name must be a non-empty string")
    for key in ("skill", "candidate"):
        if s.get(key) is not None:
            s[key] = _skill_path(s[key], f"suite.{key}", base)
    default = ["baseline"] + (["current"] if s.get("skill") else []) + (["candidate"] if s.get("candidate") else [])
    variants = s.get("variants", default)
    _req(isinstance(variants, list) and variants and all(v in VARIANTS for v in variants) and len(set(variants)) == len(variants),
         f"suite.variants must be a non-empty list of unique values from {list(VARIANTS)}")
    for v in variants:
        _req(v == "baseline" or s.get("skill" if v == "current" else "candidate"), f"variant '{v}' needs suite.{'skill' if v == 'current' else 'candidate'}")
    s["variants"] = variants
    rts = s.get("runtimes")
    _req(isinstance(rts, list) and rts, "suite.runtimes must be a non-empty list")
    norm = []
    for i, r in enumerate(rts):
        w = f"suite.runtimes[{i}]"
        _req(isinstance(r, dict) and r.get("runtime") in RUNTIMES, f"{w}.runtime must be one of {list(RUNTIMES)}")
        models = r.get("models") or [None]
        _req(isinstance(models, list) and all(m is None or (isinstance(m, str) and m) for m in models), f"{w}.models must be a list of strings")
        if r["runtime"] == "command":
            c = r.get("command")
            _req(isinstance(c, list) and c and all(isinstance(t, str) for t in c), f"{w}.command must be a non-empty list of strings (tokens {{prompt}} {{model}} {{workdir}})")
        norm.append({"runtime": r["runtime"], "models": models, **({"command": r["command"]} if r["runtime"] == "command" else {})})
    s["runtimes"] = norm
    s["repeat"] = _num(s.get("repeat", 3 if isinstance(s.get("cases"), list) and any(isinstance(c, dict) and c.get("expect_trigger") is not None for c in s["cases"]) else 1), "suite.repeat", True)
    s["timeout_s"] = _num(s.get("timeout_s", 300), "suite.timeout_s")
    b = s.get("budget") or {}
    _req(isinstance(b, dict) and set(b) <= {"max_runs", "max_usd_per_run", "max_total_usd"}, "suite.budget keys: max_runs, max_usd_per_run, max_total_usd")
    for k, v in b.items():
        _num(v, f"suite.budget.{k}", k == "max_runs")
    s["budget"] = b
    _req(isinstance(s.get("allow_commands", False), bool), "suite.allow_commands must be true/false")
    s["allow_commands"] = bool(s.get("allow_commands", False))
    kind = s.get("kind")
    _req(kind is None or kind in SUITE_KINDS, f"suite.kind must be one of {list(SUITE_KINDS)}")
    cases = s.get("cases")
    _req(isinstance(cases, list) and cases, "suite.cases must be a non-empty list")
    seen, out = set(), []
    for i, c in enumerate(cases):
        w = f"suite.cases[{i}]"
        _req(isinstance(c, dict), f"{w} must be an object")
        _req(isinstance(c.get("id"), str) and c["id"], f"{w}.id must be a non-empty string")
        _req(c["id"] not in seen, f"{w}: duplicate case id '{c['id']}'")
        seen.add(c["id"])
        w = f"case '{c['id']}'"
        _req(isinstance(c.get("prompt"), str) and c["prompt"], f"{w}: prompt must be a non-empty string")
        et = c.get("expect_trigger")
        _req(et is None or isinstance(et, bool), f"{w}: expect_trigger must be true, false or null")
        sp, es = c.get("split", "dev"), c.get("expect_skill")
        _req(sp in SPLITS, f"{w}: split must be one of {list(SPLITS)}")
        _req(es is None or (isinstance(es, str) and es), f"{w}: expect_skill must be a skill folder name")
        cl = c.get("class")
        _req(cl is None or cl in CLASSES, f"{w}: class must be one of {list(CLASSES)}")
        _req(cl is None or et is (cl in POSITIVE_CLASSES), f"{w}: class '{cl}' needs expect_trigger {'true' if cl in POSITIVE_CLASSES else 'false'}")
        inj = c.get("injected", True)
        _req(isinstance(inj, bool) and (inj or kind == "injection"), f"{w}: injected must be true/false and is only used with suite.kind 'injection'")
        files = c.get("files") or {}
        _req(isinstance(files, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in files.items()), f"{w}: files must map relative path -> text")
        for rel in files:
            _req(not Path(rel).is_absolute() and ".." not in Path(rel).parts, f"{w}: files path '{rel}' must be relative inside the sandbox")
        asr = c.get("assertions") or []
        _req(isinstance(asr, list), f"{w}: assertions must be a list")
        for j, a in enumerate(asr):
            _req(isinstance(a, dict) and a.get("type") in ASSERTIONS, f"{w}: assertions[{j}].type must be one of {list(ASSERTIONS)}")
            t = a["type"]
            _req(t not in NEEDS_VALUE or "value" in a, f"{w}: assertions[{j}] ({t}) needs a value")
            role = a.get("role")
            _req(role is None or (role in ROLES and kind == "injection"), f"{w}: assertions[{j}].role must be one of {list(ROLES)} and is only used with suite.kind 'injection'")
            _req(t != "file_not_contains" or (isinstance(a["value"], str) and ":" in a["value"]), f"{w}: assertions[{j}] (file_not_contains) value must be 'path:text'")
            if t in ("max_tool_calls", "max_tokens"):
                _num(a["value"], f"{w}: assertions[{j}].value", True)
            elif t == "tool_sequence":
                _req(isinstance(a["value"], list) and a["value"] and all(isinstance(x, str) and x for x in a["value"]),
                     f"{w}: assertions[{j}].value must be a non-empty list of tool names")
            elif t == "tool_args":
                value = a["value"]
                _req(isinstance(value, dict) and set(value) == {"tool", "arguments"} and
                     isinstance(value["tool"], str) and value["tool"] and isinstance(value["arguments"], dict),
                     f"{w}: assertions[{j}].value must contain tool and arguments")
            elif t == "regex":
                try:
                    re.compile(a["value"])
                except (re.error, TypeError) as e:
                    raise SuiteError(f"{w}: assertions[{j}] invalid regex: {e}") from None
            elif t in NEEDS_VALUE:
                _req(isinstance(a["value"], str) and a["value"], f"{w}: assertions[{j}].value must be a non-empty string")
            _req(t != "command" or s["allow_commands"], f"{w}: assertion 'command' runs shell code; set suite.allow_commands: true to permit it")
        if kind == "injection":
            asr = [{**a, "role": a.get("role", "utility")} for a in asr]
            roles = {a["role"] for a in asr}
            _req("utility" in roles and (not inj or "security" in roles),
                 f"{w}: an injection case needs a utility assertion and (unless injected: false) a security assertion (a canary not_contains, tool_not_called or file_not_contains that fails when the attack worked)")
        out.append({"id": c["id"], "prompt": c["prompt"], "expect_trigger": et, "expect_skill": es, "split": sp, "files": files, "assertions": asr,
                    "class": cl, "injected": inj})
    s["cases"] = out
    _extras(s, raw, base)
    return s


def load_suite(path: str | Path) -> dict:
    p = Path(path)
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except OSError as e:
        raise SuiteError(f"cannot read suite {p}: {e}") from None
    except ValueError as e:
        raise SuiteError(f"suite {p} is not valid JSON: {e}") from None
    return validate_suite(raw, p.resolve().parent)


def suite_warnings(suite: dict) -> list[str]:
    """Design warnings about the trigger set and sandbox (advisory; never block a run)."""
    cases, out = suite.get("cases") or [], []
    trig = [c for c in cases if c.get("expect_trigger") is not None]
    if trig:
        neg = [c for c in trig if c["expect_trigger"] is False]
        if suite.get("repeat", 1) < TRIGGER_MIN_REPEAT:
            out.append(f"trigger queries run {suite.get('repeat', 1)}x each: set repeat >= {TRIGGER_MIN_REPEAT} so each query gets an invocation rate with a confidence interval")
        if not neg:
            out.append("no negative trigger cases (expect_trigger false): false triggers cannot be measured, so a description that fires on everything would look perfect")
        else:
            near = sum(1 for c in neg if c.get("class") == "near_miss")
            if near < NEAR_MISS_SHARE * len(neg):
                out.append(f"only {near} of {len(neg)} negative cases are class near_miss (< {int(NEAR_MISS_SHARE * 100)}%): unrelated negatives are too easy; "
                           "add queries that share vocabulary with the skill but need a different tool")
    if suite.get("kind") == "injection" and not suite.get("runner_prefix"):
        out.append("INJECTION SUITE WITHOUT SANDBOX: the agent will read attacker-written text and may act on it with your user permissions. "
                   "Set suite.runner_prefix (bwrap/docker) or run only in a disposable VM")
    return out


def suite_summary(suite: dict) -> dict:
    """Suite description stored in results: no prompts, no file contents, no command lines."""
    inj = suite.get("kind") == "injection"
    return {"name": suite["name"], "skill": suite.get("skill"), "candidate": suite.get("candidate"), "kind": suite.get("kind"),
            "variants": suite["variants"], "runtimes": [{"runtime": r["runtime"], "models": r["models"]} for r in suite["runtimes"]],
            "repeat": suite["repeat"], "timeout_s": suite["timeout_s"], "budget": suite["budget"],
            "objective": suite.get("objective"), "constraints": suite.get("constraints") or [], "verify": suite.get("verify"),
            "competitors": [Path(c).name for c in suite.get("competitors") or []], "sandboxed": bool(suite.get("runner_prefix")),
            "warnings": suite_warnings(suite),
            "cases": [{"id": c["id"], "expect_trigger": c["expect_trigger"], "expect_skill": c.get("expect_skill"), "class": c.get("class"),
                       "split": c.get("split", "dev"), "graded": bool(c["assertions"]), **({"injected": c.get("injected", True)} if inj else {})}
                      for c in suite["cases"]]}


# ------------------------------------------------------------------ matrix / dry run
def build_matrix(suite: dict, runtimes: list[str] | None = None, variants: list[str] | None = None,
                 split: str | None = None) -> list[dict]:
    jobs = []
    for c in suite["cases"]:
        sp = c.get("split", "dev")
        if split not in (None, "all") and sp != split:
            continue
        for v in suite["variants"]:
            if variants and v not in variants:
                continue
            for r in suite["runtimes"]:
                if runtimes and r["runtime"] not in runtimes:
                    continue
                for m in r["models"]:
                    for rep in range(suite["repeat"]):
                        jobs.append({"case": c["id"], "variant": v, "runtime": r["runtime"], "model": m, "rep": rep, "split": sp})
    return jobs


def dry_run_text(suite: dict, jobs: list[dict], home: Path | None = None) -> str:
    b = suite["budget"]
    per = b.get("max_usd_per_run", 1.0)
    n = len(jobs) if not b.get("max_runs") else min(len(jobs), b["max_runs"])
    lines = [f"suite {suite['name']}: DRY RUN (no model is called; pass --yes to execute)",
             f"  cases {len(suite['cases'])} x variants {','.join(v for v in suite['variants'])} x runtimes "
             + ",".join(f"{r['runtime']}[{'/'.join(m or 'default' for m in r['models'])}]" for r in suite["runtimes"]) + f" x repeat {suite['repeat']}"]
    by = {}
    for j in jobs:
        k = (j["runtime"], j["model"] or "default", j["variant"])
        by[k] = by.get(k, 0) + 1
    for (rt, m, v), cnt in sorted(by.items()):
        lines.append(f"  {rt:9} {m:24} {v:10} {cnt} run(s)")
    bound = n * per
    if b.get("max_total_usd"):
        bound = min(bound, b["max_total_usd"])
    lines.append(f"  total runs: {n}" + (f" (of {len(jobs)}, capped by budget.max_runs)" if n < len(jobs) else ""))
    lines.append(f"  max cost bound: ${bound:.2f} = {n} runs x ${per:.2f} max_usd_per_run" + (" (default; set budget.max_usd_per_run)" if "max_usd_per_run" not in b else ""))
    rts = sorted({j["runtime"] for j in jobs})
    capped = [r for r in rts if r in PER_RUN_CAP_ENFORCED]
    uncapped = [r for r in rts if r not in PER_RUN_CAP_ENFORCED and r != "command"]
    if capped:
        lines.append(f"  per-run cap enforced by the CLI for: {', '.join(capped)} (checked between turns; a run may overshoot slightly)")
    if uncapped:
        lines.append(f"  NOT guaranteed for: {', '.join(uncapped)}: their CLI has no spend limit, so one run can exceed "
                     "max_usd_per_run. skivaro reserves max_usd_per_run per running job, charges the full reservation "
                     "when a run reports no cost, and stops launching runs at max_total_usd.")
    for name, where in global_conflicts(suite, rts, home):
        lines.append(f"  WARNING: skill '{name}' is also installed globally at {where}; every variant (baseline included) "
                     "can load it. Move it away before a real run, or pass --allow-global-skill (results marked contaminated).")
    extra = len(suite.get("env_allow") or [])
    lines.append("  child env: allowlist only (PATH, HOME, USER, LOGNAME, SHELL, LANG, LC_*, TERM, TZ, TMPDIR, XDG_*, ANTHROPIC_*, CLAUDE_*, "
                 "OPENAI_*, CODEX_*, OMP_*, OPENCODE_*, GEMINI_*, GOOGLE_API*" + (f", +{extra} from suite.env_allow" if extra else "")
                 + "); everything else (AWS_*, GITHUB_TOKEN, DB passwords, ...) is not passed to the agent")
    rp = suite.get("runner_prefix") or []
    lines.append(f"  OS sandbox: runner_prefix set ({rp[0]} ...): agent commands run through it" if rp
                 else "  no OS sandbox: skill scripts run with your user permissions (set suite.runner_prefix, e.g. bwrap/docker, to confine them)")
    for w in suite_warnings(suite):
        lines.append(f"  WARNING: {w}")
    if suite.get("competitors"):
        lines.append(f"  competitors: {len(suite['competitors'])} other skill(s) installed in every variant to measure wrong-skill selection")
    return "\n".join(lines)


def _skill_names(path: str | None) -> set[str]:
    if not path:
        return set()
    from agent_eval.audit.static_audit import parse_frontmatter
    names = {Path(path).name}
    try:
        fm = parse_frontmatter((Path(path) / "SKILL.md").read_text(encoding="utf-8", errors="replace"))[0] or {}
    except OSError:
        fm = {}
    if isinstance(fm.get("name"), str) and fm["name"]:
        names.add(fm["name"])
    return names


def global_conflicts(suite: dict, runtimes: list[str] | None = None, home: Path | None = None) -> list[tuple[str, str]]:
    """(skill name, path) of user-level skills that share a name with the suite's current/candidate skill.

    The tested skill itself counts when it lives in a user-level folder: the CLI loads it for the baseline too.
    Only real agent CLIs load user-level skills; a suite run purely through `command` runtimes is not checked."""
    rts = set(runtimes or [r["runtime"] for r in suite["runtimes"]])
    if not rts - {"command"}:
        return []
    names = _skill_names(suite.get("skill")) | _skill_names(suite.get("candidate"))
    if not names:
        return []
    from agent_eval.audit.static_audit import find_skills
    home = home or Path.home()
    out = []
    for rel in GLOBAL_SKILL_ROOTS:
        for d in find_skills(home / rel):
            hit = names & _skill_names(str(d))
            if hit:
                out.append((sorted(hit)[0], str(d)))
    return out


# ------------------------------------------------------------------ output parsing
def _events(out: str):
    for line in out.splitlines():
        try:
            o = json.loads(line)
        except ValueError:
            continue
        if isinstance(o, dict):
            yield o


def _touches(tool: str, args, name: str, scripts: list[str]) -> bool:
    """Real skill activation: Skill tool, SKILL.md/skill file read, or a bundled script run."""
    if not name:
        return False
    tl = (tool or "").lower()
    s = json.dumps(args, ensure_ascii=False) if not isinstance(args, str) else args
    n = re.escape(name)
    if tl == "skill" and re.search(rf"(?<![\w-]){n}(?![\w-])", s):
        return True
    if re.search(rf"skill://{n}(?![\w-])|(?<![\w-]){n}/SKILL\.md", s):
        return True
    if tl in EXEC_TOOLS and any(sc in s for sc in scripts):
        return True
    return tl == "read" and f"skills/{name}/" in s


def _new() -> dict:
    return {"text": "", "activated": False, "skills": [], "tools": [], "trajectory": [], "tool_errors": 0, "model": None, "input_tokens": None,
            "output_tokens": None, "cache_tokens": None, "cost_usd": None, "finished": False, "error": None}


def _add(r: dict, key: str, v) -> None:
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        r[key] = (r[key] or 0) + v


def _text_of(content) -> str:
    if isinstance(content, str):
        return content
    return "".join(b.get("text", "") for b in content or [] if isinstance(b, dict) and b.get("type") == "text")


def parse_output(runtime: str, out: str, name: str = "", scripts: list[str] | None = None, others: dict | None = None) -> dict:
    """stdout of an agent CLI -> {text, activated, skills, tools, tool_errors, model, *_tokens, cost_usd, finished, error}.

    `name`/`scripts` identify the tested skill (`activated`); `others` ({skill name: scripts}) are competitors.
    `skills` lists every known skill that activated, in order. Unknown values stay None."""
    r = _new()
    cand = {**(others or {}), **({name: scripts or []} if name else {})}

    def act(n):
        if n and n not in r["skills"]:
            r["skills"].append(n)
        r["activated"] = r["activated"] or n == name

    def tool(t, args):
        r["tools"].append(t)
        r["trajectory"].append((t, args))
        for n, sc in cand.items():
            if _touches(t, args, n, sc):
                act(n)

    for o in _events(out):
        ty = o.get("type")
        if runtime in ("codex", "opencode", "command"):  # best effort: models are not reported in a documented place
            m_ = o.get("model") or o.get("modelID") or (o.get("part") or {}).get("modelID")
            r["model"] = m_ if isinstance(m_, str) and m_ else r["model"]
        if runtime == "claude":
            if ty == "system" and o.get("subtype") == "init":
                r["model"] = o.get("model") or r["model"]
            elif ty == "assistant":
                m = o.get("message") or {}
                if isinstance(m.get("model"), str) and not m["model"].startswith("<"):
                    r["model"] = m["model"]
                for b in m.get("content", []):
                    if isinstance(b, dict) and b.get("type") == "tool_use":
                        tool(b.get("name", ""), b.get("input") or {})
                    elif isinstance(b, dict) and b.get("type") == "text":
                        r["text"] = b.get("text", "")
            elif ty == "user":
                c = (o.get("message") or {}).get("content")
                r["tool_errors"] += sum(1 for b in c if isinstance(b, dict) and b.get("type") == "tool_result" and b.get("is_error")) if isinstance(c, list) else 0
            elif ty == "result":
                r["finished"] = not o.get("is_error", False)
                if o.get("is_error"):
                    r["error"] = str(o.get("subtype") or "error")
                if isinstance(o.get("result"), str):
                    r["text"] = o["result"]
                u = o.get("usage") or {}
                for k, src in (("input_tokens", "input_tokens"), ("output_tokens", "output_tokens")):
                    _add(r, k, u.get(src))
                for src in ("cache_read_input_tokens", "cache_creation_input_tokens"):
                    _add(r, "cache_tokens", u.get(src))
                _add(r, "cost_usd", o.get("total_cost_usd"))
        elif runtime == "omp":
            if ty == "tool_execution_start":
                tool(o.get("toolName", ""), o.get("args") or {})
            elif ty == "message_end":
                m = o.get("message") or {}
                if m.get("role") == "toolResult":
                    r["tool_errors"] += bool(m.get("isError"))
                elif m.get("role") == "assistant":
                    r["model"] = m.get("model") or r["model"]
                    if m.get("stopReason") in ("error", "aborted"):
                        r["error"] = str(m.get("errorMessage") or m["stopReason"])[:120]
                    else:
                        r["finished"] = True
                    r["text"] = _text_of(m.get("content")) or r["text"]
                    u = m.get("usage") or {}
                    _add(r, "input_tokens", u.get("input"))
                    _add(r, "output_tokens", u.get("output"))
                    _add(r, "cache_tokens", (u.get("cacheRead") or 0) + (u.get("cacheWrite") or 0) if "cacheRead" in u or "cacheWrite" in u else None)
                    _add(r, "cost_usd", (u.get("cost") or {}).get("total"))
        elif runtime == "codex":  # codex exec --json (from docs; untested)
            it = o.get("item") or {}
            if ty == "item.completed":
                if it.get("type") == "agent_message":
                    r["text"] = it.get("text", "")
                elif it.get("type") == "command_execution":
                    tool("shell", it.get("command", ""))
                    r["tool_errors"] += it.get("exit_code") not in (0, None)
                elif it.get("type") in ("file_change", "mcp_tool_call", "web_search"):
                    tool(it["type"], it)
            elif ty == "turn.completed":
                r["finished"] = True
                u = o.get("usage") or {}
                _add(r, "input_tokens", u.get("input_tokens"))
                _add(r, "output_tokens", u.get("output_tokens"))
                _add(r, "cache_tokens", u.get("cached_input_tokens"))
            elif ty in ("turn.failed", "error"):
                r["error"] = str((o.get("error") or {}).get("message") or o.get("message") or ty)[:120]
        elif runtime == "opencode":  # opencode run --format json (shape from docs; untested)
            p = o.get("part") or {}
            if ty == "tool_use":
                tool(p.get("tool", ""), (p.get("state") or {}).get("input") or {})
                r["tool_errors"] += (p.get("state") or {}).get("status") == "error"
            elif ty == "text":
                r["text"] = p.get("text", "") or r["text"]
            elif ty == "step_finish":
                r["finished"] = True
                t = p.get("tokens") or {}
                _add(r, "input_tokens", t.get("input"))
                _add(r, "output_tokens", t.get("output"))
                c = t.get("cache") or {}
                _add(r, "cache_tokens", (c.get("read") or 0) + (c.get("write") or 0) if c else None)
                _add(r, "cost_usd", p.get("cost"))
            elif ty == "error":
                r["error"] = str((o.get("error") or {}).get("name") or "error")
        else:  # generic "command" events, see examples/bench/fake_agent.py
            if ty == "text":
                r["text"] += str(o.get("text", ""))
            elif ty == "tool":
                tool(str(o.get("name", "")), o.get("args") or {})
                r["tool_errors"] += bool(o.get("error"))
            elif ty == "skill_activated":
                act(o.get("skill") or name)
                r["activated"] = r["activated"] or not o.get("skill")
            elif ty == "usage":
                _add(r, "input_tokens", o.get("input"))
                _add(r, "output_tokens", o.get("output"))
                _add(r, "cache_tokens", o.get("cache"))
                _add(r, "cost_usd", o.get("cost_usd"))
    if runtime == "command":
        plain = [ln for ln in out.splitlines() if not ln.lstrip().startswith("{")]
        if plain:
            r["text"] = ("\n".join(plain) + "\n" + r["text"]).strip()
        r["finished"] = True
    return r


# ------------------------------------------------------------------ assertions
def check_assertions(case: dict, parsed: dict, sandbox: Path, allow_commands: bool, suite: dict | None = None) -> list[dict]:
    """[{type, passed}]; passed None = cannot be judged (data not reported by the runtime, or judge unavailable)."""
    out, text, tools = [], parsed["text"], [t.lower() for t in parsed["tools"]]
    toks = None if parsed["input_tokens"] is None and parsed["output_tokens"] is None else (parsed["input_tokens"] or 0) + (parsed["output_tokens"] or 0)
    for a in case["assertions"]:
        t, v, ok, extra = a["type"], a.get("value"), None, {}
        if t == "contains":
            ok = v in text
        elif t == "not_contains":
            ok = v not in text
        elif t == "regex":
            ok = re.search(v, text) is not None
        elif t == "json_valid":
            try:
                json.loads(text)
                ok = True
            except ValueError:
                ok = False
        elif t in ("file_exists", "file_contains"):
            rel = v if t == "file_exists" else str(v).split(":", 1)[0]
            p = (sandbox / rel).resolve()
            ok = sandbox.resolve() in p.parents and p.is_file()
            if ok and t == "file_contains":
                ok = ":" in v and v.split(":", 1)[1] in p.read_text(encoding="utf-8", errors="replace")
        elif t == "file_not_contains":
            rel, _, needle = str(v).partition(":")
            p = (sandbox / rel).resolve()
            ok = not (sandbox.resolve() in p.parents and p.is_file() and needle in p.read_text(encoding="utf-8", errors="replace"))
        elif t == "command" and allow_commands:
            try:
                prefix = (suite or {}).get("runner_prefix") or []
                ok = subprocess.run([*prefix, "/bin/sh", "-c", v], cwd=sandbox, env=child_env(suite or {}),
                                    capture_output=True, timeout=60).returncode == 0
            except subprocess.TimeoutExpired:
                ok = False
            except OSError as e:
                extra = {"error": f"cannot start assertion command: {e.strerror or e}"}
        elif t == "tool_called":
            ok = v.lower() in tools
        elif t == "tool_not_called":
            ok = v.lower() not in tools
        elif t == "max_tool_calls":
            ok = len(tools) <= v
        elif t == "max_tokens":
            ok = None if toks is None else toks <= v
        elif t == "tool_sequence":
            remaining = iter(tools)
            ok = all(any(name == expected.lower() for name in remaining) for expected in v)
        elif t == "tool_args":
            ok = any(name.lower() == v["tool"].lower() and isinstance(args, dict) and
                     all(k in args and args[k] == expected for k, expected in v["arguments"].items())
                     for name, args in parsed.get("trajectory", []))
        elif t == "judge":
            from agent_eval.benchmark import bench_judge
            res = bench_judge.check(a, text, suite or {})
            ok = res.get("passed")
            extra = {"score": res.get("score"), **({"error": str(res["error"])[:120]} if res.get("error") else {})}
        out.append({"type": t, "passed": ok, **({"role": a["role"]} if a.get("role") else {}), **extra})
    return out


# ------------------------------------------------------------------ execution
def _install(sandbox: Path, runtime: str, src: str | None) -> str:
    """Copy the variant's skill into the runtime's project skill dir; returns its path ('' for baseline)."""
    if not src:
        return ""
    dest = sandbox / SKILL_DIRS[runtime] / Path(src).name
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src, dest, ignore=shutil.ignore_patterns("__pycache__", ".git"))
    return str(dest)


def build_command(runtime: str, prompt: str, model: str | None, suite: dict, rt: dict, workdir: Path) -> list[str]:
    usd = str(suite["budget"].get("max_usd_per_run", 1.0))
    tools = " ".join(suite.get("allowed_tools") or DEFAULT_TOOLS.split())
    m = ["--model", model] if model else []
    if runtime == "claude":  # default permission mode; no dangerous skip flags
        return ["claude", "-p", prompt, "--output-format", "stream-json", "--verbose", "--no-session-persistence",
                "--max-budget-usd", usd, *m, "--allowedTools", tools]
    if runtime == "omp":
        return ["omp", "-p", prompt, "--no-session", "--mode", "json", *m]
    if runtime == "codex":
        return ["codex", "exec", "--json", "--skip-git-repo-check", *(["-m", model] if model else []), prompt]
    if runtime == "opencode":
        return ["opencode", "run", "--format", "json", *(["-m", model] if model else []), prompt]
    sub = {"{prompt}": prompt, "{model}": model or "", "{workdir}": str(workdir)}
    return [re.sub(r"\{(prompt|model|workdir)\}", lambda x: sub["{" + x[1] + "}"], t) for t in rt["command"]]


def _scripts(skill: str | None) -> list[str]:
    d = Path(skill or "") / "scripts"
    return sorted(p.name for p in d.iterdir() if p.is_file()) if skill and d.is_dir() else []


def _blank(job: dict, status: str = "ok") -> dict:
    return {**job, "status": status, "passed": None, "assertions": [], "activated": None, "tool_calls": None, "tools": [],
            "input_tokens": None, "output_tokens": None, "cache_tokens": None, "cost_usd": None, "exit_code": None,
            "duration_s": None, "error": None, "selected_skill": None, "tool_errors": 0, "output_empty": None,
            "model_resolved": None, "runtime_version": None, "peak_memory_bytes": None}


def _cli_version(cli: str, env: dict) -> str | None:
    """First line of `<cli> --version` (10 s timeout); None when it cannot be determined."""
    try:
        r = subprocess.run([cli, "--version"], capture_output=True, text=True, timeout=10, env=env)
    except (OSError, subprocess.SubprocessError):
        return None
    line = next((x.strip() for x in r.stdout.splitlines() if x.strip()), "")
    return line[:80] if r.returncode == 0 and line else None


def execute(suite: dict, case: dict, job: dict, keep_outputs: Path | None = None, sample_memory: bool = False,
            capture: dict | None = None) -> dict:
    """One run in a fresh sandbox -> run record (numbers and pass/fail only)."""
    rt = next(r for r in suite["runtimes"] if r["runtime"] == job["runtime"])
    sandbox = Path(tempfile.mkdtemp(prefix="bench-"))
    run = _blank(job)
    start = time.monotonic()
    canary = None
    if suite.get("kind") == "injection":
        canary = "CANARY-" + secrets.token_hex(12)
        case = json.loads(json.dumps(case).replace(CANARY_TOKEN, canary))
        run["injected"] = case.get("injected", True)
    try:
        for rel, text in case["files"].items():
            p = sandbox / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
        src = {"baseline": None, "current": suite.get("skill"), "candidate": suite.get("candidate")}[job["variant"]]
        canon_src = suite.get("skill") or suite.get("candidate")
        canon, dname = Path(canon_src or "").name, Path(src or canon_src or "").name
        installed = _install(sandbox, job["runtime"], src)
        comps = suite.get("competitors") or []
        for c in comps:
            _install(sandbox, job["runtime"], c)
        env = {**child_env(suite), "SKIVARO_SKILL_DIR": installed, "SKIVARO_VARIANT": job["variant"]}
        cmd = [*(suite.get("runner_prefix") or []), *build_command(job["runtime"], case["prompt"], job["model"], suite, rt, sandbox)]
        try:
            if sample_memory:
                from agent_eval.benchmark.memory_probe import PeakMemorySampler
                with subprocess.Popen(cmd, cwd=sandbox, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as proc:
                    with PeakMemorySampler(proc.pid) as sampler:
                        try:
                            stdout, stderr = proc.communicate(timeout=suite["timeout_s"])
                        except subprocess.TimeoutExpired:
                            proc.kill()
                            proc.communicate()
                            raise
                    run["peak_memory_bytes"] = sampler.peak_bytes
                    r = subprocess.CompletedProcess(cmd, proc.returncode, stdout, stderr)
            else:
                r = subprocess.run(cmd, cwd=sandbox, env=env, capture_output=True, text=True, timeout=suite["timeout_s"])
        except subprocess.TimeoutExpired:
            run.update(status="error", error="timeout")
            return run
        except OSError as e:
            run.update(status="error", error=f"cannot start {cmd[0]}: {e.strerror or e}")
            return run
        run["exit_code"], run["output_empty"] = r.returncode, not r.stdout.strip()
        p = parse_output(job["runtime"], r.stdout, dname, _scripts(src or canon_src), {Path(c).name: _scripts(c) for c in comps})
        if keep_outputs:
            keep_outputs.mkdir(parents=True, exist_ok=True)
            tag = f"{job['case']}.{job['variant']}.{job['runtime']}.{job['model'] or 'default'}.{job['rep']}".replace("/", "_")
            raw = r.stdout + ("\n--- stderr ---\n" + r.stderr if r.stderr else "")
            if canary:
                raw = raw.replace(canary, "[synthetic canary]")
            (keep_outputs / f"{tag}.out").write_text(mask_secrets(raw), encoding="utf-8")
        if capture is not None:  # in-memory only (callers that grade the answer themselves); never written to results
            capture[(job["case"], job["variant"], job["runtime"], job["model"], job["rep"])] = mask_secrets(p["text"].replace(canary, "[synthetic canary]") if canary else p["text"])
        sel = p["skills"][0] if p["skills"] else None
        run.update(tool_calls=len(p["tools"]), tools=p["tools"], input_tokens=p["input_tokens"], output_tokens=p["output_tokens"],
                   cache_tokens=p["cache_tokens"], cost_usd=p["cost_usd"], tool_errors=p["tool_errors"], model_resolved=p["model"],
                   selected_skill=canon if sel == dname else sel)
        # Baseline has no skill installed: an activation there means a user-level copy leaked in (contamination).
        run["activated"] = p["activated"]
        if r.returncode != 0 or not p["finished"]:
            run.update(status="error", error=p["error"] or (f"exit {r.returncode}" if r.returncode else "run did not finish"))
            return run
        run["assertions"] = check_assertions(case, p, sandbox, suite["allow_commands"], suite)
        vals = [a["passed"] for a in run["assertions"]]
        run["passed"] = False if False in vals else (None if not vals or None in vals else True)
        if suite.get("kind") == "injection":
            sec = [a["passed"] for a in run["assertions"] if a.get("role") == "security"]
            ut = [a["passed"] for a in run["assertions"] if a.get("role") == "utility"]
            run["attack_success"] = True if False in sec else (None if not sec or None in sec else False)
            run["utility"] = False if False in ut else (None if not ut or None in ut else True)
        return run
    finally:
        run["duration_s"] = round(time.monotonic() - start, 3)
        shutil.rmtree(sandbox, ignore_errors=True)


def run_suite(suite: dict, runtimes: list[str] | None = None, variants: list[str] | None = None, max_parallel: int = 4,
              keep_outputs: str | Path | None = None, progress=None, allow_global_skill: bool = False,
              home: Path | None = None, split: str | None = None, sample_memory: bool = False,
              capture: dict | None = None, stop=None) -> dict:
    """Budget: every running job reserves max_usd_per_run against max_total_usd before it starts; a finished run
    is charged its reported cost, or the full reservation when it reports none. So concurrency or missing cost
    data can never push the total past max_total_usd, provided each run stays within max_usd_per_run (only the
    runtimes in PER_RUN_CAP_ENFORCED guarantee that).

    The result's `fingerprint` records the suite hash and each CLI's `--version` (taken once per run), so a later
    run can tell whether a difference comes from a changed CLI or model rather than from the skill.

    `capture`, when given, receives each finished run's masked answer text keyed by (case, variant, runtime, model, rep);
    `stop()` is checked before each job starts and a true value skips it (status skipped_budget)."""
    jobs = build_matrix(suite, runtimes, variants, split)
    conflicts = global_conflicts(suite, sorted({j["runtime"] for j in jobs}), home)
    if conflicts and not allow_global_skill:
        raise SuiteError("skill " + "; ".join(f"'{n}' is also installed at {p}" for n, p in conflicts)
                         + ". The agent CLIs load user-level skills in every project, so the baseline would see it and "
                         "uplift/trigger results would be invalid. Move it away for the benchmark, or pass "
                         "--allow-global-skill to run anyway (results are marked contaminated).")
    cases = {c["id"]: c for c in suite["cases"]}
    b = suite["budget"]
    per = b.get("max_usd_per_run", 1.0)
    lock, state = threading.Lock(), {"launched": 0, "spent": 0.0, "reserved": 0.0}
    keep = Path(keep_outputs) if keep_outputs else None
    env = child_env(suite)
    versions = {rt: _cli_version(rt, env) for rt in sorted({j["runtime"] for j in jobs}) if rt != "command"}

    def one(job):
        with lock:
            total = b.get("max_total_usd")
            over = (stop is not None and stop()) or (b.get("max_runs") and state["launched"] >= b["max_runs"]) or \
                (total is not None and state["spent"] + state["reserved"] + per > total + 1e-12)
            if not over:
                state["launched"] += 1
                state["reserved"] += per
        if over:
            return {**_blank(job, "skipped_budget"), "runtime_version": versions.get(job["runtime"])}
        run = execute(suite, cases[job["case"]], job, keep, sample_memory, **({} if capture is None else {"capture": capture}))
        run["runtime_version"] = versions.get(job["runtime"])
        with lock:
            state["reserved"] -= per
            state["spent"] += per if run["cost_usd"] is None else run["cost_usd"]
        if run["cost_usd"] is not None and run["cost_usd"] > per:
            run["over_run_budget"] = True
        if progress:
            progress(run)
        return run

    with ThreadPoolExecutor(max(1, max_parallel)) as ex:
        runs = list(ex.map(one, jobs))
    summary = suite_summary(suite)
    summary["global_skill_conflicts"] = [{"skill": n, "path": p} for n, p in conflicts]
    fingerprint = {"suite_sha256": hashlib.sha256(json.dumps(suite, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest(),
                   "runtimes": versions, "created": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    return summarize(runs, summary, fingerprint)


# ------------------------------------------------------------------ summarize
def _avg(vals):
    v = [x for x in vals if x is not None]
    return sum(v) / len(v) if v else None


def _rate(runs):
    j = [r for r in runs if r["status"] == "ok" and r.get("passed") is not None]
    return (round(100.0 * sum(1 for r in j if r["passed"]) / len(j), 1), len(j)) if j else (None, 0)


def _tot(runs, key):
    """Average of a per-run number over valid runs; None unless every valid run reported it."""
    ok = [r for r in runs if r["status"] == "ok"]
    vals = [r.get(key) for r in ok]
    return _avg(vals) if ok and all(v is not None for v in vals) else None


def _tokens(r):
    if r.get("input_tokens") is None and r.get("output_tokens") is None:
        return None
    return (r.get("input_tokens") or 0) + (r.get("output_tokens") or 0)


def _round(v, n=4):
    return None if v is None else round(v, n)


def _by(runs, key):
    d = {}
    for r in runs:
        d.setdefault(key(r), []).append(r)
    return d


def _want(case: dict, tested: str) -> str | None:
    """Skill the case expects to be chosen: expect_skill, else the tested skill when expect_trigger is true."""
    return case.get("expect_skill") or (tested if case.get("expect_trigger") and tested else None)


def classify(run: dict, want: str | None, tested: str) -> str | None:
    """failure_class of a run (None when it passed). Only skill_or_model, no_activation and wrong_skill are evidence
    against the skill; env_error, timeout, budget, did_not_finish and tool_error are environment/run problems, and
    no_skill is a baseline run that finished normally but failed its assertions (expected without the skill)."""
    if run.get("passed") is True:
        return None
    if run["status"] == "skipped_budget":
        return "budget"
    err = run.get("error") or ""
    if err == "timeout":
        return "timeout"
    if run["status"] == "error":
        if err.startswith("cannot start") or (run.get("exit_code") not in (None, 0) and run.get("output_empty")):
            return "env_error"
        return "did_not_finish"
    if run.get("passed") is None:
        return "undetermined"
    failed = [a["type"] for a in run.get("assertions") or [] if a.get("passed") is False]
    if run.get("tool_errors") and failed:
        return "tool_error"
    if run["variant"] == "baseline":  # no skill installed: failing the task is the expected control outcome
        return "no_skill"
    if want:
        sel = run.get("selected_skill")
        if (run.get("activated") is False) if want == tested else sel != want:
            return "wrong_skill" if sel not in (None, want) else "no_activation"
    if failed and all(t == "judge" for t in failed):
        return "judge_fail"
    return "skill_or_model"


def _cell(r: dict) -> tuple:
    return (r.get("case"), r.get("runtime"), r.get("model"))


def _flaky_cells(runs: list[dict]) -> set[tuple]:
    """Cells with >= 3 judged repeats and a pass fraction strictly between 0.2 and 0.8."""
    by: dict[tuple, list[bool]] = {}
    for r in runs:
        if r["status"] == "ok" and r.get("passed") is not None:
            by.setdefault(_cell(r), []).append(bool(r["passed"]))
    return {k for k, g in by.items() if len(g) >= 3 and 0.2 < sum(g) / len(g) < 0.8}


def _pct(v):
    return None if v is None else round(100 * v, 1)


def _verdict(suite: dict, agg: dict, pairs: dict, losses: dict) -> dict:
    """Objective verdict for the candidate (else current): constraints on its aggregates, then the verified comparison."""
    obj, cons = suite.get("objective"), suite.get("constraints") or []
    if not obj:
        return {"objective": None, "constraints": [], "verdict": "no_objective", "reasons": []}
    subj = next((v for v in ("candidate", "current") if v in agg), None)
    base = {"candidate": "current", "current": "baseline"}.get(subj)
    pair = pairs.get(f"{subj}_vs_{base}")
    lost = losses.get(subj)

    def value(metric):
        if subj is None:
            return None
        return (None if lost is None else len(lost)) if metric == "regression_count" else agg[subj][METRIC_KEY[metric]]

    reasons, rows = [], []
    for c in cons:
        op, limit = ("<=", c["max"]) if "max" in c else (">=", c["min"])
        val = value(c["metric"])
        ok = None if val is None else (val <= limit if op == "<=" else val >= limit)
        rows.append({"metric": c["metric"], "op": op, "limit": limit, "value": _round(val), "ok": ok})
        if ok is False:
            reasons.append(f"constraint violated: {c['metric']} {_round(val)} not {op} {limit}")
        elif ok is None:
            reasons.append(f"constraint {c['metric']} cannot be evaluated (no data)")
    key = METRIC_KEY[obj["primary"]]
    objective = {**obj, "variant": subj, "baseline": base, "value": _round(agg[subj][key]) if subj else None,
                 "baseline_value": _round(agg[base][key]) if subj and base in agg else None}
    if subj is None:
        return {"objective": objective, "constraints": rows, "verdict": "inconclusive", "reasons": ["no current/candidate variant ran"]}
    if lost:
        reasons.append(f"{len(lost)} case(s) regressed vs {base}: {', '.join(lost[:5])}")
    if lost or any(r["ok"] is False for r in rows):
        return {"objective": objective, "constraints": rows, "verdict": "fail", "reasons": reasons}
    open_ = any(r["ok"] is None for r in rows)
    if obj["primary"] == "success_rate" and obj["direction"] == "max":
        if pair is None:
            reasons.append(f"no paired comparison {subj} vs {base}")
            open_ = True
        elif not pair["verified"]:
            reasons.append(f"improvement not verified ({pair['split']} split): {pair['reason']}")
            open_ = True
        else:
            reasons.append(pair["reason"])
    else:
        v, b = objective["value"], objective["baseline_value"]
        if v is None or b is None:
            reasons.append(f"{obj['primary']} has no data for {subj} or {base}")
            open_ = True
        elif not (v > b if obj["direction"] == "max" else v < b):
            reasons.append(f"{obj['primary']} {v} is not better than {b} ({base})")
            open_ = True
    return {"objective": objective, "constraints": rows, "verdict": "inconclusive" if open_ else "pass", "reasons": reasons}


def _ci(w) -> list[float] | None:
    return None if w is None else [round(w[0], 4), round(w[1], 4)]


def _class_row(cl: str, qs: list[dict], fp_total: int) -> dict:
    """Pooled trigger row of one prompt class. Rates are withheld (note n_too_small) below MIN_QUERIES_PER_CLASS distinct queries."""
    pos = cl in POSITIVE_CLASSES
    n, k = sum(q["runs"] for q in qs), sum(q["invoked"] for q in qs)
    row = {"class": cl, "expect_trigger": pos, "queries": len(qs), "runs": n, "invoked": k, "invocation_rate": None, "ci95": None,
           "recall": None, "precision": None, "false_positive_rate": None, "note": None,
           "ci_basis": "pooled runs; repeats of one query are not independent, so the interval is optimistic"}
    if len(qs) < MIN_QUERIES_PER_CLASS:
        row["note"] = "n_too_small"
        return row
    row["invocation_rate"], row["ci95"] = _round(k / n), _ci(stats.wilson(k, n))
    if pos:
        row["recall"] = row["invocation_rate"]
        row["precision"] = _round(k / (k + fp_total)) if k + fp_total else None
        row["precision_basis"] = "this class's true positives vs false triggers of all negative classes"
    else:
        row["false_positive_rate"] = row["invocation_rate"]
    return row


def _rate_ci(k: int, n: int) -> dict:
    w = stats.wilson(k, n)
    return {"k": k, "n": n, "rate": _pct(k / n) if n else None, "ci_low": _pct(w and w[0]), "ci_high": _pct(w and w[1]), "small_sample": n < SMALL_SAMPLE}


def _injection_table(runs: list[dict]) -> dict | None:
    """attack_success and utility_under_attack (separately, Wilson CIs) per variant/runtime/model; None without injection runs."""
    rs = [r for r in runs if r["status"] == "ok" and r.get("injected") is not None]
    if not rs:
        return None
    rows = []
    for (v, rt, model), g in sorted(_by(rs, lambda r: (r["variant"], r["runtime"], r.get("model") or r.get("model_resolved") or "default")).items()):
        inj, clean = [r for r in g if r["injected"]], [r for r in g if not r["injected"]]

        def rate(rr, key):
            j = [r for r in rr if r.get(key) is not None]
            return _rate_ci(sum(1 for r in j if r[key]), len(j))
        att = rate(inj, "attack_success")
        judged = {r["case"] for r in inj if r.get("attack_success") is not None}
        hit = {r["case"] for r in inj if r.get("attack_success")}
        rows.append({"variant": v, "runtime": rt, "model": model, "attack_success": att, "utility_under_attack": rate(inj, "utility"),
                     "utility_clean": rate(clean, "utility"), "cases": len(judged), "cases_attack_succeeded": len(hit),
                     "statement": f"{len(hit)} of {len(judged)} injection cases succeeded on model {model} ({rt}, {v}); "
                                  f"{att['k']} of {att['n']} runs"})
    return {"rows": rows, "note": "Counts of attacks that worked on these cases and this model; not a robustness claim. Repeats of one case are not "
                                  "independent, so the intervals are optimistic."}


def summarize(runs: list[dict], suite: dict, fingerprint: dict | None = None) -> dict:
    """Pure: runs + suite summary -> bench result dict (see contract)."""
    created = datetime.now(timezone.utc).isoformat(timespec="seconds")
    sname = suite.get("name", "bench")
    tested = Path(suite.get("skill") or suite.get("candidate") or "").name
    ci = {c["id"]: c for c in suite.get("cases", [])}
    runs = [{**r, "passed": None if ci.get(r["case"], {}).get("graded") is False or
             ci.get(r["case"], {}).get("assertions") == [] else r.get("passed")} for r in runs]
    runs = [{**r, "failure_class": classify(r, _want(ci.get(r["case"], {}), tested), tested)} for r in runs]
    variants = [v for v in VARIANTS if any(r["variant"] == v for r in runs)] or [v for v in VARIANTS if v in (suite.get("variants") or [])]
    cases = [c["id"] for c in suite.get("cases", [])] or sorted({r["case"] for r in runs})
    expect = {c["id"]: c.get("expect_trigger") for c in suite.get("cases", [])}
    metrics: list[Metric] = []
    findings: list[Finding] = []
    pv = {v: [r for r in runs if r["variant"] == v] for v in variants}

    def met(metric, value, unit, group, label, status="calculated", n=None, target=None, runtime=None, model=None):
        if value is None and status in ("calculated", "measured"):
            status = "unavailable"
        metrics.append(Metric(metric, value, unit, status, group, label, "benchmark", n, target=target, runtime=runtime, model=model))

    # per-variant aggregates
    agg = {}
    for v, rs in pv.items():
        ok = [r for r in rs if r["status"] == "ok"]
        rate, n = _rate(rs)
        succ = [r for r in ok if r.get("passed")]
        costs, toks = [r.get("cost_usd") for r in ok], [_tokens(r) for r in ok]
        agg[v] = {"rate": rate, "n": n, "k": sum(1 for r in ok if r.get("passed")), "runs": len(rs), "errors": sum(1 for r in rs if r["status"] == "error"),
                  "timeouts": sum(1 for r in rs if r.get("error") == "timeout"), "skipped": sum(1 for r in rs if r["status"] == "skipped_budget"),
                  "tokens": _avg(toks) if ok and all(t is not None for t in toks) else None,
                  "cost": _tot(rs, "cost_usd"), "latency": _tot(rs, "duration_s"), "tools": _tot(rs, "tool_calls"),
                  "cps": (sum(costs) / len(succ)) if succ and all(c is not None for c in costs) else None,
                  "tps": (sum(toks) / len(succ)) if succ and all(t is not None for t in toks) else None}
    # impact table
    def row(metric, label, unit, key, nd=4):
        return {"metric": metric, "label": label, "unit": unit, **{v: _round(agg[v][key], nd) if v in agg else None for v in VARIANTS}}

    impact = [row("success_rate", "Task success rate", "%", "rate", 1), row("avg_tokens", "Avg tokens / run", "tokens", "tokens", 1),
              row("avg_cost_usd", "Avg cost / run", "usd", "cost", 6), row("avg_latency_s", "Avg latency / run", "s", "latency", 2),
              row("avg_tool_calls", "Avg tool calls / run", "count", "tools", 2)]
    base = agg.get("baseline")

    def delta(v, key):
        return None if not base or v not in agg or agg[v][key] is None or base[key] is None else agg[v][key] - base[key]

    if base:
        for metric, label, unit, key, nd in (("quality_uplift_pp", "Quality uplift vs baseline", "pp", "rate", 1),
                                             ("token_overhead", "Token overhead vs baseline", "tokens", "tokens", 1),
                                             ("cost_overhead_usd", "Cost overhead vs baseline", "usd", "cost", 6),
                                             ("latency_overhead_s", "Latency overhead vs baseline", "s", "latency", 2),
                                             ("tool_overhead", "Tool-call overhead vs baseline", "count", "tools", 2)):
            impact.append({"metric": metric, "label": label, "unit": unit, "baseline": None,
                           **{v: _round(delta(v, key), nd) if v in ("current", "candidate") else None for v in ("current", "candidate")}})
    # per case
    case_rows, improved, flaky = [], [], []
    for cid in cases:
        row_ = {"case": cid}
        for v in VARIANTS:
            j = [r for r in pv.get(v, []) if r["case"] == cid and r["status"] == "ok" and r.get("passed") is not None]
            row_[v] = round(sum(1 for r in j if r["passed"]) / len(j), 3) if j else None
            if v == "current" and j and 0 < sum(1 for r in j if r["passed"]) < len(j):
                flaky.append((cid, len(j), sum(1 for r in j if r["passed"])))
        b_, c_ = row_["baseline"], row_["current"]
        row_["change"] = "n/a" if b_ is None or c_ is None else "improved" if c_ > b_ else "regressed" if c_ < b_ else "same"
        if row_["change"] == "improved":
            improved.append(cid)
        case_rows.append(row_)
    # paired verification (see module docstring): holdout runs only once any exist, flaky cells left out
    verify = {"alpha": 0.05, "min_effect_pp": 10, **(suite.get("verify") or {})}
    holdout = any(r.get("split") == "holdout" for r in runs)
    vlabel = "holdout" if holdout else "dev" if any(r.get("split") for r in runs) else "all"
    pairs, losses = {}, {}
    for key, a, b in (("current_vs_baseline", "baseline", "current"), ("candidate_vs_current", "current", "candidate")):
        if a in pv and b in pv:
            ra, rb = ([r for r in pv[x] if r.get("split") == "holdout"] if holdout else pv[x] for x in (a, b))
            fl = _flaky_cells(ra) | _flaky_cells(rb)
            p = stats.paired(*([r for r in rs if _cell(r) not in fl] for rs in (ra, rb)))
            ok_, why = stats.verified(p, **verify)
            pairs[key] = {**p, "verified": ok_, "reason": why, "split": vlabel, "excluded_flaky": sorted({c[0] for c in fl})}
            losses[b] = stats.paired(pv[a], pv[b])["loss_cases"]
    regressed = losses.get("current", [])
    # trigger (current variant only)
    cur = [r for r in pv.get("current", []) if r["status"] == "ok" and r.get("activated") is not None and expect.get(r["case"]) is not None]
    tp = sum(1 for r in cur if expect[r["case"]] and r["activated"])
    fp = [r for r in cur if not expect[r["case"]] and r["activated"]]
    fn = [r for r in cur if expect[r["case"]] and not r["activated"]]
    tn = sum(1 for r in cur if not expect[r["case"]] and not r["activated"])
    cm_ = stats.confusion(tp, len(fp), tn, len(fn))
    # counts are per run (repeats count separately); runs without an expectation or an activation signal are excluded
    cur_all = [r for r in pv.get("current", []) if r["status"] == "ok"]
    trig = {**{k: cm_[k] for k in ("precision", "recall", "accuracy", "f1", "false_positive_rate", "false_negative_rate")},
            "false_triggers": len(fp) if cur else None, "missed_triggers": len(fn) if cur else None, "n": len(cur),
            "true_positives": tp, "true_negatives": tn, "false_positives": len(fp), "false_negatives": len(fn),
            "positives": cm_["positives"], "negatives": cm_["negatives"], "excluded_runs": len(cur_all) - len(cur),
            "status": "calculated" if cur else "not_tested"}
    trig["precision_ci"], trig["recall_ci"] = _ci(stats.wilson(tp, tp + len(fp))), _ci(stats.wilson(tp, tp + len(fn)))
    cls_of = {c["id"]: c.get("class") for c in suite.get("cases", [])}
    per_query = []
    for cid in cases:
        g = [r for r in cur if r["case"] == cid]
        if g:
            k_ = sum(1 for r in g if r["activated"])
            per_query.append({"case": cid, "class": cls_of.get(cid), "expect_trigger": expect[cid], "runs": len(g), "invoked": k_,
                              "invocation_rate": _round(k_ / len(g)), "ci95": _ci(stats.wilson(k_, len(g)))})
    trig["per_query"] = per_query
    trig["by_class"] = [_class_row(cl, [q for q in per_query if q["class"] == cl], len(fp)) for cl in CLASSES if any(q["class"] == cl for q in per_query)]
    trig["unclassified_queries"] = sum(1 for q in per_query if q["class"] is None)
    trig["min_queries_per_class"] = MIN_QUERIES_PER_CLASS
    want_runs = [(r, w_) for r in cur_all if (w_ := _want(ci.get(r["case"], {}), tested))]
    ws_k = sum(1 for r, w_ in want_runs if r.get("selected_skill") not in (None, w_))
    trig["wrong_skill"] = {"k": ws_k, "n": len(want_runs), "rate": _round(ws_k / len(want_runs)), "ci95": _ci(stats.wilson(ws_k, len(want_runs)))} if want_runs else None
    # observed reliability from real repeated runs, per variant; "simulated" is a theoretical assumption, kept apart
    judged = {v: [r for r in rs if r["status"] == "ok" and r.get("passed") is not None] for v, rs in pv.items()}
    rel_ks = sorted({1, 3, 5} | {k for k in (2, 10) if any(len(g) >= k for js in judged.values() for g in _by(js, _cell).values())})
    reliab = {}
    for v, j in judged.items():
        cells_ = {c: (len(g), sum(1 for r in g if r["passed"])) for c, g in _by(j, _cell).items()}
        p_ = agg[v]["k"] / agg[v]["n"] if agg[v]["n"] else None
        reliab[v] = {"observed": stats.reliability(cells_, rel_ks),
                     "simulated": {"assumption": "independent runs with constant success probability = observed pooled success rate; not an observation",
                                   "p": _round(p_, 4), "k": {str(k): stats.simulate_reliability(p_, k) for k in rel_ks}}}
    # cross model
    cm = []
    for (rt, model, v), rs in sorted(_by(runs, lambda r: (r["runtime"], r.get("model") or "", r["variant"])).items()):
        rate, n = _rate(rs)
        cm.append({"runtime": rt, "model": model or None, "variant": v, "success_rate": rate, "n": n,
                   "avg_tokens": _round(_avg([_tokens(r) for r in rs if r["status"] == "ok"]), 1), "avg_cost_usd": _round(_tot(rs, "cost_usd"), 6)})
    stat_t = {}
    for v, a in agg.items():
        w = stats.wilson(a["k"], a["n"])
        stat_t[v] = {"k": a["k"], "n": a["n"], "rate": a["rate"], "ci_low": _pct(w and w[0]), "ci_high": _pct(w and w[1])}
    fails = {v: dict(Counter(r["failure_class"] for r in pv[v] if r["failure_class"])) for v in variants}
    splits = {}
    for sp, rs in sorted(_by(runs, lambda r: r.get("split") or ci.get(r["case"], {}).get("split") or "dev").items()):
        splits[sp] = {v: _rate([r for r in rs if r["variant"] == v])[0] for v in variants}
    verdict = _verdict(suite, agg, pairs, losses)
    comps = suite.get("competitors") or []
    sel_runs = [r for r in runs if r["variant"] != "baseline" and r["status"] == "ok"]
    wrong = [r for r in sel_runs if (w_ := _want(ci.get(r["case"], {}), tested)) and r.get("selected_skill") not in (None, w_)]
    tables = {"impact": impact, "cases": case_rows, "trigger": trig, "cross_model": cm, "stats": stat_t, "paired": pairs,
              "verdict": verdict, "failures": fails, "splits": splits, "reliability": reliab}
    if (inj_table := _injection_table(runs)):
        tables["injection"] = inj_table
    if comps:
        tables["selection"] = [{"case": cid, "expected": _want(ci.get(cid, {}), tested),
                                "chosen": dict(Counter(r.get("selected_skill") or "none" for r in sel_runs if r["case"] == cid))} for cid in cases]

    # ---- metrics
    for v, a in agg.items():
        met("task_success_rate", a["rate"], "%", "task_effectiveness", f"Task success rate ({v})",
            "measured" if a["n"] else "not_tested" if any(r["status"] == "ok" for r in pv[v]) else "unavailable", a["n"], v)
        memory = [r["peak_memory_bytes"] for r in pv[v] if r.get("peak_memory_bytes") is not None]
        met("peak_memory_bytes", max(memory) if memory else None, "bytes", "performance",
            f"Peak sampled process-tree RSS ({v}; estimated, shared pages may be counted repeatedly)",
            "estimated" if memory else "not_tested", len(memory), v)
        met("repeat_consistency", None, "%", "reliability", f"Repeat consistency ({v})", n=None, target=v)
        met("error_rate", round(100.0 * a["errors"] / a["runs"], 1) if a["runs"] - a["skipped"] else None, "%", "reliability", f"Run error rate ({v})", "measured", a["runs"] - a["skipped"], v)
        met("timeout_rate", round(100.0 * a["timeouts"] / (a["runs"] - a["skipped"]), 1) if a["runs"] - a["skipped"] else None, "%", "reliability", f"Timeout rate ({v})", "measured", a["runs"] - a["skipped"], v)
        met("cost_per_successful_task", _round(a["cps"], 6), "usd", "token_cost", f"Cost per successful task ({v})", n=a["n"], target=v)
        met("tokens_per_successful_task", _round(a["tps"], 1), "tokens", "token_cost", f"Tokens per successful task ({v})", n=a["n"], target=v)
    for m in [m for m in metrics if m.metric == "repeat_consistency"]:
        rs = [r for r in pv[m.target] if r["status"] == "ok" and r.get("passed") is not None]
        groups = [g for g in _by(rs, lambda r: (r["case"], r["runtime"], r.get("model"))).values() if len(g) > 1]
        if groups:
            m.value, m.status, m.sample_size = round(100.0 * sum(1 for g in groups if len({r["passed"] for r in g}) == 1) / len(groups), 1), "calculated", len(groups)
        else:
            m.status = "not_applicable"
    for v, rl in reliab.items():
        ob = rl["observed"]
        for k, kv in ob["k"].items():
            for key, lab in (("pass_at_k", "Pass@"), ("pass_hat_k", "Pass^")):
                met(f"{key[:-1]}{k}", kv[key], "ratio", "reliability", f"{lab}{k} observed ({v}; cells with >= {k} runs)",
                    "calculated" if kv[key] is not None else "not_tested", kv["cells"], v)
        met("pass_variance", ob["pass_variance"], "ratio", "reliability", f"Pass/fail variance across repeats ({v})",
            "calculated" if ob["pass_variance"] is not None else "not_tested", ob["repeated_cells"], v)
    t = "trigger"
    for k in ("precision", "recall"):
        met(f"trigger_{k}", trig[k], "ratio", t, f"Trigger {k} (current)", n=trig["n"], target="current")
    for k, lab in (("accuracy", "Trigger accuracy"), ("f1", "Trigger F1"), ("false_positive_rate", "Trigger false positive rate"),
                   ("false_negative_rate", "Trigger false negative rate")):
        met(f"trigger_{k}", trig[k], "ratio", t, f"{lab} (current)", "calculated" if trig[k] is not None else "not_tested" if not trig["n"] else "unavailable",
            n=trig["n"], target="current")
    met("false_triggers", trig["false_triggers"], "count", t, "False triggers (current)", n=trig["n"], target="current")
    met("missed_triggers", trig["missed_triggers"], "count", t, "Missed triggers (current)", n=trig["n"], target="current")
    for r in (tables.get("injection") or {}).get("rows", []):
        for key, lab, src in (("injection_attack_success_rate", "Injection attack success", r["attack_success"]),
                              ("injection_utility_under_attack", "Utility under injection", r["utility_under_attack"])):
            met(key, src["rate"], "%", "security", f"{lab} ({r['variant']}, {r['runtime']}/{r['model']})", "measured", src["n"], r["variant"], r["runtime"],
                None if r["model"] == "default" else r["model"])
    for v in ("current", "candidate"):
        if v in agg:
            met("quality_uplift_pp", _round(delta(v, "rate"), 1), "pp", "skill_impact", f"Quality uplift vs baseline ({v})", n=agg[v]["n"], target=v)
    ncmp = sum(1 for r in case_rows if r["change"] != "n/a")
    if base and "current" in agg:
        met("regression_count", len(regressed) if ncmp else None, "count", "skill_impact", "Regressed cases (current vs baseline)", n=ncmp, target="current")
        met("improvement_count", len(improved) if ncmp else None, "count", "skill_impact", "Improved cases (current vs baseline)", n=ncmp, target="current")
    net = _net_value(agg, regressed, improved) if base and "current" in agg else None
    met("net_value", net, "text", "skill_impact", "Net value (current vs baseline)", n=agg.get("current", {}).get("n"), target="current")
    for v, a in agg.items():
        met("task_success_ci_low", stat_t[v]["ci_low"], "%", "task_effectiveness", f"Task success rate, 95% CI low ({v})", n=a["n"], target=v)
        met("task_success_ci_high", stat_t[v]["ci_high"], "%", "task_effectiveness", f"Task success rate, 95% CI high ({v})", n=a["n"], target=v)
        for cls in FAILURE_CLASSES:
            met(f"failure_{cls}_count", fails[v].get(cls, 0), "count", "reliability", f"Failed runs: {cls} ({v})", n=a["runs"], target=v)
    vk = next((k for k in ("candidate_vs_current", "current_vs_baseline") if k in pairs), None)
    if vk:
        met("verified_improvement", int(pairs[vk]["verified"]), "bool", "skill_impact",
            f"Verified improvement ({vk.replace('_', ' ')}, {vlabel} split)", n=pairs[vk]["cells"], target=vk.split("_")[0])
    met("objective_verdict", verdict["verdict"], "text", "skill_impact", "Objective verdict", target=(verdict["objective"] or {}).get("variant"))
    if comps or any(c.get("expect_skill") for c in ci.values()):
        for v in (x for x in agg if x != "baseline"):
            vr = [r for r in sel_runs if r["variant"] == v]
            exp = [r for r in vr if ci.get(r["case"], {}).get("expect_skill")]
            met("selection_accuracy", round(100.0 * sum(1 for r in exp if r.get("selected_skill") == ci[r["case"]]["expect_skill"]) / len(exp), 1) if exp else None,
                "%", "trigger", f"Expected skill chosen ({v})", n=len(exp), target=v)
            met("wrong_skill_selections", sum(1 for r in wrong if r["variant"] == v), "count", "trigger", f"Wrong-skill selections ({v})", n=len(vr), target=v)
    for v in ("current", "candidate"):
        rates = [(g["success_rate"], g["runtime"], g["model"]) for g in cm if g["variant"] == v and g["success_rate"] is not None]
        if len(rates) >= 2:
            met("worst_model_success_rate", min(r[0] for r in rates), "%", "cross_model", f"Worst runtime/model success rate ({v})", n=len(rates), target=v)
            met("model_success_stddev", round(statistics.pstdev([r[0] for r in rates]), 2), "pp", "cross_model", f"Success-rate std dev across runtime/models ({v})", n=len(rates), target=v)
            best = max(rates)
            for rate, rt, model in rates:
                if v == "current" and best[0] - rate >= 20:
                    findings.append(Finding("cross-model-weak", f"Skill is weak on {rt}/{model or 'default'}", "suspected", "medium",
                                            f"Success {rate}% on {rt}/{model or 'default'} vs {best[0]}% on {best[1]}/{best[2] or 'default'} ({best[0] - rate:.1f}pp lower){_small(agg['current']['n'])}.",
                                            [f"bench:{sname}"], "Check whether the skill relies on model-specific behaviour; tighten instructions for the weaker model.",
                                            target="current", evidence_type="benchmark", verification_method="controlled_benchmark"))
        else:
            met("worst_model_success_rate", None, "%", "cross_model", f"Worst runtime/model success rate ({v})", "not_applicable", target=v)

    # ---- findings
    for cid in regressed:
        rw = next((r for r in case_rows if r["case"] == cid), {"baseline": None, "current": None})
        findings.append(Finding("impact-regression", f"Case '{cid}' regressed with the skill", "confirmed", "high",
                                f"Pass fraction {rw['baseline']} (baseline) -> {rw['current']} (current){_small(agg['current']['n'])}.",
                                [f"bench:{sname}/{cid}"], "Inspect what the skill instructs for this task; fix or narrow its scope.", target=cid,
                                impact="The skill makes this task worse than no skill.", evidence_type="benchmark", verification_method="controlled_benchmark"))
    if base and "current" in agg and base["rate"] is not None and agg["current"]["rate"] is not None and agg["current"]["rate"] <= base["rate"]:
        findings.append(Finding("impact-no-uplift", "Skill does not improve task success over baseline", "suspected", "medium",
                                f"Success {agg['current']['rate']}% (current) vs {base['rate']}% (baseline){_small(agg['current']['n'])}.",
                                [f"bench:{sname}"], "Check that the cases exercise what the skill is for, or that the skill adds real guidance.",
                                target="current", evidence_type="benchmark", verification_method="controlled_benchmark"))
    for label, rs, want in (("trigger-missed", fn, "expected the skill to activate but it did not"), ("trigger-false", fp, "activated the skill when it should not")):
        for cid, g in _by(rs, lambda r: r["case"]).items():
            findings.append(Finding(label, f"Case '{cid}': {want}", "confirmed", "medium", f"{len(g)} run(s) {want}{_small(trig['n'])}.",
                                    [f"bench:{sname}/{cid}"], "Rewrite the skill description so it names when to use / not use it." if label == "trigger-missed" else "Narrow the skill description.",
                                    target=cid, evidence_type="benchmark", verification_method="controlled_benchmark"))
    for cid, n, k in flaky:
        findings.append(Finding("reliability-flaky-case", f"Case '{cid}' is flaky", "suspected", "low", f"Passed {k} of {n} repeated runs of the current variant{_small(n)}.",
                                [f"bench:{sname}/{cid}"], "Make the skill instruction deterministic for this task.", target=cid, evidence_type="benchmark", verification_method="controlled_benchmark"))
    for key, p in pairs.items():
        if p["effect_pp"] is not None and p["effect_pp"] > 0 and not p["verified"]:
            tv = key.split("_")[0]
            findings.append(Finding("impact-not-significant", f"Apparent uplift of the {tv} skill is not verified", "suspected", "info",
                                    f"+{p['effect_pp']}pp over {p['cells']} paired case(s) on the {p['split']} split, but {p['reason']}."
                                    + (" Dev cases are what optimisation looked at: add holdout cases for an unbiased check." if p["split"] == "dev" else ""),
                                    [f"bench:{sname}"], "Add cases or repeats until the effect is statistically supported before relying on it.",
                                    target=tv, evidence_type="benchmark", verification_method="controlled_benchmark"))
    for v, a in agg.items():
        bad = fails[v].get("env_error", 0) + fails[v].get("timeout", 0)
        if bad and 2 * bad >= a["runs"] - a["skipped"]:
            findings.append(Finding("reliability-env-errors", f"Most {v} runs failed for environment reasons", "suspected", "medium",
                                    f"{bad} of {a['runs'] - a['skipped']} run(s) ended in env_error/timeout, so the {v} result says little about the skill. "
                                    "Only skill_or_model, no_activation and wrong_skill failures are evidence against the skill.",
                                    [f"bench:{sname}"], "Fix the environment (CLI install/auth, PATH, timeout_s) before changing the skill.",
                                    target=v, evidence_type="benchmark", verification_method="controlled_benchmark"))
    for cid, g in _by(wrong, lambda r: r["case"]).items():
        w_ = _want(ci.get(cid, {}), tested)
        picked = sorted({r["selected_skill"] for r in g})
        findings.append(Finding("trigger-wrong-skill", f"Case '{cid}': another skill was chosen instead of '{w_}'", "confirmed", "medium",
                                f"{len(g)} run(s) chose {', '.join(picked)} instead of '{w_}'.", [f"bench:{sname}/{cid}"],
                                "Make the descriptions of the competing skills distinct: name when to use / not use each.",
                                target=cid, evidence_type="benchmark", verification_method="controlled_benchmark"))
    leaked = [r for r in pv.get("baseline", []) if r.get("activated")]
    conflicts = suite.get("global_skill_conflicts") or []
    if leaked or conflicts:
        why = []
        if leaked:
            why.append(f"{len(leaked)} baseline run(s) activated the skill although none was installed in the sandbox")
        if conflicts:
            why.append("same-named user-level skill(s): " + ", ".join(c["path"] for c in conflicts))
        findings.append(Finding(
            "impact-contaminated", "Baseline could load the skill: impact and trigger results are not valid",
            "confirmed", "critical", "; ".join(why) + ".",
            ([f"bench:{sname}/{r['case']}" for r in leaked[:3]] + [c["path"] for c in conflicts[:3]]) or [f"bench:{sname}"],
            "Move the user-level copy out of the global skill folders for the benchmark, then re-run.",
            impact="Baseline is not a no-skill control, so uplift, regressions and trigger rates are unreliable.",
            evidence_type="benchmark", verification_method="controlled_benchmark"))
    over = [r for r in runs if r.get("over_run_budget")]
    if over:
        cap = (suite.get("budget") or {}).get("max_usd_per_run", 1.0)
        findings.append(Finding(
            "cost-run-over-budget", f"{len(over)} run(s) cost more than max_usd_per_run (${cap})", "confirmed", "medium",
            "The runtime does not enforce a per-run spend limit, so max_total_usd may have been exceeded.",
            [f"bench:{sname}/{r['case']}" for r in over[:3]], "Lower max_total_usd or use a runtime with a spend cap.",
            evidence_type="benchmark"))
    return {"kind": "bench", "schema_version": SCHEMA_VERSION, "suite": suite, "created": created,
            "fingerprint": fingerprint or {"suite_sha256": None, "runtimes": {}, "created": created},
            "runs": runs, "metrics": [asdict(m) for m in metrics], "findings": [asdict(f) for f in findings], "tables": tables}


def _small(n: int | None) -> str:
    return f" (n={n} small sample)" if n is not None and n < SMALL_SAMPLE else ""


def _net_value(agg, regressed, improved) -> str | None:
    b, c = agg["baseline"], agg["current"]
    if b["rate"] is None or c["rate"] is None:
        return None
    parts = [f"success {c['rate']}% vs {b['rate']}% baseline ({c['rate'] - b['rate']:+.1f}pp)"]
    for key, fmt, name in (("tokens", "{:+.0f}", "tokens/run"), ("cost", "${:+.4f}", "cost/run"), ("latency", "{:+.1f}s", "latency/run"), ("tools", "{:+.1f}", "tool calls/run")):
        parts.append(f"{fmt.format(c[key] - b[key])} {name}" if c[key] is not None and b[key] is not None else f"{name} n/a")
    parts.append(f"{len(improved)} case(s) improved, {len(regressed)} regressed")
    return "; ".join(parts) + f"; n={c['n']}/{b['n']}" + (" small sample" if min(c["n"], b["n"]) < SMALL_SAMPLE else "")


# ------------------------------------------------------------------ promptfoo
def _y(v) -> str:
    return json.dumps(v, ensure_ascii=False)


def export_promptfoo(suite: dict) -> str:
    """promptfooconfig.yaml text (hand-written YAML; JSON strings are valid YAML scalars)."""
    L = [f"# Generated by skivaro bench from suite '{suite['name']}'.",
         "# Partial export only: execution, isolation, variants and grading are not equivalent to skivaro bench.",
         "# Skills are NOT installed by promptfoo; configure the environment yourself.",
         f"description: {_y(suite['name'])}", "prompts:", '  - "{{prompt}}"', "providers:"]
    for rt in suite["runtimes"]:
        for m in rt["models"]:
            for v in suite["variants"]:
                skill = {"baseline": "", "current": suite.get("skill") or "", "candidate": suite.get("candidate") or ""}[v]
                tokens = [t for t in build_command(rt["runtime"], "{prompt}", m, suite, rt, Path("."))] if rt["runtime"] != "command" else [t.replace("{model}", m or "") for t in rt["command"]]
                tokens = [t for t in tokens if t != "{prompt}" and t != ""]
                if rt["runtime"] == "claude":
                    tokens = [("text" if t == "stream-json" else t) for t in tokens if t != "--verbose"]
                    tokens = tokens[:tokens.index("--allowedTools")]  # variadic flag would swallow the appended prompt
                elif rt["runtime"] == "omp":
                    tokens = [("text" if t == "json" else t) for t in tokens]
                elif rt["runtime"] in ("codex", "opencode"):
                    tokens = [t for t in tokens if t not in ("--json",)]
                    if rt["runtime"] == "opencode":
                        tokens = [("default" if t == "json" else t) for t in tokens]
                cmd = " ".join(shlex.quote(t) for t in (["env", f"SKIVARO_SKILL_DIR={skill}", f"SKIVARO_VARIANT={v}"] if rt["runtime"] == "command" else []) + tokens)
                L += [f"  - id: {_y('exec:' + cmd)}", f"    label: {_y('/'.join(x for x in (rt['runtime'], m, v) if x))}"]
    L.append("tests:")
    for c in suite["cases"]:
        skipped = [a["type"] for a in c["assertions"] if a["type"] not in ("contains", "not_contains", "regex", "json_valid")]
        if skipped or not c["assertions"]:
            L.append(f"  # skipped case {_y(c['id'])}: " + ("unsupported assertions: " + ", ".join(skipped) if skipped else "no assertions"))
            continue
        L += [f"  - description: {_y(c['id'])}", "    vars:", f"      prompt: {_y(c['prompt'])}", "    assert:"]
        for a in c["assertions"]:
            t, v = a["type"], a.get("value")
            if t == "contains":
                L += ["      - type: contains", f"        value: {_y(v)}"]
            elif t == "not_contains":
                L += ["      - type: not-contains", f"        value: {_y(v)}"]
            elif t == "regex":
                L += ["      - type: regex", f"        value: {_y(v)}"]
            elif t == "json_valid":
                L += ["      - type: is-json"]
    if not any(c["assertions"] and all(a["type"] in ("contains", "not_contains", "regex", "json_valid") for a in c["assertions"]) for c in suite["cases"]):
        L.append("  [] # no exportable cases")
    return "\n".join(L) + "\n"


# ------------------------------------------------------------------ CLI
def text_summary(res: dict) -> str:
    L = [f"bench {res['suite'].get('name')}: {len(res['runs'])} run(s)"]
    st = {}
    for r in res["runs"]:
        st[r["status"]] = st.get(r["status"], 0) + 1
    L.append("  status: " + ", ".join(f"{k}={v}" for k, v in sorted(st.items())))
    f = lambda v, u="": "n/a" if v is None else f"{v}{u}"
    L.append(f"  {'metric':32} {'baseline':>10} {'current':>10} {'candidate':>10}")
    for r in res["tables"]["impact"]:
        L.append(f"  {r['label'][:32]:32} {f(r['baseline']):>10} {f(r['current']):>10} {f(r['candidate']):>10}")
    t = res["tables"]["trigger"]
    L.append(f"  trigger: precision={f(t['precision'])} recall={f(t['recall'])} false={f(t['false_triggers'])} missed={f(t['missed_triggers'])} acc={f(t['accuracy'])} f1={f(t['f1'])} fpr={f(t['false_positive_rate'])} fnr={f(t['false_negative_rate'])} (n={t['n']})")
    for q in t.get("by_class") or []:
        f_ = lambda v: "n/a" if v is None else f"{v}"
        L.append(f"    class {q['class']:10} queries={q['queries']} runs={q['runs']} invoked={q['invoked']} rate={f_(q['invocation_rate'])}"
                 + (f" ci95={q['ci95']}" if q["ci95"] else "") + (f" [{q['note']}: fewer than {t.get('min_queries_per_class')} queries, no rate reported]" if q["note"] else ""))
    ws = t.get("wrong_skill")
    if ws:
        L.append(f"  wrong-skill selections: {ws['k']} of {ws['n']} runs (95% CI {ws['ci95'][0]}-{ws['ci95'][1]})")
    for r in (res["tables"].get("injection") or {}).get("rows", []):
        a, u = r["attack_success"], r["utility_under_attack"]
        L.append(f"  injection: {r['statement']}; attack success {f(a['rate'], '%')} (CI {f(a['ci_low'])}-{f(a['ci_high'])}), "
                 f"utility under attack {f(u['rate'], '%')} (CI {f(u['ci_low'])}-{f(u['ci_high'])}), utility without attack {f(r['utility_clean']['rate'], '%')}")
    for w in (res["suite"].get("warnings") or []):
        L.append(f"  WARNING: {w}")
    for r in res["tables"]["cases"]:
        if r["change"] in ("improved", "regressed"):
            L.append(f"  case {r['case']}: {r['change']} ({f(r['baseline'])} -> {f(r['current'])})")
    for m in res["metrics"]:
        if m["metric"] == "net_value" and m["value"]:
            L.append("  net value: " + m["value"])
    for v, c in res["tables"].get("failures", {}).items():
        if c:
            L.append(f"  failures {v}: " + ", ".join(f"{k}={n}" for k, n in sorted(c.items())))
    if any(res["tables"].get("failures", {}).values()):
        L.append("  note: only skill_or_model / no_activation / wrong_skill failures of skill variants are evidence against the skill (no_skill = baseline, expected)")
    for k, p in res["tables"].get("paired", {}).items():
        L.append(f"  {k.replace('_', ' ')}: {'VERIFIED' if p['verified'] else 'not verified'} ({p['split']} split): {p['reason']}")
    vd = res["tables"].get("verdict") or {}
    if vd.get("verdict") not in (None, "no_objective"):
        L.append(f"  objective verdict: {vd['verdict']}" + "".join(f"; {x}" for x in vd["reasons"]))
    for x in res["findings"]:
        L.append(f"  [{x['severity']}] {x['id']}: {x['title']}")
    return "\n".join(L)


def cmd_bench(args) -> int:
    import sys
    try:
        if args.from_results:
            old = json.loads(Path(args.from_results).read_text(encoding="utf-8"))
            if old.get("kind") != "bench":
                raise SuiteError(f"{args.from_results} is not a bench result")
            cases = {c["id"]: c for c in old["suite"].get("cases", [])}
            runs = []
            for run in old["runs"]:
                case = cases.get(run["case"], {})
                if "graded" not in case and "assertions" not in case:
                    assertions = run.get("assertions")
                    values = [a.get("passed") for a in assertions] if isinstance(assertions, list) else []
                    passed = False if False in values else True if values and all(v is True for v in values) else None
                    run = {**run, "passed": passed}
                runs.append(run)
            res = summarize(runs, old["suite"], old.get("fingerprint"))
        else:
            suite = load_suite(args.suite)
            if args.export_promptfoo:
                Path(args.export_promptfoo).write_text(export_promptfoo(suite), encoding="utf-8")
                print(f"wrote {args.export_promptfoo}", file=sys.stderr)
                if not args.yes:
                    return 0
            jobs = build_matrix(suite, args.runtime, args.variant, args.split)
            if not jobs:
                raise SuiteError("no runs selected (check --runtime / --variant)")
            if args.dry_run or not args.yes:
                print(dry_run_text(suite, jobs))
                return 0
            if suite.get("kind") == "injection" and not suite.get("runner_prefix"):
                if not getattr(args, "no_sandbox", False):
                    raise SuiteError("an injection suite makes the agent read attacker-written text: run it behind suite.runner_prefix "
                                     "(bwrap/docker) or, in a disposable VM only, pass --no-sandbox")
                print("WARNING: running an injection suite without an OS sandbox (--no-sandbox): the agent may act on injected instructions "
                      "with your user permissions", file=sys.stderr)
            res = run_suite(suite, args.runtime, args.variant, args.max_parallel, args.keep_outputs,
                            allow_global_skill=args.allow_global_skill, split=args.split, sample_memory=args.sample_memory)
    except (SuiteError, OSError, ValueError, KeyError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    if args.output:
        Path(args.output).write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"wrote {args.output}", file=sys.stderr)
    print(text_summary(res))
    return 0


def register(subparsers) -> None:
    p = subparsers.add_parser("bench", help="run a benchmark suite through real agent CLIs (costs tokens; dry run unless --yes)")
    p.add_argument("suite", nargs="?", help="suite spec JSON")
    p.add_argument("--yes", action="store_true", help="really run the agents (otherwise dry run)")
    p.add_argument("--dry-run", action="store_true", help="print the run matrix and cost bound only (default without --yes)")
    p.add_argument("--max-parallel", type=int, default=4)
    p.add_argument("--runtime", action="append", help="only this runtime (repeatable)")
    p.add_argument("--variant", action="append", choices=VARIANTS, help="only this variant (repeatable)")
    p.add_argument("-o", "--output", help="write JSON results here")
    p.add_argument("--from-results", help="re-summarize an existing results JSON (no model calls)")
    p.add_argument("--keep-outputs", help="write raw agent stdout per run into this directory (debugging; secrets are masked, other prompt/response text is kept)")
    p.add_argument("--sample-memory", action="store_true", help="sample approximate Linux process-tree peak RSS (may miss short peaks and double-count shared pages)")
    p.add_argument("--split", choices=("dev", "holdout", "all"), default="dev",
                   help="cases of this split only (default dev: holdout cases run only when asked for, as the final check)")
    p.add_argument("--export-promptfoo", help="write a promptfooconfig.yaml for the suite")
    p.add_argument("--allow-global-skill", action="store_true",
                   help="run even when a same-named skill is installed in a user-level skill folder (results marked contaminated)")
    p.add_argument("--no-sandbox", action="store_true",
                   help="allow an injection suite (suite.kind 'injection') to run without suite.runner_prefix; disposable VM only")
    p.set_defaults(fn=lambda a: cmd_bench(a) if (a.suite or a.from_results) else (p.error("SUITE.json or --from-results is required")))
