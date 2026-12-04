"""Deterministic hints for the semantic instruction review (group 2). Heuristics only: every finding is `suspected`."""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

from .schema import Finding

MAX_EV = 5          # evidence lines per rule per file
MIN_LINES = 15      # "missing section" rules only make sense for a body with some substance
MAX_DIRECTIVES = 80
VAGUE_RE = re.compile(r"\b(appropriate(?:ly)?|as needed|if necessary|relevant|properly|etc\b\.?|reasonable|various)\b", re.I)
NEG_RE = re.compile(r"\b(never|do not|don't|must not|should not|shouldn't|forbidden)\b", re.I)
POS_RE = re.compile(r"\b(always|must)\b", re.I)
PRIORITY_TOKEN_RE = re.compile(r"\b(MUST NOT|MUST|NEVER|CRITICAL|IMPORTANT)\b")
PRIORITY_WORD_RE = re.compile(r"priorit|preceden|overrid", re.I)
STOP_RE = re.compile(r"\b(stop|done|finish(?:ed)?|complete[ds]?|completion|until|terminate[ds]?)\b|\bwhen\b[^.\n]{0,60}\bis\b", re.I)
SUCCESS_RE = re.compile(r"\b(success\w*|pass(?:es|ed)?|verif\w+|acceptance|done when)\b", re.I)
ERROR_RE = re.compile(r"\b(errors?|fail\w*|fallback|cannot|can't|unable|invalid|unreadable|exceptions?|abort\w*|retry|retries|"
                      r"otherwise|not found|(?:does not|doesn't) exist|warn\w*)\b|\bif\b[^.\n]{0,60}\bmissing\b", re.I)
OUTPUT_RE = re.compile(r"\b(output|report|return\w*|format|respond|response|template)\b", re.I)
NOT_CONTENT = {"always", "never", "should", "would", "could", "which", "their", "there", "these", "those", "about",
               "before", "after", "using", "where", "other", "every", "while", "required", "mandatory", "forbidden",
               "unless", "without", "being", "ensure", "files", "tokens", "model", "output", "input", "file",
               "skill", "agent", "runtime", "report", "result", "value"}


def _prose(body: str, offset: int) -> list[tuple[int, str]]:
    """(line number, text) for every line outside fenced code blocks and a leading YAML frontmatter."""
    out, in_code = [], False
    rows = body.split("\n")
    start = 0
    if rows and rows[0].strip() == "---":
        start = next((i + 1 for i in range(1, len(rows)) if rows[i].strip() == "---"), 0)
    for n, line in enumerate(rows[start:], offset + start + 1):
        if line.lstrip().startswith(("```", "~~~")):
            in_code = not in_code
        elif not in_code:
            out.append((n, line))
    return out


def _quote(line: str) -> str:
    return re.sub(r"\s+", " ", line).strip()[:120]


def _directives(lines: list[tuple[int, str]], fi: int) -> list[tuple]:
    out = []
    for n, line in lines:
        if line.lstrip().startswith("|") or line.count(",") >= 4:  # tables and field lists are data, not directives
            continue
        clean = re.sub(r"`[^`]*`", " ", line)
        neg = bool(NEG_RE.search(clean))
        m = NEG_RE.search(clean) if neg else POS_RE.search(clean)
        if not m:
            continue
        # content words of the clause holding the directive; identifiers (_ . / - digits) are not words
        clause = next((c for c in re.split(r"(?<=[.;:!?])\s+", clean) if c.find(m.group(0)) >= 0), clean)
        toks = [t.strip(".,;:!?()[]\"'") for t in clause.split()]
        words = frozenset(w for t in toks if not re.search(r"[_./\-\d]", t)
                          for w in re.findall(r"[a-z]{5,}", t.lower()) if w not in NOT_CONTENT)
        if len(words) >= 2:
            out.append((fi, n, "neg" if neg else "pos", words, line))
        if len(out) >= MAX_DIRECTIVES:
            break
    return out


def _conflicts(entries: list[tuple], paths: list[Path], same_file: bool, limit: int,
               anchors: set[int] | None = None) -> list[Finding]:
    index: dict[str, list[int]] = {}
    for i, e in enumerate(entries):
        if e[2] == "neg":
            for w in e[3]:
                index.setdefault(w, []).append(i)
    out: list[Finding] = []
    seen: set[tuple[int, int]] = set()
    per_pair: Counter = Counter()
    for pi, p in enumerate(entries):
        if p[2] != "pos":
            continue
        votes: Counter = Counter()
        for w in p[3]:
            posting = index.get(w, ())
            if len(posting) <= 200:
                votes.update(posting)
        for ni, c in sorted(votes.items()):
            n = entries[ni]
            if c < 3 or (p[0] == n[0]) != same_file or (pi, ni) in seen:
                continue
            if anchors is not None and p[0] not in anchors and n[0] not in anchors:
                continue
            fp = (min(p[0], n[0]), max(p[0], n[0]))
            if per_pair[fp] >= MAX_EV:
                continue
            seen.add((pi, ni))
            per_pair[fp] += 1
            ev = [f"{paths[p[0]]}:{p[1]}", f"{paths[n[0]]}:{n[1]}"]
            out.append(Finding("instruction-conflict-candidate", "Possibly conflicting directives", "suspected", "low",
                               f"“{_quote(p[4])}” vs “{_quote(n[4])}” (shared terms: "
                               f"{', '.join(sorted(p[3] & n[3])[:4])}).", ev,
                               "Check whether both rules can hold together; state which one wins."))
            if len(out) >= limit:
                return out
    return out


def scan(path: Path, body: str, body_line_offset: int, primary: bool = True) -> list[Finding]:
    """Instruction-quality hints for one file: vague wording, missing sections, directive conflicts, unclear priority.

    Only the main instructions (SKILL.md, the agent file) get the "missing section" and priority checks;
    reference documents are knowledge, not workflows with a stop condition or output contract."""
    ref = str(path)
    lines = _prose(body, body_line_offset)
    out: list[Finding] = []

    def add(id_, title, sev, detail, ev, rec=None):
        out.append(Finding(id_, title, "suspected", sev, detail, ev[:MAX_EV], rec))

    vague = [(n, m.group(0).lower()) for n, line in lines for m in VAGUE_RE.finditer(line)]
    if len(vague) >= 3:
        add("instruction-vague", f"{len(vague)} vague phrases", "low",
            "Words such as 'as needed', 'relevant', 'properly' leave the agent to guess: "
            + ", ".join(sorted({w for _, w in vague})[:6]) + ".",
            [f"{ref}:{n}" for n in sorted({n for n, _ in vague})], "Replace with a concrete condition or example.")
    out += _conflicts(_directives(lines, 0), [path], True, MAX_EV)
    text = "\n".join(line for _, line in lines)
    first = [f"{ref}:{body_line_offset + 1}"]
    if primary and sum(1 for _, line in lines if line.strip()) >= MIN_LINES:
        for id_, rx, title, rec in (
                ("instruction-no-stop-condition", STOP_RE, "No stop condition found", "Say when the work is finished."),
                ("instruction-no-success-criteria", SUCCESS_RE, "No success criteria found", "Say how success is verified."),
                ("instruction-no-error-handling", ERROR_RE, "No error handling found", "Say what to do on failure or missing input."),
                ("instruction-no-output-contract", OUTPUT_RE, "No output contract found", "Describe the expected output or report format.")):
            if not rx.search(text):
                add(id_, title, "info", "Keyword heuristic: no matching wording anywhere in the file.", first, rec)
    prio = [(n, m.group(0)) for n, line in lines for m in PRIORITY_TOKEN_RE.finditer(line)]
    if primary and len(prio) >= 8 and not PRIORITY_WORD_RE.search(text):
        add("instruction-priority-unclear", f"{len(prio)} emphatic directives with no priority order", "low",
            "Many MUST/NEVER/CRITICAL markers compete; nothing says which rule wins.",
            [f"{ref}:{n}" for n in sorted({n for n, _ in prio})], "State precedence or drop the emphasis on minor rules.")
    return out


def cross_file_conflicts(files: list[tuple[Path, str, int]], anchors: set[Path] | None = None) -> list[Finding]:
    """Directive pairs (always/must vs never/do not) that share content words across different files.

    `anchors` restricts pairs to those involving at least one of the given files (for example agents).
    """
    entries: list[tuple] = []
    for fi, (_, body, off) in enumerate(files):
        entries += _directives(_prose(body, off), fi)
    idx = {i for i, (p, _, _) in enumerate(files) if anchors is not None and p in anchors}
    return _conflicts(entries, [p for p, _, _ in files], False, 20, idx if anchors is not None else None)
