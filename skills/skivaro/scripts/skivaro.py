#!/usr/bin/env python3
"""Self-contained launcher: runs the bundled agent_eval package. No installation needed."""
import sys

if sys.version_info < (3, 11):
    sys.exit("skivaro needs Python 3.11+ (found %d.%d). Try `python3.11` or `uv run --python 3.11`." % sys.version_info[:2])

from pathlib import Path

sys.dont_write_bytecode = True  # never write __pycache__ into the user's skill folder
sys.path.insert(0, str(Path(__file__).resolve().parent))

from agent_eval.cli import main  # noqa: E402

sys.exit(main())
