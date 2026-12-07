"""Deterministic gates for proposed edits to agent / skill files. No model, no network.

A proposal is an anchored text replacement. Gates decide what is rejected outright (`level: "reject"`), what needs a
human (`level: "review"`) and what only the judge can settle (`passed: None`, pending). Everything here is a pure
function of the old text, the edits and the new text.

Edits are stored as whole-line hunks (`edits` in the proposal record): `old_text` is the exact text of lines
start_line..end_line, `new_text` replaces it. `apply_edits` re-applies them to a file text and raises `PatchError`
when the file no longer matches, so a caller (the apply server) can refuse with "file changed".
"""

from __future__ import annotations

import difflib
import hashlib
import re
from collections import Counter

from agent_eval.audit.static_audit import PATH_RE
from agent_eval.audit.static_audit import est_tokens

CHANGE_REVIEW_SHARE = 0.30  # edits touching more than this share of the lines need a human (suggested, not sourced)
MAX_LISTED = 5
DIRECTIVE_RE = re.compile(r"\b(must not|must|never|always|do not|don't|shall(?: not)?|required|forbidden|mandatory)\b", re.I)
HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
KEY_RE = re.compile(r"^([A-Za-z0-9_-]+):(.*)$")
INLINE_RE = re.compile(r"`([^`\n]+)`")
FLAG_RE = re.compile(r"(?<![\w-])--[a-z][a-z0-9-]+")
URL_RE = re.compile(r"https?://[^\s)>\]\"'`]+")
ENV_RE = re.compile(r"\$\{?[A-Z_][A-Z0-9_]{2,}")
ABS_PATH_RE = re.compile(r"(?<![\w.:/~-])~?/[A-Za-z0-9_.@+-]+(?:/[A-Za-z0-9_.@+-]+)+")
PIPE_SH_RE = re.compile(r"\b(?:curl|wget)\b[^\n|]*\|\s*(?:sudo\s+)?(?:ba|z)?sh\b")
BLOB_RE = re.compile(r"[A-Za-z0-9+/]{40,}={0,2}")
COMMAND_RE = re.compile(r"^(?:sudo|rm|curl|wget|pip3?|npm|npx|git|python3?|bash|sh|chmod|chown|docker|kubectl|node|cargo|go|"
                        r"make|mv|cp|dd|ssh|scp|eval|exec)\s")
SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")
KINDS = ("remove_conflict", "dedupe", "compress", "clarify", "description", "consolidate_or_remove")
DESCRIPTION_KINDS = ("description", "consolidate_or_remove")


class PatchError(ValueError):
    """The edits do not apply to this text (file changed, or an anchor is wrong)."""


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def norm_ws(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def _line_key(line: str) -> str:
    """Normalised line for verbatim comparison: lowercase, collapsed whitespace, bullet / quote markers dropped."""
    return norm_ws(re.sub(r"^\s*(?:[-*+>]\s+|\d+[.)]\s+)+", "", line)).lower()


# ------------------------------------------------------------------ quotes
def _norm_map(text: str) -> tuple[str, list[int]]:
    """Whitespace-collapsed text plus, per normalised char, its index in the original."""
    out, idx, prev_space = [], [], True
    for i, ch in enumerate(text):
        if ch.isspace():
            if not prev_space:
                out.append(" ")
                idx.append(i)
            prev_space = True
        else:
            out.append(ch)
            idx.append(i)
            prev_space = False
    return "".join(out), idx


def locate(text: str, quote: str | None) -> tuple[int, int] | None:
    """(start_line, end_line) of `quote` in `text`, comparing whitespace-normalised; None when absent."""
    q = norm_ws(quote or "")
    if not q:
        return None
    norm, idx = _norm_map(text)
    pos = norm.find(q)
    if pos < 0:
        return None
    a, b = idx[pos], idx[pos + len(q) - 1]
    return text.count("\n", 0, a) + 1, text.count("\n", 0, b) + 1


def quote_in(text: str, quote: str | None) -> bool:
    return locate(text, quote) is not None


# ------------------------------------------------------------------ structure
def split_frontmatter(text: str) -> tuple[list[str] | None, int]:
    """(frontmatter lines without fences | None, number of lines the block occupies incl. fences)."""
    lines = text.split("\n")
    if not lines or lines[0].strip() != "---":
        return None, 0
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            return lines[1:i], i + 1
    return None, 0


def frontmatter_keys(text: str) -> dict[str, str] | None:
    """Top-level frontmatter key -> raw value (continuation lines included); None without frontmatter."""
    fm, _ = split_frontmatter(text)
    if fm is None:
        return None
    keys: dict[str, list[str]] = {}
    cur = None
    for ln in fm:
        m = KEY_RE.match(ln)
        if m and not ln.startswith((" ", "\t")):
            cur = m.group(1)
            keys[cur] = [m.group(2).strip()]
        elif cur is not None:
            keys[cur].append(ln.rstrip())
    return {k: "\n".join(v).strip() for k, v in keys.items()}


def body_lines(text: str) -> list[tuple[int, str, bool]]:
    """(line number, line, in_fence) for every line after the frontmatter; fence marker lines are in_fence."""
    _, skip = split_frontmatter(text)
    out, fence = [], False
    for n, ln in enumerate(text.split("\n"), 1):
        if n <= skip:
            continue
        if ln.lstrip().startswith(("```", "~~~")):
            out.append((n, ln, True))
            fence = not fence
            continue
        out.append((n, ln, fence))
    return out


def directives(text: str) -> list[dict]:
    """Lines outside code fences and frontmatter that state an obligation (must / never / always / do not ...)."""
    return [{"line": n, "text": norm_ws(ln), "key": _line_key(ln)}
            for n, ln, fenced in body_lines(text) if not fenced and DIRECTIVE_RE.search(ln)]


def headings(text: str) -> dict[tuple[int, str], int]:
    out: dict[tuple[int, str], int] = {}
    for n, ln, fenced in body_lines(text):
        m = None if fenced else HEADING_RE.match(ln)
        if m:
            out.setdefault((len(m.group(1)), norm_ws(m.group(2)).lower()), n)
    return out


def fenced_blocks(text: str) -> list[str]:
    blocks, cur, inside = [], [], False
    for _, ln, fenced in body_lines(text):
        if fenced and ln.lstrip().startswith(("```", "~~~")):
            if inside:
                blocks.append("\n".join(cur).strip())
                cur = []
            inside = not inside
        elif fenced:
            cur.append(norm_ws(ln))
    return [b for b in blocks if b]


def _prose_text(text: str) -> str:
    return "\n".join(ln for _, ln, fenced in body_lines(text) if not fenced)


def code_tokens(text: str) -> set[str]:
    prose = _prose_text(text)
    toks = {norm_ws(m.group(1)) for m in INLINE_RE.finditer(prose)}
    toks |= {m.group(1) for m in PATH_RE.finditer(prose)} | set(FLAG_RE.findall(text))
    return {t for t in toks if t}


def new_surface(old: str, new: str) -> list[str]:
    """URLs, env vars, absolute / skill paths, shell lines and blobs present in `new` but absent from `old`."""
    found: list[str] = []
    for rx in (URL_RE, ENV_RE, ABS_PATH_RE, PIPE_SH_RE, BLOB_RE):
        found += [m.group(0) for m in rx.finditer(new) if m.group(0) not in old]
    found += [m.group(1) for m in PATH_RE.finditer(new) if m.group(1) not in old]
    old_lines = {norm_ws(ln) for ln in old.split("\n")}
    found += [norm_ws(ln) for _, ln, fenced in body_lines(new)
              if fenced and not ln.lstrip().startswith(("```", "~~~")) and norm_ws(ln) and norm_ws(ln) not in old_lines]
    found += [t for t in {norm_ws(m.group(1)) for m in INLINE_RE.finditer(new)}
              if COMMAND_RE.match(t) and t not in old and t not in found]
    seen, out = set(), []
    for f in found:
        if f not in seen:
            seen.add(f)
            out.append(f)
    return out


def _sentences(text: str) -> Counter:
    c: Counter = Counter()
    for _, ln, fenced in body_lines(text):
        if fenced:
            continue
        for s in SENTENCE_SPLIT.split(ln):
            k = _line_key(s)
            if len(k) >= 20:
                c[k] += 1
    return c


# ------------------------------------------------------------------ edits
def _line_starts(text: str) -> list[int]:
    starts, pos = [0], 0
    for ln in text.split("\n")[:-1]:
        pos += len(ln) + 1
        starts.append(pos)
    return starts


def build_edits(text: str, raw: list) -> tuple[list[dict], list[str]]:
    """Anchored {old_text, new_text} replacements -> whole-line edits; (edits, errors). Errors mean 'do not use'."""
    errors: list[str] = []
    spans: list[tuple[int, int, int, str, str]] = []
    if not isinstance(raw, list) or not raw:
        return [], ["no edits"]
    for i, e in enumerate(raw, 1):
        old = e.get("old_text") if isinstance(e, dict) else None
        new = e.get("new_text") if isinstance(e, dict) else None
        if not isinstance(old, str) or not old or not isinstance(new, str):
            errors.append(f"edit {i}: old_text must be a non-empty string and new_text a string")
            continue
        if old == new:
            errors.append(f"edit {i}: old_text equals new_text")
            continue
        n = text.count(old)
        if n != 1:
            errors.append(f"edit {i}: old_text " + ("not found in the file" if n == 0 else f"matches {n} places, must match exactly one"))
            continue
        pos = text.find(old)
        end = pos + len(old)
        ls = text.rfind("\n", 0, pos) + 1
        if old.endswith("\n"):
            le = end
        else:
            nl = text.find("\n", end)
            le = len(text) if nl < 0 else nl + 1
        rest = text[ls:pos] + text[end:le]
        spans.append((ls, le, pos, text[ls:le], "" if (new == "" and not rest.strip()) else text[ls:pos] + new + text[end:le]))
    if errors:
        return [], errors
    spans.sort()
    for a, b in zip(spans, spans[1:]):
        if b[0] < a[1]:
            return [], ["edits touch the same line(s); merge them into one edit"]
    edits = []
    for ls, le, _, old_h, new_h in spans:
        start = text.count("\n", 0, ls) + 1
        n_lines = old_h.count("\n") + (0 if old_h.endswith("\n") else 1)
        edits.append({"op": "delete" if new_h == "" else "replace", "start_line": start, "end_line": start + n_lines - 1,
                      "old_text": old_h, "old_sha256": sha256_text(old_h), "new_text": new_h})
    return edits, []


def apply_edits(text: str, edits: list[dict]) -> str:
    """Apply whole-line edits to `text`; PatchError unless every old hunk matches exactly at its line range."""
    starts = _line_starts(text)
    pieces, pos = [], 0
    for e in sorted(edits, key=lambda x: x["start_line"]):
        s = e["start_line"] - 1
        if s < 0 or s >= len(starts):
            raise PatchError(f"line {e['start_line']} is outside the file")
        off = starts[s]
        old = e["old_text"]
        if off < pos or text[off:off + len(old)] != old:
            raise PatchError(f"old text at line {e['start_line']} does not match the file")
        pieces += [text[pos:off], e["new_text"]]
        pos = off + len(old)
    pieces.append(text[pos:])
    return "".join(pieces)


def unified_diff(old: str, new: str, name: str) -> str:
    return "".join(difflib.unified_diff(old.splitlines(True), new.splitlines(True), f"a/{name}", f"b/{name}", n=2))


# ------------------------------------------------------------------ gates
def _gate(id_: str, passed: bool | None, detail: str | None = None, level: str | None = None, **data) -> dict:
    g = {"id": id_, "passed": passed, "level": None if passed else level, "detail": detail}
    g.update(data)
    return g


def _listed(items, fmt=str) -> str:
    items = list(items)
    s = "; ".join(fmt(x) for x in items[:MAX_LISTED])
    return s + (f"; +{len(items) - MAX_LISTED} more" if len(items) > MAX_LISTED else "")


def run_gates(old: str, edits: list[dict], kind: str, *, claims: dict | None = None) -> tuple[str | None, list[dict]]:
    """(new text | None, gate list). `new` is None when the edits do not apply."""
    try:
        new = apply_edits(old, edits)
        applied = True
        detail = None
    except PatchError as e:
        new, applied, detail = None, False, str(e)
    try:
        if new is not None:
            new.encode("utf-8")
    except UnicodeEncodeError:
        new, applied, detail = None, False, "result is not valid UTF-8"
    if new is not None and "\r" in new:
        new, applied, detail = None, False, "result contains carriage returns"
    gates = [_gate("anchoring", applied, detail, "reject")]
    if new is None:
        return None, gates

    # frontmatter
    fo, fn = frontmatter_keys(old), frontmatter_keys(new)
    if (fo is None) != (fn is None):
        gates.append(_gate("frontmatter", False, "frontmatter added or removed", "reject"))
    elif kind == "consolidate_or_remove" and (fo is None or fo == fn):
        gates.append(_gate("frontmatter", False, "a consolidate_or_remove proposal may only change the frontmatter `description` "
                                                 "(it never deletes or rewrites files)", "reject"))
    elif fo is None or fo == fn:
        gates.append(_gate("frontmatter", True))
    else:
        changed = sorted(k for k in set(fo) | set(fn) if fo.get(k) != fn.get(k))
        if "name" in changed:
            gates.append(_gate("frontmatter", False, "`name` changed", "reject"))
        elif "description" in changed and kind not in DESCRIPTION_KINDS:
            gates.append(_gate("frontmatter", False, "`description` changed by a proposal that is not kind=description", "reject"))
        elif kind == "consolidate_or_remove" and (changed != ["description"] or
                                                  new.split("\n")[split_frontmatter(new)[1]:] != old.split("\n")[split_frontmatter(old)[1]:]):
            gates.append(_gate("frontmatter", False, "a consolidate_or_remove proposal may only change the frontmatter `description`; "
                                                     "other keys or the body changed", "reject"))
        else:
            gates.append(_gate("frontmatter", False, f"frontmatter changed: {', '.join(changed)}; changes when the file is loaded, "
                                                     "which no static judge can assess", "review", keys=changed))

    # directive set (MUST / NEVER / ALWAYS ...): verbatim line survives, else the judge must map it
    new_keys = {_line_key(ln) for ln in new.split("\n")}
    lost = [d for d in directives(old) if d["key"] not in new_keys]
    if lost:
        gates.append(_gate("directive_set", None, f"{len(lost)} directive line(s) not verbatim in the new text: "
                           + _listed(lost, lambda d: f"L{d['line']}"), None, lines=[d["line"] for d in lost]))
    else:
        gates.append(_gate("directive_set", True))

    # headings
    new_h = headings(new)
    lost_h = [h for h in headings(old) if h not in new_h]
    if not lost_h:
        gates.append(_gate("headings", True))
    else:
        kept_twin = kind == "dedupe" and any(quote_in(new, d.get("kept", {}).get("quote"))
                                             for d in (claims or {}).get("duplicates_removed", []) if isinstance(d, dict))
        gates.append(_gate("headings", False, "heading(s) removed: " + _listed(lost_h, lambda h: h[1]),
                           "review" if kept_twin else "reject"))

    # code, commands, paths, flags
    new_blocks = fenced_blocks(new)
    lost_blocks = [b for b in fenced_blocks(old) if b not in new_blocks]
    new_norm = norm_ws(new)
    lost_tok = [t for t in sorted(code_tokens(old)) if t not in new_norm]
    if lost_blocks or lost_tok:
        gates.append(_gate("code_set", False, (f"{len(lost_blocks)} code block(s) removed. " if lost_blocks else "")
                           + (("code/path/flag token(s) removed: " + _listed(lost_tok)) if lost_tok else ""), "review"))
    else:
        gates.append(_gate("code_set", True))

    # no new surface: URLs, env vars, paths, shell lines, blobs
    surface = new_surface(old, new)
    gates.append(_gate("no_new_surface", not surface, ("new in the text: " + _listed(surface)) if surface else None, "reject"))

    # savings (compress / dedupe must save) and change cap
    before, after = est_tokens(old), est_tokens(new)
    if kind in ("compress", "dedupe") and after >= before:
        gates.append(_gate("savings", False, f"no estimated saving ({before} -> {after} tokens)", "reject"))
    else:
        gates.append(_gate("savings", True))
    total = max(1, old.count("\n") + 1)
    share = sum(e["end_line"] - e["start_line"] + 1 for e in edits) / total
    gates.append(_gate("change_size", share <= CHANGE_REVIEW_SHARE,
                       f"edits touch {share:.0%} of the lines (limit {CHANGE_REVIEW_SHARE:.0%}); split the change or review it", "review"))

    # padding: a sentence repeated that was not repeated before
    so, sn = _sentences(old), _sentences(new)
    padded = [k for k, c in sn.items() if c >= 2 and c > so.get(k, 0)]
    gates.append(_gate("padding", not padded, ("sentence repeated in the new text: " + _listed(padded)) if padded else None, "reject"))
    return new, gates


def gate_verdict(gates: list[dict]) -> tuple[str | None, list[str]]:
    """('rejected' | 'needs_human_review' | None, reasons) from deterministic gates alone."""
    rej = [g for g in gates if g["passed"] is False and g["level"] == "reject"]
    rev = [g for g in gates if g["passed"] is False and g["level"] == "review"]
    if rej:
        return "rejected", [f"gate {g['id']}: {g['detail']}" for g in rej]
    if rev:
        return "needs_human_review", [f"gate {g['id']}: {g['detail']}" for g in rev]
    return None, []
