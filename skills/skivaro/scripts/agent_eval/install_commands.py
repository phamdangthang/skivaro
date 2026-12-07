"""`skivaro install-commands`: copy the /skivaro slash command into a runtime's command folder (never overwrites without --force)."""

from __future__ import annotations

import filecmp
import sys
from pathlib import Path

RUNTIMES = ("claude", "omp", "codex")
# (user folder relative to $HOME, project folder relative to cwd or None when the runtime has no project-level folder)
_DEST = {"claude": (".claude/commands", ".claude/commands"), "omp": (".omp/agent/commands", ".omp/commands"), "codex": (".codex/prompts", None)}
_HOME_MARK = {"claude": ".claude", "omp": ".omp", "codex": ".codex"}
NAME = "skivaro.md"


def assets_dir() -> Path | None:
    """Locate packaged templates, or the skill assets in a copied skill or source checkout."""
    here = Path(__file__).resolve()
    for p in (here.parent / "assets" / "commands", here.parents[2] / "assets" / "commands",
              here.parents[2] / "skills" / "skivaro" / "assets" / "commands"):
        if p.is_dir():
            return p
    return None


def plan(runtimes: list[str], *, project: bool, home: Path, cwd: Path, assets: Path) -> list[dict]:
    rows = []
    for rt in runtimes:
        user_rel, proj_rel = _DEST[rt]
        rel = proj_rel if project else user_rel
        src = assets / rt / NAME
        if rel is None:
            rows.append({"runtime": rt, "src": src, "dest": None, "state": "unsupported"})
            continue
        dest = (cwd if project else home) / rel / NAME
        if not dest.exists():
            state = "new"
        else:
            state = "same" if filecmp.cmp(src, dest, shallow=False) else "differs"
        rows.append({"runtime": rt, "src": src, "dest": dest, "state": state})
    return rows


def cmd_install(args, *, home: Path | None = None, cwd: Path | None = None, ask=input, out=None) -> int:
    out = out or sys.stdout
    home, cwd = home or Path.home(), cwd or Path.cwd()
    assets = assets_dir()
    if assets is None:
        print("error: command files not found (skills/skivaro/assets/commands); run this from the skill folder or a source checkout", file=sys.stderr)
        return 2
    if args.runtime == "all":
        runtimes = list(RUNTIMES)
    elif args.runtime == "auto":
        runtimes = [rt for rt in RUNTIMES if (home / _HOME_MARK[rt]).is_dir()]
        if not runtimes:
            print("no runtime folder found (~/.claude, ~/.omp, ~/.codex); pass --runtime claude|omp|codex", file=sys.stderr)
            return 2
    else:
        runtimes = [args.runtime]
    rows = plan(runtimes, project=args.project, home=home, cwd=cwd, assets=assets)
    for r in rows:
        where = str(r["dest"]) if r["dest"] else "n/a"
        note = {"new": "new", "same": "already installed", "differs": "exists and differs (needs --force)" if not args.force else "exists, will be overwritten",
                "unsupported": "no project-level folder for this runtime; use --runtime without --project"}[r["state"]]
        print(f"{r['runtime']:7} {where}  [{note}]", file=out)
    todo = [r for r in rows if r["state"] == "new" or (r["state"] == "differs" and args.force)]
    skipped = [r for r in rows if r["state"] in ("differs", "unsupported") and r not in todo]
    if not todo:
        print("nothing to copy", file=out)
        return 1 if skipped else 0
    if not args.yes:
        if not sys.stdin.isatty():
            print("not copying: confirm with --yes (no terminal to ask)", file=sys.stderr)
            return 2
        if ask(f"Copy {len(todo)} file(s)? [y/N] ").strip().lower() not in ("y", "yes"):
            print("cancelled", file=out)
            return 1
    for r in todo:
        r["dest"].parent.mkdir(parents=True, exist_ok=True)
        r["dest"].write_bytes(r["src"].read_bytes())
        print(f"copied {r['dest']}", file=out)
    return 1 if skipped else 0


def register(sub) -> None:
    p = sub.add_parser("install-commands", help="install the /skivaro slash command for Claude Code, omp or Codex (asks first, never overwrites without --force)")
    p.add_argument("--runtime", choices=["auto", "claude", "omp", "codex", "all"], default="auto", help="auto = runtimes whose folder exists in your home")
    p.add_argument("--project", action="store_true", help="install into the current project (.claude/commands, .omp/commands) instead of your home")
    p.add_argument("--force", action="store_true", help="overwrite a command file that differs")
    p.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    p.set_defaults(fn=cmd_install)
