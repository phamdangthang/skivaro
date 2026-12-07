"""Masking of secrets in free text (agent outputs, prompts mined from logs) before anything is written to disk.

`mask_secrets` is shared by bench (`--keep-outputs`) and bench-gen; keep its signature stable.
"""

from __future__ import annotations

import getpass
import hashlib
import os
import re
from pathlib import Path

from agent_eval.audit.security import ASSIGN_RE
from agent_eval.audit.security import PLACEHOLDER_RE
from agent_eval.audit.security import SECRET_PATTERNS
from agent_eval.audit.security import mask

_PRIVATE_BLOCK_RE = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_BEARER_RE = re.compile(r"(?i)\b(bearer|authorization:)\s+[A-Za-z0-9._~+/=-]{16,}")


def mask_secrets(text: str, emails: bool = True) -> str:
    """Replace API keys, tokens, private keys, credential assignments (and e-mail addresses) with masked forms."""
    if not text:
        return text
    text = _PRIVATE_BLOCK_RE.sub("[private key removed]", text)
    for rx in SECRET_PATTERNS:
        text = rx.sub(lambda m: m.group() if PLACEHOLDER_RE.search(m.group()) else f"[secret {mask(m.group())}]", text)
    text = ASSIGN_RE.sub(lambda m: m.group() if PLACEHOLDER_RE.search(m.group(1))
                         else m.group().replace(m.group(1), "[redacted]"), text)
    text = _BEARER_RE.sub(lambda m: f"{m.group(1)} [redacted]", text)
    if emails:
        text = _EMAIL_RE.sub("[email]", text)
    return text


_OTHER_HOME_RE = re.compile(r"/(?:home|Users)/[^/\s\"']+")
# Absolute or ~-relative path tokens (not URLs, fractions like 2/3, or refs like bench:x/y).
_PATH_RE = re.compile(r"(?<![\w.:/~-])(~?/[^\s\"'`|<>()\[\],;*]+)")
# Runtime config trees under ~ whose structure is generic and safe to keep.
_KEEP_UNDER_HOME = {".claude", ".omp", ".codex", ".agents", ".config", ".gemini", ".cache", ".local"}


def _hide_dirs(m: re.Match) -> str:
    """Keep the file name, hide directories: `/work/acme/SKILL.md` -> `dir-<hash6>/SKILL.md`; inside a known runtime
    tree under ~, only components that encode other paths (`-var-www-acme`, `--home-x--`) are hashed."""
    tok = m.group(1)
    parts = tok.split("/")
    if tok.startswith("~/") and len(parts) > 1 and parts[1] in _KEEP_UNDER_HOME:
        return "/".join(_h6(p).replace("s-", "dir-") if p.startswith("-") else p for p in parts)
    head, base = parts[:-1], parts[-1]
    if not any(head[1:] if tok.startswith("~") else head):  # bare "/x" or "~/x": nothing to hide but the name
        return tok
    prefix = "~/" if tok.startswith("~") else ""
    return f"{prefix}{_h6('/'.join(head)).replace('s-', 'dir-')}/{base}"


def _h6(s: str) -> str:
    return "s-" + hashlib.sha1(s.encode()).hexdigest()[:6]


def _collect(obj, projects: list[str], ids: dict[str, str]) -> None:
    """Gather project (cwd) paths and session ids / file stems from trace sessions anywhere in the bundle."""
    if isinstance(obj, dict):
        sess = obj.get("sessions")
        if isinstance(sess, list):
            for s in sess:
                if not isinstance(s, dict):
                    continue
                if isinstance(s.get("cwd"), str) and s["cwd"] not in projects:
                    projects.append(s["cwd"])
                for raw in (s.get("id"), s.get("parent_id"), Path(s["path"]).stem if isinstance(s.get("path"), str) else None):
                    if isinstance(raw, str) and len(raw) >= 6:
                        for variant in {raw, raw[:12]} if len(raw) >= 8 else {raw}:
                            ids[variant] = _h6(raw)
        for v in obj.values():
            _collect(v, projects, ids)
    elif isinstance(obj, list):
        for v in obj:
            _collect(v, projects, ids)


def redact_bundle(bundle, home: str | None = None, cwd: str | None = None):
    """Deep copy of a report/audit/trace/compare structure with identifying data replaced. Best effort, not a
    guarantee: review the output before sharing it.

    Home -> `~`, project (cwd) paths -> `project-<n>`, session ids and log file stems -> `s-<hash6>`, any other
    absolute directory -> `dir-<hash6>` (file names kept), other users' home dirs and the user name removed, secrets
    and e-mail addresses masked in every string. Relative paths and names inside free text are not rewritten."""
    home = home or str(Path.home())
    cwd = cwd or os.getcwd()
    projects: list[str] = []
    ids: dict[str, str] = {}
    _collect(bundle, projects, ids)
    if cwd not in projects:
        projects.append(cwd)
    subs: list[tuple[str, str]] = []
    for n, proj in enumerate(sorted(set(projects), key=lambda p: (-len(p), p)), 1):
        label = f"project-{n}"
        subs += [(proj, label), (proj.replace("/", "-"), label)]
    subs = [(a, b) for a, b in subs if len(a) > 1]
    user = getpass.getuser() if home else ""
    ordered_ids = sorted(ids.items(), key=lambda kv: -len(kv[0]))

    def red(s: str) -> str:
        for a, b in subs:
            s = s.replace(a, b)
        if len(home) > 1:
            s = s.replace(home, "~").replace(home.replace("/", "-"), "~")
        s = _OTHER_HOME_RE.sub("~", s)
        s = _PATH_RE.sub(_hide_dirs, s)
        for a, b in ordered_ids:
            s = s.replace(a, b)
        if len(user) >= 3:
            s = re.sub(rf"(?<![A-Za-z0-9_]){re.escape(user)}(?![A-Za-z0-9_])", "user", s)
        return mask_secrets(s)

    def walk(o):
        if isinstance(o, str):
            return red(o)
        if isinstance(o, dict):
            return {k: walk(v) for k, v in o.items()}
        if isinstance(o, list):
            return [walk(v) for v in o]
        return o

    return walk(bundle)
