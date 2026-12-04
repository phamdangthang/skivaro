"""skivaro: doctor | audit | trace | report | compare | history | bench | ablate | judge-calibrate | bench-gen. Local and read-only except `bench` (explicit, budget-capped)."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
from datetime import datetime, timedelta
from pathlib import Path

from . import config, dashboard, history, insights, redact, report, static_audit
from .adapters import GenericAdapter, builtin_adapters, sniff_adapter
from .schema import SCHEMA_VERSION
from .trace_analysis import analyze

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
            workspace_agents = static_audit.find_workspace_agents(pp)
            agent_files += workspace_agents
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
    if not uniq and not uniq_a:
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
    from . import pricing

    caps = {n: a.capabilities for n, a in adapters.items() if n in {s.runtime for s in sessions}}
    return analyze(sessions, caps, subagents_excluded=not args.include_subagents,
                   pricing=pricing.load(getattr(args, "pricing", None)))


def cmd_trace(args) -> int:
    res = run_trace(args)
    if isinstance(res, int):
        return res
    if args.redact:
        res = redact.redact_bundle(res)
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
    t.add_argument("--format", choices=["md", "json"], default="md")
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
    r.add_argument("--format", choices=["auto", "text", "md", "json"], default="auto",
                   help="auto = coloured text on a TTY, Markdown otherwise (agents)")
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

    from . import bench, bench_ablate, bench_gen, bench_judge

    for mod in (bench, bench_ablate, bench_judge, bench_gen):
        mod.register(sub)
    args = ap.parse_args(argv)
    if getattr(args, "no_cache", False):
        from . import cache

        cache.configure(False)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
