"""Static audit of Agent Skills (agentskills.io spec) and agent-definition files. Read-only, no model calls."""

from __future__ import annotations

import os
import re
from dataclasses import asdict
from pathlib import Path

import functools
import json
import shutil
import subprocess

from agent_eval.audit import architecture
from agent_eval.audit import hidden
from agent_eval.audit import instructions
from agent_eval.audit import lint
from agent_eval.audit import portability
from agent_eval.audit import security
from agent_eval.schema import Finding
from agent_eval.schema import Metric

NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
LINK_RE = re.compile(r"(?<!!)\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
TOKEN_NOTE = "token counts are estimates (characters / 4)"
SKILL_MAX_LINES = 500
SKILL_BODY_TOKENS = 5000
HARDCODED_RE = re.compile(r"(?<![\w.~-])(/var/www/|/home/[\w.-]+/|/Users/[\w.-]+/|[A-Za-z]:\\\\Users\\\\)")
SPEC_KEYS = {"name", "description", "license", "compatibility", "metadata", "allowed-tools"}
TEXT_EXT = {".md", ".txt", ".py", ".sh", ".bash", ".json", ".yaml", ".yml", ".toml", ".js", ".ts", ".html", ".css",
            ".csv", ".xml", ".rst", ".cfg", ".ini"}
PATH_RE = re.compile(r"(?<![\w./:~$-])((?:\./)?(?:scripts|references|assets|templates|examples|agents|evals)/[\w./\-]*[\w\-])")
TOP_OK = {"SKILL.md", "scripts", "references", "assets", "templates", "examples", "agents", "evals", "tests", "rules",
          "metadata.json", "AGENTS.md", "CLAUDE.md", "requirements.txt", "__pycache__", "node_modules"}
ALWAYS_READ_RE = re.compile(r"\b(always|first|immediately|upfront|must)\b[^.\n]{0,40}\b(read|load|open|consult)\b"
                            r"|\b(read|load|open|consult)\b[^.\n]{0,40}\b(first|always|before anything)\b", re.I)
CONDITIONAL_RE = re.compile(r"\b(if|when|unless|only|whenever|sections?)\b", re.I)
EXAMPLE_RE = re.compile(r"\b(?:e\.g\.|i\.e\.)|\b(?:for example|examples?|such as|(?:may|might|could)\s+(?:justify|benefit|need|want|add|include))\b", re.I)
MAX_FILES = 2000
MAX_LIST = 10
# Heuristic only: no source gives a universal limit for always-loaded skill/agent metadata. Raise or lower it per runtime.
CONTEXT_POOL_LARGE_TOKENS = 10_000
POOL_TOP_ITEMS = 20
POOL_TOP_PAIRS = 5


@functools.lru_cache(maxsize=512)
def _mask_fences(text: str) -> str:
    """Text with fenced code blocks blanked (line structure kept): code samples are not the skill's own links or paths."""
    out, fence = [], False
    for line in text.split("\n"):
        if line.lstrip().startswith(("```", "~~~")):
            fence = not fence
            out.append("")
        else:
            out.append("" if fence else line)
    return "\n".join(out)


def _line_at(text: str, pos: int) -> str:
    return text[text.rfind("\n", 0, pos) + 1:(text.find("\n", pos) if text.find("\n", pos) >= 0 else len(text))]


# ---------------------------------------------------------------- frontmatter
def parse_frontmatter(text: str) -> tuple[dict | None, str, list[str]]:
    """Minimal YAML subset: ``key: value``, quoted scalars, ``|``/``>`` block scalars, one-level mappings.

    Returns (data|None, body, warnings). Anything it cannot parse is reported, never guessed.
    """
    warns: list[str] = []
    lines = text.lstrip("\ufeff").split("\n")
    if not lines or lines[0].rstrip() != "---":
        return None, text, warns
    end = next((i for i in range(1, len(lines)) if lines[i].rstrip() == "---"), None)
    if end is None:
        return None, text, ["frontmatter opened with --- but never closed"]
    data: dict = {}
    block = lines[1:end]
    idx = 0
    while idx < len(block):
        raw = block[idx]
        idx += 1
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        m = re.match(r"^([A-Za-z0-9_\-]+)\s*:\s*(.*)$", raw)
        if not m or raw[0] in " \t":
            warns.append(f"unparsed frontmatter line: {raw[:60]!r}")
            continue
        key, val = m.group(1), m.group(2).strip()
        if val in ("|", ">", "|-", ">-", "|+", ">+"):
            buf = []
            while idx < len(block) and (block[idx].startswith((" ", "\t")) or not block[idx].strip()):
                buf.append(block[idx].strip())
                idx += 1
            data[key] = (" " if val.startswith(">") else "\n").join(buf).strip()
        elif val == "":
            sub: dict = {}
            while idx < len(block) and block[idx].startswith((" ", "\t")):
                sm = re.match(r"^\s+([^:#\s][^:]*)\s*:\s*(.*)$", block[idx])
                if sm:
                    sub[sm.group(1).strip()] = _scalar(sm.group(2))
                elif block[idx].strip():
                    sub.setdefault("_items", []).append(block[idx].strip().lstrip("- ").strip())
                idx += 1
            data[key] = sub if sub else ""
        else:
            if val[0] not in "\"'" and (": " in val or " #" in val):
                warns.append(f"strict-yaml: unquoted value of `{key}` contains ': ' or ' #'; strict YAML parsers "
                             "(for example skills-ref) reject or truncate it. Quote the value.")
            data[key] = _scalar(val)
    return data, "\n".join(lines[end + 1:]), warns


def _scalar(v: str) -> str:
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        return v[1:-1]
    return v


def est_tokens(text: str) -> int:
    return (len(text) + 3) // 4


# ---------------------------------------------------------------- discovery
def _non_live_dir(name: str) -> bool:
    """Directories that never hold live skills/agents: VCS metadata, dependencies, deleted-skill trash."""
    return name.startswith(".git") or name in ("node_modules", ".trash")


def _walk_skill_roots(root: Path):
    """Follow skill links once per real directory, pruning excluded directories."""
    seen = set()
    for dirpath, dirnames, filenames in os.walk(root, followlinks=True):
        real = Path(dirpath).resolve()
        if real in seen:
            dirnames[:] = []
            continue
        seen.add(real)
        dirnames[:] = [x for x in dirnames if not _non_live_dir(x)]
        yield dirpath, dirnames, filenames


def find_skills(root: Path) -> list[Path]:
    """Skill directories (containing SKILL.md) under root, de-duplicated by real path."""
    root = root.expanduser()
    if root.is_file() and root.name == "SKILL.md":
        return [root.parent]
    if not root.is_dir():
        return []
    cands = []
    for dirpath, dirnames, filenames in _walk_skill_roots(root):
        if "SKILL.md" in filenames:
            cands.append(Path(dirpath))
            dirnames[:] = []  # a skill's own subfolders are not skills
    seen, out = set(), []
    for c in cands:
        real = c.resolve()
        if real not in seen:
            seen.add(real)
            out.append(c)
    return sorted(out)


def find_workspace_skills(root: Path) -> list[Path]:
    """Find workspace skills without traversing directory symlinks."""
    found = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        directory = Path(dirpath)
        dirnames[:] = [name for name in dirnames
                       if not _non_live_dir(name)
                       and not (directory / name).is_symlink()]
        if "SKILL.md" in filenames:
            found.append(directory)
            dirnames[:] = []
    return sorted(found)


def broken_symlinks(roots: list[Path]) -> list[Path]:
    """Symlinks under the roots whose target does not exist (they silently drop skills)."""
    out: list[Path] = []
    for root in roots:
        root = root.expanduser()
        if not root.is_dir():
            continue
        for dirpath, dirnames, filenames in _walk_skill_roots(root):
            for n in dirnames + filenames:
                p = Path(dirpath) / n
                if p.is_symlink() and not p.exists():
                    out.append(p)
    return sorted(set(out))


def find_agent_files(root: Path) -> list[Path]:
    root = root.expanduser()
    if root.is_file():
        return [root]
    if not root.is_dir():
        return []
    found = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        directory = Path(dirpath)
        dirnames[:] = [name for name in dirnames
                       if not _non_live_dir(name)
                       and not (directory / name).is_symlink()]
        found.extend(directory / name for name in filenames
                     if name.endswith(".md") and not (directory / name).is_symlink())
    return sorted(found)

def find_workspace_agents(root: Path) -> list[Path]:
    """Find runtime agents and frontmatter-identified agents in plain agents directories."""
    if not root.is_dir():
        return []
    found = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        directory = Path(dirpath)
        dirnames[:] = [name for name in dirnames
                       if not _non_live_dir(name)
                       and not (directory / name).is_symlink()]
        if directory.name == "agents" and directory.parent.name in {".omp", ".claude", ".codex", ".agent", ".agents"}:
            found.extend(p for p in find_agent_files(directory) if p.name != "SKILL.md")
            dirnames[:] = []
        elif "agents" in (root.name, *directory.relative_to(root).parts):
            for name in filenames:
                path = directory / name
                if not name.endswith(".md") or name == "SKILL.md" or path.is_symlink():
                    continue
                fm, _, _ = parse_frontmatter(security.read_text(path))
                if fm and all(isinstance(fm.get(key), str) and fm[key].strip()
                              for key in ("name", "description")):
                    found.append(path)
    return sorted(found)


# ---------------------------------------------------------------- skill audit
def audit_skill(d: Path) -> tuple[dict, list[Finding]]:
    f: list[Finding] = []
    sk = d / "SKILL.md"
    ref = str(sk)
    text = security.read_text(sk)
    fm, body, warns = parse_frontmatter(text)
    info = {"path": str(d), "dir_name": d.name, "lines": text.count("\n") + 1,
            "est_tokens_total": est_tokens(text), "description": None, "name": None}

    def add(id_, title, status, sev, detail, evidence=None, rec=None):
        f.append(Finding(id_, title, status, sev, detail, evidence or [ref], rec))

    for w in warns:
        if w.startswith("strict-yaml:"):
            add("frontmatter-yaml-strict", "Frontmatter is not valid strict YAML", "confirmed", "high", w[12:].strip(),
                rec="Wrap the value in double quotes.")
        else:
            add("frontmatter-unparsed", "Frontmatter not fully parsed", "suspected", "low", w)
    if fm is None:
        add("no-frontmatter", "SKILL.md has no YAML frontmatter", "confirmed", "high",
            "The spec requires `name` and `description` in frontmatter.")
        sec = security.scan_skill(d)
        return info, f + sec + hidden.scan_skill(d, {}, sec)
    name, desc = fm.get("name"), fm.get("description")
    info["name"], info["description"] = name, desc
    if not isinstance(name, str) or not name:
        add("name-missing", "`name` missing", "confirmed", "high", "Required by the spec.")
    else:
        if len(name) > 64:
            add("name-too-long", "`name` exceeds 64 characters", "confirmed", "high", f"{len(name)} characters.")
        if not NAME_RE.match(name):
            add("name-invalid", f"`name` {name!r} violates the naming rule", "confirmed", "high",
                "Lowercase letters/digits/hyphens only; no leading, trailing or consecutive hyphens.")
        if name != d.name:
            add("name-dir-mismatch", f"`name` {name!r} differs from directory {d.name!r}", "confirmed", "medium",
                "The spec requires the name to match the parent directory.")
    if not isinstance(desc, str) or not desc.strip():
        add("description-missing", "`description` missing or empty", "confirmed", "high", "Required by the spec.")
    else:
        if len(desc) > 1024:
            add("description-too-long", "`description` exceeds 1024 characters", "confirmed", "high", f"{len(desc)}.")
        if len(desc) < 40:
            add("description-short", "`description` is very short", "suspected", "medium",
                f"{len(desc)} chars. Agents choose skills from this text alone.",
                rec="State what the skill does and when to use it.")
        if not re.search(r"\b(use when|use this|use for|use it|when |if the user|whenever)\b", desc, re.I):
            add("description-no-trigger", "`description` has no explicit 'when to use' wording", "suspected", "low",
                "Heuristic keyword check; the spec recommends describing when to use the skill.")
    if isinstance(fm.get("compatibility"), str) and len(fm["compatibility"]) > 500:
        add("compatibility-too-long", "`compatibility` exceeds 500 characters", "confirmed", "medium", "")
    if isinstance(fm.get("metadata"), dict) and any(isinstance(v, (dict, list)) for v in fm["metadata"].values()):
        add("metadata-not-strings", "`metadata` values must be strings", "confirmed", "low", "")
    extra = sorted(set(fm) - SPEC_KEYS)
    if extra:
        add("non-spec-keys", f"Non-spec frontmatter keys: {', '.join(extra)}", "confirmed", "info",
            "Allowed by many runtimes but not portable under the spec.")
    n_lines = text.count("\n") + 1
    body_tokens = est_tokens(body)
    info["est_tokens_body"] = body_tokens
    if n_lines > SKILL_MAX_LINES:
        add("skill-too-long", f"SKILL.md has {n_lines} lines (recommended <= {SKILL_MAX_LINES})", "confirmed",
            "medium", "Loaded whole on activation. " + TOKEN_NOTE, rec="Move detail into references/.")
    elif body_tokens > SKILL_BODY_TOKENS:
        add("skill-body-large", f"Body is about {body_tokens} tokens (recommended < {SKILL_BODY_TOKENS})",
            "suspected", "low", TOKEN_NOTE)
    # links
    mbody = _mask_fences(body)
    for m in LINK_RE.finditer(mbody):
        target = m.group(1).split("#")[0]
        if not target or re.match(r"^[a-z][a-z0-9+.\-]*:", target, re.I) or target.startswith("/") \
                or not re.search(r"[./]", target):  # "[text](URL)" style placeholders are not links
            continue
        p = (d / target)
        if not p.exists():
            line = text.count("\n") - body.count("\n") + mbody[:m.start()].count("\n") + 1
            add("broken-link", f"Broken relative link: {target}", "confirmed", "medium", f"Line {line}.")
        elif p.is_file() and p.suffix == ".md":
            deeper = [x for x in LINK_RE.findall(_mask_fences(security.read_text(p)))
                      if not re.match(r"^[a-z][a-z0-9+.\-]*:|^#|^/", x, re.I) and x.endswith(".md")]
            if deeper:
                add("reference-chain", f"{target} links to further files", "suspected", "low",
                    "The spec recommends keeping references one level deep.", [str(p)])
    # duplicated paragraphs
    paras = [re.sub(r"\s+", " ", p).strip().lower() for p in re.split(r"\n\s*\n", mbody)]
    dup = {p for p in paras if len(p) >= 80 and paras.count(p) > 1}
    for p in sorted(dup):
        add("duplicate-paragraph", "Paragraph repeated within SKILL.md", "confirmed", "low",
            f"{paras.count(p)} copies of: {p[:60]}...", rec="Remove the repeated paragraph.")
    # the same checks across the skill's other markdown files (references/, rules/, ...)
    others = _other_md(d)
    for fp in others:
        t = _mask_fences(security.read_text(fp))
        for m in LINK_RE.finditer(t):
            tgt = m.group(1).split("#")[0]
            if tgt and re.search(r"[./]", tgt) and not re.match(r"^[a-z][a-z0-9+.\-]*:", tgt, re.I) and not tgt.startswith("/") \
                    and not (fp.parent / tgt).exists():
                add("broken-link", f"Broken relative link in {fp.relative_to(d)}: {tgt}", "confirmed", "medium",
                    f"Line {t[:m.start()].count(chr(10)) + 1}.", [f"{fp}:{t[:m.start()].count(chr(10)) + 1}"])
    hits = []
    for fp in [sk, *others]:
        for n, line in enumerate(_mask_fences(security.read_text(fp)).split("\n"), 1):
            if HARDCODED_RE.search(line):
                hits.append(f"{fp}:{n}")
    if hits:
        add("hardcoded-path", f"{len(hits)} hard-coded absolute path(s) in the skill", "suspected", "low",
            "Machine- or project-specific paths make a shared/global skill non-portable (may be a deliberate condition).",
            hits[:5], "Use relative paths or describe the condition instead of a fixed path.")
    f += _deep_checks(d, sk, fm, text, body, info)
    sec = security.scan_skill(d)
    f += sec
    f += hidden.scan_skill(d, fm, sec)
    compat, pf = portability.scan_skill(d, fm, body)
    f += pf
    info["_compat"] = compat
    return info, f


# ---------------------------------------------------------------- structure + context efficiency
def _paragraphs(text: str, offset: int, ref: str) -> list[tuple[str, str]]:
    """(normalised paragraph >= 80 chars, "path:line") for every paragraph outside code fences."""
    out = []
    text = _mask_fences(text)
    for m in re.finditer(r"\S[\s\S]*?(?=\n\s*\n|\Z)", text):
        norm = re.sub(r"\s+", " ", m.group(0)).strip().lower()
        if len(norm) >= 80:
            out.append((norm, f"{ref}:{offset + text.count(chr(10), 0, m.start()) + 1}"))
    return out


def _skill_files(d: Path) -> list[Path]:
    out: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(d):
        dirnames[:] = sorted(x for x in dirnames if not x.startswith(".") and x not in ("node_modules", "__pycache__"))
        out += [Path(dirpath) / n for n in sorted(filenames) if not n.startswith(".")]
        if len(out) >= MAX_FILES:
            break
    return out[:MAX_FILES]


def _read_text(p: Path) -> str | None:
    try:
        if p.suffix.lower() in TEXT_EXT and p.stat().st_size <= 2_000_000:
            return security.read_text(p)
    except OSError:
        pass
    return None


def _syntax_findings(texts: dict[Path, str]) -> list[Finding]:
    out = []
    bash = shutil.which("bash")
    for p, src in texts.items():
        s, err, line = p.suffix.lower(), None, None
        if s == ".py":
            try:
                compile(src, str(p), "exec", dont_inherit=True)  # compiled only, never executed
            except SyntaxError as e:
                err, line = f"{e.msg}", e.lineno
            except ValueError as e:
                err = str(e)
        elif s == ".json":
            try:
                json.loads(src)
            except ValueError as e:
                err, line = str(e), getattr(e, "lineno", None)
        elif s in (".sh", ".bash") and bash:
            try:
                r = subprocess.run([bash, "-n", str(p)], capture_output=True, text=True, timeout=10,
                                   stdin=subprocess.DEVNULL)
            except (subprocess.TimeoutExpired, OSError):
                continue
            if r.returncode:
                err = (r.stderr.strip().split("\n")[-1] if r.stderr.strip() else "bash -n failed")[:160]
        if err:
            out.append(Finding("structure-script-syntax", f"Syntax error in {p.name}", "confirmed", "high", err[:200],
                               [f"{p}:{line}" if line else str(p)], "Fix the syntax; the skill cannot run this file."))
    return out


def _md_targets(d: Path, p: Path, text: str) -> list[tuple[Path, int]]:
    """Existing files referenced from a markdown file (links resolved from the file, plain paths from the skill root)."""
    found = []
    text = _mask_fences(text)
    for m in LINK_RE.finditer(text):
        t = m.group(1).split("#")[0]
        if t and not re.match(r"^[a-z][a-z0-9+.\-]*:", t, re.I) and not t.startswith("/"):
            found.append(((p.parent / t), text.count("\n", 0, m.start()) + 1))
    for m in PATH_RE.finditer(text):
        t = m.group(1)[2:] if m.group(1).startswith("./") else m.group(1)
        found.append(((d / t) if (d / t).exists() else (p.parent / t), text.count("\n", 0, m.start()) + 1))
    return found


def _cycles(nodes: list[Path], edges: dict[Path, set[Path]]) -> list[list[Path]]:
    """Strongly connected components with more than one node (Tarjan)."""
    index, low, stack, on, out, counter = {}, {}, [], set(), [], [0]

    def visit(v):
        index[v] = low[v] = counter[0]
        counter[0] += 1
        stack.append(v)
        on.add(v)
        for w in sorted(edges.get(v, ())):
            if w not in index:
                visit(w)
                low[v] = min(low[v], low[w])
            elif w in on:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            comp = []
            while True:
                w = stack.pop()
                on.discard(w)
                comp.append(w)
                if w == v:
                    break
            if len(comp) > 1:
                out.append(sorted(comp))

    for n in nodes:
        if n not in index:
            visit(n)
    return out


def _structure_findings(d: Path, sk: Path, fm: dict, files: list[Path], texts: dict[Path, str]) -> list[Finding]:
    out: list[Finding] = []
    out += _syntax_findings(texts)
    mds = [p for p in files if p.suffix.lower() == ".md" and p in texts][:300]
    # missing dependencies mentioned by path
    seen: set[tuple[Path, str]] = set()
    for p in mds:
        mt = _mask_fences(texts[p])
        for m in PATH_RE.finditer(mt):
            t = m.group(1)[2:] if m.group(1).startswith("./") else m.group(1)
            if (p, t) in seen or not re.search(r"\.\w+$", t) or (d / t).exists() or (p.parent / t).exists() \
                    or mt[max(m.start() - 1, 0):m.start()] == "(" or EXAMPLE_RE.search(_line_at(mt, m.start())):
                continue  # markdown links are reported as broken-link; "e.g. `assets/logo.png`" names no real dependency
            seen.add((p, t))
            if len(seen) <= 20:
                line = mt.count("\n", 0, m.start()) + 1
                out.append(Finding("structure-missing-file", f"Referenced file does not exist: {t}", "confirmed",
                                   "medium", f"{p.relative_to(d)} line {line} mentions {t}.", [f"{p}:{line}"],
                                   "Add the file or remove the reference."))
    # circular references between markdown files
    nodeset = set(mds)
    edges = {p: {t.resolve() for t, _ in _md_targets(d, p, texts[p]) if t.suffix.lower() == ".md" and t.is_file()}
             for p in mds}
    real = {p.resolve(): p for p in mds}
    graph = {p: {real[t] for t in ts if t in real and real[t] != p} for p, ts in edges.items()}
    for comp in _cycles(sorted(nodeset), graph)[:3]:
        out.append(Finding("structure-circular-reference", f"{len(comp)} markdown files reference each other in a cycle",
                           "confirmed", "low", " <-> ".join(str(c.relative_to(d)) for c in comp[:6]),
                           [str(c) for c in comp[:5]], "Make references one-directional (SKILL.md -> references)."))
    # unused resources: closure of files mentioned (by name or relative path) starting at SKILL.md
    tooling = ("metadata.json", "AGENTS.md", "CLAUDE.md", "requirements.txt")  # agent-runtime metadata, not skill resources
    cand = {p: p.relative_to(d).as_posix() for p in files
            if p != sk and not (p.parent == d and (p.name.upper().startswith(("LICENSE", "LICENCE", "README")) or p.name in tooling))
            and not (p.parent == d / "agents" and p.suffix in (".yaml", ".yml"))}
    hay = texts.get(sk, "")
    pending = dict(cand)
    changed = True
    while changed and pending:
        changed = False
        for p, rel in list(pending.items()):
            parts = p.relative_to(d).parts
            pats = [rf"(?<![\w-]){re.escape(rel)}", rf"(?<![\w/.-]){re.escape(p.name)}"]
            if p.suffix == ".py":
                if not p.stem.startswith("__"):
                    pats.append(rf"(?<![\w.-]){re.escape(p.stem)}(?![\w-])")
                mod = ".".join([*parts[:-1], p.stem])
                for q in {mod, mod.split(".", 1)[1] if len(parts) > 2 else mod}:
                    pats.append(rf"(?<![\w-]){re.escape(q)}(?![\w-])")
            pats += [rf"(?<![\w-]){re.escape(x)}(?![\w-])" for x in parts[:-1] if x not in TOP_OK]  # package directories
            if re.search("|".join(pats), hay):
                del pending[p]
                hay += "\n" + texts.get(p, "")
                changed = True
    if pending:
        shown = sorted(pending.values())[:MAX_LIST]
        out.append(Finding("structure-unused-resource", f"{len(pending)} file(s) never referenced from SKILL.md",
                           "suspected", "low", "Not mentioned by name or relative path from SKILL.md or what it references: "
                           + ", ".join(shown) + (" ..." if len(pending) > MAX_LIST else ""),
                           [str(d / r) for r in shown], "Reference the file from SKILL.md or delete it."))
    # directory layout
    odd = sorted(e.name for e in d.iterdir() if not e.name.startswith(".") and e.name not in TOP_OK
                 and not e.name.upper().startswith(("LICENSE", "LICENCE", "README")))
    if odd:
        out.append(Finding("structure-unexpected-entry", f"Unexpected top-level entries: {', '.join(odd[:MAX_LIST])}",
                           "suspected", "info", "Spec layout: SKILL.md, scripts/, references/, assets/ (plus common extras).",
                           [str(d / n) for n in odd[:MAX_LIST]]))
    at = fm.get("allowed-tools")
    if "allowed-tools" in fm and (not isinstance(at, str) or at.lstrip().startswith("[")):
        out.append(Finding("structure-allowed-tools-format", "`allowed-tools` must be a space-separated string",
                           "confirmed", "low", "The spec defines a single string; YAML lists are not portable.",
                           [str(sk)], "Write `allowed-tools: Read Grep Bash`."))
    return out


def _deep_checks(d: Path, sk: Path, fm: dict, text: str, body: str, info: dict) -> list[Finding]:
    files = _skill_files(d)
    texts = {p: t for p in files if (t := _read_text(p)) is not None}
    texts[sk] = text
    f = _structure_findings(d, sk, fm, files, texts)
    f += lint.scan_skill(d, sk, fm, files, texts)
    offset = text.count("\n") - body.count("\n")
    # instruction hints
    mds = [p for p in files if p.suffix.lower() == ".md" and p != sk and p in texts][:300]
    f += instructions.scan(sk, body, offset)
    for p in mds:
        f += instructions.scan(p, texts[p], 0, primary=False)
    if mds:
        f += instructions.cross_file_conflicts([(sk, body, offset)] + [(p, texts[p], 0) for p in mds])
    # context efficiency
    name = fm.get("name") if isinstance(fm.get("name"), str) and fm.get("name") else d.name
    desc = fm.get("description") if isinstance(fm.get("description"), str) else ""
    body_tok = est_tokens(body)
    ref_tok = sum(est_tokens(t) for p, t in texts.items() if p != sk)
    always = est_tokens(f"{name} {desc}".strip())
    paras: dict[str, list[tuple[Path, str]]] = {}
    for p in [sk, *mds]:
        for norm, loc in _paragraphs(body if p == sk else texts[p], offset if p == sk else 0, str(p)):
            paras.setdefault(norm, []).append((p, loc))
    dup_tokens, shown = 0, 0
    all_paras = [(n, loc) for n, locs in paras.items() for _, loc in locs]
    for norm, locs in sorted(paras.items()):
        if len({p for p, _ in locs}) < 2:
            continue
        dup_tokens += est_tokens(norm) * (len(locs) - 1)
        if shown < MAX_LIST:
            shown += 1
            f.append(Finding("context-duplicate-across-files", "Same paragraph in SKILL.md and a reference", "confirmed",
                             "low", f"{len(locs)} copies of: {norm[:60]}...", [loc for _, loc in locs][:5],
                             "Keep one copy and link to it."))
    if body_tok > 2000 and not mds and not (d / "references").is_dir():
        f.append(Finding("context-no-progressive-disclosure", f"Body is about {body_tok} tokens with no references/ directory",
                         "suspected", "low", "Everything loads on activation. " + TOKEN_NOTE, [str(sk)],
                         "Move detail into references/ and load it on demand."))
    shown = 0
    for n, line in enumerate(_mask_fences(body).split("\n"), offset + 1):
        if shown < 3 and ALWAYS_READ_RE.search(line) and not CONDITIONAL_RE.search(line):
            for t, _ in _md_targets(d, sk, line):
                if t.is_file() and t.stat().st_size // 4 > 1500:
                    shown += 1
                    f.append(Finding("context-unconditional-reference",
                                     f"SKILL.md always reads {t.name} (about {t.stat().st_size // 4} tokens)",
                                     "suspected", "low", "An unconditional read of a large reference adds its cost to every use.",
                                     [f"{sk}:{n}", str(t)], "Say when the reference is needed."))
                    break

    def m(metric, value, unit, status):
        return Metric(metric, value, unit, status, "context_efficiency", target=name, source="static")

    info["_metrics"] = [
        m("skill_md_bytes", len(text.encode("utf-8")), "bytes", "measured"), m("skill_md_lines", text.count("\n") + 1, "lines", "measured"),
        m("skill_md_tokens", est_tokens(text), "tokens", "estimated"), m("description_tokens", est_tokens(desc), "tokens", "estimated"),
        m("reference_tokens", ref_tok, "tokens", "estimated"), m("always_loaded_tokens", always, "tokens", "estimated"),
        m("on_demand_tokens", body_tok + ref_tok, "tokens", "estimated"), m("duplicate_tokens", dup_tokens, "tokens", "estimated")]
    info.update({"_always": always, "_doc": (sk, body, offset), "_paras": all_paras})
    return f


HEADING_RE = re.compile(r"^(#{1,4})\s+(.+?)\s*#*$")
DIRECTIVE_RE = re.compile(r"\b(always|never|must not|must|do not|don't|only|required|forbidden|mandatory)\b", re.I)


def outline(d: Path, max_headings: int = 40, max_directives: int = 15) -> dict:
    """Compact structure of a skill so a reviewer sees headings, directives and files without opening everything."""
    sk = d / "SKILL.md"
    text = security.read_text(sk)
    fm, body, _ = parse_frontmatter(text)
    offset = text.count("\n") - body.count("\n")
    heads, dirs, in_code = [], [], False
    for n, line in enumerate(body.split("\n"), offset + 1):
        if line.lstrip().startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            continue
        m = HEADING_RE.match(line)
        if m:
            heads.append({"line": n, "level": len(m.group(1)), "title": m.group(2)[:100]})
        elif DIRECTIVE_RE.search(line) and len(dirs) < max_directives:
            dirs.append({"line": n, "text": re.sub(r"\s+", " ", line).strip()[:160]})
    files = [{"path": str(p.relative_to(d)), "est_tokens": est_tokens(security.read_text(p))}
             for p in _other_md(d, 30)]
    return {"description": (fm or {}).get("description"), "headings": heads[:max_headings],
            "directives": dirs, "files": files}


def _other_md(d: Path, limit: int = 300) -> list[Path]:
    out: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(d):
        dirnames[:] = [x for x in dirnames if not x.startswith(".git") and x not in ("node_modules", "__pycache__")]
        out += [Path(dirpath) / n for n in filenames if n.lower().endswith(".md") and (Path(dirpath) != d or n != "SKILL.md")]
        if len(out) >= limit:
            break
    return sorted(out[:limit])


def _words(s: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]{4,}", s.lower())}


def cross_skill_findings(infos: list[dict]) -> list[Finding]:
    """Overlapping descriptions (trigger ambiguity) and duplicate names across roots."""
    out: list[Finding] = []
    by_name: dict[str, list[dict]] = {}
    for i in infos:
        if i.get("name"):
            by_name.setdefault(i["name"], []).append(i)
    for n, g in by_name.items():
        if len(g) > 1:
            same = len({security.read_text(Path(x["path"]) / "SKILL.md") for x in g}) == 1
            out.append(Finding("duplicate-skill-name", f"Skill name {n!r} defined {len(g)} times", "confirmed",
                               "info" if same else "low",
                               ("Identical copies (typically one skill installed for several runtimes); " if same else
                                "Different skills share the name; ") + "which one wins depends on the runtime.",
                               [x["path"] for x in g]))
    items = [(i, _words(i["description"])) for i in infos if i.get("description")]
    for a in range(len(items)):
        for b in range(a + 1, len(items)):
            (ia, wa), (ib, wb) = items[a], items[b]
            if ia.get("name") == ib.get("name") or not wa or not wb:
                continue
            j = len(wa & wb) / len(wa | wb)
            if j >= 0.6:
                out.append(Finding(
                    "description-overlap", f"Descriptions of {ia['name']!r} and {ib['name']!r} overlap ({j:.0%})",
                    "suspected", "low", "High word overlap (Jaccard) can make skill selection ambiguous.",
                    [ia["path"], ib["path"]], "Differentiate the 'when to use' wording."))
    return out


# ---------------------------------------------------------------- agent audit
def audit_agent(p: Path) -> tuple[dict, list[Finding]]:
    text = security.read_text(p)
    fm, body, warns = parse_frontmatter(text)
    ref = str(p)
    info = {"path": ref, "est_tokens_total": est_tokens(text), "name": None, "lines": text.count("\n") + 1}
    f: list[Finding] = []
    if fm is None:
        f.append(Finding("agent-no-frontmatter", "Agent file has no frontmatter", "suspected", "low",
                         "Not recognised as an agent definition (no YAML frontmatter).", [ref]))
        return info, f
    info["name"] = fm.get("name")
    info["description"] = fm.get("description") if isinstance(fm.get("description"), str) else None
    for w in warns:
        f.append(Finding("frontmatter-unparsed", "Frontmatter not fully parsed", "suspected", "low", w, [ref]))
    if not fm.get("name"):
        f.append(Finding("agent-name-missing", "`name` missing", "confirmed", "medium", "", [ref]))
    if not fm.get("description"):
        f.append(Finding("agent-description-missing", "`description` missing", "confirmed", "medium",
                         "Delegation depends on the description.", [ref]))
    if not body.strip():
        f.append(Finding("agent-empty-body", "Agent has no instructions", "confirmed", "high", "", [ref]))
    if not any(k in fm for k in ("tools", "allowed-tools", "tool", "permissions")):
        f.append(Finding("agent-tools-unspecified", "No tool restriction declared", "suspected", "info",
                         "The agent inherits whatever tools the runtime grants.", [ref]))
    if info["est_tokens_total"] > 4000:
        f.append(Finding("agent-prompt-large", f"Agent prompt is about {info['est_tokens_total']} tokens",
                         "suspected", "low", TOKEN_NOTE, [ref]))
    paras = [re.sub(r"\s+", " ", x).strip().lower() for x in re.split(r"\n\s*\n", body)]
    for x in sorted({x for x in paras if len(x) >= 80 and paras.count(x) > 1}):
        f.append(Finding("duplicate-paragraph", "Paragraph repeated within agent", "confirmed", "low",
                         x[:60] + "...", [ref]))
    offset = text.count("\n") - body.count("\n")
    f += instructions.scan(p, body, offset)
    f += security.scan_agent(p, fm, body)
    f += hidden.scan_agent(p, fm, body)
    compat, pf = portability.scan_agent(p, fm, body)
    f += pf
    info.update({"_text": (fm, body), "_compat": compat, "_doc": (p, body, offset), "_paras": _paragraphs(body, offset, ref)})
    return info, f


def _review_queue(infos: list[dict], findings: list[Finding]) -> list[dict]:
    """Deterministic worklist for the semantic review: every skill with a finding, plus large ones."""
    weight = {"critical": 5, "high": 4, "medium": 3, "low": 2, "info": 0}
    queue = []
    for i in infos:
        mine = [f for f in findings if any(str(e).startswith(i["path"]) for e in f.evidence)]
        score = sum(weight.get(f.severity, 0) for f in mine)
        big = i.get("est_tokens_body", 0) > 2000
        if score > 0 or big:
            queue.append({"path": i["path"], "name": i.get("name"), "est_tokens": i["est_tokens_total"],
                          "reasons": sorted({f.id for f in mine if f.severity != "info"} | ({"large-body"} if big else set())),
                          "score": score + (1 if big else 0)})
    return sorted(queue, key=lambda q: (-q["score"], -q["est_tokens"]))


def _cross_owner_duplicates(infos: list[dict]) -> tuple[list[Finding], Metric]:
    """Paragraphs (>= 80 chars) that appear in files of different skills/agents."""
    seen: dict[str, list[tuple[str, str]]] = {}
    for i in infos:
        # identical copies of one skill (installed for several runtimes) are one owner, not a duplication
        root = Path(i["path"])
        owner = str(hash(security.read_text(root / "SKILL.md" if root.is_dir() else root)))
        for norm, loc in i.get("_paras", []):
            seen.setdefault(norm, []).append((owner, loc))
    out, tokens = [], 0
    for norm, locs in sorted(seen.items()):
        if len({o for o, _ in locs}) < 2:
            continue
        tokens += est_tokens(norm) * (len(locs) - 1)
        if len(out) < 10:
            out.append(Finding("context-duplicate-across-files", "Same paragraph in several skills/agents", "confirmed",
                               "low", f"{len(locs)} copies of: {norm[:60]}...", [loc for _, loc in locs][:5],
                               "Keep one copy and reference it."))
    return out, Metric("duplicate_tokens", tokens, "tokens", "estimated", "context_efficiency",
                       label="cross skill/agent duplicates", source="static")


def context_pool(s_infos: list[dict], a_infos: list[dict], threshold: int = CONTEXT_POOL_LARGE_TOKENS) -> tuple[dict, list[Finding]]:
    """Description tokens for the audited pool, per-item shares and lexical description similarity."""
    items = []
    for kind, infos in (("skill", s_infos), ("agent", a_infos)):
        for i in infos:
            name = i.get("name") or i.get("dir_name") or Path(i["path"]).stem
            desc = i.get("description") if isinstance(i.get("description"), str) else ""
            tokens = est_tokens(desc)
            items.append({"kind": kind, "name": str(name), "path": i["path"], "tokens": tokens, "_words": _words(desc)})
    total = sum(x["tokens"] for x in items)
    pairs = []
    for a in range(len(items)):
        for b in range(a + 1, len(items)):
            x, y = items[a], items[b]
            if not x["_words"] or not y["_words"]:
                continue
            j = len(x["_words"] & y["_words"]) / len(x["_words"] | y["_words"])
            if j > 0:
                pairs.append((-j, x["name"], y["name"], x["path"], y["path"]))
    pairs.sort()
    ranked = sorted(items, key=lambda x: (-x["tokens"], x["name"], x["path"]))
    pool = {"skills": len(s_infos), "agents": len(a_infos), "always_loaded_tokens": total, "token_status": "estimated",
            "threshold_tokens": threshold,
            "per_item": [{"kind": x["kind"], "name": x["name"], "path": x["path"], "tokens": x["tokens"],
                          "share": x["tokens"] / total if total else 0.0} for x in ranked],
            "similar_pairs": [{"a": a, "b": b, "a_path": pa, "b_path": pb, "jaccard": round(-j, 3)}
                              for j, a, b, pa, pb in pairs[:POOL_TOP_PAIRS]],
            "similarity_method": "token-set Jaccard of description words (4+ chars); lexical, not semantic",
            "note": f"{TOKEN_NOTE}; the large-pool threshold ({threshold}) is a heuristic, not a documented limit of any runtime"}
    found = []
    if total > threshold:
        found.append(Finding("context-pool-large", f"Always-loaded metadata of {len(items)} skills/agents is about {total} tokens",
                             "suspected", "info",
                             f"Estimated description tokens exceed the configured heuristic of {threshold}. Actual loading depends "
                             "on the runtime; this threshold is not a universal limit.",
                             [x["path"] for x in ranked[:3]],
                             "Check whether every installed skill/agent is needed in this setup; shorten the largest descriptions.",
                             target="pool", verification_method="re-run audit"))
    return pool, found


def audit_paths(skill_dirs: list[Path], agent_files: list[Path], roots: list[Path] | None = None,
                deep: bool = False, pool_threshold: int | None = None) -> dict:
    s_infos, findings, metrics, compat = [], [], [], {}
    for p in broken_symlinks(roots or []):
        findings.append(Finding("broken-symlink", f"Broken symlink: {p.name}", "confirmed", "medium",
                                f"{p} -> {os.readlink(p)} does not exist; anything it should provide is silently missing.",
                                [str(p)], "Remove the link or fix its target."))
    for d in skill_dirs:
        i, f = audit_skill(d)
        if deep:
            i["outline"] = outline(d)
        s_infos.append(i)
        findings += f
    findings += cross_skill_findings(s_infos)
    a_infos, agent_texts = [], {}
    for p in agent_files:
        i, f = audit_agent(p)
        a_infos.append(i)
        findings += f
    for i in s_infos:
        metrics += i.pop("_metrics", [])
        if i.get("_compat") is not None:
            compat[i.get("name") or i["dir_name"]] = i.pop("_compat")
    for i in a_infos:
        if "_text" in i:
            agent_texts[i["path"]] = i.pop("_text")
        if i.get("_compat") is not None:
            key = i.get("name") or Path(i["path"]).stem
            compat[key if key not in compat else f"{key} (agent)"] = i.pop("_compat")
    docs = [i.pop("_doc") for i in s_infos if "_doc" in i] + [i.pop("_doc") for i in a_infos if "_doc" in i]
    findings += instructions.cross_file_conflicts(docs, {Path(i["path"]) for i in a_infos})
    dup, dup_metric = _cross_owner_duplicates(s_infos + a_infos)
    findings += dup
    for i in s_infos + a_infos:
        i.pop("_paras", None)
    if s_infos:
        metrics.append(Metric("always_loaded_tokens_total", sum(i.get("_always", 0) for i in s_infos), "tokens",
                              "estimated", "context_efficiency", label="metadata of all audited skills", source="static"))
    if s_infos or a_infos:
        metrics.append(dup_metric)
    pool, pool_findings = context_pool(s_infos, a_infos, CONTEXT_POOL_LARGE_TOKENS if pool_threshold is None else pool_threshold)
    findings += pool_findings
    for i in s_infos:
        i.pop("_always", None)
    arch_findings, graph = architecture.analyze_agents(a_infos, agent_texts, s_infos)
    findings += arch_findings
    uniq, seen = [], set()
    for x in findings:
        k = (x.id, x.title, x.detail, tuple(x.evidence))
        if k not in seen:
            seen.add(k)
            uniq.append(x)
    sev = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}
    uniq.sort(key=lambda x: (sev.get(x.severity, 9), x.id))
    return {"kind": "audit", "skills": s_infos, "agents": a_infos, "findings": [asdict(x) for x in uniq],
            "review_queue": _review_queue(s_infos, uniq), "token_note": TOKEN_NOTE,
            "metrics": [asdict(m) for m in metrics], "compatibility": compat, "graph": graph,
            "context_pool": pool}
