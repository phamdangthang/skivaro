"""`skivaro improve --all`: a whole-set optimization campaign (rank every audited file, process it in waves, resume).

Every proposal still comes from a model call through the user's own agent CLI (`improve._run_target`); this module only
ranks targets from audit/trace evidence, splits them into waves with hard call caps, keeps a persistent state file so a
rerun resumes instead of repeating paid calls, and builds the improvements document (plus a `campaign` coverage block).

Ranking (deterministic, no model; every term is shown in the plan):
  score = findings + always + loaded + usage + size
    findings = min(20, sum over static findings touching the file of CATEGORY_WEIGHT x SEVERITY_WEIGHT)
    always   = min(10, always_loaded_tokens / 25)          description of a skill / agent, in every session (estimate)
    loaded   = min(10, file_tokens / 200) x (1 for SKILL.md / agent, 0.5 for a reference)   loaded when used (estimate)
    usage    = 5 if the skill was not read in a non-empty trace window, else min(5, 1.5 x log2(1 + activations))
    size     = min(3, lines / 150)
  A set-level (`consolidate_or_remove`) item scores 6 for "not read" + 2 per overlapping skill (max 8) + `always`.
Files below `min_score` are listed but not sent (reason `no_evidence`).
"""

from __future__ import annotations

import json
import math
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from agent_eval.improve import improve as imp
from agent_eval.improve import improve_gates as gates_mod
from agent_eval.improve import improve_judge as jmod
from agent_eval.improve.improve_judge import CANARY_CALLS
from agent_eval.improve.improve_judge import DEFAULT_MAX_USD
from agent_eval.improve.improve_judge import PER_PROPOSAL_CALLS
from agent_eval.improve.improve_judge import Budget
from agent_eval.improve.improve_judge import CapReached
from agent_eval.improve.improve_judge import Caller
from agent_eval.schema import SCHEMA_VERSION

SCHEMA = "skivaro.campaign/1"
DEFAULT_WAVE_SIZE = 5
DEFAULT_CALL_CAP_TOTAL = 400
DEFAULT_MAX_TOTAL_USD = 10.0
DEFAULT_ABORT_USD = 0.45
DEFAULT_MIN_SCORE = 1.0
INPUT_TOKEN_FACTOR = 7  # propose + extract + 2 coverage + 2 pairwise each resend about the file once (plus the new text)
PROMPT_OVERHEAD_TOKENS = 800
STATE_DIR = ".skivaro"
STATE_NAME = "campaign.json"

CATEGORY_OF = {
    "instruction-conflict-candidate": "conflict",
    "context-duplicate-across-files": "duplicate", "duplicate-paragraph": "duplicate",
    "description-overlap": "overlap", "arch-responsibility-overlap": "overlap",
    "instruction-vague": "vague", "instruction-priority-unclear": "vague",
    "instruction-no-stop-condition": "no_stop", "instruction-no-success-criteria": "no_stop",
    "instruction-no-error-handling": "no_stop", "instruction-no-output-contract": "no_stop",
    "skill-too-long": "oversize", "skill-body-large": "oversize", "context-no-progressive-disclosure": "oversize",
    "context-unused-skill": "oversize", "cost-high-context": "oversize", "agent-prompt-large": "oversize",
}
CATEGORY_WEIGHT = {"conflict": 3, "duplicate": 2, "overlap": 2, "vague": 1, "no_stop": 1, "oversize": 1}
SEVERITY_WEIGHT = {"info": 1, "low": 1, "medium": 2, "high": 3, "critical": 4}
FORMULA = ("score = findings + always + loaded + usage + size; findings = min(20, sum(category x severity)) with category "
           "conflict 3, duplicate 2, overlap 2, vague 1, no-stop 1, oversize 1 and severity info/low 1, medium 2, high 3, critical 4; "
           "always = min(10, description tokens / 25); loaded = min(10, file tokens / 200), halved for reference files; "
           "usage = 5 if not read in a non-empty trace window else min(5, 1.5 x log2(1 + activations)); size = min(3, lines / 150). "
           "set-level (consolidate_or_remove) = 6 if not read + 2 per overlapping skill (max 8) + always")

LIVE = ("proposed", "judged", "verified")
FINAL_SKIPS = ("no_edit_needed", "rejected", "unsupported_location", "unsupported_file", "excluded", "no_evidence")
REASONS = ("no_edit_needed", "over_budget", "unsupported_location", "rejected", "failed_call", *FINAL_SKIPS[4:])
RAW_REASON = {"no_change": "no_edit_needed", "proposer_failed": "failed_call", "anchoring": "failed_call",
              "file_changed": "failed_call", "call_cap": "over_budget"}
ESTIMATE_NOTE = "calls and tokens are estimates (characters / 4); real usage is reported by the CLI only when it prints a cost"


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ------------------------------------------------------------------ ranking
def score_target(t: dict) -> dict:
    """Add `score`, `score_parts` and `reasons` to a target from `improve.collect_targets` (pure, deterministic)."""
    hints = t["hints"]
    parts: dict[str, float] = {}
    reasons: list[str] = []
    if t.get("set_level"):
        unused = any(h["id"] == "set-unused" for h in hints)
        overlaps = sum(len(h.get("with") or []) for h in hints if h["id"] == "set-overlap")
        parts = {"set": float(6 * unused + min(8, 2 * overlaps)), "always": min(10.0, t["always_tokens"] / 25)}
        if unused:
            reasons.append(next(h["detail"] for h in hints if h["id"] == "set-unused").split(". ")[0])
        for h in hints:
            if h["id"] == "set-overlap":
                reasons.append(h["title"].lower())
    else:
        cats: dict[str, int] = {}
        pts = 0.0
        for h in hints:
            cat = CATEGORY_OF.get(h["id"]) if h.get("source") == "audit" else None
            if cat:
                cats[cat] = cats.get(cat, 0) + 1
                pts += CATEGORY_WEIGHT[cat] * SEVERITY_WEIGHT.get(h.get("severity"), 1)
        parts["findings"] = min(20.0, pts)
        if cats:
            reasons.append(f"{sum(cats.values())} finding(s): " + ", ".join(f"{n} {c}" for c, n in sorted(cats.items())))
        parts["always"] = min(10.0, t["always_tokens"] / 25)
        parts["loaded"] = min(10.0, t["est_tokens"] / 200) * (1.0 if t["kind"] in ("skill", "agent") else 0.5)
        u = t.get("trace")
        if u is not None:
            acts = u.get("activations") or 0
            parts["usage"] = 5.0 if not acts and u.get("window_sessions") else min(5.0, 1.5 * math.log2(1 + acts))
            reasons.append(f"not read in {u['window_sessions']} traced session(s)" if not acts and u.get("window_sessions") else
                           f"read {acts}x in {u.get('sessions') or 0} session(s)")
        parts["size"] = min(3.0, t["lines"] / 150)
        if t["always_tokens"]:
            reasons.append(f"always loaded ~{t['always_tokens']} tokens (est.)")
        reasons.append(f"loaded ~{t['est_tokens']} tokens, {t['lines']} lines (est.)")
    parts = {k: round(v, 2) for k, v in parts.items()}
    return {**t, "key": t["path"] + ("#set" if t.get("set_level") else ""), "score": round(sum(parts.values()), 2),
            "score_parts": parts, "reasons": reasons}


def rank_targets(bundle: dict, *, exclude=(), min_score: float = DEFAULT_MIN_SCORE, set_level: bool = True
                 ) -> tuple[list[dict], list[dict]]:
    """(ranked targets, skipped files). Every audited file is ranked; `eligible` is false below `min_score`."""
    targets, skipped = imp.collect_targets(bundle, exclude, all_files=True, set_level=set_level)
    ranked = [score_target(t) for t in targets]
    for t in ranked:
        t["eligible"] = t["score"] >= min_score
    ranked.sort(key=lambda t: (-t["score"], t["set_level"], t["path"]))
    for i, t in enumerate(ranked, 1):
        t["rank"] = i
    return ranked, skipped


# ------------------------------------------------------------------ state
def default_state_path(output: str | None = None) -> Path:
    if output:
        o = Path(output)
        return o.with_name(o.stem + ".campaign.json")
    return Path(STATE_DIR) / STATE_NAME


def new_state() -> dict:
    return {"kind": "campaign", "schema": SCHEMA, "created": _now(), "updated": _now(), "canaries": {}, "targets": {},
            "proposals": [], "judgements": [], "advisories": [], "waves": [], "calls_log": [],
            "totals": {"calls": 0, "usd": 0.0, "est_tokens_sent": 0}}


def load_state(path: Path | None, *, move_aside: bool = True) -> tuple[dict, str | None]:
    """(state, warning). A missing file is a fresh state; a corrupt one is moved aside (never deleted) and replaced."""
    if path is None or not path.exists():
        return new_state(), None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not (isinstance(data, dict) and data.get("schema") == SCHEMA and isinstance(data.get("targets"), dict)
                and all(isinstance(data.get(k), list) for k in ("proposals", "judgements", "advisories", "waves", "calls_log"))
                and isinstance(data.get("canaries"), dict) and isinstance(data.get("totals"), dict)):
            raise ValueError("not a skivaro campaign state")
        return data, None
    except (OSError, ValueError) as e:
        aside = path.with_name(path.name + f".corrupt-{datetime.now().strftime('%Y%m%d%H%M%S')}")
        note = f"campaign state {path} is unreadable ({e}); "
        if move_aside:
            try:
                path.replace(aside)
                note += f"moved to {aside}, starting a fresh campaign"
            except OSError:
                note += "could not move it aside, starting a fresh campaign in memory"
        else:
            note += "it would be moved aside and a fresh campaign started"
        return new_state(), note


def save_state(state: dict, path: Path | None) -> None:
    if path is None:
        return
    state["updated"] = _now()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2, ensure_ascii=False)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def write_json(path: Path, doc: dict) -> None:
    """Atomic JSON write (a crash never leaves half an improvements file)."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(doc, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def is_done(rec: dict | None, t: dict, retry_failed: bool) -> bool:
    """A target whose paid work is already recorded for this exact file content is not repeated on a rerun."""
    if not rec or rec.get("sha256") != t["sha256"]:
        return False
    if rec["status"] in LIVE:
        return True
    reason = rec.get("reason")
    return reason in FINAL_SKIPS or (reason == "failed_call" and not retry_failed)


def _record(state: dict, t: dict, status: str, reason: str | None = None, detail: str | None = None, **extra) -> dict:
    rec = {"path": t["path"], "name": t["name"], "kind": t["kind"], "set_level": bool(t.get("set_level")), "sha256": t["sha256"],
           "score": t["score"], "rank": t.get("rank"), "status": status, "reason": reason, "detail": detail, "updated": _now(), **extra}
    state["targets"][t["key"]] = rec
    return rec


# ------------------------------------------------------------------ planning
class WaveBudget(Budget):
    """A per-wave cap that also draws from the global (total) cap."""

    def __init__(self, cap: int, parent: Budget):
        super().__init__(cap)
        self.parent = parent

    @property
    def left(self) -> int:
        return min(self.cap - self.used, self.parent.left)

    def take(self) -> None:
        if self.left <= 0:
            raise CapReached()
        self.used += 1
        self.parent.used += 1


def _schedule(todo: list[dict], *, wave_size: int, max_waves: int | None, call_cap: int | None, total_cap: int, canary_calls: int
              ) -> tuple[list[dict], list[dict]]:
    """(waves, left_out). Each wave holds at most `wave_size` targets whose worst case (6 calls each, plus the one-off
    canaries in the first wave) fits both the wave cap and what is left of the total cap."""
    waves, left_total, queue, canary = [], total_cap, list(todo), canary_calls
    leftover: list[dict] = []
    while queue:
        if max_waves is not None and len(waves) >= max_waves:
            leftover += [{**t, "left_out": "max_waves"} for t in queue]
            break
        wave_cap = call_cap if call_cap is not None else wave_size * PER_PROPOSAL_CALLS + canary
        n = min(wave_size, len(queue), max(0, (min(wave_cap, left_total) - canary) // PER_PROPOSAL_CALLS))
        if n < 1:
            why = "call_cap_total" if left_total < canary + PER_PROPOSAL_CALLS else "call_cap"
            leftover += [{**t, "left_out": why} for t in queue]
            break
        chunk, queue = queue[:n], queue[n:]
        calls = canary + n * PER_PROPOSAL_CALLS
        waves.append({"n": len(waves) + 1, "targets": chunk, "canary_calls": canary, "calls_max": calls,
                      "call_cap": min(wave_cap, left_total)})
        left_total -= calls
        canary = 0
    return waves, leftover


def _usd_bound(runtime, judge_runtime, calls: int, max_usd: float) -> float | None:
    return round(calls * max_usd, 2) if runtime == judge_runtime == "claude" else None


def build_plan(ranked, skipped, state, *, runtime, model, judge_runtime, judge_model, wave_size, max_waves, call_cap,
               call_cap_total, max_usd, canary, retry_failed, min_score, max_total_usd, abort_usd) -> dict:
    same = imp._family(runtime, model) == imp._family(judge_runtime, judge_model)
    sig = _judge_sig(judge_runtime, judge_model)
    todo = [t for t in ranked if t["eligible"] and not is_done(state["targets"].get(t["key"]), t, retry_failed)]
    done = [t for t in ranked if t["eligible"] and is_done(state["targets"].get(t["key"]), t, retry_failed)]
    done_keys, todo_keys = {t["key"] for t in done}, {t["key"] for t in todo}
    canary_needed = canary and bool(todo) and sig not in state["canaries"]
    waves, left_out = _schedule(todo, wave_size=wave_size, max_waves=max_waves, call_cap=call_cap, total_cap=call_cap_total,
                                canary_calls=CANARY_CALLS if canary_needed else 0)
    rows = []
    for w in waves:
        tokens = sum(INPUT_TOKEN_FACTOR * t["est_tokens"] + PROMPT_OVERHEAD_TOKENS for t in w["targets"])
        rows.append({"n": w["n"], "files": [t["path"] + (" (set-level)" if t["set_level"] else "") for t in w["targets"]],
                     "keys": [t["key"] for t in w["targets"]], "canary_calls": w["canary_calls"],
                     "calls_max": w["calls_max"], "call_cap": w["call_cap"], "est_input_tokens": tokens,
                     "cost_bound_usd": _usd_bound(runtime, judge_runtime, w["calls_max"], max_usd)})
    total_calls = sum(r["calls_max"] for r in rows)
    claude = "claude" in (runtime, judge_runtime)
    bound = _usd_bound(runtime, judge_runtime, total_calls, max_usd)
    return {
        "files": [{k: t[k] for k in ("rank", "key", "path", "name", "kind", "set_level", "score", "score_parts", "reasons", "est_tokens",
                                     "always_tokens", "lines", "bytes", "proposal_kinds", "eligible")}
                  | {"hint_ids": sorted({h["id"] for h in t["hints"]}), "resume": "done" if t["key"] in done_keys else
                     ("scheduled" if t["key"] in todo_keys else "below_min_score")} for t in ranked],
        "skipped": skipped, "total_bytes": sum(t["bytes"] for t in ranked if not t["set_level"]),
        "formula": FORMULA, "min_score": min_score, "waves": rows, "wave_size": wave_size, "max_waves": max_waves,
        "call_cap_per_wave": call_cap, "call_cap_total": call_cap_total, "per_proposal_calls": PER_PROPOSAL_CALLS,
        "canary": canary, "canary_calls": rows[0]["canary_calls"] if rows else 0, "canary_cached": canary and sig in state["canaries"],
        "max_calls": total_calls, "planned_proposals": sum(len(w["targets"]) for w in waves),
        "targets_left_out": [{"path": t["path"], "key": t["key"], "reason": t["left_out"]} for t in left_out],
        "already_done": len(done), "proposer": {"runtime": runtime, "model": model},
        "judge": {"runtime": judge_runtime, "model": judge_model}, "same_family_judge": same,
        "est_input_tokens": sum(r["est_input_tokens"] for r in rows), "estimate_note": ESTIMATE_NOTE,
        "cost_bound_usd": bound, "max_total_usd": max_total_usd, "abort_usd": abort_usd,
        "cost_bound": (f"estimated Claude budget bound ${bound:.2f} = {total_calls} calls x ${max_usd:.2f} per call (a ceiling; the CLI budget "
                       "is not a guaranteed spending limit)" if bound is not None else
                       f"cost not bounded by skivaro; call cap = {call_cap_total}" + (" (Claude CLI budgets may be exceeded)" if claude else "")),
    }


def _judge_sig(judge_runtime, judge_model) -> str:
    return json.dumps([judge_runtime, judge_model, jmod.prompt_sha()])


def plan_text(res: dict) -> str:
    p = res["plan"]
    j = p["judge"]
    files = [f for f in p["files"] if not f["set_level"]]
    sets = [f for f in p["files"] if f["set_level"]]
    L = ["skivaro improve --all: DRY RUN (no model is called; pass --yes to execute)",
         f"  {len(files)} audited file(s) ranked, {len(sets)} set-level item(s); "
         f"{sum(1 for f in p['files'] if f['resume'] == 'scheduled')} eligible, {p['planned_proposals']} of them fit the caps in "
         f"{len(p['waves'])} wave(s) of up to {p['wave_size']} proposal(s) ({len(p['targets_left_out'])} left out, run again to resume), "
         f"{p['already_done']} already done in the state file, "
         f"{sum(1 for f in p['files'] if f['resume'] == 'below_min_score')} below the score floor {p['min_score']:g} (not sent)",
         f"  rank formula: {p['formula']}",
         "  rank  score  est.tok  kind        file  [reasons]"]
    for f in p["files"]:
        tag = f"{f['kind']}{'+set' if f['set_level'] else ''}"
        L.append(f"  {f['rank']:>4}  {f['score']:>5.1f}  {f['est_tokens']:>7}  {tag:<11} {f['path']}  [{'; '.join(f['reasons'][:3])}]"
                 f"{'  (done)' if f['resume'] == 'done' else '  (not sent: no evidence)' if f['resume'] == 'below_min_score' else ''}")
    for s in p["skipped"]:
        L.append(f"  skipped {s['path']}: {s['reason']}")
    L.append(f"  sent through the {p['proposer']['runtime']} CLI (proposer {p['proposer']['model'] or 'default'}, "
             f"judge {j['runtime']}/{j['model'] or 'default'}); content goes to your model provider")
    for w in p["waves"]:
        usd = f", cost bound ${w['cost_bound_usd']:.2f}" if w["cost_bound_usd"] is not None else ", cost not bounded by skivaro"
        L.append(f"  wave {w['n']}: {len(w['files'])} proposal(s), up to {w['calls_max']} calls (cap {w['call_cap']}"
                 f"{', incl. ' + str(w['canary_calls']) + ' canary calls' if w['canary_calls'] else ''}), ~{w['est_input_tokens']} input tokens (est.){usd}")
    L.append(f"  total: up to {p['max_calls']} calls of --call-cap-total {p['call_cap_total']} in {len(p['waves'])} wave(s), "
             f"~{p['est_input_tokens']} input tokens (est.); {p['cost_bound']}")
    L.append(f"  hard stops: --call-cap-total, --max-waves, spend above ${p['max_total_usd']:.2f} this run, or one call above "
             f"${p['abort_usd']:.2f}; the state file keeps finished targets, so a rerun resumes")
    for t in p["targets_left_out"][:20]:
        L.append(f"  left out: {t['path']} ({t['reason']})")
    if len(p["targets_left_out"]) > 20:
        L.append(f"  ... and {len(p['targets_left_out']) - 20} more left out")
    if p["same_family_judge"]:
        L.append("  proposer and judge share a model family: proposals are capped at `suspected` "
                 "(use --judge-runtime/--judge-model for another family so judge_supported is reachable)")
    if p.get("panel"):
        L.append("  judge panel " + ", ".join(f"{m['label']} ({m['family']})" for m in p["panel"]["members"]) +
                 f": borderline items only, up to {p['panel_calls_per_proposal_max']} more calls per proposal, not included in the call estimates")
        L += [f"  warning: {w}" for w in p["panel"]["warnings"]]
    if "calibration" in p:
        L.append("  " + imp.calibration_text(p["calibration"], p["allow_uncalibrated"]))
    if not p["canary"]:
        L.append("  canaries off: proposals are capped at `needs_human_review`")
    elif p["canary_cached"]:
        L.append("  canaries for this judge already ran: reused from the state file, no new canary calls")
    L.append("  calls are an upper bound: a target the proposer leaves unchanged costs 1 call; token figures are estimates")
    L.append("  skivaro itself makes no network calls; secrets are masked by pattern only; set-level items never delete files")
    return "\n".join(L)


# ------------------------------------------------------------------ result document
def summarize(state: dict, ranked: list[dict], skipped: list[dict], *, stopped: str | None, state_path, run_calls: int,
              plan: dict | None) -> dict:
    live_keys = {t["key"] for t in ranked} | {s["path"] for s in skipped}
    recs = {k: r for k, r in state["targets"].items() if k in live_keys}
    files = [t for t in ranked if not t["set_level"]]
    analysed = sum(1 for t in files if (r := recs.get(t["key"])) and (r["status"] in LIVE or r.get("reason") in ("no_edit_needed", "rejected")))
    by_reason: dict[str, int] = {}
    skipped_list = []
    for key, r in recs.items():
        if r["status"] == "skipped":
            by_reason[r["reason"]] = by_reason.get(r["reason"], 0) + 1
            skipped_list.append({"path": r["path"], "reason": r["reason"], "detail": r.get("detail"), "set_level": r["set_level"],
                                 "phase": "improve"})
    totals = state["totals"]
    return {"schema": SCHEMA, "state_path": str(state_path) if state_path else None,
            "files_total": len(files) + len(skipped), "files_ranked": len(files),
            "files_analysed": analysed, "set_level_total": sum(1 for t in ranked if t["set_level"]),
            "targets_by_status": {s: sum(1 for r in recs.values() if r["status"] == s) for s in (*LIVE, "skipped")},
            "proposals": len(state["proposals"]), "advisories": len(state["advisories"]),
            "skipped_by_reason": by_reason, "skipped": sorted(skipped_list, key=lambda s: (s["reason"], s["path"])),
            "waves": state["waves"], "stopped": stopped, "run_calls": run_calls,
            "cost": {"calls": totals["calls"], "usd_reported": round(totals["usd"], 4) if totals["usd"] else None,
                     "est_tokens_sent": totals["est_tokens_sent"], "estimated": True,
                     "note": "usd is the sum of costs the CLI reported; calls without a reported cost are not priced"},
            "formula": FORMULA}


def build_result(state: dict, ranked: list[dict], skipped: list[dict], plan: dict, *, yes: bool, stopped: str | None, state_path,
                 run_calls: int, call_cap_total: int, canary_rec, warning: str | None) -> dict:
    log = state["calls_log"]
    usd = [c["usd"] for c in log if c.get("usd") is not None]
    skipped_targets = [{"path": r["path"], "reason": r["reason"], "detail": r.get("detail")} for r in state["targets"].values()
                       if r["status"] == "skipped"]
    res = {"kind": "improvements", "schema_version": SCHEMA_VERSION, "created": _now(), "dry_run": not yes, "plan": plan,
           "provider": {"proposer": plan["proposer"], "judge": plan["judge"]},
           "judge": imp.judge_block(plan, state["judgements"], dry_run=not yes), "proposals": state["proposals"],
           "judgements": state["judgements"], "advisories": state["advisories"], "canary": canary_rec,
           "targets": [{k: t[k] for k in ("path", "kind", "name", "sha256", "bytes", "est_tokens", "proposal_kinds", "score", "rank",
                                          "set_level")} for t in ranked],
           "skipped_targets": skipped_targets,
           "calls": {"used": run_calls, "cap": call_cap_total, "log": log, "usd": round(sum(usd), 4) if usd else None,
                     "est_tokens_sent": sum(c["est_tokens_sent"] for c in log), "cumulative_used": len(log)},
           "privacy": ("File content is sent to your model provider through your own agent CLI. Skivaro itself makes no network "
                       "calls and does no deliberate upload to another service."),
           "limitations": [{"id": i, "text": t} for i, t in imp.LIMITATIONS] + [
               {"id": "campaign_resume", "text": "A rerun reuses finished targets from the state file; a changed file is analysed again."},
               {"id": "set_level_advisory", "text": "Set-level items (consolidate_or_remove) are advisory: Apply only edits a description, no file is deleted."}]}
    saved = [p["token_delta"]["tokens_saved"] for p in state["proposals"]
             if p["status"] != "rejected" and p["token_delta"]["tokens_saved"] > 0]
    res["totals"] = {"proposals": len(state["proposals"]), "by_status": imp._by_status(state["proposals"]),
                     "tokens_saved_estimated": sum(saved), "estimated": True}
    res["campaign"] = summarize(state, ranked, skipped, stopped=stopped, state_path=state_path, run_calls=run_calls, plan=plan)
    if warning:
        res["campaign"]["warning"] = warning
    return res


# ------------------------------------------------------------------ run
def _set_caps(plan: dict, canary_state: str) -> tuple[str | None, str]:
    caps = [(c, r) for c, r in (
        ("suspected", "same_family_judge: proposer and judge share a model family; claim capped at suspected") if plan["same_family_judge"] else (None, None),
        ("suspected", "judge failed its canaries; claim capped at suspected") if canary_state == "failed" else (None, None),
        ("needs_human_review", "judge canaries not run; claim capped at needs_human_review") if canary_state == "not_run" else (None, None)) if c]
    cap = min((c for c, _ in caps), key=jmod.LADDER.index) if caps else None
    return cap, next((r for c, r in caps if c == cap), "")


def run_campaign(bundle: dict, *, runtime: str, model: str | None = None, judge_runtime: str | None = None,
                 judge_model: str | None = None, wave_size: int = DEFAULT_WAVE_SIZE, max_waves: int | None = None,
                 call_cap: int | None = None, call_cap_total: int = DEFAULT_CALL_CAP_TOTAL,
                 max_total_usd: float = DEFAULT_MAX_TOTAL_USD, abort_usd: float = DEFAULT_ABORT_USD,
                 max_usd: float = DEFAULT_MAX_USD, canary: bool = True, exclude=(), min_score: float = DEFAULT_MIN_SCORE,
                 set_level: bool = True, yes: bool = False, runner=None, judge_runner=None, state_path: Path | str | None = None,
                 retry_failed: bool = False, restart: bool = False, on_wave=None, emit=None,
                 calibration=None, calibration_source: str | None = None, calibration_floor: float = imp.bench_judge.CALIBRATION_KAPPA_FLOOR,
                 allow_uncalibrated: bool = False, judge_panel=None, panel_runners: dict | None = None) -> dict:
    """Plan (dry run) or execute the whole-set campaign.

    Without `yes` nothing is called, no state is written and the result carries the ranked plan (`dry_run: true`).
    `runner` / `judge_runner` ((role, prompt) -> stdout) replace the CLI (tests). `on_wave(result)` is called after each
    wave; `emit(line)` receives the progress lines (default: stderr)."""
    if wave_size < 1 or call_cap_total < 1 or (max_waves is not None and max_waves < 1) or (call_cap is not None and call_cap < 1):
        raise ValueError("wave_size, max_waves, call_cap and call_cap_total must be at least 1")
    emit = emit or (lambda s: print(s, file=sys.stderr))
    panel, panel_warnings = jmod.parse_panel(judge_panel)
    jr_name, jm = judge_runtime or runtime, judge_model if judge_runtime or judge_model else model
    state_path = Path(state_path) if state_path else None
    ranked, skipped = rank_targets(bundle, exclude=exclude, min_score=min_score, set_level=set_level)
    if restart and yes and state_path and state_path.exists():
        state_path.replace(state_path.with_name(state_path.name + f".bak-{datetime.now().strftime('%Y%m%d%H%M%S')}"))
    state, warning = (new_state(), None) if restart else load_state(state_path, move_aside=yes)
    plan = build_plan(ranked, skipped, state, runtime=runtime, model=model, judge_runtime=jr_name, judge_model=jm, wave_size=wave_size,
                      max_waves=max_waves, call_cap=call_cap, call_cap_total=call_cap_total, max_usd=max_usd, canary=canary,
                      retry_failed=retry_failed, min_score=min_score, max_total_usd=max_total_usd, abort_usd=abort_usd)
    cal_rec = imp.bench_judge.calibration_record(calibration, jr_name, jm, calibration_floor, calibration_source)
    plan.update(calibration=cal_rec, allow_uncalibrated=allow_uncalibrated,
                panel={"members": [{k: m[k] for k in ("label", "runtime", "model", "family")} for m in panel], "warnings": panel_warnings,
                       "note": "runs only on borderline items; its calls count against the wave and total call caps and are NOT in the estimates above"}
                if panel else None,
                panel_calls_per_proposal_max=jmod.PANEL_CALLS_PER_MEMBER * len(panel))
    sig = _judge_sig(jr_name, jm)
    cached = state["canaries"].get(sig)
    canary_rec = cached["record"] if cached else None
    if not yes:
        return build_result(state, ranked, skipped, plan, yes=False, stopped=None, state_path=state_path, run_calls=0,
                            call_cap_total=call_cap_total, canary_rec=canary_rec, warning=warning)

    prunner = runner or jmod.make_runner(runtime, model, max_usd)
    jrunner = judge_runner or (prunner if not (judge_runtime or judge_model) else jmod.make_runner(jr_name, jm, max_usd))
    log = state["calls_log"]
    n0 = len(log)
    total = Budget(call_cap_total)
    by_key = {t["key"]: t for t in ranked}
    stopped: str | None = None

    # files that are never sent: recorded so the report lists them with a reason
    for s in skipped:
        t = {"path": s["path"], "name": Path(s["path"]).name, "kind": "unknown", "sha256": "", "score": 0, "key": s["path"]}
        _record(state, t, "skipped", s.get("code") or "unsupported_file", s["reason"])
    for t in ranked:
        if not t["eligible"] and not is_done(state["targets"].get(t["key"]), t, retry_failed):
            _record(state, t, "skipped", "no_evidence", f"score {t['score']:g} is below the floor {min_score:g}; not sent")
    save_state(state, state_path)

    jinfo = {"runtime": jr_name, "model": jm, "prompt_id": "judge-v1", "prompt_sha256": jmod.prompt_sha(),
             "variants": ["A", "B"], "same_family_as_proposer": plan["same_family_judge"], "canary_ref": None}
    canary_state = "not_run"
    if cached:
        canary_state = cached["state"]
        jinfo = cached["record"].get("judge") or jinfo
    ctx = None

    def judge_ctx() -> dict:
        cap, why = _set_caps(plan, canary_state)
        return {"proposer": plan["proposer"], "canary_state": canary_state, "cap": cap, "cap_reason": why, "judge_info": jinfo,
                "calibration": cal_rec, "allow_uncalibrated": allow_uncalibrated,
                "panel": [{**m, "runner": (panel_runners or {}).get(m["label"]) or jmod.make_runner(m["runtime"], m["model"], max_usd)}
                          for m in panel],
                "judge_sig": json.dumps([jr_name, jm, jinfo["prompt_sha256"]])}

    cache: dict = {}
    usd_run = 0.0
    unprocessed = [k for w in plan["waves"] for k in w["keys"]]

    def over_cost() -> str | None:
        nonlocal usd_run
        new = [c["usd"] for c in log[n0:] if c.get("usd") is not None]
        usd_run = sum(new)
        big = [u for u in new if u > abort_usd]
        if big:
            return f"a call cost ${max(big):.2f}, above the ${abort_usd:.2f} runaway guard"
        if usd_run > max_total_usd:
            return f"spent ${usd_run:.2f} this run, above the ${max_total_usd:.2f} total cap"
        return None

    for w in plan["waves"]:
        if stopped:
            break
        wave_targets = [by_key[k] for k in w["keys"]]
        wbudget = WaveBudget(w["call_cap"], total)
        pc, jc = Caller(prunner, wbudget, log), Caller(jrunner, wbudget, log)
        usd_b = ""
        if w["cost_bound_usd"] is not None:
            usd_b = f", cost bound ${w['cost_bound_usd']:.2f}"
        emit(f"wave {w['n']}/{len(plan['waves'])}: {len(wave_targets)} proposal(s), up to {w['calls_max']} calls (cap {w['call_cap']}"
             f"{', incl. ' + str(w['canary_calls']) + ' one-off canary calls' if w['canary_calls'] else ''}; "
             f"{total.left} of {call_cap_total} total left), ~{w['est_input_tokens']} input tokens (est.){usd_b}")
        wave_start, calls_start = len(log), len(log)
        if w["canary_calls"] and canary and not cached and canary_state == "not_run":
            ordered = sorted(wave_targets + [by_key[k] for k in unprocessed if k not in w["keys"]],
                             key=lambda t: -len(gates_mod.directives(Path(t["path"]).read_text(encoding="utf-8"))))
            rec = None
            for t in ordered:
                if wbudget.left < CANARY_CALLS + PER_PROPOSAL_CALLS:
                    break
                try:
                    rec = jmod.run_canaries(jc, Path(t["path"]).read_text(encoding="utf-8"), jinfo)
                except OSError:
                    continue
                if rec["passed"] is not None:
                    break
            if rec is not None and rec["passed"] is not None:
                canary_rec = rec
                canary_state = "passed" if rec["passed"] else "failed"
                jinfo["canary_ref"] = {"passed": rec["n"] and sum(d["ok"] for d in rec["detail"]), "total": rec["n"],
                                       "wilson95_lower": rec.get("wilson95_lower")}
                state["canaries"][sig] = {"state": canary_state, "record": rec, "created": _now()}
            elif rec is not None:
                canary_rec = rec
            else:
                canary_rec = {"kind": "judge-canary", "judge": jinfo, "passed": None,
                              "reason": "call cap too low for canaries plus one proposal"}
            stopped = over_cost()
        ctx = judge_ctx()
        for t in wave_targets:
            if stopped:
                break
            unprocessed.remove(t["key"])
            before = len(log)
            if wbudget.left < PER_PROPOSAL_CALLS:
                _record(state, t, "skipped", "over_budget", "call cap reached before this target started")
                continue
            try:
                prop, judg, skip = imp._run_target(t, pc, jc, cache=cache, ctx=ctx)
            except CapReached:
                _record(state, t, "skipped", "over_budget", "call cap reached while processing; calls already spent are not repeated")
                break
            except OSError as e:
                _record(state, t, "skipped", "failed_call", f"file unreadable: {e}")
                continue
            spent = len(log) - before
            if skip:
                reason = RAW_REASON.get(skip["reason"], skip["reason"])
                if reason == "advisory":
                    adv = {"id": "a_" + imp.sha256_text(t["key"] + t["sha256"] + skip["decision"])[:12], "path": t["path"],
                           "kind": imp.SET_KIND, "decision": skip["decision"], "rationale": skip["detail"],
                           "evidence": [{"id": h["id"], "title": h["title"], "detail": h["detail"], "counts": h.get("counts"),
                                         "with": h.get("with")} for h in t["hints"]],
                           "origin": {"source": "llm", "runtime": plan["proposer"]["runtime"], "model": plan["proposer"]["model"]},
                           "note": "advisory only: no edit proposed; skivaro never deletes files", "base_sha256": t["sha256"]}
                    state["advisories"] = [a for a in state["advisories"] if a["id"] != adv["id"]] + [adv]
                    _record(state, t, "proposed", None, skip["detail"], advisory_id=adv["id"], calls=spent)
                else:
                    _record(state, t, "skipped", reason, skip.get("detail") or skip["reason"], calls=spent)
            else:
                state["proposals"] = [p for p in state["proposals"] if (p["target_path"], p["kind"] == imp.SET_KIND) !=
                                      (t["path"], bool(t["set_level"]))] + [prop]
                if judg:
                    state["judgements"] = [j for j in state["judgements"] if j["proposal_id"] != prop["id"]] + [judg]
                st = prop["status"]
                if st == "rejected":
                    _record(state, t, "skipped", "rejected", "; ".join(prop["status_reasons"][:2])[:300], proposal_id=prop["id"],
                            claim=st, calls=spent)
                else:
                    _record(state, t, "judged" if judg else "proposed", None, None, proposal_id=prop["id"], claim=st, calls=spent)
            save_state(state, state_path)
            why = over_cost()
            if why:
                stopped = why
                break
        for k in [k for k in w["keys"] if k in unprocessed]:  # a wave that stopped early
            unprocessed.remove(k)
            _record(state, by_key[k], "skipped", "over_budget", f"not run: {stopped or 'wave ended early'}")
        used = len(log) - calls_start
        new_usd = [c["usd"] for c in log[wave_start:] if c.get("usd") is not None]
        state["waves"].append({"n": len(state["waves"]) + 1, "run_wave": w["n"], "created": _now(), "targets": len(wave_targets),
                               "calls": used, "calls_max": w["calls_max"], "usd_reported": round(sum(new_usd), 4) if new_usd else None,
                               "est_tokens_sent": sum(c["est_tokens_sent"] for c in log[wave_start:]), "stopped": stopped})
        emit(f"  wave {w['n']} done: {used} calls, " + (f"${sum(new_usd):.4f} reported by the CLI" if new_usd else "no cost reported by the CLI")
             + (f"; STOPPED: {stopped}" if stopped else ""))
        state["totals"] = {"calls": len(log), "usd": round(sum(c["usd"] for c in log if c.get("usd") is not None), 6),
                           "est_tokens_sent": sum(c["est_tokens_sent"] for c in log)}
        save_state(state, state_path)
        if on_wave:
            on_wave(build_result(state, ranked, skipped, plan, yes=True, stopped=stopped, state_path=state_path, run_calls=len(log) - n0,
                                 call_cap_total=call_cap_total, canary_rec=canary_rec, warning=warning))
    for k in unprocessed:  # never reached: stopped by the abort guard
        _record(state, by_key[k], "skipped", "over_budget", f"not run: {stopped}")
    left = plan["targets_left_out"]
    for x in left:
        why = {"max_waves": "--max-waves reached", "call_cap_total": "--call-cap-total reached", "call_cap": "per-wave --call-cap too small"}[x["reason"]]
        _record(state, by_key[x["key"]], "skipped", "over_budget", f"not run: {why}")
    if stopped is None and left:
        stopped = f"{len(left)} target(s) left out by the caps"
    state["totals"] = {"calls": len(log), "usd": round(sum(c["usd"] for c in log if c.get("usd") is not None), 6),
                       "est_tokens_sent": sum(c["est_tokens_sent"] for c in log)}
    save_state(state, state_path)
    return build_result(state, ranked, skipped, plan, yes=True, stopped=stopped, state_path=state_path, run_calls=len(log) - n0,
                        call_cap_total=call_cap_total, canary_rec=canary_rec, warning=warning)


def summary_text(res: dict) -> str:
    if res["dry_run"]:
        return plan_text(res)
    c, cp = res["calls"], res["campaign"]
    L = [f"skivaro improve --all: {len(res['proposals'])} proposal(s) in the state, {c['used']}/{c['cap']} calls this run "
         f"({cp['cost']['calls']} in total)"
         + (f", ${cp['cost']['usd_reported']} reported by the CLI in total" if cp["cost"]["usd_reported"] is not None else "")]
    if cp.get("warning"):
        L.append("  " + cp["warning"])
    L.append(f"  coverage: {cp['files_analysed']} of {cp['files_total']} files analysed; "
             f"{cp['targets_by_status']['proposed'] + cp['targets_by_status']['judged'] + cp['targets_by_status']['verified']} with a proposal or advisory; "
             f"{cp['targets_by_status']['skipped']} skipped" + (f" ({', '.join(f'{r} {n}' for r, n in sorted(cp['skipped_by_reason'].items()))})"
                                                                if cp["skipped_by_reason"] else ""))
    if cp["stopped"]:
        L.append(f"  STOPPED: {cp['stopped']}; rerun the same command to resume (finished targets are not repeated)")
    for call in c["log"][-max(c["used"], 0):] if c["used"] else []:
        if call["exit"] != "ok":
            L.append(f"  call {call['call_id']} ({call['role']}): {call['exit']}" + (f" ({call['diagnostic']})" if call.get("diagnostic") else ""))
    ca = res.get("canary")
    if ca:
        L.append("  canaries: " + (f"{'passed' if ca['passed'] else 'FAILED'} (lower bound {ca.get('wilson95_lower')}: sanity gate, not accuracy)"
                                   if ca.get("passed") is not None else f"not run ({ca.get('reason')})"))
    for p in res["proposals"]:
        d = p["token_delta"]
        L.append(f"  {p['id']} {p['status']:<18} {p['kind']:<21} {d['tokens_saved']:+d} tokens (estimated)  {p['target_path']}")
    for a in res["advisories"]:
        L.append(f"  advisory {a['id']} {a['decision']}: {a['rationale']}  ({a['path']}; no edit proposed)")
    for s in cp["skipped"]:
        if s["reason"] not in ("no_evidence",):
            L.append(f"  not proposed: {s['path']} ({s['reason']}{': ' + s['detail'] if s.get('detail') else ''})")
    L.append("  judge_supported = no dropped requirement found; behaviour not measured; run `skivaro verify --all` next")
    return "\n".join(L)


# ------------------------------------------------------------------ verify integration
def record_verification(state_path: Path | str | None, imp_doc: dict) -> bool:
    """Copy verification outcomes of an improvements document into the campaign state (resume across commands)."""
    if not state_path or not Path(state_path).exists():
        return False
    state, warn = load_state(Path(state_path), move_aside=False)
    if warn:
        return False
    byid = {p["id"]: p for p in imp_doc.get("proposals") or [] if isinstance(p, dict) and p.get("id")}
    state["proposals"] = [byid.get(p["id"], p) for p in state["proposals"]]
    for rec in state["targets"].values():
        p = byid.get(rec.get("proposal_id"))
        v = (p or {}).get("verification")
        if not v:
            continue
        rec["verification"] = {"status": v.get("status"), "reason": v.get("reason"), "reason_code": v.get("reason_code")}
        if v.get("status") in ("verified", "inconclusive", "regression"):
            rec["status"] = "verified"
            rec["updated"] = _now()
        if v.get("reason_code") == "unsupported_location":
            rec["verify_skipped"] = "unsupported_location"
    save_state(state, Path(state_path))
    return True
