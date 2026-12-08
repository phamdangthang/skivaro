# Skivaro

Evaluate AI agent skills: audit instructions and security, analyze traces, and benchmark changes. Results appear as a dashboard in your terminal or agent chat.

**Requires Python 3.11+.** Audit and trace analysis run locally; full evaluation and benchmarks can invoke paid model services.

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

### Evaluation workflow

The skill's default evaluation combines local discovery, audit and real-session trace analysis with model-based semantic review and a separate judge of proposed optimizations or a fixed rubric. Requesting a full evaluation authorizes its necessary model calls; the agent discloses provider, data scope, exclusions, retention, call caps and cost limits before running, without asking again solely for model-call approval. It respects requested configuration and budgets and reports when a cost cap cannot be guaranteed. Explicit **Quick**, offline or no-model requests make no model calls and cannot establish optimization. If review or judging is unavailable or incomplete, the evaluation is incomplete. Benchmarks require a separate request and approval of their plan and budget. Raw logs are never sent to a model; behavior review uses human-authored sanitized summaries. See the [skill workflow](skills/skivaro/SKILL.md#choose-a-workflow) and [architecture comparison guidance](skills/skivaro/references/bench.md#comparing-architectures).

The plan's phases map to existing commands (no commands have been renamed):

| Phase | Commands |
|---|---|
| Analyze | `skivaro audit <path>`, `skivaro trace`, `skivaro report <path>`, and `skivaro semantic <path>` for model-judged instruction review |
| Trigger | `skivaro bench-gen --skill NAME -o suite.json`, then `skivaro bench suite.json` with positive and negative trigger cases |
| Ablation | `skivaro ablate suite.json` for skill sections; `skivaro ablate-agents suite.json` for agent definitions |
| Optimize | Default flow: `skivaro improve --all --plan <path>` (ranks EVERY audited file; prints waves and estimated calls/cost; sends nothing) → `skivaro improve --all --yes` (waves of 5, each with its own cap/cost line; `--wave-size`, `--max-waves`, `--call-cap-total`; resumable from `.skivaro/campaign.json`) → `skivaro verify --all --yes` → `skivaro report --improvements improvements.json`. Invoking `/skivaro` already authorizes these calls within the disclosed caps; cost scales with the size of the set. Use `--judge-runtime`/`--judge-model` of another family, or `judge_supported` stays unreachable. Set-level `consolidate_or_remove` items are LLM-proposed, advisory and never delete files |
| Verify | `skivaro verify --all improvements.json` (dry run), then `--yes` (per-proposal cost lines, resumes; files outside a skill folder are reported `unsupported_location`): original-vs-edited runs on model-generated tasks (the task, not the run, is the unit; repeats reduce noise only) set each proposal to `verified`, `regression` or `inconclusive`; the default `/skivaro` flow runs it after `improve` |
| Verify | rerun `audit` and `compare old.json new.json`; use paired `bench` and a separate holdout for behavioral claims |

`skivaro semantic <path> -o semantic.json` previews a review; after disclosure, add `--yes` to execute it within the requested full evaluation. It sends instruction content (after best-effort secret masking) to the selected provider and costs tokens; inspect the plan, exclusions, call cap and cost limits first. Add its completed output to any report format with `skivaro report <path> --semantic-json semantic.json`. Findings are suspected, cite file evidence, and do not establish runtime impact. `skivaro telemetry --help` describes offline normalized, OTLP and Langfuse JSON exports; `skivaro score input.json` is an optional, explicitly opted-in weighted score with a quality gate, not a substitute for evidence.

`skivaro case-candidates --skill NAME --skill-dir ./skill -o leads.json` produces ungraded review leads, not an approved suite. `skivaro langfuse-import export.json -o history.json` imports an explicitly supplied local export offline; it does not connect to Langfuse. `skivaro otel-import spans.json -o events.json` (OTLP/JSON GenAI spans to normalized telemetry) and `skivaro promptfoo-import results.json -o table.json` (promptfoo results to a per-row table) are likewise offline, lossy and never infer success. For model-judged behavior, preview `skivaro behavior telemetry.json --summaries summaries.json --criteria criteria.json -o behavior.json`. Summaries must be human-authored and sanitized; `--yes` sends them and the rubrics to the chosen provider, so obtain explicit consent and discuss privacy, retention and cost first. Include completed output with `skivaro report --behavior-json behavior.json`; results cite event IDs and remain suspected, not verified.

`skivaro tune-description suite.json` (dry run; `--yes -o improvements.json`) searches skill descriptions on dev trigger queries and compares the winner on held-out queries; its final holdout is only suite cases labelled `split=holdout`, and the suite is not blind to its operator. Trigger cases accept a `class` (`explicit|implicit|contextual|negative|near_miss`; label near-misses for at least 40% of negatives) and suites may use `kind: injection` for prompt-injection checks with per-run canaries. `audit` adds `context_pool` (description chars/4 estimates, a heuristic 10,000-token threshold, top lexical Jaccard pairs, per-item shares) and static/security heuristics that report only "pattern found, review manually", never "safe". `improve` no longer reaches `judge_supported` without a matching `--calibration` (`--allow-uncalibrated` to opt out; `--judge-panel A,B` for a multi-family panel); `verify` rubric judging is not yet calibration-gated. `verify` adds `--min-informative`, `--reference-check`, `--confirm-losses` and reports non-inferiority at a margin on model-written tasks only.

**Interactive report (browser).**

```bash
skivaro report --format html --open                    # one HTML file, opened in your browser
skivaro report --format html --serve --lang vi          # + Apply / Backup / Undo through a temporary 127.0.0.1 server; prints "skivaro: report ready at http://127.0.0.1:<port>/" (no browser unless --open; --port N, --url-file F; stops after 30 min idle)
skivaro install-commands                               # /skivaro slash command for Claude Code, omp, Codex (asks first)
```

The page opens on Optimize: one ranked list of what can be improved (proposals first, then LLM-review findings, then static and heuristic findings), with the estimated token saving and the LLM/judge status on top. Usage (which skills and agents are read, unused or failing), Map and Benchmark tabs appear only when the report has that data. The page is in English or Vietnamese (`--lang auto|en|vi`; auto reads `SKIVARO_LANG`, `LC_ALL`/`LANG`). It is one file with no network, CDN or external fonts. Proposals (from `--improvements improvements.json`) show the diff, a claim level (suspected, needs review, judge supported, verified), the estimated token change and the requirement check. Without `--serve` the Apply and Backup buttons are disabled; with it, every action needs a per-run token, edits only files that are proposal targets, backs up first and can be undone. The page is static analysis plus trace counts: it does not prove that a skill ran or was followed. Skivaro makes no deliberate upload to another service; proposals are written by your own agent CLI, so file text goes to your model provider.

Visualize agent–skill relationships offline. `--trace` (with `--runtime`, `--since`, `--limit`) adds `observed` edges (thick, own colour) for subagents whose agent name is taken from the spawning `task`/Claude metadata; an observed edge means the skill file was read N times in M sessions, not that it was followed:

```bash
skivaro graph ./workspace                     # Mermaid on stdout
skivaro graph ./workspace --format html -o map.html
skivaro graph ./workspace --trace --since 14d --format html -o map.html   # + edges observed in subagent traces
```

Open the self-contained HTML file locally (light and dark follow the system theme): a summary strip, a pannable dotted-canvas map of linked agents and skills as cards with curved connectors (hover, focus or click traces a node's links; `f` fits, `j`/`k` step through nodes, `Esc` clears), an agent × skill matrix, and a side panel that lists every node with search and All / Linked / Not linked and agent / skill filters.
Like `audit` and `report`, explicit paths limit discovery to those paths; without
paths, default runtime roots and the workspace are scanned. `--skills` or
`--agents` additionally scans the respective default roots. Links distinguish
frontmatter declarations from literal references; neither proves execution.
Missing and ambiguous skill names remain visible rather than being attributed
to a particular skill.

Run `skivaro --help` for all commands. Without package installation, use `python3 skills/skivaro/scripts/skivaro.py` instead of `skivaro`.

Audit and report discover agent definitions in `.omp/agents`, `.claude/agents`,
`.codex/agents` and `.agents/agents` directories throughout the current workspace
or an explicitly supplied workspace. Default audits scan runtime home roots first,
then `OMP_FORK_ROOT` runtime definitions when configured, then the workspace.
Recursive workspace discovery skips `.git`, `node_modules` and directory symlinks.

## Safety and limitations

- Skill reads are linked to their tool result: a read whose result is an error (`failed_refs`) is never an activation or an observed edge; a read with no logged result still counts but is labelled `outcome unknown` (status `inferred`).
- Built-in trace adapters support Claude Code, omp, Codex and Gemini CLI. A trace adapter does not imply benchmark-runner support. Missing data is shown as `N/A`; costs and inferred skill usage are labeled.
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
