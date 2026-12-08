"""Documented spec / best-practice lint for skills (Agent Skills spec, Anthropic skill-authoring best practices).

Static and read-only. Hard spec violations are `confirmed`; wording and style heuristics are `suspected` and at most `low`
(mostly `info`): they are hints for a human reviewer, never a quality score. The emphasis rule is advisory only:
Skivaro's improve gates preserve MUST/NEVER lines, so nothing here suggests deleting them.
"""

from __future__ import annotations

import re
from pathlib import Path

from agent_eval.schema import Finding

MAX_EV = 5
EMPHASIS_MIN = 8           # fewer emphatic tokens than this are never reported
EMPHASIS_DENSITY = 0.15    # emphatic tokens per non-blank prose line; heuristic, not a documented threshold
PLACEHOLDER_OK = {"__init__.py"}

PRONOUN_START = re.compile(r"(?i)^(?:i|i'm|i'll|we|we're|you|you're|your|my|our)\b")
FIRST_SECOND_PERSON = re.compile(r"\bI (?:can|will|help)\b|\bI'll\b|(?i:\byou can\b|\bwe can\b)")
RESERVED_NAME = re.compile(r"(?i)anthropic|claude")
XML_TAG = re.compile(r"<\s*/?\s*[A-Za-z][^<>]*>")
PLACEHOLDER = re.compile(r"(?i)\bTODO\b:?\s*(?:implement|fill|write|add|complete)\b|\blorem ipsum\b|"
                         r"\[(?:insert|add|your)\b[^\]\n]{0,40}\bhere\]|\bplaceholder (?:content|text)\b")
_MONTH = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?"
TIME_SENSITIVE = re.compile(
    rf"(?i)\b(?:before|after|until|as of|prior to)\s+(?:(?:early|late|mid)[- ]?|{_MONTH}\s+(?:\d{{1,2}},?\s+)?|\d{{1,2}}\s+{_MONTH}\s+|Q[1-4]\s+)?(?:19|20)\d{{2}}\b")
WINDOWS_PATH = re.compile(r"(?<![\w\\])(?:(?:scripts|references|assets|templates|examples)\\[\w.-]+|[\w.-]+\\[\w.-]+\\[\w.-]+\.\w{1,5})\b")
MCP_IDENT = re.compile(r"`([a-z][a-z0-9]*(?:_[a-z0-9]+)+)`")
MCP_QUALIFIED = re.compile(r"\bmcp__|[A-Za-z][\w-]*:[A-Za-z_]\w*")
EMPHASIS = re.compile(r"\b(?:MUST NOT|MUST|NEVER|ALWAYS|DO NOT|IMPORTANT|CRITICAL|REQUIRED|FORBIDDEN)\b")
H1 = re.compile(r"^#\s+(.+?)\s*#*$")


def _prose(text: str, skip_frontmatter: bool = False):
    """(line number, line) outside fenced code blocks and, optionally, outside a leading frontmatter block."""
    rows = text.split("\n")
    start = 0
    if skip_frontmatter and rows and rows[0].rstrip() == "---":
        start = next((i + 1 for i in range(1, len(rows)) if rows[i].rstrip() == "---"), 0)
    fence = False
    for n, line in enumerate(rows[start:], start + 1):
        if line.lstrip().startswith(("```", "~~~")):
            fence = not fence
        elif not fence:
            yield n, line


def _fm_line(text: str, key: str) -> int:
    for n, line in enumerate(text.split("\n"), 1):
        if re.match(rf"\s*{re.escape(key)}\s*:", line):
            return n
    return 1


def scan_skill(d: Path, sk: Path, fm: dict, files: list[Path], texts: dict[Path, str]) -> list[Finding]:
    out: list[Finding] = []
    target = d.name
    sk_text = texts.get(sk, "")

    def add(id_, title, status, sev, detail, ev, rec=None):
        out.append(Finding(id_, title, status, sev, detail, ev[:MAX_EV], rec, target=target, verification_method="re-run audit"))

    name, desc = fm.get("name"), fm.get("description")
    if isinstance(desc, str) and desc.strip():
        m = PRONOUN_START.search(desc.strip()) or FIRST_SECOND_PERSON.search(desc)
        if m:
            add("description-not-third-person", "`description` is not written in the third person", "suspected", "info",
                f"Found {m.group(0)!r}. The best-practices guide asks for third person ('Processes PDFs ...'); the description is "
                "injected into the system prompt, where a mixed point of view can confuse skill selection.",
                [f"{sk}:{_fm_line(sk_text, 'description')}"], "Rewrite as 'Does X. Use when Y.'")
    for key, val in (("name", name), ("description", desc)):
        if isinstance(val, str) and XML_TAG.search(val):
            add("structure-xml-tags-in-metadata", f"XML-like tag in `{key}`", "suspected", "low",
                f"The best-practices guide does not allow XML tags in `name` or `description`: {XML_TAG.search(val).group(0)!r}.",
                [f"{sk}:{_fm_line(sk_text, key)}"], "Remove the tag or write it in words.")
    if isinstance(name, str) and RESERVED_NAME.search(name):
        add("name-reserved-word", f"`name` {name!r} contains a reserved word", "suspected", "low",
            "The best-practices guide reserves 'anthropic' and 'claude' in skill names (some uploaders reject them).",
            [f"{sk}:{_fm_line(sk_text, 'name')}"], "Rename the skill and its directory.")
    if isinstance(name, str) and name:
        for n, line in _prose(sk_text, True):
            m = H1.match(line)
            if m:
                if re.sub(r"[`*_]", "", m.group(1)).strip().lower() == name.lower():
                    add("structure-name-as-heading", "The first heading repeats the skill name verbatim", "suspected", "info",
                        "A heading identical to `name` adds tokens without information.", [f"{sk}:{n}"],
                        "Use a descriptive title or drop the heading.")
                break

    marks: list[str] = []
    empty: list[str] = []
    for p in files:
        t = texts.get(p)
        if t is None:
            try:
                if p.stat().st_size == 0 and p.name not in PLACEHOLDER_OK:
                    empty.append(str(p))
            except OSError:
                pass
            continue
        if not t.strip() and p.name not in PLACEHOLDER_OK:
            empty.append(str(p))
            continue
        if p.suffix.lower() != ".md":
            continue  # scaffold generators and pattern lists in scripts legitimately contain these words
        for n, line in _prose(t, p == sk):
            if not line.lstrip().startswith("|") and PLACEHOLDER.search(line):
                marks.append(f"{p}:{n}")
    if marks or empty:
        add("structure-placeholder-content", "Placeholder marker or empty file in the skill", "suspected", "low",
            f"{len(marks)} placeholder marker(s) (TODO: implement, lorem ipsum, ...) and {len(empty)} empty file(s). "
            "Heuristic: scaffold leftovers pass CI but give the agent nothing.", (marks + empty),
            "Fill in or delete the placeholder.")

    md = [p for p in files if p.suffix.lower() == ".md" and p in texts]
    time_hits, win_hits, mcp_hits = [], [], []
    for p in md:
        for n, line in _prose(texts[p], p == sk):
            if TIME_SENSITIVE.search(line):
                time_hits.append(f"{p}:{n}")
            if WINDOWS_PATH.search(line):
                win_hits.append(f"{p}:{n}")
            if re.search(r"\bMCP\b", line) and re.search(r"(?i)\btools?\b", line) and MCP_IDENT.search(line) \
                    and not MCP_QUALIFIED.search(MCP_IDENT.sub("", line)):
                mcp_hits.append(f"{p}:{n}")
    if time_hits:
        add("instruction-time-sensitive", "Time-sensitive statement", "suspected", "info",
            f"{len(time_hits)} line(s) such as 'before <year>' / 'as of <date>' will silently go stale.", time_hits,
            "Move the dated variant into a clearly labelled 'old patterns' section or state the condition instead of the date.")
    if win_hits:
        add("portability-windows-path", "Windows-style path in instructions", "suspected", "low",
            f"{len(win_hits)} line(s) use backslash-separated paths; forward slashes work everywhere.", win_hits,
            "Use forward slashes.")
    if mcp_hits:
        add("instruction-mcp-tool-unqualified", "MCP tool named without its server", "suspected", "info",
            f"{len(mcp_hits)} line(s) mention an MCP tool without the `Server:tool` form; with several servers the tool may not resolve.",
            mcp_hits, "Write the fully qualified name, e.g. `GitHub:create_issue`.")

    prose = [(n, l) for n, l in _prose(sk_text, True) if l.strip()]
    hits = [n for n, l in prose for _ in EMPHASIS.finditer(l)]
    if len(hits) >= EMPHASIS_MIN and len(hits) / max(len(prose), 1) > EMPHASIS_DENSITY:
        add("instruction-emphasis-density", f"{len(hits)} ALL-CAPS emphasis markers in {len(prose)} lines", "suspected", "info",
            "Advisory only: Anthropic's guide suggests explaining why instead of shouting MUST/NEVER. Skivaro's improve gates "
            "preserve these lines, so do not remove them automatically; consider whether the few that matter most stand out.",
            [f"{sk}:{n}" for n in sorted(set(hits))])
    return out
