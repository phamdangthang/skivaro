# Skivaro

Evaluate AI agent skills: audit instructions and security, analyze traces, and benchmark changes. Results appear as a dashboard in your terminal or agent chat.

**Requires Python 3.11+.** Audit and trace analysis run locally; benchmarks can invoke paid model services.

## Install

From a checkout:

```bash
uv tool install .   # or: pipx install .
skivaro doctor
```

To install as an agent skill instead, copy the bundled folder for your runtime:

```bash
# Claude Code
mkdir -p ~/.claude/skills && cp -r skills/skivaro ~/.claude/skills/
# omp
mkdir -p ~/.omp/agent/skills && cp -r skills/skivaro ~/.omp/agent/skills/
# Codex (not yet verified)
mkdir -p ~/.codex/skills && cp -r skills/skivaro ~/.codex/skills/
```

Then ask your agent: **“Use Skivaro to audit my skills.”**

## Usage

```bash
skivaro report                              # dashboard for skills and recent traces
skivaro report ./skills/my-skill --no-trace # audit one skill
skivaro trace --since 7d                    # analyze recent sessions
skivaro bench suite.json                    # preview a benchmark; no model calls
skivaro bench suite.json --yes -o result.json # run benchmark; costs tokens
skivaro report ./skills/my-skill --bench result.json
```

Run `skivaro --help` for all commands. Without package installation, use `python3 skills/skivaro/scripts/skivaro.py` instead of `skivaro`.

Audit and report discover agent definitions in `.omp/agents`, `.claude/agents`,
`.codex/agents` and `.agents/agents` directories throughout the current workspace
or an explicitly supplied workspace. Default audits scan runtime home roots first,
then `OMP_FORK_ROOT` runtime definitions when configured, then the workspace.
Recursive workspace discovery skips `.git`, `node_modules` and directory symlinks.

## Safety and limitations

- Built-in trace adapters support Claude Code, omp and Codex. Missing data is shown as `N/A`; costs and inferred skill usage are labeled.
- Benchmarks use temporary directories, **not OS sandboxes**. Cost limits are not guaranteed by every runtime; review the dry run before using `--yes`.
- `--redact` is best effort. Review reports for sensitive data before sharing.

## Learn more

[Improvement loop](skills/skivaro/references/improvement-loop.md) · [Benchmark guide](skills/skivaro/references/bench.md) · [Evaluation criteria](skills/skivaro/references/criteria.md) · [Custom adapters](skills/skivaro/references/custom-adapter.md)

## Development

```bash
python -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/pytest
python scripts/build_skill.py --check
```

[MIT License](LICENSE)
