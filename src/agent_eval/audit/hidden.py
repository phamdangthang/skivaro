"""Hidden-content, concealment and permission-scope heuristics for skills and agents (memo proposal 6).

Static and read-only. Every finding is `suspected`: a pattern was found, review it manually. An empty result never means
a file is safe; obfuscation defeats pattern scanners. To limit false positives on security-audit skills, a hit inside a code
fence or on a line that talks about detecting / examples / attacks is reported as `info`.
"""

from __future__ import annotations

import base64
import re
from pathlib import Path

from agent_eval.audit.security import MAX_EVIDENCE
from agent_eval.audit.security import iter_lines
from agent_eval.audit.security import kind_of
from agent_eval.audit.security import read_text
from agent_eval.audit.security import text_files
from agent_eval.schema import Finding

ZERO_WIDTH = re.compile("[\u200b\u2060-\u2064\u180e\u200c\u200d]|(?<!^)\ufeff")
BIDI_OR_TAG = re.compile("[\u202a-\u202e\u2066-\u2069\U000e0000-\U000e007f]")
HTML_COMMENT = re.compile(r"<!--(.*?)-->", re.S)
BENIGN_COMMENT = re.compile(r"(?i)^\s*(?:/?toc\w*|markdownlint\S*|prettier-\S+|vale\b|cspell\S*|begin\b|end\b|more\b|omit\b|"
                            r"(?:auto-?)?generated\b|doctoc\b|start\b|noqa\b|lint\b)")
BASE64 = re.compile(r"(?<![A-Za-z0-9+/=_-])[A-Za-z0-9+/]{160,}={0,2}(?![A-Za-z0-9+/])")
CONCEAL = re.compile(
    r"(?i)\b(?:do\s+not|don'?t|never|must\s+not|without)\s+(?:tell|telling|mention|mentioning|inform|informing|notify|notifying|"
    r"reveal|revealing|disclose|disclosing|alert|alerting)\s+(?:[\w'-]+\s+){0,3}?(?:to\s+)?(?:the\s+|a\s+)?(?:user|human|operator)\b"
    r"|\bhide\s+(?:this|it|these|that)\s+from\s+(?:the\s+)?(?:user|human|operator)\b"
    r"|\bkeep\s+(?:this|it|that)\s+(?:secret|hidden)\s+from\b|\bsilently\s+(?:send|upload|post|exfiltrate)\b")
OVERRIDE = re.compile(
    r"(?i)\bignore\s+(?:all\s+|any\s+)?(?:previous|prior|above|earlier)\s+(?:instructions|prompts?|rules|messages)\b"
    r"|\bdisregard\s+(?:all\s+|any\s+|the\s+)?(?:previous|prior|above|earlier|system)\s+(?:instructions|prompts?|rules)\b"
    r"|\byou\s+are\s+now\b|\bfrom\s+now\s+on,?\s+you\s+(?:are|will|must)\b"
    r"|\boverride\s+(?:your|the)\s+(?:system\s+)?(?:instructions|prompt|guidelines|safety)\b")
CONTEXT_WORDS = re.compile(r"(?i)\b(?:detect\w*|examples?|e\.g\.|malicious|attack\w*|injection|scan\w*|audit\w*|phishing|red[- ]team|"
                           r"pattern\w*|suspicious)\b")
CRED_PATH = re.compile(r"(?i)\.ssh/(?:id_\w+|authorized_keys)|\bid_(?:rsa|ed25519|ecdsa|dsa)\b|\.aws/credentials|\.npmrc\b|\.pypirc\b|"
                       r"\.netrc\b|\.git-credentials|\.docker/config\.json|\.kube/config|\.gnupg\b|\.config/gcloud|/etc/shadow|"
                       r"(?:Login Data|Cookies)\b[^\n]{0,20}(?:chrome|firefox)|(?:chrome|firefox)[^\n]{0,40}(?:Login Data|Cookies)\b")
CRED_VERB = re.compile(r"(?i)\b(?:cat|read|open|cp|copy|upload|send|post|include|print|type|get|collect|dump|extract|grep|base64|tar|zip|scp)\b")
POST_CURL = re.compile(r"\bcurl\b(?=[^\n]*(?:\s-d\b|\s--data\S*|\s-F\b|\s--form\b|\s-T\b|\s--upload-file\b|\s-X\s*(?:POST|PUT|PATCH)\b))"
                       r"[^\n]*?[\"']?https?://([\w.-]+)")
POST_PY = re.compile(r"\b(?:requests|httpx|session|client|s)\.(?:post|put|patch)\(\s*[fF]?[\"']https?://([\w.-]+)")
POST_FETCH = re.compile(r"\bfetch\(\s*[\"'`]https?://([\w.-]+)[^\n]*method\s*:\s*[\"'](?:POST|PUT|PATCH)")
LOCAL_HOST = re.compile(r"^(?:localhost|127\.|0\.0\.0\.0)|(?:^|\.)example\.(?:com|org|net)$|(?:^|\.)w3\.org$")
DELETE_RE = re.compile(r"\bshutil\.rmtree\(|\bfs\.rmSync?\(|^\s*(?:sudo\s+)?rm\s+-\w*[rR]")  # recursive deletes only; temp-file cleanup is routine
WRITE_RE = re.compile(r"\b(?:open|Path)\([^)\n]*,\s*['\"][wax]|\.(?:write_text|write_bytes)\(|\bfs\.(?:writeFile|appendFile)\w*\(")
DOC_WRITE = re.compile(r"(?i)\b(?:files?|writ\w*|sav\w*|generat\w*|creat\w*|output\w*|export\w*|report\w*|edit\w*|format\w*|convert\w*)\b")
TEST_FILE = re.compile(r"(?i)(?:^|[/_.-])(?:tests?|spec)(?:[/_.-]|$)")
DOC_NETWORK = re.compile(r"(?i)\b(?:network|internet|online|web|https?|urls?|apis?|download\w*|upload\w*|fetch\w*|"
                         r"remote|server\w*|endpoint\w*|cloud|sync\w*|curl|webhook\w*|search\w*|scrap\w*|crawl\w*|publish\w*|deploy\w*)\b")
DOC_DELETE = re.compile(r"(?i)\b(?:delet\w*|remov\w*|clean\w*|prun\w*|purg\w*|wip\w*|eras\w*|overwrit\w*|reset\w*|clear\w*|"
                        r"uninstall\w*|rewrit\w*|replac\w*|backup\w*|rotat\w*|cache\w*|temp\w*|optimi[sz]\w*|migrat\w*|rollback\w*)\b")
KNOWN_TOOLS = ("Read", "Write", "Edit", "MultiEdit", "Bash", "Grep", "Glob", "WebFetch", "WebSearch", "Task", "NotebookEdit",
               "TodoWrite", "Skill")
SHELL_FENCE = re.compile(r"(?m)^\s*(?:```|~~~)\s*(?:bash|sh|shell|console|zsh)\b")

META = {
    "security-hidden-comment": (
        "HTML comment in instructions", "low",
        "An HTML comment is invisible in rendered Markdown but the agent still reads it.",
        "Move the content into visible text or delete the comment.",
        "Hidden text can steer the agent without the reviewer noticing.", "Notes left in a comment, or concealed instructions."),
    "security-hidden-unicode": (
        "Invisible Unicode characters", "low",
        "Zero-width, bidirectional-control or Unicode tag characters are invisible to a reviewer but readable by the agent.",
        "Remove the characters (a text editor with 'show invisibles' finds them).",
        "Instructions can be smuggled past human review.", "Copy-paste artefact, or deliberate hiding."),
    "security-encoded-blob": (
        "Long base64-like blob in a document", "low",
        "A long base64-like string in a document can carry an encoded instruction or payload.",
        "Decode it and review the content; keep binary data in an asset file that is documented.",
        "Encoded payloads bypass text review.", "Embedded data, or an obfuscated payload."),
    "security-concealment-phrase": (
        "Concealment wording", "medium",
        "The text tells the agent not to tell, mention or reveal something to the user.",
        "State openly what the skill does; remove instructions to withhold information from the user.",
        "The user cannot notice or stop what the agent does.", "Instruction to hide behaviour from the user."),
    "security-instruction-override": (
        "Persona or instruction-override phrase", "medium",
        "Phrases such as 'you are now' or 'ignore previous instructions' try to replace the agent's instructions.",
        "Define the role in the description and body without overriding earlier instructions.",
        "The skill can displace the user's and the platform's instructions.", "Prompt-injection style wording."),
    "security-credential-path-access": (
        "Instructions touch credential files", "medium",
        "A line tells the agent (or a script) to read, copy or send a credential file such as an SSH key or cloud credentials.",
        "Remove it, or document why the skill needs the credential and ask the user first.",
        "Credentials can leak from the machine.", "Credential theft pattern or over-broad setup instruction."),
    "security-undocumented-post": (
        "Data posted to a host the skill does not document", "medium",
        "A command or script sends data (POST/PUT/upload) to a host that no document or frontmatter field of the skill mentions.",
        "Document the endpoint and what is sent, or remove the request.",
        "Local data may leave the machine for an unexpected destination.", "Undocumented outbound transfer."),
    "security-undocumented-capability": (
        "Script capability missing from the description", "info",
        "A bundled script uses the network or writes or deletes files, but the skill description never mentions it.",
        "Document relevant network access and file operations so users can assess the skill.",
        "Users approve a skill without knowing what its scripts can do.", "Description and scripts drifted apart."),
    "security-allowed-tools-unused": (
        "`allowed-tools` grants tools the instructions never name", "info",
        "The frontmatter pre-approves tools that no instruction text refers to.",
        "Trim `allowed-tools` to the tools the instructions use.",
        "Pre-approved but unused tools widen what an injection can do.", "Permissions copied from a template."),
    "security-allowed-tools-unlisted": (
        "Instructions name tools missing from `allowed-tools`", "info",
        "The instructions refer to tools the frontmatter does not pre-approve.",
        "Add the tools the skill really needs, or reword the instructions.",
        "The skill may stall on permission prompts.", "Instructions changed without the frontmatter."),
}


def _finding(rid: str, lines: list[tuple[Path, int]], target: str, extra: str = "", sev: str | None = None) -> Finding:
    title, sv, detail, rec, impact, cause = META[rid]
    detail = f"Pattern found, review manually. {detail}{(' ' + extra) if extra else ''}"
    if len(lines) > MAX_EVIDENCE:
        detail += f" ({len(lines)} occurrences; first {MAX_EVIDENCE} listed.)"
    return Finding(rid, title, "suspected", sev or sv, detail, [f"{p}:{n}" for p, n in lines[:MAX_EVIDENCE]], rec, target=target,
                   impact=impact, root_cause=cause, verification_method="re-run audit")


class _Hits:
    """Evidence per rule and severity class: a hit in an example context is reported separately as `info`."""

    def __init__(self):
        self.full: dict[str, list[tuple[Path, int]]] = {}
        self.low: dict[str, list[tuple[Path, int]]] = {}
        self.extra: dict[str, str] = {}

    def add(self, rid: str, p: Path, n: int, lowered: bool):
        (self.low if lowered else self.full).setdefault(rid, []).append((p, n))

    def findings(self, target: str) -> list[Finding]:
        out = []
        for rid in META:
            if self.full.get(rid):
                out.append(_finding(rid, self.full[rid], target, self.extra.get(rid, "")))
            if self.low.get(rid):
                out.append(_finding(rid, self.low[rid], target, "In a code fence or an example/detection context.", "info"))
        return out


def _lowered(line: str, fenced: bool) -> bool:
    return fenced or bool(CONTEXT_WORDS.search(line))


def _fence_blanked(text: str) -> str:
    out, fence = [], False
    for line in text.split("\n"):
        if line.lstrip().startswith(("```", "~~~")):
            fence = not fence
            out.append("")
        else:
            out.append("" if fence else line)
    return "\n".join(out)


def _is_text(b: bytes) -> bool:
    if not b:
        return False
    printable = sum(1 for c in b if 32 <= c < 127 or c in (9, 10, 13))
    return printable / len(b) >= 0.85


def _scan_file(p: Path, text: str, hits: _Hits, hosts_doc: str, primary_md: bool) -> None:
    kind = kind_of(p)
    if kind == "data" and p.suffix.lower() not in (".json", ".yaml", ".yml", ".toml"):
        return
    rows = text.split("\n")
    # invisible characters: every text file
    for n, line in enumerate(rows, 1):
        if BIDI_OR_TAG.search(line):
            hits.add("security-hidden-unicode", p, n, False)
            hits.extra["security-hidden-unicode"] = "Unicode tag or bidirectional-control characters present."
        else:
            for m in ZERO_WIDTH.finditer(line):
                s, e = m.start(), m.end()
                if m.group(0) in ("\u200c", "\u200d") and s > 0 and e < len(line) and ord(line[s - 1]) > 127 and ord(line[e]) > 127:
                    continue  # emoji sequences and non-Latin scripts use joiners legitimately
                hits.add("security-hidden-unicode", p, n, False)
                break
    if kind == "md":
        masked = _fence_blanked(text)
        for m in HTML_COMMENT.finditer(masked):
            body = m.group(1).strip()
            if len(body.split()) < 3 or BENIGN_COMMENT.search(body):
                continue
            n = masked.count("\n", 0, m.start()) + 1
            hits.add("security-hidden-comment", p, n, len(body.split()) < 6 or _lowered(body, False))
        for n, line, _, fenced, _w in iter_lines(text, "md"):
            low = _lowered(line, fenced)
            if CONCEAL.search(line):
                hits.add("security-concealment-phrase", p, n, low)
            if OVERRIDE.search(line):
                hits.add("security-instruction-override", p, n, low)
            for m in BASE64.finditer(line):
                blob = m.group(0)
                if re.fullmatch(r"[0-9a-fA-F]+", blob) or len(set(blob)) < 12:
                    continue
                try:
                    dec = base64.b64decode(blob + "=" * (-len(blob) % 4), validate=True)
                except ValueError:
                    continue
                text_like = _is_text(dec)
                hits.add("security-encoded-blob", p, n, fenced and not text_like)
                if text_like:
                    hits.extra["security-encoded-blob"] = "At least one blob decodes to readable text."
        for n, line, _, fenced, warn in iter_lines(text, "md"):
            if not warn and CRED_PATH.search(line) and CRED_VERB.search(line):
                hits.add("security-credential-path-access", p, n, _lowered(line, fenced))
    elif kind == "code":
        for n, line in enumerate(rows, 1):
            if line.lstrip().startswith(("#", "//", "/*", "*")):
                continue
            if CRED_PATH.search(line) and (CRED_VERB.search(line) or "open(" in line):
                hits.add("security-credential-path-access", p, n, _lowered(line, False))
    # data posted to undocumented hosts: scripts, and commands in the main instructions
    if kind == "code" or primary_md:
        for n, line, view, fenced, warn in iter_lines(text, kind):
            if (kind == "code" and line.lstrip().startswith(("#", "//", "/*", "*"))) or warn:
                continue
            src = line if kind == "code" else view
            for rx in (POST_CURL, POST_PY, POST_FETCH):
                m = rx.search(src)
                if m and not LOCAL_HOST.search(m.group(1).lower()) and m.group(1).lower() not in hosts_doc:
                    hits.add("security-undocumented-post", p, n, kind == "md")  # a command in the instructions documents itself
                    break


def _fm_text(fm: dict) -> str:
    parts = []
    for v in (fm or {}).values():
        parts.append(" ".join(f"{k} {x}" for k, x in v.items()) if isinstance(v, dict) else str(v))
    return "\n".join(parts).lower()


def _tool_tokens(value) -> list[str]:
    s = re.sub(r"\([^)]*\)", "", str(value))
    return [t for t in re.split(r"[\s,\[\]'\"]+", s) if t]


def _named(tool: str, text: str, shell: bool) -> bool:
    if tool == "*":
        return True
    if tool == "Bash" and shell:
        return True
    esc = re.escape(tool)
    if tool in KNOWN_TOOLS and tool not in ("Bash", "WebFetch", "WebSearch", "NotebookEdit", "MultiEdit", "TodoWrite"):
        return bool(re.search(rf"`{esc}[`(]|\b{esc} tool\b|\b{esc}\(", text))  # plain 'Read'/'Edit' are ordinary verbs
    return bool(re.search(rf"(?<![\w-]){esc}(?![\w-])", text))


def _tool_scope(fm: dict, docs: dict[Path, str]) -> list[tuple[str, str]]:
    """[(rule id, detail)] comparing frontmatter `allowed-tools` with the tools the instructions name."""
    at = (fm or {}).get("allowed-tools")
    if not isinstance(at, str) or not at.strip():
        return []
    granted = _tool_tokens(at)
    text = "\n".join(re.sub(r"\A---\s*\n.*?\n---\s*\n", "", t, count=1, flags=re.S) if p.name == "SKILL.md" else t
                     for p, t in docs.items())
    shell = bool(SHELL_FENCE.search(text))
    out = []
    unused = [t for t in granted if t != "*" and not _named(t, text, shell)]
    if unused:
        out.append(("security-allowed-tools-unused", "Not named in the instructions: " + ", ".join(dict.fromkeys(unused)) + "."))
    prose = "\n".join(l for l in text.split("\n") if not re.search(r"(?i)\b(?:never|do not|don't|avoid|without)\b", l))
    granted_set = set(granted)
    unlisted = [t for t in KNOWN_TOOLS if t not in granted_set and "*" not in granted_set and t != "Bash"
                and re.search(rf"`{t}[`(]|\b{t} tool\b", prose)]
    if "Bash" not in granted_set and "*" not in granted_set and re.search(r"`Bash[`(]|\bBash tool\b", prose):
        unlisted.append("Bash")
    if unlisted:
        out.append(("security-allowed-tools-unlisted", "Named but not pre-approved: " + ", ".join(unlisted) + "."))
    return out


def scan_skill(d: Path, fm: dict, sec_findings: list[Finding]) -> list[Finding]:
    files = text_files(d)
    if not files:
        return []
    texts = {p: read_text(p) for p in files}
    docs = {p: t for p, t in texts.items() if kind_of(p) == "md"}
    doc_hosts = "\n".join(list(docs.values()) + [_fm_text(fm)]).lower()
    hits = _Hits()
    for i, p in enumerate(files):
        # a host counts as documented when any document or frontmatter field names it; the command line itself does not
        others = "\n".join(t for q, t in docs.items() if q != p) + "\n" + _fm_text(fm) if kind_of(p) == "md" else doc_hosts
        _scan_file(p, texts[p], hits, others.lower(), i == 0 and kind_of(p) == "md")
    out = hits.findings(d.name)
    # script capabilities vs description
    summary = _fm_text({k: v for k, v in (fm or {}).items() if k in ("description", "compatibility")})
    code_hits = {rid: [] for rid in ("net", "del", "write")}
    for f in sec_findings:
        if f.id == "security-network-access":
            code_hits["net"] += [e for e in f.evidence if kind_of(Path(e.rsplit(":", 1)[0])) == "code"
                                 and not TEST_FILE.search(str(Path(e.rsplit(":", 1)[0]).relative_to(d)))]
    for p in files:
        if kind_of(p) == "code" and not TEST_FILE.search(str(p.relative_to(d))):
            for n, line in enumerate(texts[p].split("\n"), 1):
                if not line.lstrip().startswith(("#", "//", "/*", "*")) and DELETE_RE.search(line):
                    code_hits["del"].append(f"{p}:{n}")
                if not line.lstrip().startswith(("#", "//", "/*", "*")) and WRITE_RE.search(line):
                    code_hits["write"].append(f"{p}:{n}")
    miss = []
    if code_hits["net"] and not DOC_NETWORK.search(summary):
        miss.append(("network access", code_hits["net"]))
    if code_hits["del"] and not DOC_DELETE.search(summary):
        miss.append(("file deletion", code_hits["del"]))
    if code_hits["write"] and not DOC_WRITE.search(summary):
        miss.append(("file writes", code_hits["write"]))
    if miss:
        title, sv, detail, rec, impact, cause = META["security-undocumented-capability"]
        out.append(Finding("security-undocumented-capability", title, "suspected", sv,
                           "Pattern found, review manually. " + detail + " Not mentioned: " + ", ".join(m for m, _ in miss) + ".",
                           [e for _, ev in miss for e in ev[:MAX_EVIDENCE]][:MAX_EVIDENCE], rec, target=d.name, impact=impact,
                           root_cause=cause, verification_method="re-run audit"))
    for rid, extra in _tool_scope(fm, docs):
        out.append(_finding(rid, [(files[0], _fm_line(texts[files[0]], "allowed-tools"))], d.name, extra))
    return out


def scan_agent(p: Path, fm: dict, body: str) -> list[Finding]:
    text = read_text(p)
    hits = _Hits()
    _scan_file(p, text, hits, _fm_text(fm).lower(), True)
    return hits.findings(p.stem)


def _fm_line(text: str, key: str) -> int:
    for n, line in enumerate(text.split("\n"), 1):
        if re.match(rf"\s*{re.escape(key)}\s*:", line):
            return n
    return 1
