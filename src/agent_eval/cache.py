"""On-disk cache of parsed sessions (gzip JSON), keyed per log file.

Key: adapter name + ``Adapter.version`` + absolute path + size + mtime_ns; any change of the file or of the
parser invalidates the entry. Corrupt or foreign entries are ignored and overwritten. Adapters that
de-duplicate across files (Claude) store the ids a file registered so a cache hit registers them again.
Location: ``${XDG_CACHE_HOME:-~/.cache}/skivaro/sessions-v2/``. Only metadata (the Session object; shell commands secret-masked) is cached, in a 0700 directory with 0600 files.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
from dataclasses import asdict
from pathlib import Path

from agent_eval.schema import ModelCall
from agent_eval.schema import Session
from agent_eval.schema import SkillRead
from agent_eval.schema import ToolCall

_cfg: dict = {"enabled": True, "root": None}


def configure(enabled: bool, root: Path | None = None) -> None:
    _cfg["enabled"] = bool(enabled)
    _cfg["root"] = Path(root) if root is not None else None


def cache_dir() -> Path:
    if _cfg["root"] is not None:
        return _cfg["root"]
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "skivaro" / "sessions-v2"


def session_from_dict(d: dict) -> Session:
    return Session(**{**d, "model_calls": [ModelCall(**c) for c in d["model_calls"]],
                      "tool_calls": [ToolCall(**t) for t in d["tool_calls"]],
                      "skill_reads": [SkillRead(**r) for r in d["skill_reads"]]})


def _entry_path(adapter, abspath: str) -> Path:
    h = hashlib.sha1(f"{adapter.name}\0{abspath}".encode()).hexdigest()
    return cache_dir() / f"{h}.json.gz"


def _load(entry: Path, key: list):
    try:
        with gzip.open(entry, "rt", encoding="utf-8") as fh:
            d = json.load(fh)
        if d.get("key") != key:
            return None
        return session_from_dict(d["session"]), d.get("state") or {}
    except (OSError, ValueError, TypeError, KeyError, EOFError):
        return None


def _store(entry: Path, key: list, session: Session, state: dict) -> None:
    tmp = entry.with_name(f"{entry.name}.{os.getpid()}.tmp")
    try:
        entry.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(entry.parent, 0o700)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with gzip.open(os.fdopen(fd, "wb"), "wt", encoding="utf-8", compresslevel=3) as fh:
            json.dump({"key": key, "session": asdict(session), "state": state}, fh)
        os.replace(tmp, entry)
    except OSError:  # a cache that cannot be written must never break an analysis
        tmp.unlink(missing_ok=True)


def parse_through(adapter, path: Path) -> Session:
    """``adapter._parse(path)`` served from / stored into the cache."""
    if not (_cfg["enabled"] and adapter.cacheable):
        return adapter._parse(path)
    abspath = os.path.abspath(path)
    try:
        st = os.stat(abspath)
    except OSError:
        return adapter._parse(path)
    key = [adapter.name, adapter.version, abspath, st.st_size, st.st_mtime_ns]
    entry = _entry_path(adapter, abspath)
    hit = _load(entry, key)
    if hit is not None and adapter.cache_state_restore(*hit):
        return hit[0]
    begin = adapter.cache_state_begin()
    s = adapter._parse(path)
    state = adapter.cache_state_end(begin)
    if state is not None:
        _store(entry, key, s, state)
    return s
