"""skivaro: doctor | audit | trace | report | compare | history | bench | ablate | judge-calibrate | bench-gen | improve | verify. Local and read-only except `bench` (explicit, budget-capped)."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
from datetime import datetime, timedelta
from pathlib import Path

from agent_eval import config
from agent_eval.report import dashboard
from agent_eval.report import graph
from agent_eval.report import history
from agent_eval.report import insights
from agent_eval import redact
from agent_eval.report import report
from agent_eval.report import report_html
from agent_eval.audit import static_audit
from agent_eval.trace.adapters import GenericAdapter
from agent_eval.trace.adapters import builtin_adapters
from agent_eval.trace.adapters import sniff_adapter
from agent_eval.schema import SCHEMA_VERSION
from agent_eval.trace.trace_analysis import analyze

SEVERITIES = ["info", "low", "medium", "high", "critical"]


def _since(value: str | None) -> float | None:
    if not value:
        return None
    m = re.fullmatch(r"(\d+)([dh])", value)
    if m:
        delta = timedelta(days=int(m[1])) if m[2] == "d" else timedelta(hours=int(m[1]))
        return (datetime.now() - delta).timestamp()
    return datetime.fromisoformat(value).timestamp()


def _emit(text: str, out: str | None) -> None:
    if out:
        Path(out).write_text(text, encoding="utf-8")
        print(f"wrote {out}", file=sys.stderr)
    else:
        print(text)


def _fail_code(findings: list[dict], threshold: str | None) -> int:
    if not threshold:
        return 0
    floor = SEVERITIES.index(threshold)
    return 1 if any(f.get("severity") in SEVERITIES and SEVERITIES.index(f["severity"]) >= floor for f in findings) else 0


def _threshold(args, cfg: dict | None = None) -> str | None:
    return args.fail_on or (cfg or {}).get("fail_on") or ("high" if getattr(args, "fail_on_high", False) else None)


def _prepare(args) -> tuple[dict, set | None] | int:
    """Load the config (--config or ./.skivaro.json) and the baseline bundle (--baseline); 2 on a bad file."""
    try:
        cfg = config.load(getattr(args, "config", None))
    except config.ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    base = None
    if getattr(args, "baseline", None):
        old = _load_json(args.baseline)
        if old is None:
            return 2
        base = config.baseline_keys(old)
    return cfg, base


# ------------------------------------------------------------------ doctor
def cmd_doctor(args) -> int:
    cwd = Path.cwd()
    rows = []
    for name, ad in builtin_adapters().items():
        files = ad.discover() if ad.detect() else []
        skills = sum(len(static_audit.find_skills(r)) for r in ad.skill_roots(cwd) if r.exists())
        rows.append((name, ad.detect(), len(files), skills, ad.capabilities))
    print(f"{'runtime':8} {'found':6} {'trace files':12} {'skills':7} capabilities")
    for name, found, nfiles, skills, caps in rows:
        yes = ",".join(k for k, v in caps.items() if v)
        no = ",".join(k for k, v in caps.items() if not v)
        print(f"{name:8} {'yes' if found else 'no':6} {nfiles:<12} {skills:<7} +[{yes}]" + (f" N/A:[{no}]" if no else ""))
    return 0


# ------------------------------------------------------------------ audit
def run_audit(args) -> dict | int:
    cwd = Path.cwd()
    skill_dirs: list[Path] = []
    agent_files: list[Path] = []
    if args.skills or args.agents or not args.paths:
        adapters = list(builtin_adapters().values())
        want_skills = args.skills or not (args.skills or args.agents)
        want_agents = args.agents or not (args.skills or args.agents)
        # Adapter roots list the global location first; scan every global root before project roots.
        if want_skills:
            for ad in adapters:
                skill_dirs += static_audit.find_skills(ad.skill_roots(cwd)[0])
            for name in (".agent", ".agents"):
                skill_dirs += static_audit.find_skills(Path.home() / name / "skills")
        if want_agents:
            for ad in adapters:
                agent_files += static_audit.find_agent_files(ad.agent_roots(cwd)[0])
        fork = os.environ.get("OMP_FORK_ROOT", "").strip()
        if fork:
            fork_root = Path(fork).expanduser()
            if want_skills:
                for runtime in (".claude", ".omp"):
                    skill_dirs += static_audit.find_skills(fork_root / runtime / "skills")
            if want_agents:
                agent_files += static_audit.find_agent_files(fork_root / ".omp" / "agents")
        if want_skills:
            for ad in adapters:
                for r in ad.skill_roots(cwd)[1:]:
                    skill_dirs += static_audit.find_skills(r)
            skill_dirs += static_audit.find_workspace_skills(cwd)
        if want_agents:
            for ad in adapters:
                for r in ad.agent_roots(cwd)[1:]:
                    agent_files += static_audit.find_agent_files(r)
            agent_files += static_audit.find_workspace_agents(cwd)
    for p in args.paths:
        pp = Path(p).expanduser()
        if not pp.exists():
            print(f"error: {p} does not exist", file=sys.stderr)
            return 2
        if pp.is_file() and pp.name != "SKILL.md":
            agent_files.append(pp)
        else:
            sd = static_audit.find_skills(pp)
            skill_dirs += sd
            skill_roots = [d.resolve() for d in sd]
            workspace_agents = [a for a in static_audit.find_workspace_agents(pp)
                                if not any(a.resolve().is_relative_to(root) for root in skill_roots)]
            agent_files += workspace_agents
            # In a mixed directory, discover standalone agent definitions too, but
            # never treat a skill's own documentation as agent files.
            if sd and pp.is_dir() and pp not in sd:
                for candidate in sorted(pp.iterdir()):
                    if (candidate.suffix != ".md" or candidate.name == "SKILL.md"
                            or candidate.is_symlink() or not candidate.is_file()):
                        continue
                    fm, _, _ = static_audit.parse_frontmatter(static_audit.security.read_text(candidate))
                    if fm and all(isinstance(fm.get(key), str) and fm[key].strip()
                                  for key in ("name", "description")):
                        agent_files.append(candidate)
            if not sd and not workspace_agents:
                agent_files += static_audit.find_agent_files(pp)
    seen, uniq = set(), []
    for d in skill_dirs:
        if d.resolve() not in seen:
            seen.add(d.resolve())
            uniq.append(d)
    seen_a, uniq_a = set(), []
    for a in agent_files:
        if a.resolve() not in seen_a:
            seen_a.add(a.resolve())
            uniq_a.append(a)
    if not uniq and not uniq_a and not getattr(args, "allow_empty", False):
        print("nothing to audit: pass a path, or --skills / --agents to scan default runtime roots", file=sys.stderr)
        return 2
    roots = [Path(p).expanduser() for p in args.paths if Path(p).expanduser().is_dir()]
    if args.skills or args.agents or not args.paths:
        roots += [r for ad in builtin_adapters().values() for r in ad.skill_roots(cwd) if r.is_dir()]
        roots += [Path.home() / name / "skills" for name in (".agent", ".agents")
                  if (Path.home() / name / "skills").is_dir()]
    return static_audit.audit_paths(uniq, uniq_a, roots, deep=getattr(args, "deep", False))


def cmd_audit(args) -> int:
    res = run_audit(args)
    if isinstance(res, int):
        return res
    prep = _prepare(args)
    if isinstance(prep, int):
        return prep
    cfg, base = prep
    filters = config.apply([res], cfg, base)
    code = _fail_code(res["findings"], _threshold(args, cfg))
    if args.redact:
        res = redact.redact_bundle(res)
    text = report.to_json({**res, "filters": filters}) if args.format == "json" else report.audit_md(res)
    if args.format != "json" and (filters["suppressed"] or filters["baseline_hidden"]):
        text += "\n" + " ".join(dashboard._filter_notes({"filters": filters})) + "\n"
    _emit(text, args.output)
    return code


# ------------------------------------------------------------------ graph
def cmd_graph(args) -> int:
    if args.format == "html" and not args.output:
        print("error: --format html requires -o PATH", file=sys.stderr)
        return 2
    args.allow_empty = True
    result = run_audit(args)
    if isinstance(result, int):
        return result
    observed = None
    if args.trace:
        tr = run_trace(argparse.Namespace(runtime=args.runtime, path=None, adapter=None, since=args.since, cwd=None,
                                          limit=args.limit, include_subagents=True, top=10, pricing=None))
        if isinstance(tr, int):
            return tr
        observed = tr["agent_skill_usage"]
    data = graph.build(result, observed)
    text = graph.mermaid(data) if args.format == "mermaid" else (
        graph.html(data) if args.format == "html" else json.dumps(data, indent=2, ensure_ascii=False))
    _emit(text, args.output)
    return 0


# ------------------------------------------------------------------ trace
def run_trace(args) -> dict | int:
    adapters = builtin_adapters()
    if args.adapter:
        try:
            g = GenericAdapter.from_file(args.adapter)
        except (OSError, ValueError) as e:
            print(f"error: invalid adapter spec: {e}", file=sys.stderr)
            return 2
        adapters = {g.name: g}
    chosen = list(adapters) if args.runtime == "auto" else [args.runtime]
    if args.runtime not in ("auto", *adapters):
        print(f"error: unknown runtime {args.runtime!r}; available: {', '.join(adapters)}", file=sys.stderr)
        return 2
    since = _since(args.since)
    jobs: list[tuple] = []  # (adapter, path)
    if args.path:
        for p in args.path:
            pp = Path(p).expanduser()
            for f in (adapters[chosen[0]] if len(chosen) == 1 else next(iter(adapters.values()))).discover([pp]):
                ad = adapters[chosen[0]] if len(chosen) == 1 else sniff_adapter(f, adapters)
                if ad is None:
                    print(f"skip (unknown format): {f}", file=sys.stderr)
                    continue
                jobs.append((ad, f))
    else:
        for name in chosen:
            ad = adapters[name]
            if ad.detect():
                jobs += [(ad, f) for f in ad.discover()]
    jobs = [(a, f) for a, f in jobs if since is None or f.stat().st_mtime >= since]
    if args.limit:
        jobs = jobs[-args.limit:]  # most recent N, still parsed oldest-first
    if not jobs:
        print("no trace files found (try `skivaro doctor`)", file=sys.stderr)
        return 2
    if args.include_subagents:  # a selected parent always brings its subagent logs, even past --limit/--since
        have = {f.resolve() for _, f in jobs}
        for ad, f in list(jobs):
            for child in ad.related_files(f):
                if child.resolve() not in have:
                    have.add(child.resolve())
                    jobs.append((ad, child))
        jobs.sort(key=lambda j: j[1].stat().st_mtime)
    sessions = []
    for ad, f in jobs:
        s = ad.parse(f)
        if args.cwd and not (s.cwd and args.cwd in s.cwd):
            continue
        if not args.include_subagents and s.is_subagent:
            continue
        sessions.append(s)
    if not sessions:
        print("no sessions matched the filters", file=sys.stderr)
        return 2
    from agent_eval.trace import pricing

    caps = {n: a.capabilities for n, a in adapters.items() if n in {s.runtime for s in sessions}}
    return analyze(sessions, caps, subagents_excluded=not args.include_subagents,
                   pricing=pricing.load(getattr(args, "pricing", None)))


def cmd_trace(args) -> int:
    res = run_trace(args)
    if isinstance(res, int):
        return res
    if args.redact:
        res = redact.redact_bundle(res)
    if args.format == "html":
        return report_html.run_cli(args, dashboard.normalize(res))
    _emit(report.to_json(res) if args.format == "json" else report.trace_md(res, args.top), args.output)
    return 0


# ------------------------------------------------------------------ report / compare
def _load_json(path: str) -> dict | None:
    try:
        return json.loads(Path(path).expanduser().read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        print(f"error: cannot read {path}: {e}", file=sys.stderr)
        return None


def _part(path: str, key: str) -> dict | None:
    d = _load_json(path)
    return None if d is None else dashboard.normalize(d).get(key)


def _use_color(mode: str, out: str | None) -> bool:
    if mode == "always":
        return True
    if mode == "never" or out or os.environ.get("NO_COLOR") or os.environ.get("TERM") == "dumb":
        return False
    return sys.stdout.isatty()


def _render(fmt: str, args, md, text, data) -> str:
    tty = sys.stdout.isatty() and not args.output
    if fmt == "auto":
        fmt = "text" if tty else "md"
    if fmt == "json":
        return report.to_json(data)
    if fmt == "md":
        return md()
    width = shutil.get_terminal_size((100, 24)).columns if tty else 100
    return text(_use_color(args.color, args.output), width)


_SEV_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}


def _semantic_findings(path: str) -> list[dict] | None:
    """Findings from `skivaro semantic --yes -o file`; None (after an error message) when the file is unusable."""
    from dataclasses import asdict, fields

    from agent_eval.schema import Finding

    def bad(why: str) -> None:
        print(f"error: --semantic-json {path}: {why}", file=sys.stderr)

    try:
        d = json.loads(Path(path).expanduser().read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        bad(f"cannot read: {e}")
        return None
    if not isinstance(d, dict) or d.get("kind") != "semantic_review" or not isinstance(d.get("findings"), list):
        bad('expected `skivaro semantic -o` output (kind "semantic_review" with a findings list)')
        return None
    if d.get("dry_run") is not False:
        bad("dry run with no model results; re-run `skivaro semantic ... --yes -o file` first")
        return None
    known = {f.name for f in fields(Finding)}
    out = []
    for i, f in enumerate(d["findings"]):
        if not isinstance(f, dict):
            bad(f"findings[{i}] is not an object")
            return None
        missing = [k for k in ("id", "title", "severity", "detail", "evidence") if k not in f]
        if (missing or not all(isinstance(f[k], str) and f[k].strip() for k in ("id", "title", "detail"))
                or f["id"] not in ("instruction-semantic-conflict", "instruction-semantic-unclear")
                or f["severity"] not in ("low", "medium", "high")
                or not isinstance(f["evidence"], list) or not f["evidence"]
                or not all(isinstance(e, str) and re.search(r":\d+$", e) for e in f["evidence"])
                or any(v is not None and not isinstance(v, str) for k, v in f.items()
                       if k in known and k != "evidence")):
            bad(f"findings[{i}] is malformed: expected a semantic finding with severity low/medium/high "
                "and cited path:line evidence" + (f" (missing {', '.join(missing)})" if missing else ""))
            return None
        # Model-judged text is never runtime proof: force the claim level whatever the file says.
        item = {k: v for k, v in f.items() if k in known}
        item.update(status="suspected", verification_status="not_tested", evidence_type="file")
        out.append(asdict(Finding(**item)))
    return out


def _behavior_findings(path: str) -> list[dict] | None:
    from dataclasses import asdict

    from agent_eval.improve.behavior_eval import NOTE
    from agent_eval.schema import Finding

    def bad(message: str) -> None:
        print(f"error: --behavior-json {path}: {message}", file=sys.stderr)

    try:
        doc = json.loads(Path(path).expanduser().read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        bad(f"cannot read: {exc}")
        return None
    if (not isinstance(doc, dict) or doc.get("kind") != "behavior_review"
            or doc.get("dry_run") is not False or doc.get("status") not in ("complete", "partial")
            or not isinstance(doc.get("results"), list)):
        bad("expected a completed or partial behavior review with results, not a dry run or failed call")
        return None
    findings = []
    for i, result in enumerate(doc["results"]):
        if not isinstance(result, dict):
            bad(f"results[{i}] must be an object")
            return None
        ident, verdict, refs = result.get("id"), result.get("verdict"), result.get("evidence")
        if (not isinstance(ident, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", ident)
                or verdict not in ("supported", "violated", "not_tested") or not isinstance(refs, list)):
            bad(f"results[{i}] has an invalid criterion id, verdict, or evidence")
            return None
        if verdict == "not_tested":
            if refs or result.get("status") != "not_tested":
                bad(f"results[{i}] has inconsistent not_tested evidence or status")
                return None
            continue
        if (result.get("status") != "suspected" or not refs
                or not all(isinstance(ref, dict) and set(ref) == {"event_id"}
                           and isinstance(ref["event_id"], str)
                           and re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", ref["event_id"]) for ref in refs)):
            bad(f"results[{i}] needs suspected status and cited event IDs")
            return None
        findings.append(asdict(Finding(
            id="behavior-review", title=f"Behavior criterion {ident}: {verdict}", status="suspected",
            severity="low" if verdict == "violated" else "info",
            detail=f"Model-judged {verdict}. {NOTE}",
            evidence=[ref["event_id"] for ref in refs], target=ident, evidence_type="trace",
            verification_method="human_review", verification_status="not_tested")))
    if doc["status"] == "partial":
        print(f"warning: --behavior-json {path}: review is partial; some claims were not assessed", file=sys.stderr)
    return findings


def _merge_semantic(audit: dict | None, found: list[dict]) -> dict:
    if audit is None:
        audit = {"kind": "audit", "skills": [], "agents": [], "findings": [], "review_queue": [], "metrics": [],
                 "compatibility": {}, "graph": {}}
    have = {(f["id"], f["title"], tuple(f.get("evidence") or [])) for f in audit["findings"]}
    audit["findings"] = sorted(audit["findings"] + [f for f in found
                               if (f["id"], f["title"], tuple(f["evidence"])) not in have],
                               key=lambda x: (_SEV_ORDER.get(x["severity"], 9), x["id"]))
    return audit


def cmd_report(args) -> int:
    ns = argparse.Namespace
    audit = trace = bench = None
    if args.audit_json:
        audit = _part(args.audit_json, "audit")
        if audit is None:
            return 2
    elif not args.no_audit:
        r = run_audit(ns(paths=args.paths, skills=args.skills, agents=args.agents, deep=False))
        if isinstance(r, int):
            if args.paths and not Path(args.paths[0]).expanduser().exists():
                return r
        else:
            audit = r
    if args.trace_json:
        trace = _part(args.trace_json, "trace")
        if trace is None:
            return 2
    elif not args.no_trace:
        r = run_trace(ns(runtime=args.runtime, path=None, adapter=None, since=args.since or "7d", cwd=args.cwd,
                         limit=args.limit, include_subagents=True, top=10, pricing=args.pricing))
        trace = None if isinstance(r, int) else r
    if args.bench:
        bench = _part(args.bench, "bench")
        if bench is None:
            return 2
    if args.semantic_json:
        found = _semantic_findings(args.semantic_json)
        if found is None:
            return 2
        audit = _merge_semantic(audit, found)
    if args.behavior_json:
        found = _behavior_findings(args.behavior_json)
        if found is None:
            return 2
        audit = _merge_semantic(audit, found)
    if not (audit or trace or bench):
        print("nothing to report: pass a path, --bench/--audit-json/--trace-json, or run `skivaro doctor`", file=sys.stderr)
        return 2
    prep = _prepare(args)
    if isinstance(prep, int):
        return prep
    cfg, base = prep
    bundle = {"kind": "report", "schema_version": SCHEMA_VERSION, "created": datetime.now().isoformat(timespec="seconds"),
              "audit": audit, "trace": trace, "bench": bench}
    insights.apply(bundle)
    bundle["filters"] = config.apply([audit, trace, bench, bundle["insights"]], cfg, base)
    if cfg.get("objective"):
        bundle["objective"] = cfg["objective"]
    code = _fail_code([f for p in (audit, trace, bench, bundle["insights"]) for f in ((p or {}).get("findings") or [])],
                      _threshold(args, cfg))
    if args.history:
        print(f"history: {history.append(bundle)}", file=sys.stderr)
    if args.redact:
        bundle = redact.redact_bundle(bundle)
    if report_html.wants_html(args):
        return report_html.run_cli(args, bundle) or code
    if args.serve:
        print("error: --serve needs --format html", file=sys.stderr)
        return 2
    _emit(_render(args.format, args, lambda: dashboard.render_md(bundle, args.detail),
                  lambda c, w: dashboard.render_text(bundle, color=c, width=w, detail=args.detail), bundle), args.output)
    return code


def cmd_compare(args) -> int:
    old, new = _load_json(args.old), _load_json(args.new)
    if old is None or new is None:
        return 2
    c = dashboard.compare(old, new, args.tolerance)
    code = 1 if args.fail_on_regression and c["regressions"] else 0
    if args.redact:
        c = redact.redact_bundle(c)
    _emit(_render(args.format, args, lambda: dashboard.render_compare_md(c),
                  lambda col, w: dashboard.render_compare_text(c, color=col, width=w), c), args.output)
    return code


def cmd_history(args) -> int:
    recs = history.load()
    if not recs:
        print(f"no history yet: run `skivaro report --history` (file: {history.path()})", file=sys.stderr)
        return 2
    header, rows = history.trend(recs, args.metric, args.last)
    secs = [{"title": "Trend (value, change vs previous run)", "header": header, "rows": rows, "notes": []}]
    summary = f"{len(recs)} recorded run(s)"
    _emit(_render(args.format, args, lambda: dashboard._md_sections("Skivaro history", summary, secs),
                  lambda c, w: dashboard._text_sections("Skivaro history", summary, secs, c, w, None),
                  {"kind": "history", "header": header, "rows": rows}), args.output)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="skivaro", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("doctor", help="detect runtimes, trace files and skills on this machine").set_defaults(fn=cmd_doctor)
    fail = dict(choices=SEVERITIES, help="exit 1 when a finding at or above this severity exists (CI)")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--no-cache", action="store_true", default=argparse.SUPPRESS, help="ignore and do not write the parse cache")
    common.add_argument("--redact", action="store_true", help="replace home/project paths, session ids, user names, e-mails and secrets before output")
    gate = argparse.ArgumentParser(add_help=False)
    gate.add_argument("--config", help="config file (default ./.skivaro.json): ignore rules, fail_on, objective")
    gate.add_argument("--baseline", help="earlier report/audit JSON: only findings new vs it are listed and counted")

    a = sub.add_parser("audit", help="static audit of skills and agent definitions", parents=[common, gate])
    a.add_argument("paths", nargs="*", help="skill dir, SKILL.md, agent file or a directory of them")
    a.add_argument("--skills", action="store_true", help="scan default skill roots of known runtimes")
    a.add_argument("--agents", action="store_true", help="scan default agent roots of known runtimes")
    a.add_argument("--deep", action="store_true",
                   help="add per-skill outline (headings, must/never directives, files) for review; includes short excerpts of skill text")
    a.add_argument("--format", choices=["md", "json"], default="md")
    a.add_argument("-o", "--output")
    a.add_argument("--fail-on", **fail)
    a.add_argument("--fail-on-high", action="store_true", help="same as --fail-on high")
    a.set_defaults(fn=cmd_audit)

    g = sub.add_parser("graph", help="visualize agent–skill declarations and references (--trace adds observed edges)")
    g.add_argument("paths", nargs="*", help="skill dir, SKILL.md, agent file or a directory of them")
    g.add_argument("--skills", action="store_true", help="also scan default skill roots")
    g.add_argument("--agents", action="store_true", help="also scan default agent roots")
    g.add_argument("--format", choices=["mermaid", "html", "json"], default="mermaid")
    g.add_argument("-o", "--output", help="output path (required for HTML)")
    g.add_argument("--trace", action="store_true",
                   help="add edges observed in subagent traces (a skill file was read; not proof it was followed)")
    g.add_argument("--runtime", default="auto", help="with --trace: runtime whose logs to read")
    g.add_argument("--since", help="with --trace: e.g. 7d, 12h or 2026-01-31 (by file mtime)")
    g.add_argument("--limit", type=int, help="with --trace: most recent N log files")
    g.set_defaults(fn=cmd_graph)

    t = sub.add_parser("trace", help="analyse real execution logs", parents=[common])
    t.add_argument("--runtime", default="auto")
    t.add_argument("--path", action="append", help="file or directory of logs (repeatable); default: runtime roots")
    t.add_argument("--adapter", help="JSON spec of a custom runtime (declarative, never executed)")
    t.add_argument("--since", help="e.g. 7d, 12h or 2026-01-31 (by file mtime)")
    t.add_argument("--cwd", help="keep sessions whose cwd contains this text")
    t.add_argument("--limit", type=int, help="most recent N files")
    t.add_argument("--include-subagents", action=argparse.BooleanOptionalAction, default=True)
    t.add_argument("--pricing", help="JSON price table overriding the bundled one (USD per million tokens)")
    t.add_argument("--top", type=int, default=10)
    t.add_argument("--format", choices=["md", "json", "html"], default="md")
    report_html.add_html_args(t, serve=False)
    t.add_argument("-o", "--output")
    t.set_defaults(fn=cmd_trace)

    r = sub.add_parser("report", help="statistics dashboard: audit + trace (+ bench results) in one view", parents=[common, gate])
    r.add_argument("paths", nargs="*", help="skill dir / agent file / directory to audit; default: runtime roots")
    r.add_argument("--skills", action="store_true")
    r.add_argument("--agents", action="store_true")
    r.add_argument("--since", help="trace window, default 7d")
    r.add_argument("--limit", type=int, help="most recent N trace files")
    r.add_argument("--cwd", help="keep trace sessions whose cwd contains this text")
    r.add_argument("--runtime", default="auto")
    r.add_argument("--no-trace", action="store_true")
    r.add_argument("--no-audit", action="store_true")
    r.add_argument("--bench", help="bench results.json to include")
    r.add_argument("--audit-json", help="reuse a saved audit/report JSON instead of running the audit")
    r.add_argument("--trace-json", help="reuse a saved trace/report JSON instead of reading logs")
    r.add_argument("--pricing", help="JSON price table override for trace cost")
    r.add_argument("--semantic-json", help="`skivaro semantic --yes -o` output; its findings join the audit as suspected "
                   "(model-judged, quoted evidence, runtime impact not verified)")
    r.add_argument("--behavior-json", help="completed `skivaro behavior` JSON; include cited, suspected results")
    r.add_argument("--format", choices=["auto", "text", "md", "json", "html"], default="auto",
                   help="auto = coloured text on a TTY, Markdown otherwise (agents); html = single-file report (--open, --serve)")
    report_html.add_html_args(r)
    r.add_argument("--color", choices=["auto", "always", "never"], default="auto")
    r.add_argument("-o", "--output")
    r.add_argument("--fail-on", **fail)
    r.add_argument("--fail-on-high", action="store_true")
    r.add_argument("--history", action="store_true", help="append a compact redacted record to the run history")
    r.add_argument("--detail", choices=["summary", "full"], default="summary", help="full adds the long tables")
    r.set_defaults(fn=cmd_report)

    c = sub.add_parser("compare", help="comparative evaluation of two saved results (report/audit/trace/bench JSON)", parents=[common])
    c.add_argument("old")
    c.add_argument("new")
    c.add_argument("--format", choices=["auto", "text", "md", "json"], default="auto")
    c.add_argument("--color", choices=["auto", "always", "never"], default="auto")
    c.add_argument("-o", "--output")
    c.add_argument("--fail-on-regression", action="store_true",
                   help="exit 1 when a metric worsens beyond --tolerance, a new high+ finding appears or bench shows a verified regression")
    c.add_argument("--tolerance", type=float, default=0.05, help="relative worsening allowed per metric (default 0.05)")
    c.set_defaults(fn=cmd_compare)

    h = sub.add_parser("history", help="trend of key metrics over recorded `report --history` runs")
    h.add_argument("--metric", action="append", help="metric id (repeatable), e.g. total_tokens, findings_high")
    h.add_argument("--last", type=int, help="show the last N runs")
    h.add_argument("--format", choices=["auto", "text", "md", "json"], default="auto")
    h.add_argument("--color", choices=["auto", "always", "never"], default="auto")
    h.add_argument("-o", "--output")
    h.set_defaults(fn=cmd_history)

    from agent_eval.benchmark import agent_ablate
    from agent_eval.apply import apply_server
    from agent_eval.improve import behavior_eval
    from agent_eval.benchmark import bench
    from agent_eval.benchmark import bench_ablate
    from agent_eval.benchmark import bench_gen
    from agent_eval.benchmark import bench_judge
    from agent_eval.benchmark import tune_description
    from agent_eval.trace import case_candidates
    from agent_eval.improve import improve
    from agent_eval.integrations import langfuse_import, otel_import, promptfoo_import
    from agent_eval.report import score
    from agent_eval.improve import semantic_eval
    from agent_eval.improve import verify
    from agent_eval.trace import telemetry

    for mod in (bench, bench_ablate, bench_judge, bench_gen, apply_server, improve, telemetry, semantic_eval,
                agent_ablate, score, behavior_eval, case_candidates, langfuse_import, otel_import, promptfoo_import,
                verify, tune_description):
        mod.register(sub)
    from agent_eval import install_commands

    install_commands.register(sub)
    args = ap.parse_args(argv)
    if getattr(args, "no_cache", False):
        from agent_eval import cache

        cache.configure(False)
    return (getattr(args, "fn", None) or args.func)(args)  # `score` registers its handler as `func`


if __name__ == "__main__":
    sys.exit(main())
