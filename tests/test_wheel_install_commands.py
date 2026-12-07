import os
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]


def test_wheel_installs_canonical_command_templates(tmp_path):
    pytest.importorskip("hatchling")
    dist = tmp_path / "dist"
    subprocess.run(
        [sys.executable, "-m", "hatchling", "build", "-t", "wheel", "-d", str(dist)],
        cwd=ROOT, check=True, capture_output=True, text=True,
    )
    wheel = next(dist.glob("*.whl"))
    installed = tmp_path / "installed"
    with zipfile.ZipFile(wheel) as archive:
        archive.extractall(installed)

    home = tmp_path / "home"
    home.mkdir()
    script = (
        "import sys; sys.path.insert(0, sys.argv[1]); "
        "from agent_eval.cli import main; "
        "sys.exit(main(['install-commands', '--runtime', 'all', '--yes']))"
    )
    subprocess.run(
        [sys.executable, "-I", "-c", script, str(installed)],
        cwd=tmp_path, env={**os.environ, "HOME": str(home)},
        check=True, capture_output=True, text=True,
    )
    assets = ROOT / "skills" / "skivaro" / "assets" / "commands"
    for runtime, dest in (("claude", ".claude/commands"), ("omp", ".omp/agent/commands"),
                          ("codex", ".codex/prompts")):
        assert (home / dest / "skivaro.md").read_bytes() == (assets / runtime / "skivaro.md").read_bytes()
