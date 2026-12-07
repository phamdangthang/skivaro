import getpass
import json
from pathlib import Path

from agent_eval.redact import mask_secrets
from agent_eval.redact import redact_bundle

HOME = str(Path.home())
SID = "0a1b2c3d-4e5f-6789-abcd-ef0123456789"
CWD = f"{HOME}/work/secret-project"


def _bundle():
    user = getpass.getuser()
    return {"audit": {"skills": [{"path": f"{CWD}/skills/x"}], "findings": [
        {"id": "security-secret", "detail": "key sk-ant-api03-abcdefghijklmnopqrstuvwxyz0123 mail bob@example.com",
         "evidence": [f"{HOME}/.claude/skills/x/SKILL.md:3", f"/home/other/skills/y:1"]}]},
        "trace": {"sessions": [{"id": SID, "path": f"{HOME}/.claude/projects/-{CWD[1:].replace('/', '-')}/{SID}.jsonl", "cwd": CWD}],
                  "findings": [{"title": f"Repeated calls ({SID[:12]})", "detail": f"owner {user} in {CWD}"}]}}


def test_redact_bundle_leaves_no_home_session_id_user_or_secret():
    out = json.dumps(redact_bundle(_bundle()))
    assert HOME not in out and SID not in out and SID[:12] not in out and "secret-project" not in out
    assert "bob@example.com" not in out and "abcdefghijklmnopqrstuvwxyz0123" not in out and "/home/other" not in out
    assert "project-" in out and "~/.claude/skills/x/SKILL.md:3" in out and "s-" in out
    if len(getpass.getuser()) >= 3:
        assert f'owner {getpass.getuser()} ' not in out


def test_session_ids_map_consistently_and_input_is_not_mutated():
    b = _bundle()
    before = json.dumps(b)
    out = redact_bundle(b)
    assert json.dumps(b) == before
    assert out["trace"]["sessions"][0]["id"] in out["trace"]["sessions"][0]["path"]
    assert out["trace"]["findings"][0]["title"].startswith("Repeated calls (s-")


def test_mask_secrets_unchanged():
    assert "bob@example.com" not in mask_secrets("mail bob@example.com") and mask_secrets("") == ""


def test_audit_only_paths_outside_cwd_and_home_are_hidden():
    b = {"kind": "report", "trace": None, "audit": {"skills": [{"path": "/work/client-secret/demo"}], "findings": [
        {"id": "broken-link", "evidence": ["/work/client-secret/demo/SKILL.md:12"],
         "detail": "see /srv/acme-corp/repo/run.py and ~/clients/acme-corp/notes.md, https://example.org/a/b, 2/3"}]}}
    out = json.dumps(redact_bundle(b, home="/home/someone", cwd="/tmp/elsewhere"))
    assert "client-secret" not in out and "acme-corp" not in out and "/work/" not in out and "/srv/" not in out
    assert "SKILL.md:12" in out and "run.py" in out  # file names and line refs stay usable
    assert "https://example.org/a/b" in out and "2/3" in out  # URLs and ratios untouched


def test_runtime_trees_under_home_keep_structure_but_hash_encoded_project_dirs():
    b = {"evidence": ["/home/someone/.omp/agent/sessions/--var-www-acme-corp--/x.jsonl:3",
                      "/home/someone/.claude/skills/demo/SKILL.md"]}
    out = redact_bundle(b, home="/home/someone", cwd="/tmp/elsewhere")["evidence"]
    assert out[0].startswith("~/.omp/agent/sessions/dir-") and "acme" not in out[0] and out[0].endswith(".jsonl:3")
    assert out[1] == "~/.claude/skills/demo/SKILL.md"
