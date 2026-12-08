import json
import re

import pytest
from test_improve import DEDUPE
from test_improve import PARA
from test_improve import Fake
from test_improve import bundle_for
from test_improve import make_skill

from agent_eval.cli import main
from agent_eval.improve import campaign
from agent_eval.improve import improve_judge as j
from agent_eval.improve import verify as V
from agent_eval.report import report_html

RUN = dict(runtime="claude", model="sonnet", judge_runtime="omp", judge_model="gpt-x")


def skills(tmp_path, n=7):
    return [make_skill(tmp_path, f"s{i}") for i in range(n)]


def run(bundle, fake, tmp_path, **kw):
    args = dict(RUN, runner=fake, judge_runner=fake, yes=True, state_path=tmp_path / "state.json", emit=lambda s: None)
    args.update(kw)
    return campaign.run_campaign(bundle, **args)


class Boom:
    def __call__(self, role, prompt):
        raise AssertionError(f"model called: {role}")


class CostlyPropose(Fake):
    """Proposer calls report $1.00, everything else a cent: trips the runaway guard on the first proposal."""

    def __call__(self, role, prompt):
        out = json.loads(super().__call__(role, prompt))
        out["total_cost_usd"] = 1.0 if role == "propose" else 0.01
        return json.dumps(out)


class Failing:
    def __call__(self, role, prompt):
        raise j.RunnerError("exit", "boom")


# ------------------------------------------------------------------ ranking
def test_ranking_is_deterministic_and_explained(tmp_path):
    ds = skills(tmp_path, 4)
    vague = {"id": "instruction-conflict-candidate", "title": "c", "severity": "high", "detail": "x", "evidence": [f"{ds[3] / 'SKILL.md'}:5"]}
    trace = {"kind": "trace", "scope": {"sessions": 6}, "skill_usage": [
        {"skill": "s0", "activations": 0, "sessions": 0}, {"skill": "s1", "activations": 8, "sessions": 3, "tokens_after_activation": 10}]}
    bundle = {**bundle_for(*ds, extra_findings=[vague]), "trace": trace}
    a, _ = campaign.rank_targets(bundle)
    b, _ = campaign.rank_targets(json.loads(json.dumps(bundle)))
    assert [(t["key"], t["score"]) for t in a] == [(t["key"], t["score"]) for t in b]
    assert [t["rank"] for t in a] == list(range(1, len(a) + 1))
    by = {t["name"]: t for t in a if not t["set_level"]}
    assert by["s3"]["rank"] == 1 and by["s3"]["score_parts"]["findings"] == 3 * 3 + 2 * 1  # conflict/high + duplicate/low
    assert by["s0"]["score_parts"]["usage"] == 5.0 and any("not read in 6" in r for r in by["s0"]["reasons"])
    assert by["s2"]["score_parts"]["usage"] == 5.0  # no trace row in a non-empty window = not read
    assert 0 < by["s1"]["score_parts"]["usage"] < 5 and any("read 8x" in r for r in by["s1"]["reasons"])
    assert all(t["score"] == pytest.approx(sum(t["score_parts"].values()), abs=0.011) for t in a)
    assert "findings" in campaign.FORMULA and "always" in campaign.FORMULA


def test_files_without_evidence_are_listed_but_not_sent(tmp_path):
    d = make_skill(tmp_path, "big")
    tiny = make_skill(tmp_path, "tiny", text="---\nname: tiny\ndescription: x\n---\nok\n")
    bundle = bundle_for(d)
    bundle["audit"]["skills"].append({"path": str(tiny), "name": "tiny", "dir_name": "tiny"})
    f = Fake()
    res = run(bundle, f, tmp_path, min_score=2.0, wave_size=5)
    recs = {r["name"]: r for r in json.loads((tmp_path / "state.json").read_text())["targets"].values()}
    assert recs["tiny"]["status"] == "skipped" and recs["tiny"]["reason"] == "no_evidence"
    assert recs["big"]["status"] in ("judged", "proposed")
    assert {p["target_path"] for p in res["proposals"]} == {str(d / "SKILL.md")}
    assert res["campaign"]["skipped_by_reason"] == {"no_evidence": 1}


# ------------------------------------------------------------------ waves and caps
def test_waves_split_canaries_once_and_each_wave_discloses_its_cap_first(tmp_path):
    ds = skills(tmp_path)
    f, lines = Fake(), []
    res = run(bundle_for(*ds), f, tmp_path, wave_size=3, emit=lines.append)
    assert [w["targets"] for w in res["campaign"]["waves"]] == [3, 3, 1]
    assert len(res["proposals"]) == 7 and res["calls"]["used"] == len(f.calls) == 9 + 7 * 6
    heads = [ln for ln in lines if ln.startswith("wave ")]
    assert len(heads) == 3 and "up to 27 calls (cap 27" in heads[0] and "up to 18 calls (cap 18" in heads[1]
    assert "canary" not in heads[1] and res["campaign"]["stopped"] is None
    assert res["campaign"]["files_analysed"] == 7 and res["campaign"]["files_total"] == 7


def test_total_call_cap_is_hard_and_leftovers_are_reported(tmp_path):
    ds = skills(tmp_path)
    f = Fake()
    res = run(bundle_for(*ds), f, tmp_path, wave_size=3, call_cap_total=9 + 6 * 4)
    assert len(f.calls) <= 33 and len(res["proposals"]) == 4
    left = [s for s in res["campaign"]["skipped"] if s["reason"] == "over_budget"]
    assert len(left) == 3 and all("call-cap-total" in s["detail"] for s in left)
    assert "left out" in res["campaign"]["stopped"] and res["campaign"]["files_analysed"] == 4


def test_max_waves_stops_after_n_waves(tmp_path):
    ds = skills(tmp_path)
    f = Fake()
    res = run(bundle_for(*ds), f, tmp_path, wave_size=3, max_waves=1)
    assert len(res["proposals"]) == 3 and len(f.calls) == 9 + 3 * 6
    assert sum(1 for s in res["campaign"]["skipped"] if s["reason"] == "over_budget") == 4


def test_dry_run_plans_waves_and_sends_nothing(tmp_path):
    ds = skills(tmp_path)
    res = campaign.run_campaign(bundle_for(*ds), wave_size=3, state_path=tmp_path / "state.json", runner=Boom(), yes=False,
                                runtime="claude", judge_runtime="claude", judge_model="other")
    p = res["plan"]
    assert res["dry_run"] and res["proposals"] == [] and not (tmp_path / "state.json").exists()
    assert [len(w["files"]) for w in p["waves"]] == [3, 3, 1] and p["waves"][0]["canary_calls"] == 9 and p["waves"][1]["canary_calls"] == 0
    assert p["max_calls"] == 9 + 7 * 6 and p["cost_bound_usd"] == pytest.approx(51 * 0.2)
    assert len(p["files"]) == 7 and all(f["reasons"] for f in p["files"])
    text = campaign.plan_text(res)
    assert "wave 1:" in text and "wave 3:" in text and "DRY RUN" in text and "rank formula" in text and "resumes" in text


# ------------------------------------------------------------------ resume, abort, failure
def test_rerun_resumes_and_never_repeats_paid_work(tmp_path):
    ds = skills(tmp_path)
    bundle = bundle_for(*ds)
    first = Fake()
    r1 = run(bundle, first, tmp_path, wave_size=3, max_waves=1)
    assert len(r1["proposals"]) == 3
    second = Fake()
    r2 = run(bundle, second, tmp_path, wave_size=3)
    assert len(second.calls) == 4 * 6  # canary reused from the state file, finished targets skipped
    assert len(r2["proposals"]) == 7 and r2["campaign"]["files_analysed"] == 7
    assert {p["id"] for p in r1["proposals"]} <= {p["id"] for p in r2["proposals"]}
    r3 = run(bundle, Boom(), tmp_path, wave_size=3)  # everything done: no call at all
    assert r3["calls"]["used"] == 0 and len(r3["proposals"]) == 7 and r3["plan"]["already_done"] == 7


def test_changed_file_is_analysed_again(tmp_path):
    ds = skills(tmp_path, 2)
    bundle = bundle_for(*ds)
    run(bundle, Fake(), tmp_path)
    p = ds[0] / "SKILL.md"
    p.write_text(p.read_text() + "\nExtra line.\n")
    f = Fake()
    r = run(bundle_for(*ds), f, tmp_path)
    assert len([c for c in f.calls if c[0] == "propose"]) == 1 and r["calls"]["used"] == len(f.calls)


def test_runaway_cost_stops_cleanly_and_records_state(tmp_path):
    ds = skills(tmp_path)
    bundle = bundle_for(*ds)
    f = CostlyPropose()
    r = run(bundle, f, tmp_path, wave_size=3)
    assert "runaway guard" in r["campaign"]["stopped"] and len(r["proposals"]) == 1
    state = json.loads((tmp_path / "state.json").read_text())
    assert sum(1 for t in state["targets"].values() if t["status"] in ("proposed", "judged")) == 1
    over = [t for t in state["targets"].values() if t["reason"] == "over_budget"]
    assert len(over) == 6 and all("not run" in t["detail"] for t in over)
    assert state["waves"][-1]["stopped"] and len(state["calls_log"]) == len(f.calls) == 9 + 6
    g = Fake()
    r2 = run(bundle, g, tmp_path, wave_size=3)  # resume: only the six unfinished targets, canary reused
    assert len(g.calls) == 6 * 6 and len(r2["proposals"]) == 7 and r2["campaign"]["stopped"] is None


def test_total_usd_cap_stops_the_run(tmp_path):
    ds = skills(tmp_path)
    r = run(bundle_for(*ds), Fake(), tmp_path, wave_size=3, max_total_usd=0.2)  # 0.01 per call
    assert "total cap" in r["campaign"]["stopped"] and len(r["proposals"]) < 7


def test_failed_calls_are_recorded_and_retried_only_on_request(tmp_path):
    ds = skills(tmp_path, 2)
    bundle = bundle_for(*ds)
    r = run(bundle, Failing(), tmp_path, canary=False)
    assert r["proposals"] == [] and r["campaign"]["skipped_by_reason"] == {"failed_call": 2}
    r2 = run(bundle, Boom(), tmp_path, canary=False)  # not retried by default: nothing is sent
    assert r2["calls"]["used"] == 0
    f = Fake()
    r3 = run(bundle, f, tmp_path, canary=False, retry_failed=True)
    assert len(r3["proposals"]) == 2 and not r3["campaign"]["skipped_by_reason"]


def test_proposer_with_nothing_to_change_is_no_edit_needed_and_final(tmp_path):
    ds = skills(tmp_path, 1)
    r = run(bundle_for(*ds), Fake([{"kind": "compress", "edits": []}]), tmp_path, canary=False)
    assert r["campaign"]["skipped_by_reason"] == {"no_edit_needed": 1} and r["campaign"]["files_analysed"] == 1
    assert run(bundle_for(*ds), Boom(), tmp_path, canary=False)["calls"]["used"] == 0


def test_rejected_proposal_stays_listed_with_its_reason(tmp_path):
    ds = skills(tmp_path, 1)
    drop = {"kind": "compress", "rationale": "x", "edits": [{"old_text": "NEVER delete user files.", "new_text": ""}]}
    r = run(bundle_for(*ds), Fake([drop]), tmp_path, canary=False)
    assert r["proposals"][0]["status"] == "rejected" and r["campaign"]["skipped_by_reason"] == {"rejected": 1}


# ------------------------------------------------------------------ state file
@pytest.mark.parametrize("content", ["{not json", json.dumps({"kind": "other"}), json.dumps(["x"]),
                                     json.dumps({"schema": campaign.SCHEMA, "targets": [], "proposals": []})])
def test_corrupt_state_is_set_aside_not_deleted_and_the_campaign_starts_fresh(tmp_path, content):
    ds = skills(tmp_path, 2)
    sp = tmp_path / "state.json"
    sp.write_text(content)
    r = run(bundle_for(*ds), Fake(), tmp_path)
    assert "unreadable" in r["campaign"]["warning"] and len(r["proposals"]) == 2
    aside = list(tmp_path.glob("state.json.corrupt-*"))
    assert len(aside) == 1 and aside[0].read_text() == content
    assert json.loads(sp.read_text())["schema"] == campaign.SCHEMA


def test_dry_run_with_corrupt_state_moves_nothing(tmp_path):
    ds = skills(tmp_path, 1)
    sp = tmp_path / "state.json"
    sp.write_text("{nope")
    r = run(bundle_for(*ds), Boom(), tmp_path, yes=False)
    assert "would be moved aside" in r["campaign"]["warning"] and sp.read_text() == "{nope" and not list(tmp_path.glob("*.corrupt-*"))


def test_restart_sets_the_old_state_aside(tmp_path):
    ds = skills(tmp_path, 1)
    run(bundle_for(*ds), Fake(), tmp_path)
    f = Fake()
    run(bundle_for(*ds), f, tmp_path, restart=True)
    assert len(list(tmp_path.glob("state.json.bak-*"))) == 1 and len(f.calls) == 9 + 6


# ------------------------------------------------------------------ set-level proposals
class SetFake(Fake):
    """Answers the set-level prompt from a table keyed by the skill name found in the file text."""

    def __init__(self, table, **kw):
        super().__init__(proposals=[{"kind": "compress", "edits": []}], **kw)
        self.table, self.set_prompts = table, []

    def _propose(self, prompt):
        if "SET-LEVEL" not in prompt:
            return {"kind": "compress", "edits": []}
        self.set_prompts.append(prompt)
        name = re.search(r"^name: (\w+)$", prompt, re.M).group(1)
        return self.table[name]


def overlap_bundle(tmp_path):
    a, b, c = (make_skill(tmp_path, n) for n in ("alpha", "beta", "gamma"))
    finding = {"id": "description-overlap", "title": "Descriptions of 'alpha' and 'beta' overlap (80%)", "severity": "low",
               "detail": "High word overlap", "evidence": [str(a / "SKILL.md"), str(b / "SKILL.md")]}
    bundle = bundle_for(a, b, c, extra_findings=[finding])
    bundle["audit"]["skills"] = [{**s, "description": "Use when demoing the improve flow."} for s in bundle["audit"]["skills"]]
    bundle["trace"] = {"kind": "trace", "scope": {"sessions": 9}, "skill_usage": [
        {"skill": "alpha", "activations": 4, "sessions": 2}, {"skill": "beta", "activations": 5, "sessions": 2}]}
    return bundle, (a, b, c)


def test_consolidate_proposals_exist_only_as_runner_output(tmp_path):
    bundle, (a, b, c) = overlap_bundle(tmp_path)
    plan = campaign.run_campaign(bundle, runner=Boom(), yes=False, **RUN)
    sets = [f for f in plan["plan"]["files"] if f["set_level"]]
    assert {Path_name(f["path"]) for f in sets} == {"alpha", "beta", "gamma"}  # alpha/beta overlap, gamma never read in the window
    assert plan["proposals"] == [] and plan["advisories"] == []
    ev = {Path_name(f["path"]): f["hint_ids"] for f in sets}
    assert ev["gamma"] == ["set-unused"] and ev["alpha"] == ["set-overlap"]
    edit = {"old_text": "description: Use when demoing the improve flow.\n",
            "new_text": "description: Deprecated: use alpha. Use when demoing the improve flow.\n"}
    table = {"gamma": {"kind": "consolidate_or_remove", "decision": "consolidate", "rationale": "never read in 9 sessions", "edits": [edit]},
             "beta": {"kind": "consolidate_or_remove", "decision": "remove", "rationale": "overlaps alpha 80%", "edits": []},
             "alpha": {"kind": "consolidate_or_remove", "decision": "keep", "rationale": "needed", "edits": []}}
    f = SetFake(table)
    before = {p: p.read_text() for p in (a / "SKILL.md", b / "SKILL.md", c / "SKILL.md")}
    res = run(bundle, f, tmp_path, canary=False)
    assert len(f.set_prompts) == 3 and any("0 activations in 9 traced session" in x for x in f.set_prompts)
    (p,) = res["proposals"]
    assert p["kind"] == "consolidate_or_remove" and p["origin"]["source"] == "llm" and p["target_path"] == str(c / "SKILL.md")
    assert p["status"] in ("suspected", "needs_human_review") and p["apply"]["requires_review"] is True and p["risk"] == "high"
    assert p["set_level"]["decision"] == "consolidate" and p["set_level"]["evidence"][0]["id"] == "set-unused"
    assert "description:" in p["patch"]["new"] and "Deprecated" in p["patch"]["new"]
    (adv,) = res["advisories"]
    assert adv["decision"] == "remove" and adv["path"] == str(b / "SKILL.md") and "never deletes" in adv["note"]
    recs = json.loads((tmp_path / "state.json").read_text())["targets"]
    assert recs[str(a / "SKILL.md") + "#set"]["reason"] == "no_edit_needed"
    assert recs[str(b / "SKILL.md") + "#set"]["status"] == "proposed" and recs[str(b / "SKILL.md") + "#set"]["advisory_id"] == adv["id"]
    assert all(p.read_text() == before[p] for p in before) and all(p.exists() for p in before)  # nothing written, nothing deleted


def Path_name(p):
    return re.search(r"/(\w+)/SKILL\.md$", p).group(1)


def test_set_level_edit_may_only_touch_the_description(tmp_path):
    bundle, (a, b, c) = overlap_bundle(tmp_path)
    body = {"old_text": "NEVER delete user files.\n", "new_text": "NEVER delete user files. Deprecated.\n"}
    table = {n: {"kind": "consolidate_or_remove", "decision": "remove", "rationale": "x", "edits": [body]} for n in ("alpha", "beta", "gamma")}
    res = run(bundle, SetFake(table), tmp_path, canary=False)
    sets = [p for p in res["proposals"] if p["kind"] == "consolidate_or_remove"]
    assert sets and all(p["status"] == "rejected" and p["apply"]["allowed"] is False for p in sets)
    assert any(g["id"] == "frontmatter" and not g["passed"] for g in sets[0]["gates"])


def test_no_set_level_option_removes_the_items(tmp_path):
    bundle, _ = overlap_bundle(tmp_path)
    res = campaign.run_campaign(bundle, runner=Boom(), yes=False, set_level=False, **RUN)
    assert not [f for f in res["plan"]["files"] if f["set_level"]]


# ------------------------------------------------------------------ verify --all
def agent_doc(tmp_path):
    ag = tmp_path / "agents" / "coder.md"
    ag.parent.mkdir()
    ag.write_text("---\nname: coder\ndescription: d\n---\nbody\n")
    return {"kind": "improvements", "proposals": [{
        "id": "p_agent", "target_path": str(ag), "target": {"path": str(ag), "kind": "agent"}, "kind": "compress", "status": "suspected",
        "edits": [], "apply": {"allowed": True}, "token_delta": {"tokens_saved": 1}}]}


def test_verify_reports_unsupported_location_instead_of_dropping(tmp_path):
    doc = agent_doc(tmp_path)
    dry = V.verify_improvements(doc, yes=False)
    assert dry["verify"]["plan"]["unsupported_location"][0]["id"] == "p_agent" and dry["verify"]["plan"]["proposals"] == []
    assert "unsupported_location p_agent" in V.plan_text(dry["verify"]["plan"])
    seen = []
    res = V.verify_improvements(doc, yes=True, all_proposals=True, runner=Boom(), judge_runner=Boom(), on_proposal=lambda p, v, i: seen.append((p["id"], v, i)))
    v = res["proposals"][0]["verification"]
    assert v["status"] == "unsupported" and v["reason_code"] == "unsupported_location" and res["verify"]["calls"]["used"] == 0
    assert res["verify"]["outcomes"] == {"unsupported": 1} and seen[0][0] == "p_agent" and seen[0][2]["calls"] == 0
    assert "unsupported_location" in V.summary_text(res) and "UNSUPPORTED" in V.summary_text(res)
    assert V.verify_improvements(res, yes=True, all_proposals=True, runner=Boom())["verify"]["outcomes"] == {}  # resume: already recorded


def test_verify_all_leaves_unaffordable_proposals_unrecorded_so_a_rerun_resumes(tmp_path):
    d = make_skill(tmp_path)
    imp = run(bundle_for(d), Fake(), tmp_path)
    doc = {"kind": "improvements", "proposals": imp["proposals"]}
    res = V.verify_improvements(doc, yes=True, all_proposals=True, call_cap=5, runner=Boom(), judge_runner=Boom())
    assert "verification" not in res["proposals"][0] and res["verify"]["calls"]["used"] == 0
    assert res["verify"]["not_run"][0]["reason"] == "over_budget" and "not run" in V.summary_text(res)


def test_verify_state_sync_marks_targets_verified_and_report_counts_coverage(tmp_path):
    d = make_skill(tmp_path)
    ag = tmp_path / "ag.md"
    ag.write_text("---\nname: ag\ndescription: d\n---\nbody\n")
    imp = run(bundle_for(d), Fake(), tmp_path)
    p = imp["proposals"][0]
    p["verification"] = {"status": "verified", "reason": "ok", "reason_code": None}
    imp["proposals"].append({"id": "p_ag", "target_path": str(ag), "kind": "compress", "status": "suspected", "edits": [],
                             "verification": {"status": "unsupported", "reason": "unsupported_location: agent", "reason_code": "unsupported_location"}})
    imp["verify"] = {"usd": {"reported_total": 0.5}, "calls": {"used": 70}, "not_run": [{"id": "p_x", "path": "/x/SKILL.md", "reason": "over_budget", "detail": "cap"}]}
    assert campaign.record_verification(tmp_path / "state.json", imp)
    state = json.loads((tmp_path / "state.json").read_text())
    rec = next(r for r in state["targets"].values() if r.get("proposal_id") == p["id"])
    assert rec["status"] == "verified" and rec["verification"]["status"] == "verified"
    view = report_html.build_view({"kind": "report", "audit": None, "trace": None, "bench": None}, imp)["improve"]["campaign"]
    assert view["files_total"] == 1 and view["analysed"] == 1 and view["proposals"] == 2 and view["verified"] == 1
    assert view["skipped_by_reason"] == {"unsupported_location": 1, "over_budget": 1}
    assert view["cost"]["calls"] == imp["campaign"]["cost"]["calls"] + 70 and view["cost"]["usd"] == pytest.approx(0.5 + imp["campaign"]["cost"]["usd_reported"])
    html = report_html.render_html({"kind": "report", "audit": None, "trace": None, "bench": None}, imp, lang="vi")
    assert "chart.camp" in html and "Ph\\u1ea1m vi chi\\u1ebfn d\\u1ecbch" in html


# ------------------------------------------------------------------ CLI
def test_cli_plan_prints_every_target_and_writes_nothing(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    d = make_skill(tmp_path)
    ref = d / "references"
    ref.mkdir()
    (ref / "dup.md").write_text(f"# Dup\n\n{PARA}\n" * 30)
    assert main(["improve", str(d), "--no-trace", "--plan", "--runtime", "omp", "--wave-size", "1"]) == 0
    out = capsys.readouterr().out
    assert "DRY RUN" in out and "wave 1:" in out and "wave 2:" in out and "dup.md" in out and "SKILL.md" in out and "rank formula" in out
    assert not (tmp_path / ".skivaro").exists() and not (tmp_path / "improvements.json").exists()
    assert main(["improve", str(d), "--no-trace", "--all", "--format", "json", "-o", str(tmp_path / "o.json")]) == 0  # --all without --yes
    data = json.loads((tmp_path / "o.json").read_text())
    assert data["dry_run"] is True and data["proposals"] == [] and not (tmp_path / "o.campaign.json").exists()
    assert campaign.default_state_path("x/o.json").name == "o.campaign.json" and str(campaign.default_state_path()) == ".skivaro/campaign.json"


def test_cli_rejects_bad_caps(tmp_path, capsys):
    d = make_skill(tmp_path)
    assert main(["improve", str(d), "--no-trace", "--all", "--wave-size", "0"]) == 2
    assert "at least 1" in capsys.readouterr().err
