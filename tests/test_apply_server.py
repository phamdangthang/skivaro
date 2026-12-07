import json
import os
import stat
import threading
import time
import urllib.error
import urllib.request

import pytest

from agent_eval.apply import apply_server as A

OLD = "alpha\nbeta\ngamma\n"


def sha(b):
    return A.sha256_bytes(b)


def proposal(pid, path, content: bytes, old="beta\n", new="BETA\n", start=2, **kw):
    p = {"id": pid, "target": {"path": str(path), "sha256": sha(content)}, "kind": "compress",
         "status": "judge_supported",
         "edits": [{"op": "replace", "start_line": start, "end_line": start, "old_text": old, "new_text": new}]}
    p.update(kw)
    return p


@pytest.fixture
def env(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    f = proj / "SKILL.md"
    f.write_bytes(OLD.encode())
    os.chmod(f, 0o640)
    data = {"proposals": [proposal("p1", f, OLD.encode())]}
    s = A.Session(data, base_dir=proj, roots=[proj])
    return proj, f, s


def code(exc):
    return exc.value.code


def test_apply_undo_roundtrip_byte_identical(env):
    proj, f, s = env
    res = A.apply_proposal(s, "p1")
    assert f.read_bytes() == b"alpha\nBETA\ngamma\n"
    assert stat.S_IMODE(os.stat(f).st_mode) == 0o640
    assert s.state()["proposals"][0]["applied"] is True
    A.undo(s, res["backup_id"])
    assert f.read_bytes() == OLD.encode()
    assert stat.S_IMODE(os.stat(f).st_mode) == 0o640
    assert s.state()["proposals"][0]["status"] == "undone"
    m = json.loads((proj / ".skivaro/backups" / res["backup_id"] / "manifest.json").read_text())
    fl = m["files"][0]
    assert (fl["path"], fl["sha256_before"]) == (str(f.resolve()), sha(OLD.encode()))
    assert fl["sha256_after"] == res["sha256_after"]
    log = [json.loads(x) for x in (proj / ".skivaro/apply-log.jsonl").read_text().splitlines()]
    assert [r["action"] for r in log] == ["apply", "undo"] and all(r["ok"] for r in log)
    assert not list(proj.glob(".skivaro-*.tmp"))


def test_undo_refused_when_file_changed_after_apply(env):
    proj, f, s = env
    res = A.apply_proposal(s, "p1")
    f.write_bytes(f.read_bytes() + b"user edit\n")
    with pytest.raises(A.ApplyError) as e:
        A.undo(s, res["backup_id"])
    assert code(e) == "undo_conflict"
    assert f.read_bytes().endswith(b"user edit\n")


def test_undo_twice_refused(env):
    _, f, s = env
    r = A.apply_proposal(s, "p1")
    A.undo(s, r["backup_id"])
    with pytest.raises(A.ApplyError) as e:
        A.undo(s, r["backup_id"])
    assert code(e) == "not_applied"


def test_file_changed_since_proposal(env):
    _, f, s = env
    f.write_bytes(b"alpha\nbeta\ngamma\nextra\n")
    with pytest.raises(A.ApplyError) as e:
        A.apply_proposal(s, "p1")
    assert code(e) == "file_changed"
    assert f.read_bytes() == b"alpha\nbeta\ngamma\nextra\n"


def test_unknown_proposal_and_path_not_from_request(env):
    _, f, s = env
    for bad in ("../etc/passwd", "/etc/passwd", None, 5):
        with pytest.raises(A.ApplyError) as e:
            A.apply_proposal(s, bad)
        assert code(e) == "unknown_proposal"
    with pytest.raises(A.ApplyError) as e:
        A.undo(s, "../../x")
    assert code(e) == "unknown_backup"


def test_symlink_target_refused(tmp_path):
    proj, out = tmp_path / "proj", tmp_path / "outside"
    proj.mkdir(), out.mkdir()
    real = out / "real.md"
    real.write_bytes(OLD.encode())
    link = proj / "link.md"
    link.symlink_to(real)
    s = A.Session({"proposals": [proposal("p1", link, OLD.encode())]}, base_dir=proj, roots=[proj])
    with pytest.raises(A.ApplyError) as e:
        A.apply_proposal(s, "p1")
    assert code(e) == "path_not_allowed"
    assert real.read_bytes() == OLD.encode()
    assert s.targets() == {}


def test_symlinked_parent_escape_refused(tmp_path):
    proj, out = tmp_path / "proj", tmp_path / "outside"
    proj.mkdir(), out.mkdir()
    (out / "real.md").write_bytes(OLD.encode())
    (proj / "d").symlink_to(out)
    s = A.Session({"proposals": [proposal("p1", proj / "d" / "real.md", OLD.encode())]}, base_dir=proj, roots=[proj])
    with pytest.raises(A.ApplyError) as e:
        A.apply_proposal(s, "p1")
    assert code(e) == "path_not_allowed"
    assert (out / "real.md").read_bytes() == OLD.encode()


def test_symlink_swapped_after_load_refused(env, tmp_path):
    proj, f, s = env
    other = tmp_path / "other.md"
    other.write_bytes(OLD.encode())
    f.unlink()
    f.symlink_to(other)
    with pytest.raises(A.ApplyError) as e:
        A.apply_proposal(s, "p1")
    assert code(e) == "path_not_allowed"
    assert other.read_bytes() == OLD.encode()


def test_hunk_must_match_once_at_stated_lines(tmp_path):
    f = tmp_path / "a.md"
    c = b"x\nsame\ny\nsame\n"
    f.write_bytes(c)
    for p in (proposal("dup", f, c, old="same\n", new="S\n", start=2),          # twice in file
              proposal("line", f, c, old="y\n", new="Y\n", start=2),            # wrong line
              proposal("missing", f, c, old="nope\n", new="N\n", start=1),
              proposal("endl", f, c, old="y\n", new="Y\n", start=3, edits=[{"op": "replace", "start_line": 3, "end_line": 4, "old_text": "y\n", "new_text": "Y\n"}])):
        s = A.Session({"proposals": [p]}, base_dir=tmp_path, roots=[tmp_path])
        with pytest.raises(A.ApplyError) as e:
            A.apply_proposal(s, p["id"])
        assert code(e) == "file_changed"
    assert f.read_bytes() == c


def test_crlf_and_bom_preserved(tmp_path):
    f = tmp_path / "a.md"
    c = b"\xef\xbb\xbfone\r\ntwo\r\nthree\r\n"
    f.write_bytes(c)
    p = proposal("p", f, c, old="two\nthree\n", new="2\n", start=2)
    p["edits"][0]["end_line"] = 3
    s = A.Session({"proposals": [p]}, base_dir=tmp_path, roots=[tmp_path])
    r = A.apply_proposal(s, "p")
    assert f.read_bytes() == b"\xef\xbb\xbfone\r\n2\r\n"
    A.undo(s, r["backup_id"])
    assert f.read_bytes() == c


def test_delete_and_insert_after_and_multi_edit(tmp_path):
    f = tmp_path / "a.md"
    c = b"a\nb\nc\nd\n"
    f.write_bytes(c)
    p = {"id": "m", "status": "verified", "target": {"path": str(f), "sha256": sha(c)}, "edits": [
        {"op": "delete", "start_line": 2, "old_text": "b\n", "new_text": ""},
        {"op": "insert_after", "start_line": 4, "old_text": "d\n", "new_text": "e\n"}]}
    s = A.Session({"proposals": [p]}, base_dir=tmp_path, roots=[tmp_path])
    A.apply_proposal(s, "m")
    assert f.read_bytes() == b"a\nc\nd\ne\n"


def test_rejected_proposal_not_applied(env):
    proj, f, _ = env
    p = proposal("r", f, OLD.encode(), status="rejected")
    s = A.Session({"proposals": [p]}, base_dir=proj, roots=[proj])
    with pytest.raises(A.ApplyError) as e:
        A.apply_proposal(s, "r")
    assert code(e) == "apply_not_allowed"


def test_backup_all(tmp_path):
    a, b = tmp_path / "a.md", tmp_path / "b.md"
    a.write_bytes(b"A\n")
    b.write_bytes(b"B\n")
    props = [proposal("1", a, b"A\n", old="A\n", new="x\n", start=1), proposal("2", b, b"B\n", old="B\n", new="y\n", start=1)]
    s = A.Session({"proposals": props}, base_dir=tmp_path, roots=[tmp_path])
    r = A.backup_all(s)
    assert r["files"] == 2
    m = A.list_backups(s)[0]
    blobs = {x["path"]: (tmp_path / ".skivaro/backups" / m["backup_id"] / x["blob"]).read_bytes() for x in m["files"]}
    assert blobs == {str(a.resolve()): b"A\n", str(b.resolve()): b"B\n"}
    with pytest.raises(A.ApplyError) as e:
        A.undo(s, r["backup_id"])
    assert code(e) == "not_applied"


def test_concurrent_double_apply(env):
    _, f, s = env
    results = []

    def go():
        try:
            results.append(A.apply_proposal(s, "p1")["ok"])
        except A.ApplyError as e:
            results.append(e.code)

    ts = [threading.Thread(target=go) for _ in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert results.count(True) == 1 and results.count("already_applied") == 7
    assert f.read_bytes() == b"alpha\nBETA\ngamma\n"
    assert len(A.list_backups(s)) == 1


# ---------------------------------------------------------------- real server

class Client:
    def __init__(self, srv, token):
        self.port = srv.server_address[1]
        self.token = token

    def req(self, method, path, body=None, token="auto", headers=None):
        h = {"Content-Type": "application/json"}
        if token == "auto":
            token = self.token
        if token is not None:
            h[A.TOKEN_HEADER] = token
        h.update(headers or {})
        data = json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=data, method=method, headers=h)
        try:
            with urllib.request.urlopen(r, timeout=5) as resp:
                return resp.status, resp.read(), resp.headers
        except urllib.error.HTTPError as e:
            return e.code, e.read(), e.headers

    def j(self, *a, **k):
        st, body, _ = self.req(*a, **k)
        return st, json.loads(body)


@pytest.fixture
def live(env):
    proj, f, _ = env
    data = {"proposals": [proposal("p1", f, OLD.encode())]}
    html = f"<html>{A.TOKEN_PLACEHOLDER}</html>"
    srv = A.make_server(data, html, base_dir=proj, roots=[proj])
    t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    t.start()
    yield proj, f, srv, Client(srv, srv.token)
    srv.shutdown()
    srv.server_close()


def test_http_token_and_html_injection(live):
    proj, f, srv, c = live
    assert srv.server_address[0] == "127.0.0.1"
    st, body, h = c.req("GET", "/")
    assert st == 200 and body == f"<html>{srv.token}</html>".encode()
    assert "frame-ancestors 'none'" in h["Content-Security-Policy"]
    for bad in (None, "wrong"):
        st, j = c.j("GET", "/api/state", token=bad)
        assert st == 403 and j["error"]["code"] == "unauthorized"
        st, j = c.j("POST", "/api/apply", {"id": "p1"}, token=bad)
        assert st == 403
    assert f.read_bytes() == OLD.encode()
    # the token appears in no API response
    st, body, _ = c.req("GET", "/api/state")
    assert srv.token.encode() not in body


def test_http_bad_host_and_origin(live):
    proj, f, srv, c = live
    st, j = c.j("GET", "/api/state", headers={"Host": "evil.example:%d" % c.port})
    assert st == 403 and j["error"]["code"] == "bad_host"
    st, j = c.j("POST", "/api/apply", {"id": "p1"}, headers={"Host": "evil.example"})
    assert st == 403
    st, j = c.j("POST", "/api/apply", {"id": "p1"}, headers={"Origin": "http://evil.example"})
    assert st == 403 and j["error"]["code"] == "bad_origin"
    st, _, _ = c.req("GET", "/", headers={"Host": "rebind.test:%d" % c.port})
    assert st == 403
    assert f.read_bytes() == OLD.encode()


def test_http_flow_and_errors(live):
    proj, f, srv, c = live
    st, j = c.j("POST", "/api/apply", {"id": "nope", "path": str(f)})
    assert st == 404 and j["error"]["code"] == "unknown_proposal" and j["error"]["message"]
    st, j = c.j("POST", "/api/backup", {})
    assert st == 200 and j["files"] == 1
    st, j = c.j("POST", "/api/apply", {"id": "p1"})
    assert st == 200
    bid = j["backup_id"]
    st, j = c.j("POST", "/api/apply", {"id": "p1"})
    assert st == 409 and j["error"]["code"] == "already_applied"
    st, j = c.j("GET", "/api/state")
    p = j["proposals"][0]
    assert (p["id"], p["applied"], p["backup_id"], p["status"]) == ("p1", True, bid, "applied")
    assert {b["backup_id"] for b in j["backups"]} >= {bid}
    st, j = c.j("POST", "/api/undo", {"backup_id": bid})
    assert st == 200 and f.read_bytes() == OLD.encode()
    # wrong content type (CSRF-style form post) refused
    st, j = c.j("POST", "/api/apply", {"id": "p1"}, headers={"Content-Type": "text/plain"})
    assert st == 415


def test_http_shutdown(env):
    proj, f, _ = env
    srv = A.make_server({"proposals": [proposal("p1", f, OLD.encode())]}, "x", base_dir=proj, roots=[proj])
    t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05})
    t.start()
    c = Client(srv, srv.token)
    st, _ = c.j("POST", "/api/shutdown", {})
    assert st == 200
    t.join(3)
    assert not t.is_alive()
    srv.server_close()


def test_idle_timeout_stops_serve(env):
    proj, f, _ = env
    done = threading.Event()
    t0 = time.monotonic()

    def run():
        A.serve({"proposals": [proposal("p1", f, OLD.encode())]}, "x", idle_timeout=0.4, base_dir=proj, roots=[proj])
        done.set()

    threading.Thread(target=run, daemon=True).start()
    assert done.wait(5)
    assert time.monotonic() - t0 < 4


def test_non_loopback_host_refused(env):
    with pytest.raises(ValueError):
        A.make_server({"proposals": []}, "x", host="0.0.0.0")


# ---------------------------------------------------------------- review acknowledgement (server-side)
@pytest.mark.parametrize("extra", [{"status": "suspected"}, {"status": "needs_human_review"}, {"status": None},
                                   {"status": "judge_supported", "apply": {"requires_review": True}}])
def test_review_required_proposals_need_explicit_acknowledgement(tmp_path, extra):
    proj = tmp_path / "proj"
    proj.mkdir()
    f = proj / "SKILL.md"
    f.write_bytes(OLD.encode())
    p = proposal("p1", f, OLD.encode())
    p.update(extra)
    s = A.Session({"proposals": [p]}, base_dir=proj, roots=[proj])
    assert s.state()["proposals"][0]["requires_review"] is True
    for bad in (False, None, "true", 1, "yes"):
        with pytest.raises(A.ApplyError) as e:
            A.apply_proposal(s, "p1", bad)
        assert e.value.code == "review_required"
    assert f.read_bytes() == OLD.encode() and not (proj / ".skivaro" / "backups").exists()
    # acknowledgement does not bypass the optimistic hash
    f.write_bytes(OLD.encode() + b"x")
    with pytest.raises(A.ApplyError) as e:
        A.apply_proposal(s, "p1", True)
    assert e.value.code == "file_changed"
    f.write_bytes(OLD.encode())
    assert A.apply_proposal(s, "p1", True)["ok"]


def test_judge_supported_needs_no_acknowledgement(env):
    _, _, s = env
    assert s.state()["proposals"][0]["requires_review"] is False
    assert A.apply_proposal(s, "p1")["ok"]


def test_http_apply_enforces_review_acknowledgement(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    f = proj / "SKILL.md"
    f.write_bytes(OLD.encode())
    srv = A.make_server({"proposals": [proposal("p1", f, OLD.encode(), status="suspected")]}, "x", base_dir=proj, roots=[proj])
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    try:
        c = Client(srv, srv.token)
        st, j = c.j("POST", "/api/apply", {"id": "p1"})
        assert st == 428 and j["error"]["code"] == "review_required"
        st, j = c.j("POST", "/api/apply", {"id": "p1", "acknowledge_review": "true"})
        assert st == 428 and f.read_bytes() == OLD.encode()
        assert c.j("GET", "/api/state")[1]["proposals"][0]["requires_review"] is True
        st, j = c.j("POST", "/api/apply", {"id": "p1", "acknowledge_review": True})
        assert st == 200 and j["ok"] and f.read_bytes() != OLD.encode()
    finally:
        srv.shutdown()
        srv.server_close()


def test_backups_are_private_with_permissive_umask_and_existing_directories(env):
    proj, f, s = env
    os.chmod(f, 0o600)
    state = proj / ".skivaro"
    backups = state / "backups"
    backups.mkdir(parents=True)
    os.chmod(state, 0o777)
    os.chmod(backups, 0o777)
    old = os.umask(0)
    try:
        result = A.apply_proposal(s, "p1")
    finally:
        os.umask(old)
    bdir = backups / result["backup_id"]
    for path in (state, backups, bdir):
        assert stat.S_IMODE(path.stat().st_mode) == 0o700
    for path in (bdir / "0.bak", bdir / "manifest.json", state / "apply-log.jsonl"):
        assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_restart_restores_undo_state(env):
    proj, f, s = env
    result = A.apply_proposal(s, "p1")
    restarted = A.Session({"proposals": [proposal("p1", f, OLD.encode())]}, base_dir=proj, roots=[proj])
    state = restarted.state()["proposals"][0]
    assert state["applied"] and state["backup_id"] == result["backup_id"]
    A.undo(restarted, result["backup_id"])
    assert f.read_bytes() == OLD.encode()


def test_failed_manifest_finalization_is_recoverable_after_restart(env, monkeypatch):
    proj, f, s = env
    write = A._write_json

    def fail_finalization(path, manifest):
        if manifest.get("applied"):
            raise OSError("simulated finalization failure")
        return write(path, manifest)

    monkeypatch.setattr(A, "_write_json", fail_finalization)
    with pytest.raises(A.ApplyError) as exc:
        A.apply_proposal(s, "p1")
    assert code(exc) == "write_failed"
    bid = s.state()["proposals"][0]["backup_id"]
    assert bid and f.read_bytes() == b"alpha\nBETA\ngamma\n"
    monkeypatch.setattr(A, "_write_json", write)
    restarted = A.Session({"proposals": [proposal("p1", f, OLD.encode())]}, base_dir=proj, roots=[proj])
    assert restarted.state()["proposals"][0]["backup_id"] == bid
    A.undo(restarted, bid)
    assert f.read_bytes() == OLD.encode()


@pytest.mark.parametrize("operation", ["apply", "undo"])
def test_parent_symlink_swap_during_write_never_touches_outside(tmp_path, monkeypatch, operation):
    proj, outside = tmp_path / "proj", tmp_path / "outside"
    proj.mkdir()
    outside.mkdir()
    parent = proj / "dir"
    parent.mkdir()
    target = parent / "file.md"
    target.write_bytes(OLD.encode())
    other = outside / "file.md"
    other.write_bytes(OLD.encode())
    s = A.Session({"proposals": [proposal("p", target, OLD.encode())]}, base_dir=proj, roots=[proj])
    result = A.apply_proposal(s, "p") if operation == "undo" else None
    read_at = A._read_at
    swapped = False

    def swap_during_final_check(fd, name):
        nonlocal swapped
        if name == target.name and not swapped and any(n.endswith(".tmp") for n in os.listdir(fd)):
            swapped = True
            parent.rename(proj / "moved")
            parent.symlink_to(outside, target_is_directory=True)
        return read_at(fd, name)

    monkeypatch.setattr(A, "_read_at", swap_during_final_check)
    with pytest.raises(A.ApplyError):
        A.undo(s, result["backup_id"]) if result else A.apply_proposal(s, "p")
    assert swapped
    assert other.read_bytes() == OLD.encode()
    assert (proj / "moved" / "file.md").read_bytes() == (
        b"alpha\nBETA\ngamma\n" if operation == "undo" else OLD.encode()
    )


def test_custom_html_is_rejected(tmp_path, capsys):
    from argparse import Namespace

    source = tmp_path / "input.json"
    source.write_text('{"proposals": []}', encoding="utf-8")
    page = tmp_path / "untrusted.html"
    page.write_text("<html>wrong review</html>", encoding="utf-8")
    args = Namespace(input=str(source), html=str(page), lang="en")
    assert A.cmd_serve(args) == 2
    assert "custom HTML is not supported" in capsys.readouterr().err


def test_interrupted_before_swap_is_not_undoable(env, monkeypatch):
    proj, f, s = env

    def fail_before_swap(*args):
        raise A.ApplyError("write_failed")

    monkeypatch.setattr(A, "_atomic_write", fail_before_swap)
    with pytest.raises(A.ApplyError):
        A.apply_proposal(s, "p1")
    bid = A.list_backups(s)[0]["backup_id"]
    restarted = A.Session({"proposals": [proposal("p1", f, OLD.encode())]}, base_dir=proj, roots=[proj])
    with pytest.raises(A.ApplyError) as exc:
        A.undo(restarted, bid)
    assert code(exc) == "not_applied"
    assert f.read_bytes() == OLD.encode()


def test_symlinked_backup_directory_is_refused(env, tmp_path):
    proj, f, s = env
    outside = tmp_path / "outside"
    outside.mkdir()
    state = proj / ".skivaro"
    state.mkdir()
    (state / "backups").symlink_to(outside, target_is_directory=True)
    with pytest.raises(OSError):
        A.apply_proposal(s, "p1")
    assert f.read_bytes() == OLD.encode()
    assert list(outside.iterdir()) == []
