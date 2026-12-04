"""Vendor the CLI into the skill so that copying the skill folder is enough (stdlib only, no install).

Generates skills/skivaro/scripts/{skivaro.py,agent_eval/}. Run after any change in src/.
`python scripts/build_skill.py --check` exits 1 if the vendored copy is stale (used by tests/CI).
"""
import filecmp
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "agent_eval"
DEST = ROOT / "skills" / "skivaro" / "scripts"

LAUNCHER = '''#!/usr/bin/env python3
"""Self-contained launcher: runs the bundled agent_eval package. No installation needed."""
import sys

if sys.version_info < (3, 11):
    sys.exit("skivaro needs Python 3.11+ (found %d.%d). Try `python3.11` or `uv run --python 3.11`." % sys.version_info[:2])

from pathlib import Path

sys.dont_write_bytecode = True  # never write __pycache__ into the user's skill folder
sys.path.insert(0, str(Path(__file__).resolve().parent))

from agent_eval.cli import main  # noqa: E402

sys.exit(main())
'''


def _py_files(root: Path):
    return sorted(p.relative_to(root) for p in root.rglob("*.py") if "__pycache__" not in p.parts)


def stale() -> list[str]:
    problems = []
    if not (DEST / "skivaro.py").exists() or (DEST / "skivaro.py").read_text() != LAUNCHER:
        problems.append("skivaro.py")
    want, have = _py_files(SRC), _py_files(DEST / "agent_eval") if (DEST / "agent_eval").exists() else []
    for rel in sorted(set(want) | set(have)):
        a, b = SRC / rel, DEST / "agent_eval" / rel
        if rel not in want or rel not in have or not filecmp.cmp(a, b, shallow=False):
            problems.append(str(rel))
    return problems


def build() -> None:
    shutil.rmtree(DEST / "agent_eval", ignore_errors=True)
    shutil.copytree(SRC, DEST / "agent_eval", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    (DEST / "skivaro.py").write_text(LAUNCHER)
    (DEST / "skivaro.py").chmod(0o755)


if __name__ == "__main__":
    if "--check" in sys.argv:
        bad = stale()
        print("stale: " + ", ".join(bad) if bad else "vendored copy is up to date")
        sys.exit(1 if bad else 0)
    build()
    print(f"built {DEST}")
