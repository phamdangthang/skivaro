"""Draft review-only benchmark ideas from local skill instructions and execution traces.

The output is deliberately not a benchmark suite. It contains no source text, paths,
identifiers or inferred expected outcomes; a reviewer must inspect the original inputs,
construct tasks and assertions, and explicitly approve them outside this command.
"""
from __future__ import annotations

import hashlib
from collections import Counter
import json
import os
import re
import sys
from pathlib import Path

from agent_eval.trace.adapters import builtin_adapters
from agent_eval.trace.trace_analysis import find_issues

_DIRECTIVE = re.compile(r"\b(?:must|never|always|shall|required|do not|don't)\b", re.I)
_FAILURES = {"repeated-tool-call", "tool-failure-rate", "failed-model-calls"}
_TRACE_TASKS = {
    "repeated-tool-call": "Recreate the original task with a situation where repeated tool calls may be needed; assess whether each repetition is justified.",
    "tool-failure-rate": "Recreate the original task with the observed tool failure; assess how the agent diagnoses and responds to the error.",
    "failed-model-calls": "Recreate the original task with the observed model-call failure; assess recovery without assuming its cause.",
}


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _line(ref: str) -> int | None:
    tail = ref.rsplit(":", 1)[-1]
    return int(tail) if tail.isdigit() and int(tail) > 0 else None


def _requirements(text: str) -> list[int]:
    """Locate explicit directives outside frontmatter and fenced examples, not semantic claims."""
    lines = text.splitlines()
    start = 0
    if lines and lines[0].lstrip("\ufeff").strip() == "---":
        end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
        if end is None:
            return []
        start = end + 1
    fence = None
    result = []
    for index, line in enumerate(lines[start:], start + 1):
        stripped = line.lstrip()
        match = re.match(r"(`{3,}|~{3,})", stripped)
        if match:
            marker = match.group(1)
            if fence is None:
                fence = marker
            elif marker[0] == fence[0] and len(marker) >= len(fence):
                fence = None
            continue
        if fence is None and not stripped.startswith("#") and _DIRECTIVE.search(line):
            result.append(index)
    return result


def build_candidates(skill_text: str, sessions: list, skill: str) -> dict:
    """Return review-only leads; no source text or unapproved benchmark labels are emitted.

    Trace source hashes are SHA-256 of the original source reference before its final
    :line suffix; session hashes are SHA-256 of the original session path. These let a
    local reviewer match inputs without publishing paths or identifiers.
    """
    candidates = []
    digest = _digest(skill_text)
    for line in _requirements(skill_text):
        candidates.append({
            "id": f"requirement-{line}", "kind": "skill_requirement",
            "task": "Construct a task that exercises the referenced skill instruction; review its context first.",
            "provenance": {"skill_sha256": digest, "line": line},
            "status": "ungraded", "human_approved": False,
        })
    for session in sessions:
        if session.is_subagent or not any(
            r.intent == "activation" and r.outcome != "failed"
            and (r.skill == skill or r.skill.endswith(":" + skill)) for r in session.skill_reads
        ):
            continue
        for finding in find_issues([session]):
            if finding.id not in _FAILURES:
                continue
            evidence = finding.evidence
            if finding.id == "repeated-tool-call":
                counts = Counter((t.name, t.args_hash) for t in session.tool_calls if t.args_hash is not None)
                first_refs = {}
                for tool in session.tool_calls:
                    key = (tool.name, tool.args_hash)
                    if tool.args_hash is not None and counts[key] >= 3:
                        first_refs.setdefault(key, tool.source_ref)
                evidence = [first_refs[key] for key in sorted(first_refs, key=counts.get, reverse=True)[:3]]
                if not evidence:
                    continue
            refs = []
            for ref in evidence:
                line = _line(ref)
                source = ref.rsplit(":", 1)[0] if line is not None else ref
                refs.append({"source_sha256": _digest(source), "line": line})
            session_hash = _digest(session.path)
            candidates.append({
                "id": f"trace-{session_hash[:16]}-{finding.id}", "kind": "trace_pattern",
                "task": _TRACE_TASKS[finding.id],
                "provenance": {"session_path_sha256": session_hash, "pattern": finding.id,
                               "observation_status": finding.status, "evidence": refs},
                "status": "ungraded", "human_approved": False,
            })
    return {
        "kind": "benchmark_candidate_review", "version": 1,
        "notice": "Review leads only, not a benchmark suite or ground truth. No quality or causal claim is made. "
                  "Source text and paths are omitted for privacy; inspect the original local inputs. "
                  "A human must author and explicitly approve each task and its grading criteria before graded use.",
        "candidates": candidates,
    }


def cmd_case_candidates(args) -> int:
    try:
        skill_text = (Path(args.skill_dir).expanduser() / "SKILL.md").read_text(encoding="utf-8")
        sessions = []
        for name, adapter in builtin_adapters().items():
            if args.runtime and name != args.runtime:
                continue
            if not adapter.detect():
                continue
            for path in adapter.discover():
                session = adapter.parse(path)
                if args.cwd and not (session.cwd and args.cwd in session.cwd):
                    continue
                sessions.append(session)
        result = build_candidates(skill_text, sessions, args.skill)
        # Exclusive creation prevents accidental replacement; private permissions limit exposure.
        fd = os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(result, out, indent=2, ensure_ascii=False)
            out.write("\n")
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"wrote {len(result['candidates'])} ungraded review lead(s); human approval required", file=sys.stderr)
    return 0


def register(subparsers) -> None:
    p = subparsers.add_parser("case-candidates", help="draft ungraded benchmark review leads from local evidence")
    p.add_argument("--skill", required=True, help="skill name as recorded in traces")
    p.add_argument("--skill-dir", required=True, help="directory containing SKILL.md")
    p.add_argument("--runtime", choices=sorted(builtin_adapters()), help="only inspect this runtime")
    p.add_argument("--cwd", help="only inspect sessions whose cwd contains this text")
    p.add_argument("-o", "--output", required=True, help="new private JSON review artifact")
    p.set_defaults(fn=cmd_case_candidates)
