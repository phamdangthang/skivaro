"""Architecture checks for agent definitions (group 4): overlap, delegation contracts, tool fit, graph edges.

Pure heuristics over already-parsed agent/skill info; every finding is `suspected` unless stated.
"""

from __future__ import annotations

import re
from pathlib import Path

from agent_eval.schema import Finding
from agent_eval.schema import tool_category

CLAUDE_KEYS = {"name", "description", "tools", "model", "color", "permissionMode", "skills", "hooks",
               "disallowedTools", "mcpServers", "maxTurns", "memory"}
OMP_KEYS = {"name", "description", "tools", "model", "spawns", "thinking", "thinking-level", "output", "blocking",
            "skills", "reasoning", "temperature"}
RUNTIME_KEYS = {"claude": CLAUDE_KEYS, "omp": OMP_KEYS}
DELEGATE_RE = re.compile(r"\b(sub-?agents?|delegat\w*|spawn\w*|hand(?:s|ing)?[ -]?off)\b|\bTask tool\b|`Task`", re.I)
OUTPUT_RE = re.compile(r"\b(output|return\w*|report\w*|deliverable\w*)\b", re.I)
FAIL_RE = re.compile(r"\b(fail\w*|error\w*|blocked|blockers?)\b", re.I)
STATE_RE = re.compile(r"\b(state|artifacts?|checkpoints?|scratchpad|(?:hand-?off|plan|notes?) file)\b|local://", re.I)
WRITE_MENTION_RE = re.compile(r"\b(?:edit|modify|write|create|implement|fix|patch|refactor)\b[^.\n]{0,40}\b(?:files?|code|tests?|changes?|source|modules?|patch(?:es)?|configs?|scripts?|fix)\b"
                              r"|\bcommit\b", re.I)
NEGATION_RE = re.compile(r"\b(not|never|no|without|read-only|don't|cannot)\b", re.I)
READONLY_ROLE_RE = re.compile(r"review|scout|planner", re.I)
SKILL_REF_RE = re.compile(r"skill://([a-z0-9][a-z0-9-]*)|\bskills/([a-z0-9][a-z0-9-]*)")
VERBS = {"review", "write", "test", "debug", "deploy", "plan", "implement", "design", "analyze", "analyse", "fix",
         "refactor", "document", "build", "audit", "create", "run", "search", "explore", "generate", "optimize",
         "validate", "check", "find", "research", "edit", "migrate", "monitor", "manage", "update", "summarize",
         "triage", "investigate", "verify", "inspect", "coordinate", "execute", "commit", "format", "lint"}


def _words(s: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]{4,}", (s or "").lower()))


def runtime_of(path: str) -> str | None:
    """Runtime whose configuration root contains the file (nearest matching path part), else None."""
    for part in reversed(Path(path).parts[:-1]):
        p = part.lower()
        if p in (".claude", "claude"):
            return "claude"
        if p in (".omp", "omp"):
            return "omp"
    return None


def _tools(fm: dict) -> list[str] | None:
    v = fm.get("tools", fm.get("allowed-tools"))
    if v is None or v == "":
        return None
    if isinstance(v, dict):
        v = v.get("_items", [])
    if isinstance(v, str):
        v = re.split(r"[\s,]+", v.strip("[]"))
    return [str(x).strip().strip("'\"").lower() for x in v if str(x).strip().strip("'\"")]


def _list(v) -> list[str]:
    if isinstance(v, dict):
        v = v.get("_items", [])
    if isinstance(v, str):
        v = re.split(r"[\s,\[\]]+", v)
    return [str(x).strip("'\"") for x in v if str(x).strip("'\"")]


def _paras(body: str) -> set[str]:
    ps = (re.sub(r"\s+", " ", p).strip().lower() for p in re.split(r"\n\s*\n", body))
    return {p for p in ps if len(p) >= 80}


def analyze_agents(agent_infos: list[dict], agent_texts: dict[str, tuple[dict, str]],
                   skill_infos: list[dict]) -> tuple[list[Finding], dict]:
    """Findings and graph edges ([from, to, kind]) for the audited agents; skills are used for reference checks."""
    out: list[Finding] = []
    edges: list[list[str]] = []
    skill_names = {i.get("name") or i.get("dir_name") for i in skill_infos} - {None}
    skills_scanned = bool(skill_infos)
    agents = []  # (info, name, fm, body)
    for i in agent_infos:
        fm_body = agent_texts.get(i["path"])
        if fm_body and fm_body[0] is not None:
            agents.append((i, i.get("name") or Path(i["path"]).stem, fm_body[0], fm_body[1]))
    names = {a[1] for a in agents}

    def add(id_, title, sev, detail, path, status="suspected", rec=None):
        out.append(Finding(id_, title, status, sev, detail, [path], rec))

    for info, name, fm, body in agents:
        path = info["path"]
        rt = info.get("runtime") or runtime_of(path)
        if rt in RUNTIME_KEYS:
            extra = sorted(set(fm) - RUNTIME_KEYS[rt])
            if extra:
                add("agent-unknown-key", f"Unknown {rt} agent key(s): {', '.join(extra)}", "info",
                    f"Not a documented frontmatter key for {rt} agents; the runtime may ignore it.", path)
        # skills referenced
        refs = {a or b for a, b in SKILL_REF_RE.findall(body)} | set(_list(fm.get("skills", [])))
        for s in sorted(refs):
            if s in skill_names:
                edges.append([name, s, "uses_skill"])
            else:
                add("arch-missing-skill-ref", f"Agent references skill {s!r} that was not found", "low",
                    "Scanned skill roots contain no skill with this name." if skills_scanned
                    else "No skill roots were scanned, so the reference could not be resolved.", path,
                    "confirmed" if skills_scanned else "suspected", "Install the skill or fix the reference.")
        # delegation
        delegations = DELEGATE_RE.findall(body)
        if delegations:
            if not OUTPUT_RE.search(body):
                add("arch-no-handoff-contract", "Agent delegates but defines no output/return contract", "low",
                    "Mentions delegation but no output, return, report or deliverable wording.", path, rec="Say what a delegate must return.")
            if not FAIL_RE.search(body):
                add("arch-no-failure-propagation", "Agent delegates but never mentions failure handling", "low",
                    "No fail/error/blocked wording: a failing delegate may go unnoticed.", path, rec="Say how a delegate failure is reported or retried.")
            if len(delegations) >= 3 and not STATE_RE.search(body):
                add("arch-no-state", "Multi-agent workflow without shared state or artifact", "info",
                    f"{len(delegations)} delegation mentions and no state/artifact/handoff-file wording.", path)
            for other in sorted(names - {name}):
                if len(other) >= 3 and re.search(rf"(?<![\w-]){re.escape(other)}(?![\w-])", body):
                    edges.append([name, other, "delegates_to"])
        # tools versus role
        tools = _tools(fm)
        if tools:
            cats = {tool_category(t) for t in tools}
            mentions = [ln for ln in body.split("\n") if WRITE_MENTION_RE.search(ln) and not NEGATION_RE.search(ln)]
            role = f"{name} {fm.get('description') or ''}"
            if mentions and "edit" not in cats:
                add("arch-tool-mismatch", "Instructions need file edits but no write/edit tool is declared", "medium",
                    f"Declared tools: {', '.join(tools[:8])}.", path)
            elif READONLY_ROLE_RE.search(role) and cats & {"edit", "exec"}:
                add("arch-tool-mismatch", "Read-only role declares write/edit/bash tools", "medium",
                    f"Role looks read-only (reviewer/scout/planner); tools: {', '.join(tools[:8])}.", path)
        # many responsibilities
        desc = str(fm.get("description") or "")
        parts = re.split(r",|;|\band\b|&", desc.split(".")[0].lower())
        heads = {p.split()[0].strip("'\"") for p in (x.strip() for x in parts) if p.split()}
        verbs = {next((c for c in (h, h[:-1], h[:-2]) if c in VERBS), "") for h in heads} - {""}
        if len(verbs) >= 4:
            add("arch-single-responsibility", f"Description lists {len(verbs)} distinct duties", "info",
                f"Verbs: {', '.join(sorted(verbs))}. Several roles in one agent blur delegation.", path,
                rec="Consider splitting into focused agents.")
    # overlap between agents
    for a in range(len(agents)):
        for b in range(a + 1, len(agents)):
            ia, na, fa, ba = agents[a]
            ib, nb, fb, bb = agents[b]
            wa, wb = _words(fa.get("description")), _words(fb.get("description"))
            j = len(wa & wb) / len(wa | wb) if wa and wb else 0.0
            shared = _paras(ba) & _paras(bb)
            if j >= 0.5 or shared:
                why = (f"description overlap {j:.0%}" if j >= 0.5 else "") + \
                      (" and " if j >= 0.5 and shared else "") + (f"{len(shared)} identical paragraph(s)" if shared else "")
                out.append(Finding("arch-responsibility-overlap", f"Agents {na!r} and {nb!r} overlap", "suspected",
                                   "medium", why.capitalize() + ".", [ia["path"], ib["path"]],
                                   "Differentiate responsibilities or merge the agents."))
    # skill -> skill mentions
    for si in skill_infos:
        name = si.get("name") or si.get("dir_name")
        try:
            text = (Path(si["path"]) / "SKILL.md").read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for other in sorted(skill_names - {name}):
            if re.search(rf"skill://{re.escape(other)}\b|skills/{re.escape(other)}\b|`{re.escape(other)}`", text):
                edges.append([name, other, "mentions"])
    seen, uniq = set(), []
    for e in edges:
        if tuple(e) not in seen:
            seen.add(tuple(e))
            uniq.append(e)
    return out, {"edges": uniq}
