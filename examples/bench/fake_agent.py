"""Deterministic stand-in agent for `runtime: command` (tests and format docs). No model, no network.

Usage: fake_agent.py PROMPT. Reads env SKIVARO_SKILL_DIR ('' = baseline, no skill installed).
Without a skill it answers "plain". With a skill it answers "SKILLED" plus every word on `ANSWER: word` lines of the
skill's SKILL.md, and (if the prompt contains "use-skill") reports the skill as activated.
Output = one JSON event per line (the generic `command` event format understood by skivaro bench):
  {"type": "text", "text": ...}          assistant text (non-JSON lines are also taken as text)
  {"type": "tool", "name": ..., "args": {...}}
  {"type": "skill_activated", "skill": name?}   (no name = the tested skill)
  {"type": "usage", "input": n, "output": n, "cache": n, "cost_usd": x, "model": ...}
Prompt keywords (for tests): "pick:NAME" activates skill NAME (e.g. a competitor), "echo-env:VAR" prints
`ENV:VAR=<value or UNSET>`, "tool-error" emits a failing tool event, "leak-secret" prints a fake API key.
"""
import json
import os
import re
import sys
from pathlib import Path

prompt = sys.argv[1] if len(sys.argv) > 1 else ""
skill = os.environ.get("SKIVARO_SKILL_DIR", "")


def emit(**o):
    print(json.dumps(o))


answer, usage = "plain", (100, 20, 0.001)
if skill:
    words = []
    md = Path(skill) / "SKILL.md"
    if md.is_file():
        words = [ln.split(":", 1)[1].strip() for ln in md.read_text().splitlines() if ln.startswith("ANSWER:")]
    answer, usage = " ".join(["SKILLED", *words]), (150, 30, 0.002)
    if "use-skill" in prompt:
        emit(type="skill_activated")
for name in re.findall(r"pick:([\w-]+)", prompt):
    emit(type="skill_activated", skill=name)
for var in re.findall(r"echo-env:(\w+)", prompt):
    answer += f" ENV:{var}={os.environ.get(var, 'UNSET')}"
if "tool-error" in prompt:
    emit(type="tool", name="Bash", args={"command": "false"}, error=True)
if "leak-secret" in prompt:
    answer += " key sk-ant-" + "A1b2C3d4" * 4
if "write-file" in prompt:
    Path("out.txt").write_text("hello from the fake agent\n")
    emit(type="tool", name="Write", args={"file_path": "out.txt"})
emit(type="text", text=answer)
emit(type="usage", input=usage[0], output=usage[1], cache=0, cost_usd=usage[2], model="fake-model-1")
