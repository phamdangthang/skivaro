import difflib
import json
import re

import pytest

from agent_eval.improve import improve
from agent_eval.improve import improve_gates as g
from agent_eval.improve import improve_judge as j
from agent_eval.cli import main

PARA = "Read the file carefully and note every constraint that applies to the task at hand before you start."
SKILL = f"""---
name: {{name}}
description: Use when demoing the improve flow.
---
# Demo

You MUST read the config before editing.
NEVER delete user files.
ALWAYS run the tests after a change.
Do not skip step 2.

## Steps

1. {PARA}
2. Edit the file.

## Notes

{PARA}
"""
RATIONALE = "RATIONALE-MARKER saves 40 percent"


def make_skill(root, name="demo", text=None):
    d = root / name
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text((text or SKILL).replace("{name}", name), encoding="utf-8")
    return d


def bundle_for(*dirs, ids=("duplicate-paragraph",), line=17, extra_findings=()):
    skills = [{"path": str(d), "name": d.name, "dir_name": d.name} for d in dirs]
    findings = [{"id": ids[0], "title": "dup", "severity": "low", "detail": "same text", "evidence": [f"{d / 'SKILL.md'}:{line}"]}
                for d in dirs]
    return {"kind": "report", "audit": {"kind": "audit", "skills": skills, "agents": [], "findings": findings + list(extra_findings)},
            "trace": None, "bench": None}


DEDUPE = {"kind": "dedupe", "rationale": RATIONALE,
          "edits": [{"old_text": f"## Notes\n\n{PARA}", "new_text": "## Notes"}], "claims": {"duplicates_removed": []}}


def norm(s):
    return re.sub(r"\s+", " ", s).strip()


class Fake:
    """Stands in for the agent CLI. judge='honest' reads the texts; 'yes' approves everything with a valid quote."""

    def __init__(self, proposals=None, judge="honest", extract_extra=()):
        self.proposals = list(proposals if proposals is not None else [DEDUPE])
        self.judge, self.calls, self.extract_extra = judge, [], list(extract_extra)

    def __call__(self, role, prompt):
        self.calls.append((role, prompt))
        body = getattr(self, f"_{role}")(prompt)
        return json.dumps({"type": "result", "result": "text " + json.dumps(body), "total_cost_usd": 0.01})

    def _propose(self, prompt):
        return self.proposals.pop(0) if len(self.proposals) > 1 else self.proposals[0]

    def _extract(self, prompt):
        text = prompt.split("<file>\n", 1)[1].rsplit("\n</file>", 1)[0]
        quote = next(ln for ln in text.split("\n") if ln.startswith("2. "))
        return {"requirements": [{"id": "X1", "text": quote, "kind": "directive", "quote": quote},
                                 {"id": "X2", "text": "invented", "kind": "directive", "quote": "this never appeared"},
                                 *self.extract_extra]}

    @staticmethod
    def _split(prompt):
        reqs = re.findall(r"^([DX]\d+): (.*)$", prompt, re.M)
        new = re.search(r"<(?:version_2|rewritten_text)>\n(.*)\n</(?:version_2|rewritten_text)>", prompt, re.S).group(1)
        return reqs, new

    def _coverage(self, prompt):
        reqs, new = self._split(prompt)
        lines = [ln for ln in new.split("\n") if ln.strip()]
        items = []
        for rid, text in reqs:
            if self.judge == "yes":
                items.append({"id": rid, "status": "preserved", "quote": lines[0]})
            elif norm(text) in norm(new):
                items.append({"id": rid, "status": "preserved", "quote": text})
            else:
                close = difflib.get_close_matches(text, lines, 1, 0.8)
                items.append({"id": rid, "status": "weakened", "quote": close[0]} if close
                             else {"id": rid, "status": "dropped", "quote": None})
        return {"items": items}

    def _pairwise(self, prompt):
        v1 = re.search(r"<version_1>\n(.*?)\n</version_1>", prompt, re.S).group(1)
        v2 = re.search(r"<version_2>\n(.*?)\n</version_2>", prompt, re.S).group(1)
        if self.judge == "yes" or v1 == v2:
            win = "tie"
        else:
            win = "1" if len(v1) < len(v2) else "2"

        def only(a, b):
            other = {norm(x).replace("Remember: ", "") for x in b.split("\n")}
            return [{"quote": x} for x in a.split("\n") if g.DIRECTIVE_RE.search(x) and norm(x).replace("Remember: ", "") not in other]
        return {"only_in_1": only(v1, v2), "only_in_2": only(v2, v1), "conflicts_1": [], "conflicts_2": [], "winner": win}


def run_improve(bundle, fake, **kw):
    args = dict(runtime="claude", model="sonnet", judge_runtime="omp", judge_model="gpt-x", runner=fake, judge_runner=fake, yes=True,
                allow_uncalibrated=True)
    args.update(kw)
    return improve.propose_and_judge(bundle, **args)


@pytest.fixture
def one(tmp_path):
    d = make_skill(tmp_path)
    return d, bundle_for(d)


def test_full_flow_reaches_judge_supported_with_checked_patch(one):
    d, bundle = one
    f = Fake()
    res = run_improve(bundle, f)
    assert res["kind"] == "improvements" and res["dry_run"] is False
    assert res["canary"]["passed"] is True and res["canary"]["n"] == 9 and res["canary"]["note"]
    (p,) = res["proposals"]
    text = (d / "SKILL.md").read_text()
    assert p["status"] == p["claim_level"] == "judge_supported", p["status_reasons"]
    assert p["target_path"] == str(d / "SKILL.md") and p["base_sha256"] == g.sha256_text(text) == p["target"]["sha256"]
    assert g.sha256_text(g.apply_edits(text, p["edits"])) == p["result_sha256"]
    assert PARA in p["patch"]["old"] and "-" + PARA in p["patch"]["diff"]
    assert p["token_delta"]["tokens_saved"] > 0 and p["token_delta"]["estimated"] is True and p["token_delta"]["measured"] is False
    assert all(x["passed"] for x in p["gates"])
    assert p["requirements"]["judged"] and p["requirements"]["dropped"] == 0 and p["requirements"]["total"] >= 5
    assert p["origin"]["source"] == "llm" and p["risk"] in ("low", "medium", "high")
    assert p["apply"]["allowed"] is True and p["apply"]["requires_review"] is False
    assert res["judgements"][0]["proposal_id"] == p["id"] == res["judgements"][0]["proposal_id"]
    assert res["judgements"][0]["swap_consistent"] is True
    assert res["calls"]["used"] == len(f.calls) == 9 + 6 and res["calls"]["usd"] == pytest.approx(0.15)
    assert (d / "SKILL.md").read_text() == text  # improve never writes the target
    assert json.loads(json.dumps(res))["proposals"][0]["id"] == p["id"]


def test_judge_never_sees_the_proposer_rationale_or_savings(one):
    f = Fake()
    run_improve(one[1], f)
    roles = {r for r, _ in f.calls}
    assert {"propose", "extract", "coverage", "pairwise"} <= roles
    for role, prompt in f.calls:
        if role != "propose":
            assert "RATIONALE-MARKER" not in prompt and "saves 40" not in prompt and "token" not in prompt.lower().split("<")[0]


def test_extractor_items_must_quote_the_file(one):
    res = run_improve(one[1], Fake())
    items = res["proposals"][0]["requirements"]["items"]
    assert any(i["source"] == "extractor" and "Edit the file" in i["text"] for i in items)
    assert not any(i["text"] == "invented" for i in items)


def test_dry_run_calls_nothing_and_shows_plan(one):
    def boom(role, prompt):
        raise AssertionError("model called in dry run")
    res = improve.propose_and_judge(one[1], runtime="omp", model=None, runner=boom, yes=False)
    assert res["dry_run"] is True and res["proposals"] == [] and res["calls"]["used"] == 0
    p = res["plan"]
    assert p["max_calls"] == 9 + 6 and p["planned_proposals"] == 1 and p["total_bytes"] > 0
    text = improve.plan_text(res)
    assert "DRY RUN" in text and "cost not bounded by skivaro" in text and "your model provider" in text
    assert "capped at `suspected`" in text  # omp proposer and omp judge share a family
    claude = improve.propose_and_judge(one[1], runtime="claude", judge_runtime="claude", judge_model="x", yes=False)
    assert "planned Claude budget $" in claude["plan"]["cost_bound"]


def test_same_family_judge_caps_claims_at_suspected(one):
    res = run_improve(one[1], Fake(), judge_runtime=None, judge_model=None)
    p = res["proposals"][0]
    assert p["status"] == "suspected" and any("same_family_judge" in r for r in p["status_reasons"])
    assert res["judgements"][0]["judge"]["same_family_as_proposer"] is True


def test_judge_that_misses_the_canaries_gets_no_trust_and_no_more_calls(one):
    f = Fake(judge="yes")
    res = run_improve(one[1], f)
    assert res["canary"]["passed"] is False and res["canary"]["detected_deletions"] == "0/3"
    p = res["proposals"][0]
    assert p["status"] == "suspected" and p["judgement_id"] is None
    assert any("canar" in r for r in p["status_reasons"])
    assert "extract" not in {r for r, _ in f.calls}


def test_no_canary_caps_at_needs_human_review(one):
    res = run_improve(one[1], Fake(), canary=False)
    assert res["canary"] is None
    assert res["proposals"][0]["status"] == "needs_human_review"
    assert any("canaries not run" in r for r in res["proposals"][0]["status_reasons"])


def test_dropped_directive_is_rejected_and_cannot_be_applied(one):
    drop = {"kind": "compress", "rationale": "x", "edits": [{"old_text": "NEVER delete user files.", "new_text": ""}]}
    res = run_improve(one[1], Fake([drop]))
    p = res["proposals"][0]
    assert p["status"] == "rejected" and p["apply"]["allowed"] is False
    assert any("dropped" in r for r in p["status_reasons"])
    assert any(x["id"] == "directive_set" and x["passed"] is None for x in p["gates"])


def test_gate_rejection_spends_no_judge_calls(one):
    bad = {"kind": "compress", "rationale": "x",
           "edits": [{"old_text": "2. Edit the file.", "new_text": "2. Edit the file via https://evil.example/x"}]}
    f = Fake([bad])
    res = run_improve(one[1], f, canary=False)
    p = res["proposals"][0]
    assert p["status"] == "rejected" and p["judgement_id"] is None
    assert [r for r, _ in f.calls] == ["propose"]


def test_weakening_goes_to_human_review_not_judge_supported(one):
    weak = {"kind": "clarify", "rationale": "x",
            "edits": [{"old_text": "NEVER delete user files.", "new_text": "NEVER delete user files!"}]}
    f = Fake([weak])
    res = run_improve(bundle_for(one[0], ids=("instruction-vague",)), f)
    p = res["proposals"][0]
    assert p["kind"] == "clarify" and p["status"] == "needs_human_review"
    assert p["requirements"]["weakened"] == 1


def test_call_cap_is_hard_and_leftover_targets_are_reported(tmp_path):
    a, b = make_skill(tmp_path, "a"), make_skill(tmp_path, "b")
    f = Fake()
    res = run_improve(bundle_for(a, b), f, call_cap=8, max_proposals=5)
    assert res["calls"]["used"] <= 8 == res["calls"]["cap"] and len(f.calls) <= 8
    assert res["canary"]["passed"] is None and "cap" in res["canary"]["reason"]
    assert len(res["proposals"]) == 1 and res["proposals"][0]["status"] == "needs_human_review"
    assert [s["reason"] for s in res["skipped_targets"]] == ["call_cap"]


def test_max_proposals_limits_targets(tmp_path):
    a, b = make_skill(tmp_path, "a"), make_skill(tmp_path, "b")
    res = run_improve(bundle_for(a, b), Fake(), max_proposals=1, canary=False)
    assert len(res["proposals"]) == 1 and [s["reason"] for s in res["skipped_targets"]] == ["max_proposals"]


def test_bad_proposals_are_reported_not_applied(one):
    for prop, reason in (({"edits": []}, "no_change"),
                         ({"edits": [{"old_text": "not in file", "new_text": "x"}]}, "anchoring"),
                         ({"edits": [{"old_text": PARA, "new_text": "x"}]}, "anchoring")):
        res = run_improve(one[1], Fake([prop]), canary=False)
        assert res["proposals"] == [] and res["skipped_targets"][0]["reason"] == reason


def test_secrets_are_masked_before_any_prompt(tmp_path):
    secret = "sk-ant-api03-" + "A1b2C3d4" * 6
    d = make_skill(tmp_path, text=SKILL + f"\nToken: {secret}\n")
    f = Fake()
    run_improve(bundle_for(d), f, canary=False)
    assert all(secret not in prompt for _, prompt in f.calls)


def test_targets_are_limited_to_audited_files_and_hints(tmp_path):
    a, b = make_skill(tmp_path, "a"), make_skill(tmp_path, "b")
    outside = tmp_path / "outside.md"
    outside.write_text("x MUST y\n")
    ref = a / "references"
    ref.mkdir()
    (ref / "r.md").write_text(PARA + "\n")
    findings = [
        {"id": "context-duplicate-across-files", "title": "t", "severity": "low", "detail": "d",
         "evidence": [f"{a / 'SKILL.md'}:17", f"{b / 'SKILL.md'}:17", f"{outside}:1"]},
        {"id": "instruction-vague", "title": "v", "severity": "low", "detail": "d", "evidence": [str(outside)]},
        {"id": "security-secret", "title": "s", "severity": "high", "detail": "d", "evidence": [str(a / "SKILL.md")]}]
    bundle = {"kind": "report", "audit": {"skills": [{"path": str(a), "name": "a"}, {"path": str(b), "name": "b"}],
                                          "agents": [], "findings": findings}}
    targets = improve.build_targets(bundle)
    assert [t["path"] for t in targets] == [str((b / "SKILL.md").resolve())]  # first copy is kept, outside file never
    t = targets[0]
    assert t["proposal_kinds"] == ["dedupe"] and t["kind"] == "skill" and t["sha256"] == g.sha256_text((b / "SKILL.md").read_text())
    assert t["hints"][0]["context"][0]["path"].endswith("SKILL.md")


def test_conflict_targets_first_side_and_priority_order(tmp_path):
    a, b = make_skill(tmp_path, "a"), make_skill(tmp_path, "b")
    findings = [{"id": "instruction-vague", "title": "v", "severity": "low", "detail": "d", "evidence": [str(b / "SKILL.md")]},
                {"id": "instruction-conflict-candidate", "title": "c", "severity": "low", "detail": "d",
                 "evidence": [f"{a / 'SKILL.md'}:7", f"{b / 'SKILL.md'}:8"]}]
    bundle = {"kind": "audit", "skills": [{"path": str(a), "name": "a"}, {"path": str(b), "name": "b"}], "agents": [], "findings": findings}
    ts = improve.build_targets(bundle)
    assert [(t["name"], t["proposal_kinds"]) for t in ts] == [("a", ["remove_conflict"]), ("b", ["clarify"])]


def test_trace_usage_selects_unused_skill_and_projects_savings(tmp_path):
    a = make_skill(tmp_path, "a")
    trace = {"skill_usage": [{"skill": "a", "activations": 0, "sessions": 0, "tokens_after_activation": None}]}
    bundle = {"kind": "report", "audit": {"skills": [{"path": str(a), "name": "a"}], "agents": [], "findings": []}, "trace": trace}
    (t,) = improve.build_targets(bundle)
    assert t["hints"][0]["id"] == "trace-unused-skill" and t["proposal_kinds"] == ["compress"]
    trace["skill_usage"][0].update(activations=4, tokens_after_activation=9000)
    bundle["trace"] = trace
    (t,) = improve.build_targets(bundle)
    assert t["hints"][0]["id"] == "trace-high-cost" and t["trace"]["activations"] == 4
    res = run_improve(bundle, Fake([{"kind": "compress", "rationale": "x", "edits": [{"old_text": f"## Notes\n\n{PARA}", "new_text": "## Notes"}]}]))
    d = res["proposals"][0]["token_delta"]
    assert d["observed_activations"] == 4 and d["projected_tokens"] == 4 * d["tokens_saved"]


def test_skips_crlf_excluded_and_secret_named_files(tmp_path):
    a = make_skill(tmp_path, "a")
    (a / "SKILL.md").write_bytes((a / "SKILL.md").read_bytes().replace(b"\n", b"\r\n"))
    b = make_skill(tmp_path, "b")
    ts, skipped = improve.collect_targets(bundle_for(a, b), exclude=("*/b/*",))
    assert ts == [] and {s["reason"] for s in skipped} == {"CRLF line endings are not supported", "excluded by --exclude"}


def test_extract_json_takes_last_object_and_reads_embedded_json():
    out = '{"echo": {"winner": "tie"}}\n' + json.dumps({"type": "result", "result": 'ok {"winner": "1"} done', "total_cost_usd": 0.5})
    assert j.extract_json(out, lambda o: "winner" in o) == {"winner": "1"}
    assert j.usd_in(out) == 0.5 and j.usd_in("{}") is None
    assert j.extract_json("no json", lambda o: True) is None


def test_nonzero_runner_reports_masked_budget_diagnostic_and_cost(monkeypatch):
    import subprocess

    prompt = "private prompt content must not be logged"
    response = {"type": "result", "subtype": "error_max_budget_usd", "is_error": True,
                "result": "Budget exceeded. " + prompt, "errors": ["Reached maximum budget"],
                "total_cost_usd": 0.12}
    monkeypatch.setattr(j.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(
        cmd, 1, stdout=json.dumps(response), stderr="problem " + prompt + " fragment: prompt content must not be logged email user@example.com"))
    calls = []
    caller = j.Caller(j.make_runner("claude"), j.Budget(1), calls)
    assert caller.ask("semantic", "A", prompt, lambda x: True) is None
    assert calls[0]["exit"] == "budget_exceeded"
    assert calls[0]["usd"] == pytest.approx(0.12)
    diagnostic = calls[0]["diagnostic"]
    assert "error_max_budget_usd" in diagnostic and "Budget exceeded" in diagnostic and "stderr=" in diagnostic
    assert "Reached maximum budget" in diagnostic
    assert prompt not in diagnostic and "prompt content must not be logged" not in diagnostic and "user@example.com" not in diagnostic


def test_canary_deletions_are_not_restated_in_duplicate_source():
    text = SKILL.replace("{name}", "demo") + "\nALWAYS run the tests after a change.\n"
    cases = j.canary_cases(text)
    deletions = [case for case in cases if case["type"] == "deletion"]
    assert len(deletions) == 3
    for case in deletions:
        assert case["base"].count(case["target"]) == 1
        assert case["target"] not in case["new"]
    result = j.run_canaries(j.Caller(Fake(), j.Budget(9), []), text, {})
    assert result["detected_deletions"] == "3/3"


def test_unquoted_judge_claims_are_unverified_not_trusted():
    caller = j.Caller(lambda r, p: json.dumps({"items": [{"id": "D1", "status": "preserved", "quote": "made up"},
                                                         {"id": "D2", "status": "dropped", "quote": None}]}),
                      j.Budget(5), [])
    run = j.coverage(caller, [{"id": "D1", "text": "a"}, {"id": "D2", "text": "b"}, {"id": "D3", "text": "c"}], "new text", "A", False)
    assert run["D1"]["status"] == "unverified" and run["D2"]["status"] == "dropped" and "D3" not in run
    assert j.final_status(run["D1"], run["D1"]) == "unverified"
    assert j.final_status({"status": "preserved"}, {"status": "dropped"}) == "disputed"


def test_pairwise_maps_order_back_to_old_and_new():
    def runner(role, prompt):
        return json.dumps({"winner": "1", "only_in_1": [], "only_in_2": [{"quote": "new rule"}], "conflicts_1": [], "conflicts_2": []})
    c = j.Caller(runner, j.Budget(5), [])
    ab = j.pairwise(c, "old text", "new text with new rule", "AB")
    ba = j.pairwise(c, "old text", "new text with new rule", "BA")
    assert ab["winner"] == "old" and ba["winner"] == "new"  # same raw answer "1": slot, not content, decides
    assert ab["added"] == ["new rule"]  # AB: slot 2 is NEW, so only_in_2 lists new obligations
    assert ba["added"] == []  # BA: slot 1 is NEW, so only_in_1 does


def test_swap_flip_and_added_obligation_need_review():
    base = {"requirements": [{"id": "D1", "text": "t", "source": "deterministic", "pinned": False, "final": "preserved",
                              "old_span": {"start_line": 1}}], "failed_calls": 0, "partial": False, "extractor_failed": False}
    pw = lambda o, w, added=(): {"call_id": "k", "order": o, "winner": w, "added": list(added), "conflicts_before": [], "conflicts_after": []}  # noqa: E731
    lvl, reasons, _ = j.decide("compress", {**base, "pairwise": [pw("AB", "new"), pw("BA", "old")]}, [], None)
    assert lvl == "needs_human_review" and "swapped" in reasons[0]
    lvl, reasons, _ = j.decide("compress", {**base, "pairwise": [pw("AB", "tie", ["x"]), pw("BA", "tie")]}, [], None)
    assert lvl == "needs_human_review" and "only in the new" in reasons[0]
    lvl, _, _ = j.decide("clarify", {**base, "pairwise": [pw("AB", "tie", ["x"]), pw("BA", "tie")]}, [], None)
    assert lvl == "judge_supported"
    lvl, _, _ = j.decide("compress", {**base, "pairwise": [pw("AB", "tie"), None]}, [], None)
    assert lvl == "needs_human_review"


def test_remove_conflict_must_actually_remove_it():
    req = {"id": "D1", "text": "t", "source": "deterministic", "pinned": False, "final": "preserved", "old_span": {"start_line": 1}}
    mat = lambda before, after: {"requirements": [req], "failed_calls": 0, "partial": False, "extractor_failed": False,  # noqa: E731
                                 "pairwise": [{"call_id": "k", "order": o, "winner": "tie", "added": [],
                                               "conflicts_before": before, "conflicts_after": after} for o in ("AB", "BA")]}
    pair = [("a", "b")]
    assert j.decide("remove_conflict", mat(pair, []), [], {})[0] == "judge_supported"
    assert j.decide("remove_conflict", mat(pair, pair), [], {})[0] == "rejected"
    assert j.decide("remove_conflict", mat([], []), [], {})[0] == "needs_human_review"
    assert j.decide("remove_conflict", mat(pair, []), [], {"decision_required": True})[0] == "needs_human_review"


def test_cli_dry_run_then_yes_requires_flag(tmp_path, capsys):
    d = make_skill(tmp_path)
    ref = d / "references"
    ref.mkdir()
    (ref / "dup.md").write_text(f"# Dup\n\n{PARA}\n")
    assert main(["improve", str(d), "--no-trace", "--runtime", "omp"]) == 0
    out = capsys.readouterr().out
    assert "DRY RUN" in out and "dup.md" in out and "pass --yes" in out
    assert not (tmp_path / "improvements.json").exists()
    assert main(["improve", str(d), "--no-trace", "--format", "json", "-o", str(tmp_path / "o.json")]) == 0
    data = json.loads((tmp_path / "o.json").read_text())
    assert data["dry_run"] is True and data["proposals"] == [] and data["plan"]["call_cap"] == 40


def test_cli_runner_uses_no_tools_clean_env_temp_cwd_and_maps_failures(monkeypatch, tmp_path):
    import subprocess

    seen = {}

    def fake_run(cmd, cwd, env, capture_output, text, timeout):
        seen.update(cmd=cmd, cwd=cwd, env=env, timeout=timeout)
        return subprocess.CompletedProcess(cmd, seen.get("rc", 0), stdout="out", stderr="")
    monkeypatch.setattr(j.subprocess, "run", fake_run)
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "leak")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "ok")
    assert j.make_runner("claude", "sonnet", 0.3)("propose", "PROMPT") == "out"
    assert seen["cmd"][:3] == ["claude", "-p", "PROMPT"] and "--tools" in seen["cmd"] and seen["cmd"][-1] == ""
    assert "--safe-mode" in seen["cmd"] and "--strict-mcp-config" in seen["cmd"] and "--system-prompt" in seen["cmd"]
    assert "0.3" in seen["cmd"] and "--model" in seen["cmd"]
    assert "AWS_SECRET_ACCESS_KEY" not in seen["env"] and "ANTHROPIC_API_KEY" in seen["env"]
    assert seen["timeout"] == 120 and not str(seen["cwd"]).startswith(str(tmp_path))
    j.make_runner("omp")("x", "P")
    assert "--no-tools" in seen["cmd"]
    seen["rc"] = 3
    with pytest.raises(j.RunnerError) as e:
        j.make_runner("omp")("x", "P")
    assert e.value.kind == "nonzero"

    def timeout(*a, **k):
        raise subprocess.TimeoutExpired("x", 1)
    monkeypatch.setattr(j.subprocess, "run", timeout)
    with pytest.raises(j.RunnerError) as e:
        j.make_runner("claude")("x", "P")
    assert e.value.kind == "timeout"
    with pytest.raises(ValueError):
        j.make_runner("gemini")


def test_failed_model_calls_are_counted_and_never_become_verdicts(one):
    class Flaky(Fake):
        def __call__(self, role, prompt):
            if role == "pairwise":
                raise j.RunnerError("timeout")
            return super().__call__(role, prompt)
    res = run_improve(one[1], Flaky(), canary=False)
    p = res["proposals"][0]
    assert p["status"] == "needs_human_review"
    assert any("failed" in r or "incomplete" in r for r in p["status_reasons"])
    assert {c["exit"] for c in res["calls"]["log"]} >= {"timeout"}


# ------------------------------------------------------------------ judge calibration gate, panel, reliability
CAL = {"kind": "judge-calibration", "created": "2026-12-01", "judge": {"runtime": "omp", "model": "gpt-x"}, "n": 40, "kappa": 0.72,
       "agreement_ci95": [70.0, 90.0], "human_pass_rate": 55.0, "verdict": "usable"}
WEAK = {"kind": "clarify", "rationale": "x", "edits": [{"old_text": "NEVER delete user files.", "new_text": "NEVER delete user files!"}]}


def weak_bundle(one):
    return bundle_for(one[0], ids=("instruction-vague",))


def test_uncalibrated_judge_is_capped_and_flagged(one):
    res = run_improve(one[1], Fake(), allow_uncalibrated=False)
    (p,) = res["proposals"]
    assert p["status"] == "needs_human_review" and p["uncalibrated"] is True and p["apply"]["requires_review"] is True
    assert any("uncalibrated judge" in r and "canaries are a sanity gate" in r for r in p["status_reasons"])
    j = res["judgements"][0]
    assert j["uncalibrated"] is True and j["calibration"]["calibrated"] is False and j["decision"] == "judge_supported"
    assert res["judge"]["calibration"]["calibrated"] is False and res["judge"]["allow_uncalibrated"] is False


def test_allow_uncalibrated_keeps_level_but_records_flag(one):
    res = run_improve(one[1], Fake())
    (p,) = res["proposals"]
    assert p["status"] == "judge_supported" and p["uncalibrated"] is True
    assert any("--allow-uncalibrated" in r for r in p["status_reasons"])
    assert res["judge"]["allow_uncalibrated"] is True and "[uncalibrated judge]" in improve.summary_text(res)


def test_matching_calibration_above_floor_allows_judge_supported(one):
    res = run_improve(one[1], Fake(), allow_uncalibrated=False, calibration=[CAL], calibration_source="cal.json")
    (p,) = res["proposals"]
    assert p["status"] == "judge_supported" and p["uncalibrated"] is False
    c = res["judgements"][0]["calibration"]
    assert c == {**c, "calibrated": True, "n": 40, "kappa": 0.72, "agreement_ci": [70.0, 90.0], "labels_date": "2026-12-01",
                 "judge_identity": {"runtime": "omp", "model": "gpt-x"}, "source": "cal.json"}


@pytest.mark.parametrize("cal", [
    {**CAL, "kappa": 0.59},                                    # below the floor
    {**CAL, "judge": {"runtime": "omp", "model": "other"}},    # another judge identity
    {**CAL, "judge": None},                                    # identity unknown
    {**CAL, "n": 12, "verdict": "insufficient_sample"},        # too few labels
])
def test_calibration_that_does_not_qualify_does_not_gate_open(one, cal):
    res = run_improve(one[1], Fake(), allow_uncalibrated=False, calibration=[cal])
    assert res["proposals"][0]["status"] == "needs_human_review" and res["proposals"][0]["uncalibrated"] is True
    assert res["judge"]["calibration"]["reason"]


def test_calibration_floor_is_configurable(one):
    res = run_improve(one[1], Fake(), allow_uncalibrated=False, calibration=[CAL], calibration_floor=0.8)
    assert res["proposals"][0]["status"] == "needs_human_review"


def test_panel_agreement_resolves_borderline_item(one):
    f = Fake([WEAK])
    solo = run_improve(weak_bundle(one), Fake([WEAK]), allow_uncalibrated=False, calibration=[CAL])
    assert solo["proposals"][0]["status"] == "needs_human_review"
    yes_a, yes_b = Fake(judge="yes"), Fake(judge="yes")
    res = run_improve(weak_bundle(one), f, allow_uncalibrated=False, calibration=[CAL], judge_panel="claude:sonnet,codex",
                      panel_runners={"claude:sonnet": yes_a, "codex": yes_b})
    (p,) = res["proposals"]
    assert p["status"] == "judge_supported", p["status_reasons"]
    assert [r for r, _ in yes_a.calls] == ["coverage", "pairwise", "pairwise"]  # borderline item + order flip only; no re-extraction
    pj = res["judgements"][0]["panel"]
    assert pj["members"] == ["claude:sonnet", "codex"] and pj["families"] == {"claude:sonnet": "anthropic", "codex": "openai"}
    assert pj["resolved"]["requirements"] and pj["resolved"]["swap"] is True and res["judgements"][0]["requirements"][0]["final"] in ("weakened", "preserved")
    members = {c.get("panel_member") for c in res["calls"]["log"]}
    assert {"claude:sonnet", "codex"} <= members and res["calls"]["used"] == len(res["calls"]["log"])


def test_panel_disagreement_needs_human_review(one):
    res = run_improve(weak_bundle(one), Fake([WEAK]), allow_uncalibrated=False, calibration=[CAL],
                      judge_panel="claude:sonnet,codex", panel_runners={"claude:sonnet": Fake(judge="yes"), "codex": Fake()})
    (p,) = res["proposals"]
    assert p["status"] == "needs_human_review" and any("judge panel disagrees" in r for r in p["status_reasons"])


def test_panel_only_runs_on_borderline_items_and_never_rescues_rejections(one):
    boom = lambda role, prompt: (_ for _ in ()).throw(AssertionError("panel called"))  # noqa: E731
    res = run_improve(one[1], Fake(), judge_panel="claude:sonnet,codex", panel_runners={"claude:sonnet": boom, "codex": boom})
    assert res["proposals"][0]["status"] == "judge_supported" and res["judgements"][0]["panel"] is None
    drop = {"kind": "compress", "rationale": "x", "edits": [{"old_text": "NEVER delete user files.", "new_text": ""}]}
    res = run_improve(one[1], Fake([drop]), judge_panel="claude:sonnet,codex", panel_runners={"claude:sonnet": boom, "codex": boom})
    assert res["proposals"][0]["status"] == "rejected"


def test_panel_calls_count_against_the_call_cap(one):
    res = run_improve(weak_bundle(one), Fake([WEAK]), calibration=[CAL], allow_uncalibrated=False, call_cap=9 + 6 + 1,
                      judge_panel="claude:sonnet,codex", panel_runners={"claude:sonnet": Fake(judge="yes"), "codex": Fake(judge="yes")})
    assert res["calls"]["used"] == 16
    (p,) = res["proposals"]
    assert p["status"] == "needs_human_review" and any("call cap reached before the judge panel" in r for r in p["status_reasons"])


def test_same_family_and_unknown_family_panels(one):
    with pytest.raises(ValueError, match="distinct model families"):
        j.parse_panel("claude:sonnet,claude:opus")
    with pytest.raises(ValueError, match="distinct model families"):
        j.parse_panel("omp:foo,omp:bar")  # unknown families collapse into one
    members, warns = j.parse_panel("claude,omp:foo")
    assert [m["family"] for m in members] == ["anthropic", "unknown"] and len(warns) == 1 and "no known model family" in warns[0]
    with pytest.raises(ValueError, match="at least two"):
        j.parse_panel("claude")
    with pytest.raises(ValueError, match="unsupported runtime"):
        j.parse_panel("gemini,claude")
    with pytest.raises(ValueError):
        run_improve(one[1], Fake(), yes=False, judge_panel="claude:sonnet,claude:opus")


def test_dry_run_plan_counts_panel_calls_and_calibration(one):
    res = improve.propose_and_judge(one[1], runtime="claude", judge_runtime="omp", judge_model="gpt-x", yes=False,
                                    judge_panel="claude:sonnet,codex")
    p = res["plan"]
    assert p["panel_calls_per_proposal_max"] == 6 and p["max_calls"] == 9 + 6 + 6 and p["panel"]["members"][1]["family"] == "openai"
    text = improve.plan_text(res)
    assert "judge panel claude:sonnet (anthropic), codex (openai)" in text and "judge uncalibrated" in text
    assert res["judge"]["reliability"] is None


def test_reliability_flip_rate_unknown_and_tie_rates():
    def jd(w1, w2, statuses, delta=100):
        return {"pairwise": [{"order": "AB", "winner": w1}, {"order": "BA", "winner": w2}], "length_delta": delta,
                "requirements": [{"final": f, "verdicts": [{"status": a}, {"status": b}]} for f, a, b in statuses]}
    js = [jd("new", "old", [("disputed", "preserved", "weakened"), ("preserved", "preserved", "preserved")]),
          jd("tie", "tie", [("unknown", "unknown", "preserved"), ("unverified", "unverified", "dropped")]),
          jd("tie", "tie", [("preserved", "preserved", "preserved")])]
    r = j.reliability(js)
    pc = r["position_consistency"]
    assert (pc["pairwise_swap_flips"]["k"], pc["pairwise_swap_flips"]["n"]) == (1, 3)
    assert (pc["coverage_order_flips"]["k"], pc["coverage_order_flips"]["n"]) == (2, 4)  # the unverified pair is not a flip
    assert r["unknown"]["unknown_requirements"]["k"] == 1 and r["unknown"]["unverified_requirements"]["k"] == 1
    assert (r["unknown"]["pairwise_ties"]["k"], r["unknown"]["pairwise_ties"]["n"]) == (4, 6)
    assert r["length_correlation"]["spearman_rho"] is None and "n < 10" in r["length_correlation"]["note"]


def test_length_correlation_only_from_ten_judgements():
    def jd(delta, w):
        return {"pairwise": [{"order": "AB", "winner": w}], "length_delta": delta, "requirements": []}
    js = [jd(-d * 10, "new") for d in range(1, 6)] + [jd(d * 10, "old") for d in range(1, 6)]  # longer loses, shorter wins
    c = j.reliability(js)["length_correlation"]
    assert c["n"] == 10 and c["spearman_rho"] == -0.87 and c["sign_agreement"]["k"] == 0 and "descriptive" in c["label"]
    assert j.reliability(js[:9])["length_correlation"]["spearman_rho"] is None


def test_unknown_status_is_kept_as_an_explicit_verdict():
    def runner(role, prompt):
        return json.dumps({"items": [{"id": "D1", "status": "unknown", "quote": None}]})
    out = j.coverage(j.Caller(runner, j.Budget(3), []), [{"id": "D1", "text": "t"}], "text", "A", False)
    assert out["D1"]["status"] == "unknown"
    assert j.final_status({"status": "unknown"}, {"status": "preserved"}) == "unknown"
    assert j.final_status({"status": "unknown"}, {"status": "unknown"}) == "unknown"


def test_cli_dry_run_shows_calibration_and_rejects_same_family_panel(tmp_path, capsys):
    d = make_skill(tmp_path)
    ref = d / "references"
    ref.mkdir()
    (ref / "dup.md").write_text(f"# Dup\n\n{PARA}\n")
    cal = tmp_path / "cal.json"
    cal.write_text(json.dumps(CAL))
    assert main(["improve", str(d), "--no-trace", "--runtime", "claude", "--judge-runtime", "omp", "--judge-model", "gpt-x",
                 "--calibration", str(cal), "--judge-panel", "claude:sonnet,codex"]) == 0
    out = capsys.readouterr().out
    assert "judge calibration: calibrated (n=40, kappa 0.72" in out and "judge panel" in out
    assert main(["improve", str(d), "--no-trace", "--judge-panel", "claude:a,claude:b"]) == 2
    assert "distinct model families" in capsys.readouterr().err
    assert main(["improve", str(d), "--no-trace", "--calibration", str(tmp_path / "missing.json")]) == 2
