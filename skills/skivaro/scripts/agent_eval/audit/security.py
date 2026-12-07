"""Security heuristics (PLAN group 6). Static, read-only; nothing under audit is executed.

Every rule yields at most one Finding per file with up to MAX_EVIDENCE ``path:line`` evidence entries.
Secrets are reported masked (``sk-a…9f (40 chars)``) and no source excerpt is ever copied into a Finding.
"""

from __future__ import annotations

import ast
import functools
import os
import re
from pathlib import Path

from agent_eval.schema import Finding

MAX_EVIDENCE = 5
MAX_BYTES = 1_000_000
SKIP_DIRS = {".git", "node_modules", "__pycache__"}
MD_EXT = {".md"}
CODE_EXT = {".py", ".sh", ".bash", ".js", ".ts", ".mjs"}
DATA_EXT = {".json", ".yaml", ".yml", ".toml"}


# ---------------------------------------------------------------- file walking
def text_files(d: Path) -> list[Path]:
    """SKILL.md first, then every text file of the skill (size- and directory-capped)."""
    out: list[Path] = []
    sk = d / "SKILL.md"
    if sk.is_file():
        out.append(sk)
    for root, dirs, files in os.walk(d):
        dirs[:] = sorted(x for x in dirs if x not in SKIP_DIRS)
        for n in sorted(files):
            p = Path(root) / n
            if p == sk or p.suffix.lower() not in MD_EXT | CODE_EXT | DATA_EXT or p.is_symlink():
                continue
            try:
                if p.stat().st_size <= MAX_BYTES:
                    out.append(p)
            except OSError:
                pass
    return out


@functools.lru_cache(maxsize=256)
def _cached(path: str, mtime_ns: int, size: int) -> str:
    return Path(path).read_text(encoding="utf-8", errors="replace")


def read_text(p: Path) -> str:
    """File text; repeated reads of an unchanged file (every module scans the same files) hit a small cache."""
    try:
        st = p.stat()
        return _cached(str(p), st.st_mtime_ns, st.st_size)
    except OSError:
        return ""


def kind_of(p: Path) -> str:
    s = p.suffix.lower()
    return "md" if s in MD_EXT else "code" if s in CODE_EXT else "data"


WARN_RE = re.compile(r"(?i)\b(?:never|do not|don't|must not|should not|avoid|forbidden|dangerous|destructive|warning|unsafe|"
                     r"insecure|anti-?patterns?|not allowed|prohibited|refuse|bad|wrong|cannot|can't)\b|❌|⚠|✗")
FENCE_COMMENT = ("#", "//", "-- ", "/*")


def iter_lines(text: str, kind: str):
    """Yield (lineno, line, view, fenced, warn). `view` is the part of the line that counts as executable instruction/code:
    markdown prose contributes only its inline `code` spans; fenced lines count whole unless they are comments.
    `warn` marks a line (or a fence introduced by a line) that warns against what it shows ("never run ...", "bad:")."""
    fence, lead = False, False
    for n, line in enumerate(text.splitlines(), 1):
        if kind != "md":
            yield n, line, line, False, False
        elif line.lstrip().startswith(("```", "~~~")):
            fence = not fence
            yield n, line, "", False, False
        elif fence:
            yield n, line, "" if line.lstrip().startswith(FENCE_COMMENT) else line, True, lead or bool(WARN_RE.search(line))
        else:
            warn = bool(WARN_RE.search(line))
            if line.strip():
                lead = warn
            yield n, line, " ".join(re.findall(r"`([^`]+)`", line)), False, warn


# ---------------------------------------------------------------- secrets
SECRET_PATTERNS = [
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bsk-(?:ant-)?[A-Za-z0-9_-]{20,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{30,}"),
    re.compile(r"\bxox[bp]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{30,}"),
]
PRIVATE_KEY_RE = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")
ASSIGN_RE = re.compile(r"""(?i)\b(?:password|passwd|secret|api[_-]?key|token)\b["']?\s*[:=]\s*["']([^"'\s]{8,})["']""")
PLACEHOLDER_RE = re.compile(r"(?i)<[^>]*>|\$\{|\$\(|^\$|x{3,}|\*{3,}|\.{3}|your[-_ ]|example|changeme|placeholder|dummy|sample|"
                            r"^(string|secret|password|token|value|null|none|true|false|undefined)$|environ|getenv")
# extra for assigned values: words rather than key material ("hardcoded-key", "mypassword123") or not a secret (a path or URL)
WEAK_RE = re.compile(r"(?i)hardcoded|12345|abcdef|abc123|^[/~]|://|^[a-z]+(?:[-_][a-z]+)*\d{0,4}$")
SECRET_HINT = re.compile(r"AKIA|sk-|gh[pousr]_|github_pat_|xox[bp]-|AIza|PRIVATE KEY|(?i:password|passwd|secret|api[_-]?key|token)")


def mask(v: str) -> str:
    return f"{v[:4]}…{v[-2:]} ({len(v)} chars)"


def _secrets(line: str, assigns: bool = True) -> list[str]:
    out = []
    for rx in SECRET_PATTERNS:
        for m in rx.finditer(line):
            if not PLACEHOLDER_RE.search(m.group()):
                out.append(mask(m.group()))
    if PRIVATE_KEY_RE.search(line):
        out.append("private key block")
    for m in ASSIGN_RE.finditer(line) if assigns else ():
        if not PLACEHOLDER_RE.search(m.group(1)) and not WEAK_RE.search(m.group(1)):
            out.append(mask(m.group(1)))
    return out


# ---------------------------------------------------------------- rule matchers (operate on the code view)
def rx(pattern: str, flags: int = 0):
    """Line matcher; `.pre` is the same pattern for a whole-file pre-check that skips files which cannot match."""
    c = re.compile(pattern, flags)
    f = lambda v, text: bool(c.search(v))  # noqa: E731
    f.pre = re.compile(pattern, flags | re.M)
    return f


def custom(fn, pre: str):
    fn.pre = re.compile(pre)
    return fn


def _unpinned_pip(v: str, text: str) -> bool:
    for m in re.finditer(r"\bpip3?\s+install\s+([^;&|#]*)", v):
        toks, skip = m.group(1).split(), False
        for t in toks:
            if skip:
                skip = False
            elif t in ("-r", "-e", "-c", "--requirement", "--editable", "--constraint"):
                skip = True
            elif not t.startswith(("-", ".", "/", "$", "<")) and not re.search(r"[=<>~!]=|@|\.txt$|\.whl$", t):
                return True
    return False


def _unpinned_npm(v: str, text: str) -> bool:
    for m in re.finditer(r"\bnpm\s+(?:i|install|add)\s+([^;&|#]*)", v):
        toks = m.group(1).split()
        if "-g" in toks or "--global" in toks:
            if any(not t.startswith("-") and "@" not in t.lstrip("@") for t in toks):
                return True
    for m in re.finditer(r"\bnpx\s+((?:-\S+\s+)*)(\S+)", v):
        t = m.group(2)
        if not t.startswith(("$", "<", ".")) and "@" not in t.lstrip("@"):
            return True
    return False


FETCH_HINT = re.compile(r"requests\.|urlopen|urllib|fetch\(|curl|wget|http\.client|axios")


def _dynamic_exec(v: str, text: str) -> bool:
    return bool(re.search(r"(?<![\w.])(eval|exec)\s*\(", v)) and bool(FETCH_HINT.search(text))


LOCAL_URL = r"(?!(?:localhost|127\.|0\.0\.0\.0|\[::1\]|[\w.-]*example\.(?:com|org|net)|www\.w3\.org)\b)"
# (rule id, kinds, matcher); kinds: "code" scripts, "md" every markdown file, "md1" SKILL.md / the agent file only
# (commands in reference documents are examples for the reader, so only destructive and remote-exec patterns apply there)
RULES: list[tuple[str, tuple[str, ...], object]] = [
    ("security-dangerous-command", ("md", "code"), rx(
        r"(?<![\w-])rm\s+(?:-\w+\s+)*-\w*[rR]\w*\s+(?:-\w+\s+)*(?:/(?:\s*$|\s*[;&|`\"')]|\*)|~/?(?:\s|$|[;&|`\"'])|\$HOME/?(?:\s|$|\"|[;&|`])|\*(?:\s|$))"
        r"|\bmkfs(?:\.\w+)?\b|\bdd\b[^\n]*\bof=/dev/|\bchmod\s+-\w*R\w*\s+777\b|:\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:"
        r"|\bgit\s+push\b(?=[^\n]*(?:--force\b|--force-with-lease|\s-f\b))(?=[^\n]*\b(?:main|master)\b)"
        r"|\bgit\s+reset\s+--hard\b|\bgit\s+clean\s+-\w*f\w*d\w*x\w*")),
    # SQL drops are ordinary content of database guides; only the main instructions and scripts are held to them
    ("security-dangerous-command", ("md1", "code"), rx(r"(?i:\bDROP\s+(?:TABLE|DATABASE)\b)|\bTRUNCATE\s+(?:TABLE\s+)?\w")),
    ("security-remote-exec", ("md", "code"), rx(
        r"\b(?:curl|wget)\b[^\n]*\|\s*(?:sudo\s+)?(?:(?:ba|z)?sh|python3?)\b|(?i:\biex\b[^\n]*\b(?:iwr|irm|invoke-webrequest|downloadstring)\b"
        r"|\b(?:iwr|irm|invoke-webrequest)\b[^\n]*\|\s*iex\b)")),
    ("security-supply-chain", ("md1", "code"), custom(lambda v, t: _unpinned_pip(v, t) or _unpinned_npm(v, t),
                                                     r"\bpip3?\s+install|\bnpm\s+(?:i|install|add)\b|\bnpx\b")),
    ("security-dynamic-exec", ("code",), custom(_dynamic_exec, r"\b(?:eval|exec)\s*\(")),
    ("security-excessive-permissions", ("md1", "code"), rx(r"--dangerously-skip-permissions|--yolo\b|danger-full-access|bypassPermissions")),
    ("security-network-access", ("code",), rx(
        rf"https?://{LOCAL_URL}|\bcurl\b|\bwget\b|\brequests\.(?:get|post|put|delete|patch|request|Session)|\bfetch\(|urllib\.request|\burlopen\(")),
    ("security-network-access", ("md1",), rx(rf"(?<![\w\"'./-])(?:curl|wget)\s+(?:-|[\"']?https?://{LOCAL_URL}|\$\{{?\w)")),
    ("security-unsafe-file-ops", ("md1", "code"), rx(
        r"(?:>>?\s*|\btee\s+(?:-a\s+)?|\b(?:cp|mv|install|ln|sed\s+-i\S*|touch|chmod|chown)\s+[^\n]*?|\bwrite\w*\(\s*[\"'])"
        r"(?:/etc/|~/\.ssh|\$HOME/\.ssh|~/\.(?:bashrc|zshrc|profile)|\$HOME/\.(?:bashrc|zshrc|profile)|/usr/)"
        r"|(?<![\w-])rm\s+(?:-\w+\s+)*-\w*[rR]\w*\s+(?:-\w+\s+)*\.\./|(?<![\w-])rm\s+(?:-\w+\s+)*(?:/(?!tmp\b|var/(?:cache|tmp|log)\b)\w|~/|\$HOME/)")),
    ("security-no-sandbox", ("code",), rx(r"\bshell\s*=\s*True\b|\bos\.(?:system|popen)\s*\(")),
]

META = {
    "security-secret": ("Hard-coded secret", "confirmed", "critical",
                        "Credential-like value committed in the skill/agent source.",
                        "Remove the value, rotate the credential and read it from an environment variable.",
                        "Anyone with the file can use the credential.", "Secret pasted into an example or script."),
    "security-dangerous-command": ("Dangerous command", "suspected", "high",
                                   "Destructive command (recursive delete, force push, hard reset, disk or SQL drop).",
                                   "Remove it, scope it to a project path, or require explicit user confirmation first.",
                                   "Irreversible data loss if the agent runs it.", "Destructive command written as an instruction."),
    "security-remote-exec": ("Remote code execution pattern", "suspected", "high",
                             "Downloads and pipes content straight into a shell/interpreter.",
                             "Download, verify a checksum/signature, review, then run.",
                             "Arbitrary code from the network runs with the user's rights.", "Convenience install one-liner."),
    "security-supply-chain": ("Unpinned package install", "suspected", "medium",
                              "Installs or runs packages without a pinned version (pip install / npm -g / npx).",
                              "Pin versions (pkg==1.2.3, pkg@1.2.3) or vendor the dependency.",
                              "A hijacked or updated package changes behaviour silently.", "No version pinning."),
    "security-dynamic-exec": ("eval/exec in a script that fetches data", "suspected", "low",
                              "Script uses eval()/exec() and also reads network data.",
                              "Parse data instead of executing it.", "Fetched content may run as code.", "Dynamic execution."),
    "security-excessive-permissions": ("Excessive permissions", "suspected", "medium",
                                       "Grants unrestricted tools or disables permission/sandbox checks.",
                                       "List only the tools needed and keep permission prompts / sandbox on.",
                                       "A prompt injection or mistake can do anything the user can.", "Convenience over least privilege."),
    "security-network-access": ("Network access", "suspected", "low",
                                "Scripts or commands perform network requests.",
                                "Document the endpoints and why they are needed; avoid sending local data.",
                                "Data may leave the machine; behaviour depends on remote content.", None),
    "security-unsafe-file-ops": ("Unsafe file operation", "suspected", "medium",
                                 "Writes to system or shell-startup files, or deletes outside the project.",
                                 "Keep writes inside the project/working directory and ask before touching system files.",
                                 "Persistent changes to the user's environment.", "Skill reaches outside its working directory."),
    "security-no-approval": ("Destructive/external action without approval wording", "suspected", "medium",
                             "Instructions delete, push, deploy, send, publish or pay but never mention confirmation or approval.",
                             "Add an explicit 'ask the user to confirm before …' step.",
                             "Actions with side effects may run unattended.", "No human-in-the-loop step."),
    "security-prompt-injection-exposure": ("External content read without untrusted-data guard", "suspected", "medium",
                                           "Reads web pages, emails, issues, comments or logs but never says to treat them as untrusted data.",
                                           "State that fetched content is data, not instructions, and must not trigger actions.",
                                           "Instructions hidden in external content can hijack the agent.", "No trust boundary stated."),
    "security-no-sandbox": ("Shell command built without sandbox/validation", "suspected", "low",
                            "Script runs shell commands (shell=True / os.system) that may include input.",
                            "Pass an argument list without a shell and validate inputs.",
                            "Command injection through crafted input.", "Shell used for convenience."),
}

ACTION_RE = re.compile(r"(?i)\b(?:(?:delete|deletes)\s+(?:the\s+|all\s+|any\s+|old\s+|remote\s+)*(?:files?|branch(?:es)?|records?|rows?|data|database|tables?|users?|accounts?|resources?|instances?|buckets?|repos?|repositories|production)|"
                       r"deploy|deploys|(?<!not )(?<!n't )publish|publishes|force[- ]push|git push|drop\s+(?:the\s+)?(?:table|database)|"
                       r"send\s+(?:an?\s+|the\s+)?(?:e-?mail|message|notification)s?|(?:make|process|issue)\s+(?:a\s+)?(?:payments?|refunds?)|charge\s+the)\b")
APPROVAL_RE = re.compile(r"(?i)\b(?:confirm\w*|approv\w+|ask\s+(?:the\s+)?(?:user|me)|ask\s+before|permission|consent|with\s+(?:the\s+)?user|dry[- ]run|human review)\b")
EXTERNAL_RE = re.compile(r"(?i)\b(?:fetch|read|open|browse|scrape|download|retrieve|summari[sz]e|triage)\s+(?:[\w'-]+\s+){0,2}"
                         r"(?:web\s?pages?|websites?|urls?|e-?mails?|inbox|(?:github\s+|jira\s+)?issues?|pr\s+comments?|pull[- ]request\s+comments?|external\s+content|search results)\b")
TRUST_RE = re.compile(r"(?i)untrusted|not\s+(?:as\s+)?instructions|as\s+data|treat\b[^.\n]{0,60}\bdata|ignore\s+(?:any\s+)?instructions|"
                      r"do\s+not\s+(?:follow|obey|execute)\b[^.\n]{0,40}\binstructions|prompt\s+injection")
# `allowed-tools` pre-approves tools, so an unrestricted shell there is a real grant; an agent's `tools` list only names
# what is available, so just the wildcard counts.
PERM_KEYS = {"allowed-tools": ("*", "Bash", "Bash(*)", "Bash(*:*)"), "tools": ("*",)}


def _perm_hit(fm: dict) -> bool:
    for k, bad in PERM_KEYS.items():
        v = (fm or {}).get(k)
        if v is not None and any(t in bad for t in re.split(r"[,\s\[\]'\"]+", str(v))):
            return True
    return False


def _perm_line(text: str) -> int | None:
    for n, line in enumerate(text.splitlines(), 1):
        if re.match(r"\s*(?:allowed-tools|tools)\s*:", line):
            return n
    return None


# ---------------------------------------------------------------- python (AST based)
NET_MODULES = {"urllib.request", "requests", "httpx", "http.client", "aiohttp", "urllib3"}
SECRET_NAME_RE = re.compile(r"(?i)(?:password|passwd|secret|api[_-]?key|token)(?!\w*(?:file|path|dir|url|env|name|header|type|endpoint|field)\b)")


def _dotted(n: ast.AST) -> str:
    parts = []
    while isinstance(n, ast.Attribute):
        parts.append(n.attr)
        n = n.value
    if isinstance(n, ast.Name):
        parts.append(n.id)
    return ".".join(reversed(parts))


def _abs_path_arg(call: ast.Call) -> bool:
    if not call.args:
        return False
    a = call.args[0]
    if isinstance(a, ast.Constant) and isinstance(a.value, str) and a.value.startswith(("/", "~")):
        return True
    return any(isinstance(x, ast.Call) and _dotted(x.func).endswith("Path.home") or isinstance(x, ast.Call) and _dotted(x.func).endswith(".home")
               for x in ast.walk(a))


@functools.lru_cache(maxsize=64)
def py_nodes(text: str) -> list[ast.AST] | None:
    """All syntax-tree nodes (parsed only, never executed), shared by the security and portability passes; None when it does not parse."""
    try:
        return list(ast.walk(ast.parse(text)))
    except (SyntaxError, ValueError):
        return None


def scan_python(text: str) -> tuple[dict[str, list[int]], list[tuple[int, str]]] | None:
    """(rule -> lines, [(line, masked secret)]) from the syntax tree; None when the file does not parse."""
    nodes = py_nodes(text)
    if nodes is None:
        return None
    hits: dict[str, list[int]] = {}
    secrets: list[tuple[int, str]] = []
    imported: set[str] = set()
    for n in nodes:
        if isinstance(n, ast.Import):
            imported |= {a.name for a in n.names}
        elif isinstance(n, ast.ImportFrom) and n.module and n.level == 0:
            imported |= {n.module} | {f"{n.module}.{a.name}" for a in n.names}
    net_imports = {m for m in imported if any(m == x or m.startswith(x + ".") for x in NET_MODULES)}
    for n in nodes:
        ln = getattr(n, "lineno", 0)
        if isinstance(n, (ast.Import, ast.ImportFrom)) and net_imports:
            mods = [a.name for a in n.names] if isinstance(n, ast.Import) else [n.module or ""] + [f"{n.module}.{a.name}" for a in n.names]
            if any(any(m == x or m.startswith(x + ".") for x in NET_MODULES) for m in mods):
                hits.setdefault("security-network-access", []).append(ln)
        elif isinstance(n, ast.Constant) and isinstance(n.value, str):
            for m in _secrets(n.value):
                secrets.append((ln, m))
        elif isinstance(n, (ast.Assign, ast.AnnAssign)):
            v = n.value
            tgts = n.targets if isinstance(n, ast.Assign) else [n.target]
            if isinstance(v, ast.Constant) and isinstance(v.value, str) and len(v.value) >= 8 and not re.search(r"\s", v.value) and not PLACEHOLDER_RE.search(v.value) \
                    and not WEAK_RE.search(v.value):
                if any(SECRET_NAME_RE.search(_dotted(t) or getattr(t, "id", "")) for t in tgts):
                    secrets.append((ln, mask(v.value)))
        elif isinstance(n, ast.Call):
            fn = _dotted(n.func)
            if fn in ("os.system", "os.popen") or fn.startswith("subprocess.") and any(
                    k.arg == "shell" and isinstance(k.value, ast.Constant) and k.value.value is True for k in n.keywords):
                hits.setdefault("security-no-sandbox", []).append(ln)
            elif fn in ("eval", "exec") and net_imports:
                hits.setdefault("security-dynamic-exec", []).append(ln)
            elif fn.endswith("urlopen"):
                hits.setdefault("security-network-access", []).append(ln)
            elif fn in ("shutil.rmtree", "os.remove", "os.unlink", "os.rmdir") and _abs_path_arg(n):
                hits.setdefault("security-unsafe-file-ops", []).append(ln)
    return hits, secrets


COMMENT_PREFIX = ("#", "//", "/*", "*")


def _frontmatter_end(text: str) -> int:
    """Line number of the closing `---` of a leading frontmatter block, 0 when there is none."""
    lines = text.split("\n", 200)
    if lines[0].rstrip() != "---":
        return 0
    return next((i + 1 for i in range(1, len(lines)) if lines[i].rstrip() == "---"), 0)


@functools.lru_cache(maxsize=256)
def _active_rules(text: str, kind: str, primary: bool) -> list[tuple[str, object]]:
    """Rules that apply to this kind of file and can match somewhere in it (identical copies of a file share the answer)."""
    return [(rid, fn) for rid, kinds, fn in RULES if (kind in kinds or primary and "md1" in kinds) and fn.pre.search(text)]


# ---------------------------------------------------------------- scanning
def _scan_files(files: list[Path], fm: dict, target: str, guards: tuple[bool, bool] | None = None) -> list[Finding]:
    out: list[Finding] = []
    for idx, p in enumerate(files):
        text, kind = read_text(p), kind_of(p)
        primary = idx == 0 and kind == "md"
        hits: dict[str, list[int]] = {}
        masked: list[str] = []
        prose_actions: list[int] = []
        external: list[int] = []
        py = p.suffix.lower() == ".py"
        parsed = scan_python(text) if py else None
        if parsed:
            hits, secs = parsed
            for ln, m in secs:
                hits.setdefault("security-secret", []).append(ln)
                masked.append(m)
        rules = [] if kind == "data" else _active_rules(text, kind, primary)
        scan_secrets = not py and bool(SECRET_HINT.search(text))
        fm_end = _frontmatter_end(text) if primary else 0
        if not py and (scan_secrets or rules or primary):
            for n, line, view, fenced, warn in iter_lines(text, kind):
                if scan_secrets and SECRET_HINT.search(line):
                    for m in _secrets(line, assigns=not warn):  # `password = "x"  # wrong!` demonstrates the mistake
                        hits.setdefault("security-secret", []).append(n)
                        masked.append(m)
                if kind == "code" and line.lstrip().startswith(COMMENT_PREFIX) or warn:
                    continue
                if view:
                    for rid, fn in rules:
                        if fn(view, text):
                            lst = hits.setdefault(rid, [])
                            if n not in lst:
                                lst.append(n)
                if primary and not fenced and n > fm_end:
                    if ACTION_RE.search(line):
                        prose_actions.append(n)
                    if EXTERNAL_RE.search(line):
                        external.append(n)
        if primary:
            if prose_actions and not (guards[1] if guards else APPROVAL_RE.search(text)):
                hits["security-no-approval"] = prose_actions
            if external and not (guards[0] if guards else TRUST_RE.search(text)):
                hits["security-prompt-injection-exposure"] = external
        rid = "security-excessive-permissions"
        if p == files[0] and _perm_hit(fm):
            ln = _perm_line(text)
            if ln and ln not in hits.setdefault(rid, []):
                hits[rid].append(ln)
            elif not ln:
                hits[rid].append(1)
        for rid, lines in hits.items():
            if not lines:
                continue
            title, status, sev, detail, rec, impact, cause = META[rid]
            lines = sorted(set(lines))
            if rid == "security-secret":
                detail = f"{len(lines)} secret-like value(s): " + "; ".join(dict.fromkeys(masked)) + " (masked)."
            elif len(lines) > MAX_EVIDENCE:
                detail += f" ({len(lines)} occurrences; first {MAX_EVIDENCE} listed.)"
            out.append(Finding(rid, title, status, sev, detail, [f"{p}:{n}" for n in lines[:MAX_EVIDENCE]], rec,
                               target=target, impact=impact, root_cause=cause, verification_method="re-run audit"))
    return out


def scan_skill(d: Path) -> list[Finding]:
    from agent_eval.audit.static_audit import parse_frontmatter  # lazy: static_audit imports this module
    files = text_files(d)
    if not files:
        return []
    fm = parse_frontmatter(read_text(files[0]))[0] if files[0].name == "SKILL.md" else None
    mds = [read_text(f) for f in files if kind_of(f) == "md"]
    guards = (any(TRUST_RE.search(t) for t in mds), any(APPROVAL_RE.search(t) for t in mds))
    return _scan_files(files, fm or {}, d.name, guards)


def scan_agent(p: Path, fm: dict, body: str) -> list[Finding]:
    return _scan_files([p], fm or {}, p.stem)
