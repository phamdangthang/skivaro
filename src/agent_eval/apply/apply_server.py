"""Temporary localhost server that applies reviewed proposals to the user's real files.

Safety model (all enforced in code, see tests/test_apply_server.py):
  * binds 127.0.0.1 only; random port; random per-run token (header X-Skivaro-Token) on every /api call
  * Host and Origin checks (DNS rebinding / cross-site requests)
  * only files that are targets of proposals in the loaded bundle can be written; the path is
    never read from a request; symlinked targets and targets outside the allowed roots are refused
  * sha256 of the current file must equal the proposal's base sha, else `file_changed`
  * bytes in, bytes out: only the exact old hunk is replaced (must occur exactly once, at the stated
    lines); CRLF/BOM/trailing-newline style is preserved; atomic write keeps the file mode
  * backup (with manifest) before every write; Undo only if the file still equals sha_after
  * every action is appended to <state>/.skivaro/apply-log.jsonl; files are edited, never deleted

Proposal field names follow the judge memo (skivaro.proposal/1): target.{path,sha256}, edits[],
kind, status (claim level), apply.allowed, static, risk, rationale. Flat aliases `target_path`,
`base_sha256` and a single `patch` hunk are accepted too.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import stat
import contextlib
import threading
import time
import webbrowser
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

TOKEN_PLACEHOLDER = "__SKIVARO_TOKEN__"
TOKEN_HEADER = "X-Skivaro-Token"
MAX_BODY = 64 * 1024
_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


MESSAGES = {
    "unauthorized": "Missing or wrong token.", "bad_host": "Host not allowed.", "bad_origin": "Origin not allowed.",
    "not_found": "Not found.", "bad_request": "Bad request.", "unknown_proposal": "Unknown proposal.",
    "unknown_backup": "Unknown backup.", "file_changed": "File changed since the proposal was made.",
    "path_not_allowed": "Path is not an allowed target.", "apply_not_allowed": "This proposal cannot be applied.",
    "already_applied": "Already applied.", "not_applied": "Nothing to undo.",
    "undo_conflict": "File changed after apply; undo refused.", "backup_missing": "Backup file missing or corrupt.",
    "write_failed": "Write failed.", "review_required": "Review acknowledgement required.", "not_utf8": "File is not UTF-8.", "internal": "Internal error.",
}


class ApplyError(Exception):
    """`code` is an i18n key suffix (err.<code>); `detail` is non-localized debug text."""

    def __init__(self, code: str, detail: str = "", http: int = 409):
        super().__init__(code)
        self.code, self.detail, self.http = code, detail, http


_NO_REVIEW_CLAIMS = ("judge_supported", "verified")


def requires_review(raw: dict) -> bool:
    """Server-side rule, independent of what the page shows: anything not judge_supported/verified
    (including a missing or unknown status) or flagged apply.requires_review needs an explicit acknowledgement."""
    ap = raw.get("apply")
    if isinstance(ap, dict) and ap.get("requires_review") is True:
        return True
    return (raw.get("status") or raw.get("claim_level")) not in _NO_REVIEW_CLAIMS


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------- session

class Session:
    """Loaded proposals + allowlist + state dir. One lock serialises every mutation."""

    def __init__(self, data: dict, *, base_dir=None, state_dir=None, roots=None):
        self.base_dir = Path(base_dir or os.getcwd()).resolve()
        self.state_dir = Path(state_dir) if state_dir else self.base_dir / ".skivaro"
        if roots is None:
            roots = [self.base_dir, Path.home()]
        self.roots = [Path(os.path.realpath(r)) for r in roots]
        self.lock = threading.RLock()
        self.proposals: dict[str, dict] = {}
        self.runtime: dict[str, dict] = {}  # id -> {state, backup_id}
        props = data.get("proposals")
        if props is None and isinstance(data.get("improvements"), dict):
            props = data["improvements"].get("proposals")
        for p in props or []:
            self._load(p)
        self._restore_runtime()

    def _restore_runtime(self) -> None:
        for m in list_backups(self):
            pid = m.get("proposal_id")
            t = self.proposals.get(pid)
            files = m.get("files")
            if (m.get("kind") != "apply" or not t or not isinstance(files, list)
                    or len(files) != 1 or files[0].get("path") != str(t["real"])
                    or files[0].get("sha256_before") != t["sha"]):
                continue
            if m.get("undone_at"):
                self.runtime[pid] = {"state": "undone", "backup_id": m["backup_id"]}
                continue
            try:
                current = sha256_bytes(_read(t["lexical"]))
            except ApplyError:
                continue
            if current == files[0].get("sha256_after"):
                self.runtime[pid] = {"state": "applied", "backup_id": m["backup_id"]}

    def _load(self, p) -> None:
        if not isinstance(p, dict):
            return
        pid = p.get("id")
        if not isinstance(pid, str) or not _ID_RE.match(pid) or pid in self.proposals:
            return
        tgt = p.get("target") if isinstance(p.get("target"), dict) else {}
        path = tgt.get("path") or p.get("target_path")
        sha = tgt.get("sha256") or p.get("base_sha256")
        edits = p.get("edits")
        if edits is None and isinstance(p.get("patch"), dict):
            edits = [p["patch"]]
        if not isinstance(path, str) or not path or not isinstance(sha, str):
            return
        lexical = Path(path) if os.path.isabs(path) else self.base_dir / path
        lexical = Path(os.path.abspath(lexical))
        real = Path(os.path.realpath(lexical))
        refuse = None
        if os.path.islink(lexical):
            refuse = "path_not_allowed"
        elif not any(real == r or r in real.parents for r in self.roots):
            refuse = "path_not_allowed"
        self.proposals[pid] = {
            "raw": p, "lexical": lexical, "real": real, "sha": sha.lower(),
            "edits": edits if isinstance(edits, list) else [], "refuse": refuse,
        }
        self.runtime[pid] = {"state": "pending", "backup_id": None}

    # allowlist = realpaths of proposal targets only
    def targets(self) -> dict[Path, Path]:
        out: dict[Path, Path] = {}
        for t in self.proposals.values():
            if not t["refuse"]:
                out.setdefault(t["real"], t["lexical"])
        return out

    def check_target(self, t: dict) -> Path:
        """Re-validate at use time (symlink swapped after load?). Returns the real path."""
        if t["refuse"]:
            raise ApplyError(t["refuse"], str(t["lexical"]), 403)
        lex = t["lexical"]
        if os.path.islink(lex) or Path(os.path.realpath(lex)) != t["real"]:
            raise ApplyError("path_not_allowed", str(lex), 403)
        if not t["real"].is_file():
            raise ApplyError("file_changed", str(lex), 404)
        return t["real"]

    # -- state
    def state(self) -> dict:
        with self.lock:
            props = []
            for pid, t in self.proposals.items():
                rt = self.runtime[pid]
                raw = t["raw"]
                props.append({
                    "id": pid, "target_path": str(t["lexical"]), "status": rt["state"],
                    "applied": rt["state"] == "applied", "backup_id": rt["backup_id"],
                    "claim_status": raw.get("status"), "allowed": not t["refuse"],
                    "requires_review": requires_review(raw),
                    "refuse_code": t["refuse"],
                })
            return {"proposals": props, "backups": list_backups(self)}


# ---------------------------------------------------------------- files

@contextlib.contextmanager
def _directory(path: Path, *, create=False, private=False):
    """Walk from / without following links; keep the resulting directory pinned."""
    path = Path(os.path.abspath(path))
    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in path.parts[1:]:
            if create:
                try:
                    os.mkdir(part, 0o700, dir_fd=fd)
                except FileExistsError:
                    pass
            new_fd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = new_fd
        if private:
            st = os.fstat(fd)
            if st.st_uid != os.geteuid():
                raise PermissionError("state directory is not owned by current user")
            os.fchmod(fd, 0o700)
        yield fd
    finally:
        os.close(fd)


def _read_at(fd: int, name: str) -> bytes:
    file_fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    with os.fdopen(file_fd, "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise OSError("not a regular file")
        return f.read()


def _atomic_write(path: Path, data: bytes, expected: str, conflict: str) -> None:
    # Rename is atomic, but POSIX has no conditional rename by content hash: an
    # uncooperative writer can still race the final check and replacement.
    try:
        with _directory(path.parent) as dfd:
            st = os.stat(path.name, dir_fd=dfd, follow_symlinks=False)
            if not stat.S_ISREG(st.st_mode):
                raise ApplyError("path_not_allowed", str(path), 403)
            tmp = ".skivaro-" + secrets.token_hex(16) + ".tmp"
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=dfd)
            try:
                with os.fdopen(fd, "wb") as f:
                    f.write(data)
                    f.flush()
                    os.fchmod(f.fileno(), stat.S_IMODE(st.st_mode))
                    try:
                        os.fchown(f.fileno(), st.st_uid, st.st_gid)
                    except PermissionError:
                        pass
                    os.fsync(f.fileno())
                if sha256_bytes(_read_at(dfd, path.name)) != expected:
                    raise ApplyError(conflict, "", 409)
                with _directory(path.parent) as current_fd:
                    a, b = os.fstat(dfd), os.fstat(current_fd)
                    if (a.st_dev, a.st_ino) != (b.st_dev, b.st_ino):
                        raise ApplyError("path_not_allowed", str(path), 403)
                os.replace(tmp, path.name, src_dir_fd=dfd, dst_dir_fd=dfd)
                os.fsync(dfd)
            finally:
                try:
                    os.unlink(tmp, dir_fd=dfd)
                except FileNotFoundError:
                    pass
    except ApplyError:
        raise
    except OSError as e:
        raise ApplyError("write_failed", str(e), 500)


def _private_write(path: Path, data: bytes, *, replace=False) -> None:
    with _directory(path.parent, private=True) as dfd:
        name = ".skivaro-" + secrets.token_hex(16) if replace else path.name
        fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=dfd)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            if replace:
                os.replace(name, path.name, src_dir_fd=dfd, dst_dir_fd=dfd)
            os.fsync(dfd)
        finally:
            if replace:
                try:
                    os.unlink(name, dir_fd=dfd)
                except FileNotFoundError:
                    pass


def _write_json(path: Path, obj: dict) -> None:
    _private_write(path, json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8"), replace=True)


def _log(session: Session, action: str, **fields) -> None:
    rec = {"ts": _iso(_now()), "action": action, **fields}
    try:
        with _directory(session.state_dir, create=True, private=True) as dfd:
            fd = os.open("apply-log.jsonl", os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600, dir_fd=dfd)
            with os.fdopen(fd, "ab") as f:
                os.fchmod(f.fileno(), 0o600)
                f.write(json.dumps(rec, ensure_ascii=False).encode("utf-8") + b"\n")
    except OSError:
        pass


def _read(path: Path) -> bytes:
    try:
        with _directory(path.parent) as dfd:
            return _read_at(dfd, path.name)
    except OSError as e:
        raise ApplyError("path_not_allowed", str(e), 403)


# ---------------------------------------------------------------- hunks

def _style(data: bytes, text: str) -> bytes:
    t = text.replace("\r\n", "\n")
    if data.count(b"\r\n") * 2 > data.count(b"\n"):
        t = t.replace("\n", "\r\n")
    return t.encode("utf-8")


def apply_edits(data: bytes, edits: list) -> bytes:
    """Replace each edit's old_text (exactly once, at start_line[..end_line]); returns new bytes."""
    if not edits:
        raise ApplyError("apply_not_allowed", "no edits", 422)
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        raise ApplyError("not_utf8", "", 422)
    spans = []
    for e in edits:
        if not isinstance(e, dict):
            raise ApplyError("apply_not_allowed", "edit", 422)
        op = e.get("op", "replace")
        old_t, new_t = e.get("old_text"), e.get("new_text", "")
        if op not in ("replace", "delete", "insert_after") or not isinstance(old_t, str) or not old_t \
                or not isinstance(new_t, str) or (op == "delete" and new_t):
            raise ApplyError("apply_not_allowed", "edit fields", 422)
        old = _style(data, old_t)
        if e.get("old_sha256") and sha256_bytes(old_t.encode("utf-8")) != e["old_sha256"]:
            raise ApplyError("file_changed", "old_sha256", 409)
        off = data.find(old)
        if off < 0 or data.find(old, off + 1) >= 0:
            raise ApplyError("file_changed", "old_text not found exactly once", 409)
        start = data.count(b"\n", 0, off) + 1
        end = start + old.count(b"\n") - (1 if old.endswith(b"\n") else 0)
        sl, el = e.get("start_line"), e.get("end_line")
        if not isinstance(sl, int) or sl != start or (el is not None and el != end):
            raise ApplyError("file_changed", f"lines {start}-{end}", 409)
        new = _style(data, new_t)
        spans.append((off, off + len(old), old + new if op == "insert_after" else new))
    spans.sort()
    out, pos = [], 0
    for a, b, rep in spans:
        if a < pos:
            raise ApplyError("file_changed", "overlapping edits", 409)
        out += [data[pos:a], rep]
        pos = b
    out.append(data[pos:])
    new_data = b"".join(out)
    if new_data == data:
        raise ApplyError("apply_not_allowed", "", 409)
    return new_data


# ---------------------------------------------------------------- backups

def _new_backup_dir(session: Session, tag: str) -> tuple[str, Path]:
    root = session.state_dir / "backups"
    with _directory(session.state_dir, create=True, private=True):
        pass
    with _directory(root, create=True, private=True) as fd:
        stamp = _now().strftime("%Y%m%dT%H%M%S%f")
        bid = f"{stamp}-{tag}-{secrets.token_hex(4)}"
        os.mkdir(bid, 0o700, dir_fd=fd)
        os.fsync(fd)
    return bid, root / bid


def _backup_file(bdir: Path, idx: int, data: bytes) -> str:
    blob = f"{idx}.bak"
    _private_write(bdir / blob, data)
    return blob


def list_backups(session: Session) -> list[dict]:
    root = session.state_dir / "backups"
    out = []
    try:
        with _directory(session.state_dir, private=True):
            pass
        with _directory(root, private=True) as fd:
            names = sorted(os.listdir(fd))
    except OSError:
        return out
    for name in names:
        if not _ID_RE.fullmatch(name):
            continue
        try:
            with _directory(root / name, private=True) as fd:
                m = json.loads(_read_at(fd, "manifest.json"))
        except (OSError, ValueError):
            continue
        if isinstance(m, dict) and m.get("backup_id") == name:
            out.append(m)
    return out


def _load_manifest(session: Session, backup_id) -> tuple[dict, Path]:
    if not isinstance(backup_id, str) or not _ID_RE.match(backup_id):
        raise ApplyError("unknown_backup", "", 404)
    bdir = session.state_dir / "backups" / backup_id
    try:
        with _directory(bdir, private=True) as fd:
            m = json.loads(_read_at(fd, "manifest.json"))
    except (OSError, ValueError):
        raise ApplyError("unknown_backup", "", 404)
    if not isinstance(m, dict) or m.get("backup_id") != backup_id:
        raise ApplyError("unknown_backup", "", 404)
    return m, bdir


# ---------------------------------------------------------------- pure operations

def apply_proposal(session: Session, proposal_id, acknowledge_review=False) -> dict:
    with session.lock:
        try:
            res = _apply(session, proposal_id, acknowledge_review is True)
        except ApplyError as e:
            _log(session, "apply", id=proposal_id if isinstance(proposal_id, str) else None, ok=False, error=e.code)
            raise
        _log(session, "apply", ok=True, **{k: res[k] for k in ("id", "path", "backup_id", "sha256_before", "sha256_after")},
             reviewed=acknowledge_review is True and requires_review(session.proposals[res["id"]]["raw"]))
        return res


def _apply(session: Session, pid, acknowledged: bool = False) -> dict:
    t = session.proposals.get(pid) if isinstance(pid, str) else None
    if t is None:
        raise ApplyError("unknown_proposal", "", 404)
    rt = session.runtime[pid]
    if rt["state"] == "applied":
        raise ApplyError("already_applied", "", 409)
    raw = t["raw"]
    if raw.get("status") == "rejected" or (isinstance(raw.get("apply"), dict) and raw["apply"].get("allowed") is False):
        raise ApplyError("apply_not_allowed", "", 403)
    if requires_review(raw) and not acknowledged:
        raise ApplyError("review_required", "", 428)
    real = session.check_target(t)
    before = _read(t["lexical"])
    sha_before = sha256_bytes(before)
    if sha_before != t["sha"]:
        raise ApplyError("file_changed", "", 409)
    after = apply_edits(before, t["edits"])
    sha_after = sha256_bytes(after)
    expected = raw.get("result_sha256") or (raw.get("target") or {}).get("result_sha256")
    if isinstance(expected, str) and expected.lower() != sha_after:
        raise ApplyError("apply_not_allowed", "result_sha256 mismatch", 409)
    bid, bdir = _new_backup_dir(session, pid)
    blob = _backup_file(bdir, 0, before)
    manifest = {
        "backup_id": bid, "kind": "apply", "proposal_id": pid, "created_at": _iso(_now()), "applied": False,
        "undone_at": None,
        "files": [{"path": str(real), "blob": blob, "sha256_before": sha_before, "sha256_after": sha_after}],
    }
    try:
        _write_json(bdir / "manifest.json", manifest)
        _atomic_write(t["lexical"], after, sha_before, "file_changed")
        rt.update(state="applied", backup_id=bid)
        if sha256_bytes(_read(t["lexical"])) != sha_after:
            raise ApplyError("write_failed", "verify", 500)
        manifest["applied"] = True
        _write_json(bdir / "manifest.json", manifest)
    except OSError as e:
        raise ApplyError("write_failed", str(e), 500)
    return {"ok": True, "id": pid, "path": str(real), "backup_id": bid,
            "sha256_before": sha_before, "sha256_after": sha_after}


def undo(session: Session, backup_id) -> dict:
    with session.lock:
        try:
            res = _undo(session, backup_id)
        except ApplyError as e:
            _log(session, "undo", backup_id=backup_id if isinstance(backup_id, str) else None, ok=False, error=e.code)
            raise
        _log(session, "undo", ok=True, backup_id=res["backup_id"], paths=res["paths"])
        return res


def _undo(session: Session, backup_id) -> dict:
    m, bdir = _load_manifest(session, backup_id)
    if m.get("kind") != "apply":
        raise ApplyError("not_applied", "", 409)
    if m.get("undone_at"):
        raise ApplyError("not_applied", "", 409)
    pid = m.get("proposal_id")
    t = session.proposals.get(pid)
    files = m.get("files")
    if not t or not isinstance(files, list) or len(files) != 1:
        raise ApplyError("path_not_allowed", "", 403)
    f = files[0]
    if f.get("path") != str(t["real"]) or f.get("sha256_before") != t["sha"]:
        raise ApplyError("path_not_allowed", "", 403)
    session.check_target(t)
    current = sha256_bytes(_read(t["lexical"]))
    if current != f.get("sha256_after"):
        if not m.get("applied") and current == f.get("sha256_before"):
            raise ApplyError("not_applied", "", 409)
        raise ApplyError("undo_conflict", "", 409)
    blob_name = f.get("blob")
    if not isinstance(blob_name, str) or os.path.basename(blob_name) != blob_name:
        raise ApplyError("unknown_backup", "", 404)
    try:
        with _directory(bdir, private=True) as fd:
            blob = _read_at(fd, blob_name)
    except OSError:
        raise ApplyError("unknown_backup", "", 404)
    if sha256_bytes(blob) != f["sha256_before"]:
        raise ApplyError("backup_missing", "", 409)
    _atomic_write(t["lexical"], blob, f["sha256_after"], "undo_conflict")
    m["undone_at"] = _iso(_now())
    session.runtime[pid] = {"state": "undone", "backup_id": backup_id}
    try:
        _write_json(bdir / "manifest.json", m)
    except OSError as e:
        raise ApplyError("write_failed", str(e), 500)
    return {"ok": True, "backup_id": backup_id, "paths": [str(t["real"])]}


def backup_all(session: Session) -> dict:
    with session.lock:
        try:
            res = _backup_all(session)
        except ApplyError as e:
            _log(session, "backup", ok=False, error=e.code)
            raise
        _log(session, "backup", ok=True, backup_id=res["backup_id"], files=res["files"])
        return res


def _backup_all(session: Session) -> dict:
    files, bid, bdir = [], None, None
    for real in session.targets():
        t = next(t for t in session.proposals.values() if t["real"] == real)
        try:
            session.check_target(t)
        except ApplyError:
            continue
        data = _read(t["lexical"])
        if bdir is None:
            bid, bdir = _new_backup_dir(session, "all")
        sha = sha256_bytes(data)
        files.append({"path": str(real), "blob": _backup_file(bdir, len(files), data),
                      "sha256_before": sha, "sha256_after": sha})
    if not files:
        raise ApplyError("apply_not_allowed", "", 409)
    _write_json(bdir / "manifest.json", {"backup_id": bid, "kind": "manual", "proposal_id": None,
                                         "created_at": _iso(_now()), "applied": False, "undone_at": None,
                                         "files": files})
    return {"ok": True, "backup_id": bid, "files": len(files)}


# ---------------------------------------------------------------- HTTP

class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, handler, session, html, token, lang):
        super().__init__(addr, handler)
        self.session, self.token, self.lang = session, token, lang
        self.html = html.replace(TOKEN_PLACEHOLDER, token).encode("utf-8")
        self.last_activity = time.monotonic()

    @property
    def allowed_hosts(self) -> set[str]:
        p = self.server_address[1]
        return {f"127.0.0.1:{p}", f"localhost:{p}"}


class _Handler(BaseHTTPRequestHandler):
    server_version = "skivaro"
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):  # silence default stderr logging
        pass

    def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, obj: dict) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _err(self, e: ApplyError) -> None:
        self._json(e.http, {"error": {"code": e.code, "message": MESSAGES.get(e.code, e.code), "detail": e.detail}})

    def _guard(self, need_token: bool) -> None:
        srv: _Server = self.server  # type: ignore[assignment]
        if self.headers.get("Host", "") not in srv.allowed_hosts:
            raise ApplyError("bad_host", "", 403)
        origin = self.headers.get("Origin")
        if origin is not None and origin not in {f"http://{h}" for h in srv.allowed_hosts}:
            raise ApplyError("bad_origin", "", 403)
        if need_token:
            got = self.headers.get(TOKEN_HEADER, "")
            if not hmac.compare_digest(got.encode("utf-8"), srv.token.encode("utf-8")):
                raise ApplyError("unauthorized", "", 403)

    def _body(self) -> dict:
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "application/json":
            raise ApplyError("bad_request", "content-type", 415)
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if n < 0 or n > MAX_BODY:
            raise ApplyError("bad_request", "length", 413)
        try:
            obj = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            raise ApplyError("bad_request", "json", 400)
        if not isinstance(obj, dict):
            raise ApplyError("bad_request", "json", 400)
        return obj

    def do_GET(self):
        srv: _Server = self.server  # type: ignore[assignment]
        srv.last_activity = time.monotonic()
        path = self.path.split("?", 1)[0]
        try:
            if path == "/":
                self._guard(False)
                self._send(200, srv.html, "text/html; charset=utf-8", {
                    "Content-Security-Policy": "default-src 'none'; script-src 'unsafe-inline'; "
                    "style-src 'unsafe-inline'; img-src data: blob:; font-src data:; "
                    "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"})
            elif path == "/api/state":
                self._guard(True)
                st = srv.session.state()
                st["lang"] = srv.lang
                self._json(200, st)
            else:
                self._guard(False)
                raise ApplyError("not_found", "", 404)
        except ApplyError as e:
            self._err(e)

    def do_POST(self):
        srv: _Server = self.server  # type: ignore[assignment]
        srv.last_activity = time.monotonic()
        path = self.path.split("?", 1)[0]
        try:
            self._guard(True)
            body = self._body()
            if path == "/api/apply":
                self._json(200, apply_proposal(srv.session, body.get("id"), body.get("acknowledge_review")))
            elif path == "/api/undo":
                self._json(200, undo(srv.session, body.get("backup_id")))
            elif path == "/api/backup":
                self._json(200, backup_all(srv.session))
            elif path == "/api/shutdown":
                _log(srv.session, "shutdown", ok=True)
                self._json(200, {"ok": True})
                threading.Thread(target=srv.shutdown, daemon=True).start()
            else:
                raise ApplyError("not_found", "", 404)
        except ApplyError as e:
            self._err(e)
        except Exception:  # never leak internals; the log has the action, not the traceback
            self._err(ApplyError("internal", "", 500))


def make_server(data: dict, html: str, *, host="127.0.0.1", port=0, lang="en", base_dir=None,
                state_dir=None, roots=None, token=None) -> _Server:
    """Build (not start) the server. `data` = improvements dict (or a bundle holding it)."""
    if host != "127.0.0.1":
        raise ValueError("skivaro serve binds 127.0.0.1 only")
    session = Session(data, base_dir=base_dir, state_dir=state_dir, roots=roots)
    return _Server((host, port), _Handler, session, html, token or secrets.token_urlsafe(32), lang)


def serve(bundle_or_improvements: dict, html: str, *, host="127.0.0.1", port=0, open_browser=False,
          idle_timeout=1800, lang="en", base_dir=None, state_dir=None, roots=None, on_ready=None) -> None:
    """Blocking. `html` may contain TOKEN_PLACEHOLDER; it is replaced by the run token in the
    response of GET / only. Stops on POST /api/shutdown, idle_timeout seconds without requests,
    or Ctrl-C."""
    srv = make_server(bundle_or_improvements, html, host=host, port=port, lang=lang,
                      base_dir=base_dir, state_dir=state_dir, roots=roots)
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    done = threading.Event()

    def watchdog():
        while not done.wait(min(1.0, max(idle_timeout / 4, 0.05))):
            if time.monotonic() - srv.last_activity > idle_timeout:
                srv.shutdown()
                return

    threading.Thread(target=watchdog, daemon=True).start()
    _log(srv.session, "serve", ok=True, url=url)
    if on_ready:
        on_ready(url, srv)
    if open_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    try:
        srv.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        pass
    finally:
        done.set()
        srv.server_close()


# ---------------------------------------------------------------- CLI

def cmd_serve(args) -> int:
    import sys

    try:
        data = json.loads(Path(args.input).read_text("utf-8"))
    except (OSError, ValueError) as e:
        print(f"skivaro serve: cannot read {args.input}: {e}", file=sys.stderr)
        return 2
    if not isinstance(data, dict):
        print("skivaro serve: input must be a JSON object", file=sys.stderr)
        return 2
    imp = data["improvements"] if isinstance(data.get("improvements"), dict) else data
    try:
        from agent_eval.report.i18n import resolve_lang
        lang = resolve_lang(args.lang, os.environ)
    except ImportError:
        lang = args.lang if args.lang in ("en", "vi") else "en"
    if args.html:
        print("skivaro serve: custom HTML is not supported; the review must match the input", file=sys.stderr)
        return 2
    try:
        from agent_eval.report.report_html import render_html
    except ImportError:
        print("skivaro serve: HTML renderer not available", file=sys.stderr)
        return 2
    html = render_html(data.get("bundle") or data, imp, lang=lang,
                       serve_info={"served": True, "token_placeholder": TOKEN_PLACEHOLDER})
    n = len(Session(imp, base_dir=args.project_dir).targets())
    print(f"skivaro serve: {n} target file(s); Ctrl-C to stop", file=sys.stderr)
    serve(imp, html, port=args.port, open_browser=args.open, idle_timeout=args.idle_timeout, lang=lang,
          base_dir=args.project_dir, on_ready=lambda url, s: print(url, flush=True))
    return 0


def register(sub) -> None:
    s = sub.add_parser("serve", help="serve a report with working Apply/Backup/Undo on 127.0.0.1 (temporary)")
    s.add_argument("input", help="improvements JSON (skivaro improve -o ...) or a bundle containing 'improvements'")
    s.add_argument("--html", help="unsupported: reports are rendered from the input JSON")
    s.add_argument("--open", action="store_true", help="open the browser")
    s.add_argument("--port", type=int, default=0, help="0 = random free port")
    s.add_argument("--idle-timeout", type=float, default=1800, help="seconds without requests before shutdown")
    s.add_argument("--lang", default="auto", help="auto|en|vi")
    s.add_argument("--project-dir", help="where .skivaro/ (backups, apply-log.jsonl) lives; default cwd")
    s.set_defaults(fn=cmd_serve)
