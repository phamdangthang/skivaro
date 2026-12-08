# The 14 evaluation groups: what measures them

Layers: **static** (read files, no model), **runtime** (real session logs via `trace`), **experimental** (`bench`: real agent runs, costs tokens). Metric `group` and finding `category` use the keys below. Finding ids are prefixes (`security-*`) or exact ids.

| # | Group (key) | Layer | Measured by | Finding ids | Notes |
|---|---|---|---|---|---|
| 1 | Structure (`structure`) | static | `audit` | `frontmatter-*`, `name-*`, `description-*`, `broken-link`, `reference-chain`, `duplicate-skill-name` | spec rules: confirmed |
| 2 | Instruction quality (`instruction_quality`) | static + semantic | `audit` heuristics, then your review | `instruction-*` | heuristics are `suspected`; real judgement is yours |
| 3 | Context efficiency (`context_efficiency`) | static | `audit` (always-loaded tokens, body size, duplicates) | `context-*`, `skill-too-long`, `duplicate-paragraph` | tokens = chars/4 estimates |
| 4 | Architecture (`architecture`) | static + semantic | `audit` (`graph`, agent checks) | `arch-*`, `agent-*` | prose-only delegation needs your read |
| 5 | Portability (`portability`) | static | `audit` (`compatibility` matrix per runtime) | `portability-*`, `non-spec-keys`, `hardcoded-path` | basis `static` until a bench run covers the runtime (`tested`) |
| 6 | Security (`security`) | static | `audit` | `security-*` | secrets always masked; nothing is executed |
| 7 | Task effectiveness (`task_effectiveness`) | runtime + bench | `bench` success rate, cost per success; trace shows only proxies | `task-*` | no outcome data in logs = N/A |
| 8 | Instruction adherence (`instruction_adherence`) | runtime + bench | trace (verification steps) and bench assertions | `adherence-*` | |
| 9 | Tool efficiency (`tool_efficiency`) | runtime | `trace` (tool failure rate, duplicate reads, retries) | `tool-*`, `repeated-tool-call`, `tool-failure-rate` | |
| 10 | Token, cost & performance (`token_cost`) | runtime | `trace` (tokens, cost, peak context, latency) | `cost-*`, `cache-not-reused` | cost is a list-price estimate (`--pricing` overrides) |
| 11 | Reliability (`reliability`) | runtime + bench | `trace` (failed calls, loops), bench repeats (flaky cases) | `reliability-*`, `failed-model-calls` | |
| 12 | Trigger (`trigger`) | bench | bench trigger table (precision, recall, false/missed triggers); static description checks | `trigger-*`, `description-overlap`, `description-no-trigger` | |
| 13 | Skill impact (`skill_impact`) | bench | baseline vs current vs candidate | `impact-*` | no bench = `not_tested` |
| 14 | Cross-model (`cross_model`) | bench | success per runtime/model/variant | `cross-model-*` | only runtimes actually run |

## Metric statuses
`measured` (read from a log/run), `calculated` (derived from measured values), `estimated` (list price, chars/4), `inferred` (heuristic), `unavailable` (data source lacks it), `not_applicable`, `not_tested` (needs a bench or trace that was not run). `N/A` in tables = unavailable or not_tested; never fill it in.

## Dashboard group status
`measured` all metrics have values · `partial` some do · `static` static group checked by `audit` · `unavailable` input present but the data is missing · `not_tested` no input for that layer.

## Dashboard order
**Verdict** (where worst, likely cause as hypothesis, fix first and whether verified) → **Primary metrics** (the bench objective and constraints, or success/cost/regressions/tool failure rate) → cost by skill, unused skills, top opportunities (ranked by playbook priority) → verification, bench tables → coverage → **Diagnostics** (process metrics such as adherence or duplicate reads: labelled diagnostic, never goals) → limitations. `--detail full` adds long tables. Findings suppressed by `.skivaro.json` or hidden by `--baseline` are counted in a note.

Extra ids: `context-unused-skill` (suspected; skill never activated in >= 7 days of logs), `context-removable-section` / `instruction-needed-section` (ablation), `trigger-wrong-skill`, `impact-not-significant`, `reliability-env-errors`. Every id has a fix, effort, risk and verification in `references/improvement-loop.md` (linked from SKILL.md).

## Static and security heuristics (all `suspected`, mostly `info`/`low`)
These report "pattern found, review manually"; none is proof of a problem and none ever means "safe". Absence of a finding is not a clean bill of health. Ids: `security-hidden-comment`, `security-hidden-unicode`, `security-encoded-blob`, `security-concealment-phrase`, `security-instruction-override`, `security-credential-path-access`, `security-undocumented-post`, `security-undocumented-capability` (a bundled script uses the network or writes/deletes files but the description never says so), `security-allowed-tools-unused` / `security-allowed-tools-unlisted` (`allowed-tools` versus tools the instructions name), `instruction-emphasis-density` (advisory; improve gates keep such lines), `instruction-time-sensitive`, `instruction-mcp-tool-unqualified`, `description-not-third-person`, `structure-placeholder-content` (TODO-style markers, lorem ipsum, empty files), `structure-name-as-heading`, `structure-xml-tags-in-metadata`, `context-pool-large`. Measured precision on the labelled corpus: `python3 scripts/rule_precision.py` (corpus is small and synthetic; treat precision as a regression check, not a field estimate).

## Context pool (`audit` JSON `context_pool`)
Always-loaded cost of the whole audited set: description characters / 4 per skill and agent (an estimate, `token_status: estimated`), `always_loaded_tokens`, per-item `share`, and the top lexical Jaccard pairs of description words (`similar_pairs`; lexical, not semantic). `context-pool-large` fires above a heuristic 10,000 tokens (`pool_threshold` argument of `audit_paths`; there is no universal runtime limit).

## Verification
A finding is `confirmed` (seen in file/log), `suspected` (heuristic) and, after a bench or before/after `compare`, `benchmarked`. Only changes with a paired bench `verified` or an ablation `verified` removable count as **verified improvements**; raw metric deltas never do.
