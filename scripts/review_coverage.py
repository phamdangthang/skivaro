"""How many skills did the agent actually read during an audit? Checks the agent's own tool log.

Usage: python scripts/review_coverage.py --log run.jsonl --audit audit.json [--audit-md audit.md] [--base DIR]
  run.jsonl   `claude -p ... --output-format stream-json --verbose` or `omp -p ... --mode json` output
  audit.json  `skivaro audit ... --format json` of the same scope (lists the discovered skills)
  --audit-md  path of the Markdown audit the agent was given; if the agent read it, every skill counts as `outline`
Classes (heuristic, from tool-call text only; reads done by subagents are invisible here):
  full     successful Read without offset/limit, or a successful `cat`-only shell segment
  partial  successful Read with offset/limit, or sed/head/tail/grep/cut/awk/pipe on SKILL.md (globs included)
  outline  only via the Markdown audit/outline report
  touched  SKILL.md merely mentioned (ls, wc, stat, no logged result): NOT evidence of reading
  none     no evidence; failed calls earn nothing
"""
import argparse, fnmatch, glob, json, os, re
from pathlib import Path

PARTIAL_CMD = re.compile(r"\b(sed\s+-n|head|tail|grep|cut|awk|wc|diff|cmp)\b|\|")
SKILL_TOKEN = re.compile(r"[\w~./*?\[\]{}\-]*SKILL\.md")
CAT_SEGMENT = re.compile(r"^\s*cat(\s+-[A-Za-z]+)*(\s+[^\s|<>&;`$()]+)+\s*$")
RANK = {"none": 0, "touched": 1, "outline": 2, "partial": 3, "full": 4}


def tool_calls(log: str):
    """(name, input, ok) with ok = True/False from the paired tool result, None when no result was logged."""
    calls, results = [], {}
    for line in Path(log).read_text(errors="replace").splitlines():
        try:
            o = json.loads(line)
        except ValueError:
            continue
        t = o.get("type")
        if t == "assistant":
            for b in (o.get("message") or {}).get("content", []):
                if b.get("type") == "tool_use":
                    calls.append((b.get("id"), b["name"].lower(), b.get("input") or {}))
        elif t == "user":
            c = (o.get("message") or {}).get("content")
            for b in c if isinstance(c, list) else []:
                if isinstance(b, dict) and b.get("type") == "tool_result":
                    results[b.get("tool_use_id")] = not b.get("is_error", False)
        elif t == "tool_execution_start":
            calls.append((o.get("toolCallId"), str(o.get("toolName", "")).lower(), o.get("args") or {}))
        elif t == "tool_execution_end":
            results[o.get("toolCallId")] = not bool(o.get("isError", False))
    return [(n, i, results.get(cid)) for cid, n, i in calls]


def classify(calls, skill_paths: list[str], audit_md: str | None, base: Path) -> dict[str, str]:
    """Credit only successful reads. `full` = Read tool without offset/limit, or a `cat`-only shell segment.
    Anything else that merely mentions SKILL.md (ls, wc, stat, test, ...) is `touched`, never a read."""
    res = {p: "none" for p in skill_paths}
    files = {str(Path(p) / "SKILL.md"): p for p in skill_paths}
    real = {os.path.realpath(f): p for f, p in files.items()}

    def bump(p, cls):
        if RANK[cls] > RANK[res[p]]:
            res[p] = cls

    def resolve(tok):
        t = os.path.expanduser(tok)
        t = t if os.path.isabs(t) else str(base / t)
        return glob.glob(t) if re.search(r"[*?\[{]", t) else [t]

    for name, inp, ok in calls:
        if ok is False:  # failed call: no credit at all
            continue
        if name == "read":
            path = os.path.expanduser(str(inp.get("file_path") or inp.get("path") or ""))
            if audit_md and os.path.realpath(path) == os.path.realpath(audit_md) and ok:
                for p in skill_paths:
                    bump(p, "outline")
            tgt = real.get(os.path.realpath(path))
            if tgt:
                bump(tgt, "touched" if ok is None else ("partial" if (inp.get("offset") or inp.get("limit")) else "full"))
        elif name in ("bash", "grep", "glob"):
            cmd = str(inp.get("command") or inp.get("pattern") or "")
            segments = re.split(r"[;\n]|&&|\|\|", cmd) if name == "bash" else [cmd]
            for seg in segments:
                whole = name == "bash" and ok and CAT_SEGMENT.match(seg) and not PARTIAL_CMD.search(seg)
                for tok in SKILL_TOKEN.findall(seg):
                    for h in resolve(tok):
                        tgt = real.get(os.path.realpath(h))
                        if tgt:
                            ctx = cmd if seg.lstrip().startswith(("for ", "while ")) else seg  # loop body is in other segments
                            reading = ok and (name != "bash" or re.search(r"\b(sed\s+-n|head|tail|grep|cut|awk)\b|\|", ctx))
                            bump(tgt, "full" if whole else ("partial" if reading else "touched"))
    return res


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--log", required=True)
    ap.add_argument("--audit", required=True)
    ap.add_argument("--audit-md")
    ap.add_argument("--base", default=str(Path.home()), help="directory relative paths in commands resolve from")
    a = ap.parse_args()
    skills = [s["path"] for s in json.load(open(a.audit))["skills"]]
    res = classify(list(tool_calls(a.log)), skills, a.audit_md, Path(a.base))
    counts = {c: sum(1 for v in res.values() if v == c) for c in ("full", "partial", "outline", "touched", "none")}
    print(f"skills discovered: {len(skills)} | " + " | ".join(f"{k}: {v}" for k, v in counts.items()))
    for p, c in res.items():
        if c in ("none", "outline", "touched"):
            print(f"  {c:8} {p}")
