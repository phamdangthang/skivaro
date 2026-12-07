"""Adapter contract and shared parsing helpers."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Iterator

from agent_eval.redact import mask_secrets
from agent_eval.schema import Session
from agent_eval.schema import SkillRead
from agent_eval.schema import ToolCall
from agent_eval.schema import tool_category

_SKILL_PATH_RE = re.compile(r"([\w.\-]+)/SKILL\.md")
_SKILL_URI_RE = re.compile(r"skill://([\w\-]+)(/[^\s\"'`\\;|&),\]}*]*)?")
_REF_RE = re.compile(r"([\w.\-]+)/(references|scripts|assets)/([^\s\"'`\\;|&),\]}*]+)")
_TARGET_KEYS = ("path", "file_path", "filePath", "file", "notebook_path")
_EDIT_HEAD_RE = re.compile(r"^\s*\[([^\]#]+)#")  # omp hashline edit: "[path#TAG]"
_PATCH_FILE_RE = re.compile(r"\*\*\* (?:Update|Add|Delete) File: (.+)")  # codex apply_patch
_JS_CMD_RE = re.compile(r"""\bcmd\s*:\s*(?:"((?:[^"\\]|\\.)*)"|'((?:[^'\\]|\\.)*)')""")  # codex code-mode `exec` wrapper
CMD_MAX = 300


class Adapter:
    """One adapter per agent *runtime* (not per model provider)."""

    name = "base"
    # Honest declaration of what the log provides. Missing capability -> metric is N/A.
    capabilities: dict[str, bool] = {}

    def trace_roots(self) -> list[Path]:
        return []

    def skill_roots(self, cwd: Path) -> list[Path]:
        return []

    def agent_roots(self, cwd: Path) -> list[Path]:
        return []

    def detect(self) -> bool:
        return any(r.exists() for r in self.trace_roots())

    def discover(self, roots: list[Path] | None = None) -> list[Path]:
        """Session files, oldest first (parse order matters for cross-file de-duplication)."""
        files: list[Path] = []
        for root in roots or self.trace_roots():
            if root.is_file():
                files.append(root)
            elif root.is_dir():
                files.extend(p for p in root.rglob(self.glob) if p.is_file())
        return sorted(set(files), key=lambda p: p.stat().st_mtime)

    glob = "*.jsonl"
    version = 1  # bump whenever _parse output changes: part of the parse-cache key
    cacheable = True

    def first_user_prompt(self, path: Path) -> str | None:
        """Text of the first real user prompt of a session file (None if the format has none).
        Never stored in Session objects or reports; used only by `bench-gen`."""
        return None

    def cache_state_begin(self):
        """Marker taken before parsing a file, for adapters that de-duplicate across files."""
        return None

    def cache_state_end(self, begin) -> dict | None:
        """JSON-able de-dup state registered while parsing since ``begin``; None = this parse is not cacheable."""
        return {}

    def cache_state_restore(self, session: Session, state: dict) -> bool:
        """Re-register de-dup state when a cached session is used instead of parsing. False = the cached
        result is invalid in this context (ids already seen): parse the file instead."""
        return True

    def related_files(self, path: Path) -> list[Path]:
        """Child (subagent) logs that belong to a parent session file. Needed so a selected parent
        never silently loses its subagents' usage."""
        return []

    def sniff(self, first_obj: dict) -> bool:  # pragma: no cover - overridden
        return False

    def parse(self, path: Path) -> Session:
        """Parsed session, served from the on-disk parse cache when the file is unchanged."""
        from agent_eval import cache

        return cache.parse_through(self, path)

    def _parse(self, path: Path) -> Session:  # pragma: no cover - overridden
        raise NotImplementedError


def iter_jsonl(path: Path, session: Session | None = None) -> Iterator[tuple[int, dict]]:
    """Stream (line_number, object); malformed lines are counted, not fatal."""
    with open(path, encoding="utf-8", errors="replace") as fh:
        for n, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                if session is not None:
                    session.bad_lines += 1
                continue
            if isinstance(obj, dict):
                yield n, obj


def parse_ts(value) -> float | None:
    """ISO-8601 string or epoch (s or ms) -> epoch seconds."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return value / 1000.0 if value > 1e11 else float(value)
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
        except ValueError:
            return None
    return None


def stable_hash(obj) -> str:
    try:
        raw = json.dumps(obj, sort_keys=True, default=str)
    except (TypeError, ValueError):
        raw = str(obj)
    return hashlib.sha1(raw.encode()).hexdigest()[:12]


def as_int(v) -> int | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return int(v)
    return None


def as_float(v) -> float | None:
    if isinstance(v, bool):
        return None
    return float(v) if isinstance(v, (int, float)) else None


def find_skill_refs(args) -> list[str]:
    """Skill names a tool-call argument payload points at: ``<skill>/SKILL.md`` paths, ``skill://<skill>`` and
    ``skill://<skill>/SKILL.md`` URIs (``skill://<skill>/<other file>`` is a reference read, not the skill itself)."""
    try:
        text = json.dumps(args, default=str) if not isinstance(args, str) else args
    except (TypeError, ValueError):
        return []
    found = [m.group(1) for m in _SKILL_PATH_RE.finditer(text)]
    found += [m.group(1) for m in _SKILL_URI_RE.finditer(text) if m.group(2) in (None, "", "/") or m.group(2).endswith("SKILL.md")]
    return list(dict.fromkeys(found))


_READ_TOOLS = {"read", "view", "cat", "encoded_read", "notebookread", "read_file", "open",
               "read_many_files"}
_READ_CMDS = {"cat", "head", "tail", "less", "more", "nl", "bat", "batcat", "sed", "awk", "wc", "cut", "tr", "sort", "uniq"}
_WRITE_CMD_RE = re.compile(r"(?:^|[\s;&|(])(?:mkdir|touch|cp|mv|rm|tee|install|ln|chmod|git\s+(?:add|mv|rm|commit|checkout|restore)|"
                           r"(?:sed|perl)\s+-\w*i\w*)\b|(?<![\d&])>{1,2}(?!&)|<<")


def _pure_read(cmd: str) -> bool:
    """True for ``cat/head/tail/sed -n/...`` pipelines: every segment starts with a read/filter command, no
    redirect to a file, no substitution, no in-place edit."""
    if "$(" in cmd or "`" in cmd or _WRITE_CMD_RE.search(cmd.replace("2>/dev/null", "").replace("2>&1", "")):
        return False
    segs = [x.strip() for x in re.split(r"&&|\|\||;|\||\n", cmd) if x.strip()]
    for seg in segs:
        words = seg.split()
        while words and re.fullmatch(r"[A-Za-z_]\w*=\S*", words[0]):
            words.pop(0)
        if not words or words[0].rsplit("/", 1)[-1] not in _READ_CMDS:
            return False
        if words[0].rsplit("/", 1)[-1] == "awk" and re.search(r"system\s*\(|print[^|]*>", seg):
            return False
    return bool(segs)


def classify_skill_ref(name: str, args) -> tuple[str, str]:
    """(intent, via) of a tool call that names a skill file.

    activation: a read-type tool (or a pure-read shell command) loaded it; authoring: an edit/write tool or a shell
    command that writes; mention: anything else (task prompt, grep, glob, todo, ...)."""
    n = (name or "").lower()
    if n in _READ_TOOLS:
        return "activation", "skill_uri" if isinstance(args, (dict, str)) and "skill://" in json.dumps(args, default=str) else "file_read"
    cat = tool_category(name)
    if cat == "edit":
        return "authoring", "file_edit"
    if cat == "exec":
        cmd = extract_command(name, args) or ""
        if cmd and _pure_read(cmd):
            return "activation", "bash_read"
        if _WRITE_CMD_RE.search(cmd):
            return "authoring", "bash_write"
    return "mention", "mention"


def skill_reads_for(s: Session, ref: str, name: str, args, is_sub: bool = False, call_id=None,
                    pending: dict | None = None) -> list[SkillRead]:
    """One SkillRead per skill the call refers to, classified by what the tool did with it. With ``pending``
    the reads are registered under ``call_id`` so ``settle_reads`` can set their outcome when the result arrives."""
    refs = find_skill_refs(args)
    if not refs:
        return []
    intent, via = classify_skill_ref(name, args)
    reads = [SkillRead(s.id, ref, sk, via, is_sub, intent, call_id) for sk in refs]
    track_reads(pending, call_id, reads)
    return reads


def track_reads(pending: dict | None, call_id, reads: list[SkillRead]) -> None:
    if pending is not None and call_id and reads:
        pending.setdefault(call_id, []).extend(reads)


def settle_reads(pending: dict, call_id, is_error: bool | None) -> None:
    """Result of tool call ``call_id`` arrived: its skill reads become ok / failed (unknown when the error flag is unknown)."""
    if is_error is None:
        return
    for r in pending.get(call_id) or ():
        r.outcome = "failed" if is_error else "ok"


def update_span(session: Session, ts: float | None) -> None:
    if ts is None:
        return
    if session.start is None or ts < session.start:
        session.start = ts
    if session.end is None or ts > session.end:
        session.end = ts


def args_dict(args) -> dict:
    """Tool arguments as a dict (Codex writes them as a JSON string)."""
    if isinstance(args, str) and args.lstrip().startswith("{"):
        try:
            args = json.loads(args)
        except ValueError:
            return {}
    return args if isinstance(args, dict) else {}


def extract_target(args) -> str | None:
    """File path argument of a tool call (path/file_path/filePath/file/notebook_path, omp edit header, apply_patch)."""
    d = args_dict(args)
    for k in _TARGET_KEYS:
        if isinstance(d.get(k), str) and d[k]:
            return d[k]
    texts = [d.get("input"), d.get("patch")] if d else [args]
    for v in texts:
        if isinstance(v, str):
            m = _EDIT_HEAD_RE.match(v) or _PATCH_FILE_RE.search(v)
            if m:
                return m.group(1).strip()
    return None


def extract_command(name: str, args) -> str | None:
    """Shell command string of an exec tool, secret-masked, first 300 chars."""
    if tool_category(name) != "exec":
        return None
    d = args_dict(args)
    cmd = d.get("command", d.get("cmd"))
    if cmd is None and not d and isinstance(args, str):
        m = _JS_CMD_RE.search(args)
        if m:
            raw = m.group(1) if m.group(1) is not None else m.group(2)
            try:
                cmd = json.loads(f'"{raw}"') if m.group(1) is not None else raw
            except ValueError:
                cmd = raw
    if isinstance(cmd, list):
        cmd = " ".join(str(x) for x in cmd)
    return mask_secrets(cmd, emails=False)[:CMD_MAX] if isinstance(cmd, str) and cmd else None


def find_reference_reads(args) -> list[str]:
    """``<skill>/<rel>`` for argument values pointing at <skill>/(references|scripts|assets)/<file>."""
    try:
        text = args if isinstance(args, str) else json.dumps(args, default=str, ensure_ascii=False)
    except (TypeError, ValueError):
        return []
    return [f"{m.group(1)}/{m.group(2)}/{m.group(3)}" for m in _REF_RE.finditer(text)]


def add_reference_reads(s: Session, args) -> None:
    for r in find_reference_reads(args):
        if r not in s.reference_reads:
            s.reference_reads.append(r)


def make_tool_call(s: Session, ref: str, name: str, args, call_id=None, ts=None, is_subagent=False) -> ToolCall:
    """Build a ToolCall with hash/target/command and record reference reads on the session."""
    tc = ToolCall(s.id, ref, name, call_id=call_id, ts=ts, args_hash=stable_hash(args), is_subagent=is_subagent,
                  target=extract_target(args), command=extract_command(name, args))
    add_reference_reads(s, args)
    return tc


def set_result(tc: ToolCall, ts: float | None, is_error: bool | None = None) -> None:
    """Record a tool result: error flag (when known) and duration = result ts - call ts."""
    if is_error is not None:
        tc.is_error = is_error
    if ts is not None and tc.ts is not None and ts >= tc.ts:
        tc.duration_ms = (ts - tc.ts) * 1000.0


def text_of(content) -> str:
    """Concatenated text blocks of a message ``content`` (string or list of {type, text} blocks)."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b["text"] for b in content if isinstance(b, dict) and isinstance(b.get("text"), str))
    return ""
