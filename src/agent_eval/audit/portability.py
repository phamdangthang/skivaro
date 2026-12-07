"""Portability heuristics (PLAN group 5): runtime-specific dependencies and per-runtime static compatibility.

Static only: nothing is executed. Runtime-specific features are information, not errors; every verdict has basis "static".
"""

from __future__ import annotations

import ast
import functools
import re
import sys
from pathlib import Path

from agent_eval.schema import Finding
from agent_eval.audit.security import iter_lines
from agent_eval.audit.security import kind_of
from agent_eval.audit.security import py_nodes
from agent_eval.audit.security import read_text
from agent_eval.audit.security import text_files

RUNTIMES = ["claude", "codex", "omp", "opencode", "gemini"]
MAX_EVIDENCE = 5
CLEAN = "static: no runtime-specific dependency found"

# runtime -> [(regex, label)]
CATALOG: dict[str, list[tuple[re.Pattern, str]]] = {
    "omp": [(re.compile(p), l) for p, l in [
        (r"\b(?:encoded_read|encoded_edit|ast_edit|ast_grep)\b", "omp tool"),
        (r"\b(?:skill|local|agent|memory|history)://", "omp internal URL"),
        (r"~/\.omp/", "~/.omp/")]],
    "claude": [(re.compile(p), l) for p, l in [
        (r"\bTask tool\b|`Task`|\bTask\(", "Task tool"),
        (r"\bSkill tool\b|`Skill`", "Skill tool"),
        (r"\b(?:TodoWrite|MultiEdit|NotebookEdit)\b", "Claude tool"),
        (r"\$CLAUDE_PLUGIN_ROOT|\$\{CLAUDE_", "Claude env variable"),
        (r"~/\.claude/", "~/.claude/"),
        (r"(?<![\w.~/-])\.claude/", ".claude/"),
        (r"\bCLAUDE\.md\b", "CLAUDE.md")]],
    "codex": [(re.compile(p), l) for p, l in [
        (r"\b(?:apply_patch|update_plan)\b", "Codex tool"),
        (r"~/\.codex/", "~/.codex/"),
        (r"\bAGENTS\.md\b[^\n]*\b(?:config|configure|settings?)\b|\b(?:config|configure|settings?)\b[^\n]*\bAGENTS\.md\b", "AGENTS.md as config")]],
    "gemini": [(re.compile(p), l) for p, l in [(r"\bGEMINI\.md\b", "GEMINI.md"), (r"~/\.gemini/", "~/.gemini/")]],
    "opencode": [(re.compile(p), l) for p, l in [(r"~/\.config/opencode", "~/.config/opencode"), (r"\bopencode\.json\b", "opencode.json")]],
}
FALLBACK_RE = re.compile(r"(?i)if\s+(?:it\s+is\s+|they\s+are\s+|that\s+is\s+)?(?:unavailable|not\s+available)|\botherwise\b|fall\s?back|"
                         r"if\s+your\s+runtime|when\s+[^.\n]{0,30}unavailable|\balternatively\b|\bif\s+(?:the\s+)?[\w` ]{1,30}\s+(?:tool\s+)?(?:is\s+)?(?:missing|unsupported)")
HARD_RE = re.compile(r"(?i)\b(?:requires?|required|must\s+(?:use|have)|only\s+works?|mandatory|needs?)\b")
MODEL_RE = re.compile(r"(?i)\bclaude-(?:3|opus|sonnet|haiku)[\w.-]*|\bgpt-[45][\w.-]*|\bgemini-[\w.-]+|\bdeepseek-[\w.-]+|\bkimi[\w-]*|\bminimax[\w-]*|(?-i:\bo3(?:-mini)?\b)")
OS_RES = [
    (re.compile(r"(?i)\bpowershell\b|\.ps1\b|\bcmd\.exe\b|\b[A-Za-z]:\\"), "windows"),
    (re.compile(r"\bbrew\s+install\b"), "brew"),
    (re.compile(r"\bapt(?:-get)?\s+install\b"), "apt"),
    (re.compile(r"/usr/(?:local/)?bin/(?:python3?|perl|ruby|bash|sh|node|php)\b"), "absolute interpreter path"),
    (re.compile(r"\bsed\s+-i\b|\breadlink\s+-f\b|\bgrep\s+-\w*P\b"), "GNU/BSD-specific flag"),
]
TOOL_RE = re.compile(r"(?<![\w./-])(npm|npx|node|jq|docker)\s+[-\w./@'\"]")
AUTH_RE = re.compile(r"\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*_(?:API_KEY|TOKEN|SECRET)\b|\bgh\s+auth\b|\b(?:npm|docker|gcloud|az|vercel|firebase|huggingface-cli)\s+login\b")
NO_AUTH_RE = re.compile(r"(?i)\b(?:no|not|n't|without|never|optional|optionally)\b")
MODEL_FM = {"sonnet", "opus", "haiku", "inherit"}


def _fm_line(text: str, key: str) -> int:
    for n, line in enumerate(text.splitlines(), 1):
        if re.match(rf"\s*{re.escape(key)}\s*:", line):
            return n
    return 1


def _local_modules(p: Path, root: Path) -> set[str]:
    names: set[str] = set()
    for base in {p.parent, root}:
        if base.is_dir():
            for c in base.iterdir():
                names.add(c.stem if c.is_file() else c.name)
    return names


@functools.lru_cache(maxsize=256)
def _catalog(text: str) -> list[tuple[str, re.Pattern, str]]:
    """Runtime-specific patterns that occur somewhere in the text."""
    return [(rt, rx_, label) for rt, pats in CATALOG.items() for rx_, label in pats if rx_.search(text)]


def _py_imports(text: str) -> list[tuple[str, int]]:
    out = []
    for node in py_nodes(text) or ():
        if isinstance(node, ast.Import):
            out += [(a.name.split(".")[0], node.lineno) for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            out.append((node.module.split(".")[0], node.lineno))
    return out


def _analyze(files: list[Path], root: Path, fm: dict, target: str) -> tuple[dict, list[Finding]]:
    fm = fm or {}
    compat_txt = str(fm.get("compatibility") or "").lower()
    deps: dict[str, list[tuple[str, int, str, bool]]] = {r: [] for r in RUNTIMES}  # (path, line, label, hard)
    model_hits: list[str] = []
    allowed_line = None
    os_hits: dict[str, list[str]] = {}
    pkg_hits: list[tuple[str, str]] = []  # (evidence, name)
    auth_hits: list[tuple[str, str]] = []
    md_text: list[str] = []
    for idx, p in enumerate(files):
        text, kind = read_text(p), kind_of(p)
        if kind == "data":
            continue
        if kind == "md":
            md_text.append(text)
        # reference docs under rules/ or references/ are knowledge, not setup instructions: only runtime coupling and model ids count there
        setup = kind == "code" or idx == 0
        catalog = _catalog(text) if kind == "md" else []
        has_model, has_auth = kind == "md" and bool(MODEL_RE.search(text)), setup and bool(AUTH_RE.search(text))
        for n, line, view, _, warn in iter_lines(text, kind):
            ref = f"{p}:{n}"
            for rt, rx_, label in catalog:
                if rx_.search(line) and not any(x[0] == str(p) and x[1] == n for x in deps[rt]):
                    deps[rt].append((str(p), n, label, bool(HARD_RE.search(line))))
            if has_model and MODEL_RE.search(line):
                model_hits.append(ref)
            if has_auth and not NO_AUTH_RE.search(line):
                auth_hits += [(ref, m.group()) for m in AUTH_RE.finditer(line)]
            if not (view and setup) or warn:
                continue
            for rx_, label in OS_RES:
                if (kind == "md" or p.suffix.lower() in (".sh", ".bash")) and rx_.search(view):
                    os_hits.setdefault(label, []).append(ref)
            if p.suffix.lower() != ".py":
                for m in TOOL_RE.finditer(view):
                    name = "node" if m.group(1) in ("npx", "npm") else m.group(1)
                    pkg_hits.append((ref, m.group(1) if m.group(1) in ("jq", "docker") else name))
        if idx == 0:
            if fm.get("allowed-tools") is not None:
                allowed_line = f"{p}:{_fm_line(text, 'allowed-tools')}"
            if str(fm.get("model") or "").lower() in MODEL_FM:
                deps["claude"].append((str(p), _fm_line(text, "model"), "model alias", False))
        if p.suffix.lower() == ".py":
            local = _local_modules(p, root)
            for mod, ln in _py_imports(text):
                if mod not in sys.stdlib_module_names and mod not in local and mod != "__future__":
                    pkg_hits.append((f"{p}:{ln}", mod))
        if p.suffix.lower() in (".js", ".mjs", ".ts"):
            pkg_hits.append((f"{p}:1", "node"))
    all_md = "\n".join(md_text)
    has_fallback = bool(FALLBACK_RE.search(all_md))

    findings: list[Finding] = []

    def add(id_, title, sev, detail, evid, rec=None, impact=None, cause=None):
        findings.append(Finding(id_, title, "suspected", sev, detail, evid[:MAX_EVIDENCE], rec, target=target,
                                impact=impact, root_cause=cause, verification_method="re-run audit"))

    for rt in RUNTIMES:
        d = deps[rt]
        if d:
            labels = ", ".join(dict.fromkeys(x[2] for x in d))
            add("portability-runtime-specific", f"Depends on {rt}-specific features", "info",
                f"Runtime: {rt}. Uses {labels}. This is not an error; other runtimes may need an equivalent.",
                [f"{x[0]}:{x[1]}" for x in d], "Name the capability generically and describe an equivalent for other runtimes.",
                f"Other runtimes may not provide these {rt} features.", "Runtime-native tool/path named directly.")
    if allowed_line:
        add("portability-runtime-specific", "`allowed-tools` enforcement varies by runtime", "info",
            "`allowed-tools` is experimental in the Agent Skills spec; enforcement varies by runtime. Compatibility is unaffected.",
            [allowed_line])
    any_dep = any(deps.values())
    if any_dep and not has_fallback:
        ev = [f"{x[0]}:{x[1]}" for rt in RUNTIMES for x in deps[rt]]
        add("portability-no-fallback", "Runtime-specific tools without fallback wording", "low",
            "Runtime-specific features are used but no fallback ('if unavailable', 'otherwise', 'if your runtime') is described.",
            ev, "Add a fallback instruction for runtimes lacking these tools.",
            "The skill may stall or misbehave outside its native runtime.", "No degraded path described.")
    if model_hits:
        add("portability-hardcoded-model", "Hard-coded model id", "low",
            f"{len(model_hits)} reference(s) to a specific model id.", model_hits,
            "Say 'a capable model' or let the user choose; avoid pinning vendor model ids.",
            "Breaks or misleads on other providers and when the model is retired.", "Model id written into instructions.")
    os_all = dict(os_hits)
    if "brew" in os_all and "apt" in os_all:
        del os_all["brew"], os_all["apt"]
    if os_all:
        add("portability-os-specific", "OS-specific instructions", "low",
            "Found: " + ", ".join(sorted(os_all)) + ".", [e for v in os_all.values() for e in v],
            "Offer equivalents per OS or use portable commands.", "Fails on other operating systems.", "Single-OS assumptions.")
    missing = [(e, n) for e, n in pkg_hits if n.lower() not in compat_txt]
    if missing:
        names = list(dict.fromkeys(n for _, n in missing))
        add("portability-dependency", "Undeclared external dependencies", "low",
            "Requires " + ", ".join(names[:10]) + " but `compatibility` does not mention it.", [e for e, _ in missing],
            "State required interpreters and packages in the `compatibility` field.",
            "Scripts fail where the dependency is missing.", "Dependencies not declared.")
    if auth_hits:
        names = list(dict.fromkeys(n for _, n in auth_hits))
        documented = any(n in compat_txt.upper() or n.lower() in compat_txt for n in names) or \
            bool(re.search(r"(?i)\b(?:api key|auth|login|token)\b", compat_txt)) or \
            any(n in ln for n in names for ln in prose_lines(md_text))
        add("portability-auth", "Requires credentials or login", "info",
            "Needs " + ", ".join(names[:10]) + "; " + ("documented in the skill." if documented else "not documented in `compatibility` or the instructions."),
            [e for e, _ in auth_hits], "Document required env vars / logins and what happens without them.")

    compat: dict[str, dict] = {}
    for rt in RUNTIMES:
        foreign = [(o, x) for o in RUNTIMES if o != rt for x in deps[o]]
        if not foreign:
            own = deps[rt]
            reasons = [f"static: uses only {rt}-native features ({own[0][2]}, line {own[0][1]})"] if own else [CLEAN]
            compat[rt] = {"status": "compatible", "basis": "static", "reasons": reasons}
            continue
        hard = any(x[3] for _, x in foreign) and not has_fallback
        reasons = [f"requires {o} {x[2]} (line {x[1]})" if x[3] else f"uses {o} {x[2]} (line {x[1]})" for o, x in foreign[:MAX_EVIDENCE]]
        compat[rt] = {"status": "incompatible" if hard else "partial", "basis": "static", "reasons": reasons}
    return compat, findings


def prose_lines(md_texts: list[str]):
    for t in md_texts:
        fence = False
        for line in t.splitlines():
            if line.lstrip().startswith(("```", "~~~")):
                fence = not fence
            elif not fence:
                yield line


def scan_skill(d: Path, fm: dict, body: str) -> tuple[dict, list[Finding]]:
    return _analyze(text_files(d), d, fm, d.name)


def scan_agent(p: Path, fm: dict, body: str) -> tuple[dict, list[Finding]]:
    return _analyze([p], p.parent, fm, p.stem)
