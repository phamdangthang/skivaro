"""`skivaro bench-gen`: starter benchmark suite mined from the user's own past sessions.

Activation and non-activation are historical observations, not reviewed trigger expectations. Prompts are read
straight from the logs (never kept in Session objects or reports), secret-masked, truncated, and dropped when they
still look sensitive. Selection and the dev/holdout split are deterministic (hash of session id).
The file contains the user's own prompts.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

from agent_eval import redact
from agent_eval.benchmark import bench
from agent_eval.audit import static_audit
from agent_eval.trace.adapters import builtin_adapters
from agent_eval.schema import Session

PROMPT_MAX = 2000
DEV_PERCENT = 70
_SENSITIVE_RE = re.compile(r"(?i)password|passwd|BEGIN |[0-9a-f]{32,}")
_BLOB_RE = re.compile(r"[A-Za-z0-9+/=_-]{40,}")
DOC = ("Starter suite generated from past sessions. _observed_trigger is a historical observation, not ground truth: "
       "review each prompt and explicitly set expect_trigger true or false before measuring trigger accuracy. "
       "The assertions are empty: add them before measuring task success. "
       "Set each case's `class` (explicit, implicit, contextual for positives; negative or near_miss for negatives): at least 40% of "
       "negatives should be near_miss (share vocabulary with the skill but need something else). Trigger queries run 3x each (repeat). "
       "The deterministic ~70/30 dev/holdout split supports tuning on dev and checking on holdout. "
       "This file contains your own prompts: review and edit it before sharing.")


def _h(*parts: str) -> str:
    return hashlib.sha1("\0".join(parts).encode()).hexdigest()


def _is_blob(tok: str) -> bool:
    """Base64/token-like run: mixed letters and digits, mostly not a path (paths are full of '/', '-', '_')."""
    return any(c.isdigit() for c in tok) and any(c.isalpha() for c in tok) and sum(c in "/-_" for c in tok) < len(tok) / 10


def clean_prompt(text: str | None) -> str | None:
    """Masked, truncated prompt; None when empty or still sensitive-looking."""
    if not text or not text.strip():
        return None
    masked = redact.mask_secrets(text.strip())[:PROMPT_MAX]
    return None if _SENSITIVE_RE.search(masked) or any(map(_is_blob, _BLOB_RE.findall(masked))) else masked


def _activated(s: Session, skill: str) -> bool:
    return any(r.intent == "activation" and r.outcome != "failed" and (r.skill == skill or r.skill.endswith(":" + skill))
               for r in s.skill_reads)


def build_suite(skill: str, runtime: str | None = None, since: float | None = None, cwd: str | None = None,
                max_cases: int = 20, negatives: int = 10, skill_dir: str | None = None,
                adapters: dict | None = None) -> tuple[dict, dict]:
    """(suite, stats). ``stats``: counts of candidate sessions and skipped ones."""
    adapters = adapters or builtin_adapters()
    pos: list[tuple[str, str, str]] = []  # (hash, runtime, prompt)
    neg: list[tuple[str, str, str]] = []
    stats = {"sessions": 0, "positive_sessions": 0, "negative_sessions": 0, "skipped_sensitive_or_empty": 0}
    seen: set[str] = set()
    for name, ad in adapters.items():
        if runtime and runtime != name:
            continue
        if not ad.detect():
            continue
        for f in ad.discover():
            if since is not None and f.stat().st_mtime < since:
                continue
            s = ad.parse(f)
            if s.is_subagent or (cwd and not (s.cwd and cwd in s.cwd)):
                continue
            stats["sessions"] += 1
            activated = _activated(s, skill)
            stats["positive_sessions" if activated else "negative_sessions"] += 1
            prompt = clean_prompt(ad.first_user_prompt(f))
            if prompt is None or prompt in seen:
                stats["skipped_sensitive_or_empty"] += prompt is None
                continue
            seen.add(prompt)
            (pos if activated else neg).append((_h(name, s.id, skill), name, prompt))
    chosen = [("trigger", p) for p in sorted(pos)[:max_cases]] + [("neg", p) for p in sorted(neg)[:negatives]]
    cases = []
    for kind, (h, _rt, prompt) in chosen:
        cases.append({"id": f"{kind[:3]}-{h[:8]}", "prompt": prompt, "expect_trigger": None,
                      "_observed_trigger": kind == "trigger",
                      "split": "dev" if int(h[8:12], 16) % 100 < DEV_PERCENT else "holdout", "assertions": []})
    runtimes = [runtime] if runtime else sorted({rt for _, rt, _ in pos} or {rt for _, rt, _ in neg})[:1] or ["omp"]
    suite = {"_doc": DOC, "name": f"{skill}-starter", "runtimes": [{"runtime": r, "models": [None]} for r in runtimes],
             "repeat": bench.TRIGGER_MIN_REPEAT, "cases": cases}
    if skill_dir:
        suite["skill"] = skill_dir
    return suite, stats


def design_warnings(n_pos: int, n_neg: int) -> list[str]:
    """Warnings about the generated trigger set (classes are unlabelled, so near_miss is always 0 here)."""
    out = []
    if not n_neg:
        out.append("no negative cases: false triggers cannot be measured. Add negatives (--negatives) or write them by hand")
    out.append(f"label every case with `class` before measuring: at least {int(bench.NEAR_MISS_SHARE * 100)}% of negatives should be near_miss "
               "(same domain or vocabulary as the skill, but another tool is right); unrelated negatives are too easy, and a positive that any "
               "one-step prompt would satisfy may never trigger a skill. Per-class rates are withheld below "
               f"{bench.MIN_QUERIES_PER_CLASS} queries per class")
    return out


def find_skill_dir(skill: str, cwd: Path) -> Path | None:
    for ad in builtin_adapters().values():
        for root in ad.skill_roots(cwd):
            for d in static_audit.find_skills(root):
                if d.name == skill:
                    return d.resolve()
    return None


def cmd_bench_gen(args) -> int:
    from agent_eval.cli import _since

    skill_dir = Path(args.skill_dir).expanduser().resolve() if args.skill_dir else find_skill_dir(args.skill, Path.cwd())
    if skill_dir is not None and not (skill_dir / "SKILL.md").is_file():
        print(f"error: {skill_dir} has no SKILL.md", file=sys.stderr)
        return 2
    suite, st = build_suite(args.skill, args.runtime, _since(args.since), args.cwd, args.max_cases, args.negatives,
                            str(skill_dir) if skill_dir else None)
    n_pos = sum(1 for c in suite["cases"] if c["_observed_trigger"])
    if not n_pos:
        print(f"error: skill '{args.skill}' did not activate in {st['sessions']} session(s) with a usable prompt; "
              "nothing to build positive cases from (widen --since, check --cwd/--runtime)", file=sys.stderr)
        return 2
    if skill_dir is None:
        print("warning: skill directory not found; the suite has no 'skill' (baseline-only). Pass --skill-dir.",
              file=sys.stderr)
    Path(args.output).write_text(json.dumps(suite, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {args.output}: {n_pos} observed activations + {len(suite['cases']) - n_pos} observed non-activations from "
          f"{st['sessions']} session(s); {st['skipped_sensitive_or_empty']} skipped (empty or sensitive-looking prompt)",
          file=sys.stderr)
    for w in design_warnings(n_pos, len(suite["cases"]) - n_pos):
        print(f"warning: {w}", file=sys.stderr)
    print("WARNING: the file contains your own (secret-masked) prompts. Review it and do not share it unreviewed. "
          "Assertions are empty: add them before measuring task success.", file=sys.stderr)
    return 0


def register(subparsers) -> None:
    p = subparsers.add_parser("bench-gen", help="build a starter bench suite from your real past sessions")
    p.add_argument("--skill", required=True, help="skill name to build trigger cases for")
    p.add_argument("--runtime", choices=sorted(builtin_adapters()), help="only sessions of this runtime")
    p.add_argument("--since", default="30d", help="e.g. 30d, 12h or 2026-01-31 (by file mtime)")
    p.add_argument("--cwd", help="keep sessions whose cwd contains this text")
    p.add_argument("--max-cases", type=int, default=20, help="max positive cases")
    p.add_argument("--negatives", type=int, default=10, help="max negative cases")
    p.add_argument("--skill-dir", help="path of the skill folder (default: found in the runtimes' skill folders)")
    p.add_argument("-o", "--output", required=True, help="suite JSON to write")
    p.set_defaults(fn=cmd_bench_gen)
