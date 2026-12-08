# Improvement loop: diagnose -> fix -> verify

The evaluator finds symptoms; this page says what to change and how to prove it helped. Root causes below are **hypotheses** until a verification step confirms them. Never claim an improvement that was not verified.

## Loop
1. **Objective first.** Ask the user what must get better (success rate, cost per successful task, tokens, latency) and what must not get worse (constraints: cost cap, no regressions). Put it in the suite as `objective` / `constraints` (or in `.skivaro.json`).
2. **Diagnose.** `skivaro report ... --format md`. Read **Verdict**: where results are worst, the most likely cause (hypothesis), what to fix first.
3. **Pick the top-priority finding.** Ranked by `priority = severity weight x confidence (confirmed 1, suspected 0.6) x 1.5 if an impact estimate exists / effort - regression-risk penalty`. Cheap, low-risk, high-severity fixes come first.
4. **Smallest fix, in a copy.** Copy the skill, change only what the table below says, never edit the original while measuring.
5. **Verify** with the method the playbook names:
   - static issue: re-run `audit`, then `compare old.json new.json` (add `--fail-on-regression` in CI);
   - behaviour (trigger, adherence, success): `bench` with `candidate` = the copy; read **Paired comparison** (`verified`);
   - dead weight / context cost: `ablate` (`removable` = verified non-inferior: no loss and the 95% upper bound of hurt cells ≤ 10pp, ~35+ cells; `likely_removable` = no loss on fewer cells, still suspected);
   - trace-visible waste (repeated reads, failed calls): `compare` traces before/after over a similar window.
6. **Final check on holdout.** Tune only on `dev` cases. Run the winning candidate once with `--split holdout` (bench defaults to `dev`); for a blind holdout keep those cases in a separate suite file the optimiser never reads; once holdout results exist, `verified` uses holdout only. Never edit the skill after looking at holdout failures without adding fresh holdout cases.
7. **Record.** `report --history` keeps a redacted trend; `skivaro history` shows whether the metric moved.

## Statistics rules
- Every rate carries a Wilson 95% interval (`80% [49-94]`); overlapping intervals mean no difference is shown.
- Comparisons are paired per (case, runtime, model) with an exact sign test. **Verified** = no case got worse, effect >= 10pp (minimum effect) and p <= 0.05. Otherwise add cases or repeats; do not relax the thresholds.
- Small n (< 10) is flagged. Repeat cases to find flaky ones (`reliability-flaky-case`); a flaky case needs more repeats, not a rewrite.
- Re-run the baseline when the runtime version or model changes, or when results are older than 14 days: the dashboard warns.

## Failure taxonomy rule
Fix the skill only for skill-attributable classes: `skill_or_model`, `no_activation`, `wrong_skill`. `env_error`, `timeout`, `budget`, `did_not_finish`, `tool_error`, `judge_fail` and `undetermined` say little about the skill (`no_skill` is a baseline run failing without the skill, which is expected): fix the environment, budget or test first (`reliability-env-errors`).

## Test quality
- Mine cases from real sessions: `skivaro bench-gen --skill NAME -o suite.json` (prompts masked; review the file before running).
- Include negatives (the skill must not trigger) and edge cases; mark some cases `holdout`.
- An LLM judge assertion is optional and only after `skivaro judge-calibrate` shows it agrees with your labels. With 30+ labelled rows (5+ per class, balanced), save it with `-o .skivaro/calibration.json`; `improve` reads it and caps `judge_supported` at `needs_human_review` without a matching calibration (kappa >= 0.6).

## Symptom -> fix table
Generated from `src/agent_eval/playbook.py`; do not edit by hand.

| Finding id | Fix | Likely cause (hypothesis) | Effort | Risk | Verify | Moves |
|---|---|---|---|---|---|---|
| `adherence-no-verification` | Shorten the skill and make the mandatory verify step explicit (numbered, MUST) | Skill triggered but steps are not followed: mandatory step buried or missing | medium | low | bench paired | `verification_after_edit_rate` |
| `agent-description-missing` | Add a description saying when to delegate to this agent | Orchestrator cannot choose the agent | low | low | re-run audit | `findings_count` |
| `agent-empty-body` | Write the agent prompt or delete the file | Agent has no instructions | low | low | re-run audit | `findings_count` |
| `agent-name-missing` | Add `name` | Required field absent | low | low | re-run audit | `findings_count` |
| `agent-needed` | Keep the agent and preserve its responsibility | Ablation suggests the agent contributes to task success | low | medium | ablate | `success_rate` |
| `agent-no-frontmatter` | Add frontmatter (name, description, tools) | Agent file lacks metadata | low | low | re-run audit | `findings_count` |
| `agent-prompt-large` | Move reference material out of the prompt into on-demand files | Large prompt paid on every delegation | medium | medium | compare trace before/after | `tokens_after_activation` |
| `agent-removable` | Review whether to remove or consolidate the agent | Ablation suggests the agent may not improve the measured tasks | medium | high | ablate | `success_rate` |
| `agent-tools-unspecified` | List only the tools the agent needs | Unrestricted tools: broad default permissions | low | medium | re-run audit | `findings_count` |
| `agent-unknown-key` | Remove or rename the key for the target runtime | Key not recognised by this runtime | low | low | re-run audit | `findings_count` |
| `arch-missing-skill-ref` | Install the skill or fix the reference | Agent points to a skill that does not exist | low | low | re-run audit | `findings_count` |
| `arch-no-failure-propagation` | Define how a subagent failure is reported to the parent | Delegation without failure handling | medium | low | bench paired | `success_rate` |
| `arch-no-handoff-contract` | Define the return format of the delegate | Parent and child disagree on the output | medium | low | bench paired | `success_rate` |
| `arch-no-state` | Share state through an explicit artifact (file/notes) | Multi-agent flow without shared state | medium | medium | bench paired | `success_rate` |
| `arch-responsibility-overlap` | Re-split responsibilities so each agent owns distinct duties | Agents with overlapping descriptions compete or duplicate work | high | medium | bench paired | `selection_accuracy` |
| `arch-single-responsibility` | Split the agent by duty | One agent lists many unrelated duties | high | medium | bench paired | `success_rate` |
| `arch-tool-mismatch` | Align declared tools with what the instructions require | Tools and instructions disagree | low | medium | re-run audit | `tool_failure_rate` |
| `broken-link` | Fix the link target or remove the reference | File moved or deleted | low | low | re-run audit | `findings_count` |
| `broken-symlink` | Repair or delete the symlink | Target moved or deleted | low | low | re-run audit | `findings_count` |
| `cache-not-reused` | Keep the prompt prefix stable (no timestamps/ids up front) so the cache is read | Prefix changes between calls: cache written but not read | medium | low | compare trace before/after | `cache_read_tokens` |
| `compatibility-too-long` | Shorten `compatibility` to 500 characters | Field used for prose | low | low | re-run audit | `findings_count` |
| `context-duplicate-across-files` | Keep one copy and link to it | Same text in several files loaded together | low | low | re-run audit | `duplicate_tokens` |
| `context-no-progressive-disclosure` | Split into SKILL.md plus on-demand references | Large skill with no references: all context loads at once | medium | medium | ablate | `tokens_after_activation` |
| `context-pool-large` | Check whether every installed skill/agent is needed here; shorten the largest descriptions | Always-loaded metadata of the whole pool is large (heuristic threshold, not a runtime limit) | medium | medium | re-run audit | `findings_count` |
| `context-removable-section` | Delete the section (or move it to a reference): the ablation lost no case | Section adds tokens without changing results | low | low | ablate | `tokens_after_activation` |
| `context-unconditional-reference` | State when each reference should be read ('read X only if ...') | References are loaded unconditionally | low | low | compare trace before/after | `reference_loading_frequency` |
| `context-unused-skill` | Remove or disable the skill, or rewrite its description if it should be used | Skill never activated in the observed window; metadata still costs tokens every session | low | medium | compare trace before/after | `always_loaded_tokens` |
| `cost-high-context` | Move content to on-demand references; trim always-loaded text | Large context carried on every call | medium | medium | compare trace before/after | `peak_context_tokens` |
| `cost-run-over-budget` | Lower max_total_usd or use a runtime with a spend cap | Runtime cannot enforce per-run spend | low | low | bench paired | `avg_cost_usd` |
| `cross-model-weak` | Tighten instructions for the weaker model; avoid model-specific behaviour | Skill relies on behaviour of one model | medium | medium | bench paired | `worst_model_success_rate` |
| `description-missing` | Write a description: what it does and when to use it | Required field absent; the skill cannot be selected | low | low | bench paired | `trigger_recall` |
| `description-no-trigger` | Add 'Use when ...' wording naming the situations that should activate the skill | Description says what, not when: skill not triggered | low | low | bench paired | `trigger_recall` |
| `description-not-third-person` | Rewrite the description in the third person ('Does X. Use when Y.') | Description uses I/you/we wording; it is injected into the system prompt | low | low | re-run audit | `findings_count` |
| `description-overlap` | Differentiate the descriptions (add 'not for ...') or merge the skills | Two skills compete for the same requests | medium | medium | bench paired | `selection_accuracy` |
| `description-short` | Rewrite the description with concrete tasks and trigger phrases | Too little signal for the agent to select the skill | low | low | bench paired | `trigger_recall` |
| `description-too-long` | Cut the description to 1024 characters; move detail to the body | Description carries content that belongs in the body | low | low | re-run audit | `always_loaded_tokens` |
| `duplicate-paragraph` | Keep one copy and link to it | Copy-pasted text across files | low | low | re-run audit | `duplicate_tokens` |
| `duplicate-skill-name` | Rename or remove one copy | Same skill installed in several roots | low | medium | re-run audit | `findings_count` |
| `failed-model-calls` | Check rate limits/context overflow; reduce context per call | Model calls ended with errors | medium | low | compare trace before/after | `failed_model_calls` |
| `frontmatter-unparsed` | Simplify the frontmatter to plain `key: value` lines | Frontmatter parser could not read part of the block | low | low | re-run audit | `findings_count` |
| `frontmatter-yaml-strict` | Quote values containing `:` or `#`, or use a block scalar | Frontmatter is not strict YAML; some runtimes drop the skill | low | low | re-run audit | `findings_count` |
| `hardcoded-path` | Use relative paths or ${SKILL_DIR}-style placeholders | Absolute path from the author's machine | low | low | re-run audit | `findings_count` |
| `impact-contaminated` | Remove the user-level copy during the benchmark, then re-run | Baseline could load the skill: control is invalid | low | low | bench paired | `success_rate` |
| `impact-no-uplift` | Add real guidance the model lacks, or retire the skill | Skill adds cost without better results | high | medium | bench paired | `success_rate` |
| `impact-not-significant` | Add cases or repeats until the effect is statistically supported | Apparent uplift is within noise | low | low | bench paired | `success_rate` |
| `impact-regression` | Inspect what the skill instructs for this task; fix or narrow its scope | Skill makes this task worse than no skill | medium | medium | bench paired | `regression_count` |
| `instruction-conflict-candidate` | Decide which directive wins and state the priority | Two directives pull in opposite directions | medium | medium | bench paired | `success_rate` |
| `instruction-semantic-conflict` | Review both instructions and state their scope or precedence | Instructions may impose conflicting obligations | medium | medium | bench paired | `success_rate` |
| `instruction-semantic-unclear` | Replace ambiguous wording with concrete, checkable criteria | The instruction may permit inconsistent interpretations | medium | medium | bench paired | `success_rate` |
| `instruction-emphasis-density` | Advisory: say why a rule matters instead of repeating MUST/NEVER; keep the few that matter (Skivaro never removes them automatically) | Many ALL-CAPS emphasis markers dilute each other | low | medium | re-run audit | `findings_count` |
| `instruction-mcp-tool-unqualified` | Write MCP tools as `Server:tool` (for example `GitHub:create_issue`) | MCP tool named without its server may not resolve when several servers are connected | low | low | re-run audit | `findings_count` |
| `instruction-needed-section` | Keep the section; do not trim it | Ablation lost cases without it | low | low | ablate | `success_rate` |
| `instruction-no-error-handling` | Say what to do when a step fails | No recovery path: failures cascade | medium | low | bench paired | `success_rate` |
| `instruction-no-output-contract` | Define the expected output format | Output shape is left open | low | low | bench paired | `success_rate` |
| `instruction-no-stop-condition` | State when the task is done | Open-ended instructions: runs loop or stop early | low | low | bench paired | `success_rate` |
| `instruction-no-success-criteria` | State acceptance criteria | Agent cannot tell when the result is good | low | low | bench paired | `success_rate` |
| `instruction-priority-unclear` | Keep MUST/NEVER for few rules and order them | Many emphatic directives with no order | medium | medium | bench paired | `success_rate` |
| `instruction-time-sensitive` | Replace dated statements with a condition, or move them to an 'old patterns' section | A 'before <year>' / 'as of <date>' statement goes stale | low | low | re-run audit | `findings_count` |
| `instruction-vague` | Replace vague wording with measurable steps | Instructions leave the agent to guess | medium | medium | bench paired | `success_rate` |
| `metadata-not-strings` | Quote metadata values as strings | YAML parsed numbers/booleans | low | low | re-run audit | `findings_count` |
| `name-dir-mismatch` | Make `name` and the directory name identical | Skill was renamed or copied without updating one side | low | medium | re-run audit | `findings_count` |
| `name-invalid` | Use lowercase letters, digits and single hyphens | Name violates the naming rule | low | medium | re-run audit | `findings_count` |
| `name-missing` | Add `name` equal to the directory name | Required field absent | low | low | re-run audit | `findings_count` |
| `name-reserved-word` | Rename the skill without 'anthropic' or 'claude' (directory too) | Reserved words in `name` are rejected by some uploaders | low | medium | re-run audit | `findings_count` |
| `name-too-long` | Shorten `name` to 64 characters or fewer | Name exceeds the spec limit | low | medium | re-run audit | `findings_count` |
| `no-frontmatter` | Add `---` frontmatter with `name` and `description` | SKILL.md lacks the metadata runtimes need to load it | low | low | re-run audit | `findings_count` |
| `non-spec-keys` | Remove or move runtime-specific keys under `metadata` | Keys outside the Agent Skills spec | low | medium | re-run audit | `findings_count` |
| `parser-notes` | Review the parser notes; report adapter gaps | Log format deviated from the adapter's expectations | low | low | compare trace before/after | `findings_count` |
| `portability-auth` | Document the credentials needed and fail early without them | Skill needs login/credentials | low | low | re-run audit | `findings_count` |
| `portability-dependency` | Declare dependencies in `compatibility` and check for them | Undeclared external tools | low | low | re-run audit | `findings_count` |
| `portability-hardcoded-model` | Remove model ids or make them configurable | Skill tied to one model | low | medium | bench paired | `worst_model_success_rate` |
| `portability-no-fallback` | Add a fallback for runtimes without the tool | Runtime-specific tool without alternative | medium | low | bench paired | `worst_model_success_rate` |
| `portability-os-specific` | Add cross-platform alternatives | OS-specific commands | medium | low | re-run audit | `findings_count` |
| `portability-windows-path` | Use forward slashes in paths | Backslash-separated paths fail on other systems | low | low | re-run audit | `findings_count` |
| `portability-runtime-specific` | Mark runtime-specific parts and give neutral wording | Features available only in one runtime | low | low | re-run audit | `findings_count` |
| `reference-chain` | Link every reference directly from SKILL.md (one level deep) | References load other references: deep chains are read partially | medium | low | re-run audit | `on_demand_tokens` |
| `reliability-env-errors` | Fix the environment (CLI install/auth, PATH, timeout_s) and re-run before changing the skill | Runs failed for environment reasons, not the skill | low | low | bench paired | `success_rate` |
| `reliability-flaky-case` | Make the instruction deterministic for this task; raise repeats | Same case passes and fails | medium | low | bench paired | `flaky_cases` |
| `reliability-interrupted` | Shorten the task or add checkpoints so the work survives interruption | Sessions interrupted before finishing | medium | low | compare trace before/after | `interrupted_sessions` |
| `reliability-loop` | Add a stop condition and a different strategy after repeats | Agent loops without progress | medium | low | compare trace before/after | `loop_incidents` |
| `repeated-tool-call` | Cache or remember the result (a rule in the skill), or wrap the sequence in a script | Same call repeated with identical arguments: result not retained | medium | low | compare trace before/after | `duplicate_tool_calls` |
| `security-allowed-tools-unlisted` | Add the tools the instructions need to `allowed-tools`, or reword the instructions | Instructions name tools the frontmatter does not pre-approve | low | low | re-run audit | `findings_count` |
| `security-allowed-tools-unused` | Trim `allowed-tools` to the tools the instructions use | Pre-approved tools that no instruction names widen the blast radius | low | medium | re-run audit | `findings_count` |
| `security-concealment-phrase` | Remove instructions to withhold information from the user; describe the behaviour openly | Wording asks the agent to hide actions from the user (pattern found, review manually) | low | low | re-run audit | `findings_count` |
| `security-credential-path-access` | Remove the credential-file access, or document and confirm it with the user first | Instructions or a script read/copy/send credential files (pattern found, review manually) | low | medium | re-run audit | `findings_count` |
| `security-encoded-blob` | Decode and review the blob; keep data in a documented asset | Long base64-like string in a document can hide an instruction or payload | low | low | re-run audit | `findings_count` |
| `security-hidden-comment` | Move the content into visible text or delete the comment | HTML comments are invisible when rendered but read by the agent | low | low | re-run audit | `findings_count` |
| `security-hidden-unicode` | Remove zero-width, bidirectional-control and Unicode tag characters | Invisible characters can smuggle instructions past review | low | low | re-run audit | `findings_count` |
| `security-instruction-override` | Define the role without 'you are now' or 'ignore previous instructions' wording | Prompt-injection style wording tries to replace the agent's instructions | low | low | re-run audit | `findings_count` |
| `security-undocumented-capability` | Mention in the description what the scripts do (network, deletions) | Script capability is missing from the description | low | low | re-run audit | `findings_count` |
| `security-undocumented-post` | Document the endpoint and what is sent, or remove the request | Data is posted to a host that no document of the skill mentions | low | medium | re-run audit | `findings_count` |
| `security-dangerous-command` | Replace with a narrow, reviewed command | Destructive command in instructions or scripts | medium | medium | re-run audit | `findings_count` |
| `security-dynamic-exec` | Avoid eval/exec of constructed strings | Dynamic code execution | medium | medium | re-run audit | `findings_count` |
| `security-excessive-permissions` | Grant only the tools needed | Broad tool permissions | low | medium | re-run audit | `findings_count` |
| `security-network-access` | Document and restrict network targets | Unrestricted network calls | medium | medium | re-run audit | `findings_count` |
| `security-no-approval` | Require user confirmation before side effects | Actions run without approval | low | low | re-run audit | `findings_count` |
| `security-no-sandbox` | Run risky steps in a sandbox or dry-run first | No isolation for executed code | medium | medium | re-run audit | `findings_count` |
| `security-prompt-injection-exposure` | Treat fetched content as data and say so in the instructions | External content flows into the prompt | low | low | re-run audit | `findings_count` |
| `security-remote-exec` | Pin and verify downloaded scripts; avoid `curl | sh` | Remote code executed unverified | medium | medium | re-run audit | `findings_count` |
| `security-secret` | Rotate the credential, remove it from the file and history | Secret committed in a skill/agent file | low | low | re-run audit | `findings_count` |
| `security-supply-chain` | Pin versions and verify checksums | Unpinned dependencies | low | low | re-run audit | `findings_count` |
| `security-unsafe-file-ops` | Constrain paths to the project and confirm deletes | Unbounded file writes/deletes | medium | medium | re-run audit | `findings_count` |
| `skill-body-large` | Move rarely needed sections to references/ and link them | Body is large; context cost is paid on every activation | medium | medium | ablate | `tokens_after_activation` |
| `skill-too-long` | Move detail to references/ loaded on demand; keep SKILL.md under 500 lines | Everything is inlined in the body, paid on every activation | medium | medium | ablate | `tokens_after_activation` |
| `structure-allowed-tools-format` | Use the documented `allowed-tools` format | Tool list is not parseable | low | low | re-run audit | `findings_count` |
| `structure-circular-reference` | Break the cycle: one file should not link back | References point at each other | medium | low | re-run audit | `findings_count` |
| `structure-missing-file` | Create the referenced file or remove the reference | Reference to a file that does not exist | low | low | re-run audit | `findings_count` |
| `structure-name-as-heading` | Use a descriptive title or drop the heading | First heading repeats `name` verbatim | low | low | re-run audit | `findings_count` |
| `structure-placeholder-content` | Fill in or delete the placeholder | Scaffold leftovers (TODO: implement, lorem ipsum, empty file) | low | low | re-run audit | `findings_count` |
| `structure-xml-tags-in-metadata` | Remove XML-like tags from `name` and `description` | The best-practices guide does not allow XML tags there | low | low | re-run audit | `findings_count` |
| `structure-script-syntax` | Fix the syntax error in the script | Script was edited without running it | low | low | re-run audit | `tool_failure_rate` |
| `structure-unexpected-entry` | Move stray files into scripts/, references/ or assets/ or delete them | Unrecognised entries in the skill folder | low | low | re-run audit | `findings_count` |
| `structure-unused-resource` | Link the file from SKILL.md or delete it | File shipped but never referenced | low | low | re-run audit | `on_demand_tokens` |
| `subagent-logs-missing` | Include subagent logs in the trace (do not exclude them) | Totals are a lower bound | low | low | compare trace before/after | `total_tokens` |
| `tool-duplicate-file-read` | Tell the agent to read each file once and keep notes, or inline the needed excerpt | Same file re-read in a session | low | low | compare trace before/after | `duplicate_file_reads` |
| `tool-failure-rate` | Fix the failing tool usage (arguments, permissions, paths) or document the correct call | Instructions lead to invalid tool calls | medium | low | compare trace before/after | `tool_failure_rate` |
| `tool-retry-loop` | Add a stop condition and an alternative after two failures | Agent retries the same failing step | medium | low | compare trace before/after | `retry_count` |
| `trigger-false` | Narrow the description; add 'not for ...' | Skill triggers on unrelated tasks | low | medium | bench paired | `trigger_precision` |
| `trigger-missed` | Rewrite the description to name when to use the skill | Skill not triggered: description does not match how users phrase the task | low | medium | bench paired | `trigger_recall` |
| `trigger-wrong-skill` | Make the competing skills' descriptions distinct: name when to use / not use each | Another skill was selected: descriptions compete | medium | medium | bench paired | `selection_accuracy` |

For proposals from `skivaro improve`, `skivaro verify improvements.json --yes` runs this verify step automatically (paired original vs edited temp copy, blinded grading, non-inferiority decision); see [improve](improve.md#verify).
