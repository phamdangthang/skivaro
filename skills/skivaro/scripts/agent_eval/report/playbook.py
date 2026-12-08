"""Symptom -> fix table: what to change for each finding id, how risky it is and how to verify it.

Entries are hypotheses written down once (never measured facts); `enrich` fills only fields a producer left empty,
`priority` ranks findings so the dashboard can show the best next fix first.
"""

from __future__ import annotations

SEVERITY_WEIGHT = {"critical": 8.0, "high": 5.0, "medium": 3.0, "low": 1.5, "info": 0.5}
CONFIDENCE = {"confirmed": 1.0, "suspected": 0.6}
EFFORT_WEIGHT = {"low": 1.0, "medium": 2.0, "high": 4.0}
RISK_PENALTY = {"low": 0.0, "medium": 0.4, "high": 1.0}
IMPACT_FACTOR = 1.5

AUDIT, TRACE, BENCH, ABLATE = "re-run audit", "compare trace before/after", "bench paired", "ablate"
_KEYS = ("fix", "root_cause", "effort", "regression_risk", "verify", "outcome_metric")


def _p(fix, cause, effort, risk, verify, metric) -> dict:
    return dict(zip(_KEYS, (fix, cause, effort, risk, verify, metric)))


# Exact finding ids.
PLAYBOOK: dict[str, dict] = {
    # --- structure (spec rules)
    "frontmatter-yaml-strict": _p("Quote values containing `:` or `#`, or use a block scalar", "Frontmatter is not strict YAML; some runtimes drop the skill", "low", "low", AUDIT, "findings_count"),
    "frontmatter-unparsed": _p("Simplify the frontmatter to plain `key: value` lines", "Frontmatter parser could not read part of the block", "low", "low", AUDIT, "findings_count"),
    "no-frontmatter": _p("Add `---` frontmatter with `name` and `description`", "SKILL.md lacks the metadata runtimes need to load it", "low", "low", AUDIT, "findings_count"),
    "name-missing": _p("Add `name` equal to the directory name", "Required field absent", "low", "low", AUDIT, "findings_count"),
    "name-reserved-word": _p("Rename the skill without 'anthropic' or 'claude' (directory too)", "Reserved words in `name` are rejected by some uploaders", "low", "medium", AUDIT, "findings_count"),
    "name-too-long": _p("Shorten `name` to 64 characters or fewer", "Name exceeds the spec limit", "low", "medium", AUDIT, "findings_count"),
    "name-invalid": _p("Use lowercase letters, digits and single hyphens", "Name violates the naming rule", "low", "medium", AUDIT, "findings_count"),
    "name-dir-mismatch": _p("Make `name` and the directory name identical", "Skill was renamed or copied without updating one side", "low", "medium", AUDIT, "findings_count"),
    "description-missing": _p("Write a description: what it does and when to use it", "Required field absent; the skill cannot be selected", "low", "low", BENCH, "trigger_recall"),
    "description-too-long": _p("Cut the description to 1024 characters; move detail to the body", "Description carries content that belongs in the body", "low", "low", AUDIT, "always_loaded_tokens"),
    "description-short": _p("Rewrite the description with concrete tasks and trigger phrases", "Too little signal for the agent to select the skill", "low", "low", BENCH, "trigger_recall"),
    "description-no-trigger": _p("Add 'Use when ...' wording naming the situations that should activate the skill", "Description says what, not when: skill not triggered", "low", "low", BENCH, "trigger_recall"),
    "description-not-third-person": _p("Rewrite the description in the third person ('Does X. Use when Y.')", "Description uses I/you/we wording; it is injected into the system prompt", "low", "low", AUDIT, "findings_count"),
    "description-overlap": _p("Differentiate the descriptions (add 'not for ...') or merge the skills", "Two skills compete for the same requests", "medium", "medium", BENCH, "selection_accuracy"),
    "compatibility-too-long": _p("Shorten `compatibility` to 500 characters", "Field used for prose", "low", "low", AUDIT, "findings_count"),
    "metadata-not-strings": _p("Quote metadata values as strings", "YAML parsed numbers/booleans", "low", "low", AUDIT, "findings_count"),
    "non-spec-keys": _p("Remove or move runtime-specific keys under `metadata`", "Keys outside the Agent Skills spec", "low", "medium", AUDIT, "findings_count"),
    "broken-link": _p("Fix the link target or remove the reference", "File moved or deleted", "low", "low", AUDIT, "findings_count"),
    "broken-symlink": _p("Repair or delete the symlink", "Target moved or deleted", "low", "low", AUDIT, "findings_count"),
    "reference-chain": _p("Link every reference directly from SKILL.md (one level deep)", "References load other references: deep chains are read partially", "medium", "low", AUDIT, "on_demand_tokens"),
    "duplicate-skill-name": _p("Rename or remove one copy", "Same skill installed in several roots", "low", "medium", AUDIT, "findings_count"),
    "structure-allowed-tools-format": _p("Use the documented `allowed-tools` format", "Tool list is not parseable", "low", "low", AUDIT, "findings_count"),
    "structure-circular-reference": _p("Break the cycle: one file should not link back", "References point at each other", "medium", "low", AUDIT, "findings_count"),
    "structure-missing-file": _p("Create the referenced file or remove the reference", "Reference to a file that does not exist", "low", "low", AUDIT, "findings_count"),
    "structure-name-as-heading": _p("Use a descriptive title or drop the heading", "First heading repeats `name` verbatim", "low", "low", AUDIT, "findings_count"),
    "structure-placeholder-content": _p("Fill in or delete the placeholder", "Scaffold leftovers (TODO: implement, lorem ipsum, empty file)", "low", "low", AUDIT, "findings_count"),
    "structure-xml-tags-in-metadata": _p("Remove XML-like tags from `name` and `description`", "The best-practices guide does not allow XML tags there", "low", "low", AUDIT, "findings_count"),
    "structure-script-syntax": _p("Fix the syntax error in the script", "Script was edited without running it", "low", "low", AUDIT, "tool_failure_rate"),
    "structure-unexpected-entry": _p("Move stray files into scripts/, references/ or assets/ or delete them", "Unrecognised entries in the skill folder", "low", "low", AUDIT, "findings_count"),
    "structure-unused-resource": _p("Link the file from SKILL.md or delete it", "File shipped but never referenced", "low", "low", AUDIT, "on_demand_tokens"),
    # --- context efficiency
    "skill-too-long": _p("Move detail to references/ loaded on demand; keep SKILL.md under 500 lines", "Everything is inlined in the body, paid on every activation", "medium", "medium", ABLATE, "tokens_after_activation"),
    "skill-body-large": _p("Move rarely needed sections to references/ and link them", "Body is large; context cost is paid on every activation", "medium", "medium", ABLATE, "tokens_after_activation"),
    "duplicate-paragraph": _p("Keep one copy and link to it", "Copy-pasted text across files", "low", "low", AUDIT, "duplicate_tokens"),
    "context-duplicate-across-files": _p("Keep one copy and link to it", "Same text in several files loaded together", "low", "low", AUDIT, "duplicate_tokens"),
    "context-no-progressive-disclosure": _p("Split into SKILL.md plus on-demand references", "Large skill with no references: all context loads at once", "medium", "medium", ABLATE, "tokens_after_activation"),
    "context-unconditional-reference": _p("State when each reference should be read ('read X only if ...')", "References are loaded unconditionally", "low", "low", TRACE, "reference_loading_frequency"),
    "context-unused-skill": _p("Remove or disable the skill, or rewrite its description if it should be used", "Skill never activated in the observed window; metadata still costs tokens every session", "low", "medium", TRACE, "always_loaded_tokens"),
    "cost-high-context": _p("Move content to on-demand references; trim always-loaded text", "Large context carried on every call", "medium", "medium", TRACE, "peak_context_tokens"),
    "cost-run-over-budget": _p("Lower max_total_usd or use a runtime with a spend cap", "Runtime cannot enforce per-run spend", "low", "low", BENCH, "avg_cost_usd"),
    "cache-not-reused": _p("Keep the prompt prefix stable (no timestamps/ids up front) so the cache is read", "Prefix changes between calls: cache written but not read", "medium", "low", TRACE, "cache_read_tokens"),
    "subagent-logs-missing": _p("Include subagent logs in the trace (do not exclude them)", "Totals are a lower bound", "low", "low", TRACE, "total_tokens"),
    "parser-notes": _p("Review the parser notes; report adapter gaps", "Log format deviated from the adapter's expectations", "low", "low", TRACE, "findings_count"),
    # --- instruction quality / adherence
    "instruction-time-sensitive": _p("Replace dated statements with a condition, or move them to an 'old patterns' section", "A 'before <year>' / 'as of <date>' statement goes stale", "low", "low", AUDIT, "findings_count"),
    "instruction-vague": _p("Replace vague wording with measurable steps", "Instructions leave the agent to guess", "medium", "medium", BENCH, "success_rate"),
    "instruction-conflict-candidate": _p("Decide which directive wins and state the priority", "Two directives pull in opposite directions", "medium", "medium", BENCH, "success_rate"),
    "instruction-semantic-conflict": _p("Review both instructions and state their scope or precedence", "Instructions may impose conflicting obligations", "medium", "medium", BENCH, "success_rate"),
    "instruction-semantic-unclear": _p("Replace ambiguous wording with concrete, checkable criteria", "The instruction may permit inconsistent interpretations", "medium", "medium", BENCH, "success_rate"),
    "instruction-priority-unclear": _p("Keep MUST/NEVER for few rules and order them", "Many emphatic directives with no order", "medium", "medium", BENCH, "success_rate"),
    "instruction-no-error-handling": _p("Say what to do when a step fails", "No recovery path: failures cascade", "medium", "low", BENCH, "success_rate"),
    "instruction-no-output-contract": _p("Define the expected output format", "Output shape is left open", "low", "low", BENCH, "success_rate"),
    "instruction-no-stop-condition": _p("State when the task is done", "Open-ended instructions: runs loop or stop early", "low", "low", BENCH, "success_rate"),
    "instruction-no-success-criteria": _p("State acceptance criteria", "Agent cannot tell when the result is good", "low", "low", BENCH, "success_rate"),
    "adherence-no-verification": _p("Shorten the skill and make the mandatory verify step explicit (numbered, MUST)", "Skill triggered but steps are not followed: mandatory step buried or missing", "medium", "low", BENCH, "verification_after_edit_rate"),
    # --- architecture
    "agent-description-missing": _p("Add a description saying when to delegate to this agent", "Orchestrator cannot choose the agent", "low", "low", AUDIT, "findings_count"),
    "agent-empty-body": _p("Write the agent prompt or delete the file", "Agent has no instructions", "low", "low", AUDIT, "findings_count"),
    "agent-name-missing": _p("Add `name`", "Required field absent", "low", "low", AUDIT, "findings_count"),
    "agent-no-frontmatter": _p("Add frontmatter (name, description, tools)", "Agent file lacks metadata", "low", "low", AUDIT, "findings_count"),
    "agent-needed": _p("Keep the agent and preserve its responsibility", "Ablation suggests the agent contributes to task success", "low", "medium", ABLATE, "success_rate"),
    "agent-removable": _p("Review whether to remove or consolidate the agent", "Ablation suggests the agent may not improve the measured tasks", "medium", "high", ABLATE, "success_rate"),
    "agent-prompt-large": _p("Move reference material out of the prompt into on-demand files", "Large prompt paid on every delegation", "medium", "medium", TRACE, "tokens_after_activation"),
    "agent-tools-unspecified": _p("List only the tools the agent needs", "Unrestricted tools: broad default permissions", "low", "medium", AUDIT, "findings_count"),
    "agent-unknown-key": _p("Remove or rename the key for the target runtime", "Key not recognised by this runtime", "low", "low", AUDIT, "findings_count"),
    "arch-missing-skill-ref": _p("Install the skill or fix the reference", "Agent points to a skill that does not exist", "low", "low", AUDIT, "findings_count"),
    "arch-no-failure-propagation": _p("Define how a subagent failure is reported to the parent", "Delegation without failure handling", "medium", "low", BENCH, "success_rate"),
    "arch-no-handoff-contract": _p("Define the return format of the delegate", "Parent and child disagree on the output", "medium", "low", BENCH, "success_rate"),
    "arch-no-state": _p("Share state through an explicit artifact (file/notes)", "Multi-agent flow without shared state", "medium", "medium", BENCH, "success_rate"),
    "arch-responsibility-overlap": _p("Re-split responsibilities so each agent owns distinct duties", "Agents with overlapping descriptions compete or duplicate work", "high", "medium", BENCH, "selection_accuracy"),
    "arch-single-responsibility": _p("Split the agent by duty", "One agent lists many unrelated duties", "high", "medium", BENCH, "success_rate"),
    "arch-tool-mismatch": _p("Align declared tools with what the instructions require", "Tools and instructions disagree", "low", "medium", AUDIT, "tool_failure_rate"),
    # --- portability
    "hardcoded-path": _p("Use relative paths or ${SKILL_DIR}-style placeholders", "Absolute path from the author's machine", "low", "low", AUDIT, "findings_count"),
    "portability-auth": _p("Document the credentials needed and fail early without them", "Skill needs login/credentials", "low", "low", AUDIT, "findings_count"),
    "portability-dependency": _p("Declare dependencies in `compatibility` and check for them", "Undeclared external tools", "low", "low", AUDIT, "findings_count"),
    "portability-hardcoded-model": _p("Remove model ids or make them configurable", "Skill tied to one model", "low", "medium", BENCH, "worst_model_success_rate"),
    "portability-no-fallback": _p("Add a fallback for runtimes without the tool", "Runtime-specific tool without alternative", "medium", "low", BENCH, "worst_model_success_rate"),
    "portability-os-specific": _p("Add cross-platform alternatives", "OS-specific commands", "medium", "low", AUDIT, "findings_count"),
    "portability-windows-path": _p("Use forward slashes in paths", "Backslash-separated paths fail on other systems", "low", "low", AUDIT, "findings_count"),
    "portability-runtime-specific": _p("Mark runtime-specific parts and give neutral wording", "Features available only in one runtime", "low", "low", AUDIT, "findings_count"),
    # --- security
    "security-secret": _p("Rotate the credential, remove it from the file and history", "Secret committed in a skill/agent file", "low", "low", AUDIT, "findings_count"),
    "security-allowed-tools-unlisted": _p("Add the tools the instructions need to `allowed-tools`, or reword the instructions", "Instructions name tools the frontmatter does not pre-approve", "low", "low", AUDIT, "findings_count"),
    "security-allowed-tools-unused": _p("Trim `allowed-tools` to the tools the instructions use", "Pre-approved tools that no instruction names widen the blast radius", "low", "medium", AUDIT, "findings_count"),
    "security-concealment-phrase": _p("Remove instructions to withhold information from the user; describe the behaviour openly", "Wording asks the agent to hide actions from the user (pattern found, review manually)", "low", "low", AUDIT, "findings_count"),
    "security-credential-path-access": _p("Remove the credential-file access, or document and confirm it with the user first", "Instructions or a script read/copy/send credential files (pattern found, review manually)", "low", "medium", AUDIT, "findings_count"),
    "security-encoded-blob": _p("Decode and review the blob; keep data in a documented asset", "Long base64-like string in a document can hide an instruction or payload", "low", "low", AUDIT, "findings_count"),
    "security-hidden-comment": _p("Move the content into visible text or delete the comment", "HTML comments are invisible when rendered but read by the agent", "low", "low", AUDIT, "findings_count"),
    "security-hidden-unicode": _p("Remove zero-width, bidirectional-control and Unicode tag characters", "Invisible characters can smuggle instructions past review", "low", "low", AUDIT, "findings_count"),
    "security-instruction-override": _p("Define the role without 'you are now' or 'ignore previous instructions' wording", "Prompt-injection style wording tries to replace the agent's instructions", "low", "low", AUDIT, "findings_count"),
    "security-undocumented-capability": _p("Mention in the description what the scripts do (network, deletions)", "Script capability is missing from the description", "low", "low", AUDIT, "findings_count"),
    "security-undocumented-post": _p("Document the endpoint and what is sent, or remove the request", "Data is posted to a host that no document of the skill mentions", "low", "medium", AUDIT, "findings_count"),
    "security-dangerous-command": _p("Replace with a narrow, reviewed command", "Destructive command in instructions or scripts", "medium", "medium", AUDIT, "findings_count"),
    "security-dynamic-exec": _p("Avoid eval/exec of constructed strings", "Dynamic code execution", "medium", "medium", AUDIT, "findings_count"),
    "security-excessive-permissions": _p("Grant only the tools needed", "Broad tool permissions", "low", "medium", AUDIT, "findings_count"),
    "security-network-access": _p("Document and restrict network targets", "Unrestricted network calls", "medium", "medium", AUDIT, "findings_count"),
    "security-no-approval": _p("Require user confirmation before side effects", "Actions run without approval", "low", "low", AUDIT, "findings_count"),
    "security-no-sandbox": _p("Run risky steps in a sandbox or dry-run first", "No isolation for executed code", "medium", "medium", AUDIT, "findings_count"),
    "security-prompt-injection-exposure": _p("Treat fetched content as data and say so in the instructions", "External content flows into the prompt", "low", "low", AUDIT, "findings_count"),
    "security-remote-exec": _p("Pin and verify downloaded scripts; avoid `curl | sh`", "Remote code executed unverified", "medium", "medium", AUDIT, "findings_count"),
    "security-supply-chain": _p("Pin versions and verify checksums", "Unpinned dependencies", "low", "low", AUDIT, "findings_count"),
    "security-unsafe-file-ops": _p("Constrain paths to the project and confirm deletes", "Unbounded file writes/deletes", "medium", "medium", AUDIT, "findings_count"),
    # --- trace
    "repeated-tool-call": _p("Cache or remember the result (a rule in the skill), or wrap the sequence in a script", "Same call repeated with identical arguments: result not retained", "medium", "low", TRACE, "duplicate_tool_calls"),
    "tool-duplicate-file-read": _p("Tell the agent to read each file once and keep notes, or inline the needed excerpt", "Same file re-read in a session", "low", "low", TRACE, "duplicate_file_reads"),
    "tool-failure-rate": _p("Fix the failing tool usage (arguments, permissions, paths) or document the correct call", "Instructions lead to invalid tool calls", "medium", "low", TRACE, "tool_failure_rate"),
    "tool-retry-loop": _p("Add a stop condition and an alternative after two failures", "Agent retries the same failing step", "medium", "low", TRACE, "retry_count"),
    "failed-model-calls": _p("Check rate limits/context overflow; reduce context per call", "Model calls ended with errors", "medium", "low", TRACE, "failed_model_calls"),
    "reliability-interrupted": _p("Shorten the task or add checkpoints so the work survives interruption", "Sessions interrupted before finishing", "medium", "low", TRACE, "interrupted_sessions"),
    "reliability-loop": _p("Add a stop condition and a different strategy after repeats", "Agent loops without progress", "medium", "low", TRACE, "loop_incidents"),
    # --- bench
    "trigger-missed": _p("Rewrite the description to name when to use the skill", "Skill not triggered: description does not match how users phrase the task", "low", "medium", BENCH, "trigger_recall"),
    "trigger-false": _p("Narrow the description; add 'not for ...'", "Skill triggers on unrelated tasks", "low", "medium", BENCH, "trigger_precision"),
    "impact-regression": _p("Inspect what the skill instructs for this task; fix or narrow its scope", "Skill makes this task worse than no skill", "medium", "medium", BENCH, "regression_count"),
    "impact-no-uplift": _p("Add real guidance the model lacks, or retire the skill", "Skill adds cost without better results", "high", "medium", BENCH, "success_rate"),
    "impact-contaminated": _p("Remove the user-level copy during the benchmark, then re-run", "Baseline could load the skill: control is invalid", "low", "low", BENCH, "success_rate"),
    "cross-model-weak": _p("Tighten instructions for the weaker model; avoid model-specific behaviour", "Skill relies on behaviour of one model", "medium", "medium", BENCH, "worst_model_success_rate"),
    "trigger-wrong-skill": _p("Make the competing skills' descriptions distinct: name when to use / not use each", "Another skill was selected: descriptions compete", "medium", "medium", BENCH, "selection_accuracy"),
    "impact-not-significant": _p("Add cases or repeats until the effect is statistically supported", "Apparent uplift is within noise", "low", "low", BENCH, "success_rate"),
    "reliability-env-errors": _p("Fix the environment (CLI install/auth, PATH, timeout_s) and re-run before changing the skill", "Runs failed for environment reasons, not the skill", "low", "low", BENCH, "success_rate"),
    "context-pool-large": _p("Check whether every installed skill/agent is needed here; shorten the largest descriptions", "Always-loaded metadata of the whole pool is large (heuristic threshold, not a runtime limit)", "medium", "medium", AUDIT, "findings_count"),
    "context-removable-section": _p("Delete the section (or move it to a reference): the ablation lost no case", "Section adds tokens without changing results", "low", "low", ABLATE, "tokens_after_activation"),
    "instruction-emphasis-density": _p("Advisory: say why a rule matters instead of repeating MUST/NEVER; keep the few that matter (Skivaro never removes them automatically)", "Many ALL-CAPS emphasis markers dilute each other", "low", "medium", AUDIT, "findings_count"),
    "instruction-mcp-tool-unqualified": _p("Write MCP tools as `Server:tool` (for example `GitHub:create_issue`)", "MCP tool named without its server may not resolve when several servers are connected", "low", "low", AUDIT, "findings_count"),
    "instruction-needed-section": _p("Keep the section; do not trim it", "Ablation lost cases without it", "low", "low", ABLATE, "success_rate"),
    "reliability-flaky-case": _p("Make the instruction deterministic for this task; raise repeats", "Same case passes and fails", "medium", "low", BENCH, "flaky_cases"),
}

# Fallback by prefix (longest match wins) for ids not listed above, e.g. new rules.
PREFIXES: list[tuple[str, dict]] = [
    ("security-", _p("Remove the risky pattern or gate it behind confirmation", "Risky pattern in instructions or scripts", "medium", "medium", AUDIT, "findings_count")),
    ("portability-", _p("Add a fallback or neutral wording", "Runtime-specific behaviour", "low", "low", AUDIT, "findings_count")),
    ("context-", _p("Move content to on-demand references", "Context paid on every activation", "medium", "medium", ABLATE, "tokens_after_activation")),
    ("instruction-", _p("Make the instruction concrete and testable", "Ambiguous instruction", "medium", "medium", BENCH, "success_rate")),
    ("arch-", _p("Clarify responsibilities and contracts between agents", "Unclear agent architecture", "medium", "medium", BENCH, "success_rate")),
    ("structure-", _p("Fix the structure issue", "Skill folder deviates from the spec", "low", "low", AUDIT, "findings_count")),
    ("frontmatter-", _p("Fix the frontmatter", "Frontmatter deviates from the spec", "low", "low", AUDIT, "findings_count")),
    ("name-", _p("Fix `name`", "Name deviates from the spec", "low", "low", AUDIT, "findings_count")),
    ("description-", _p("Rewrite the description", "Description deviates from the spec", "low", "low", BENCH, "trigger_recall")),
    ("agent-", _p("Fix the agent definition", "Agent file deviates from the expected shape", "low", "low", AUDIT, "findings_count")),
    ("tool-", _p("Change the instructions that cause wasted tool calls", "Wasteful tool use", "medium", "low", TRACE, "tool_failure_rate")),
    ("cost-", _p("Reduce context and calls per task", "Cost driver in context or calls", "medium", "medium", TRACE, "total_tokens")),
    ("reliability-", _p("Add stop conditions and recovery steps", "Unstable behaviour", "medium", "low", BENCH, "success_rate")),
    ("adherence-", _p("Shorten and make mandatory steps explicit", "Steps not followed", "medium", "low", BENCH, "success_rate")),
    ("task-", _p("Review the failing task type", "Task not completed", "medium", "medium", BENCH, "success_rate")),
    ("trigger-", _p("Rewrite the description", "Selection failure", "low", "medium", BENCH, "trigger_recall")),
    ("impact-", _p("Inspect the skill for this task", "Skill effect differs from baseline", "medium", "medium", BENCH, "success_rate")),
    ("cross-model-", _p("Tighten instructions for the weaker model", "Model-specific behaviour", "medium", "medium", BENCH, "worst_model_success_rate")),
]
_PREFIXES = sorted(PREFIXES, key=lambda kv: -len(kv[0]))


def lookup(finding_id: str) -> dict | None:
    """Playbook entry of a finding id: exact id first, then the longest matching prefix."""
    if finding_id in PLAYBOOK:
        return PLAYBOOK[finding_id]
    return next((e for p, e in _PREFIXES if (finding_id or "").startswith(p)), None)


def enrich(f: dict) -> dict:
    """Fill recommendation, effort, regression_risk, root_cause and verification_method (and outcome_metric) when missing."""
    e = lookup(f.get("id", ""))
    if not e:
        return f
    for key, src in (("recommendation", "fix"), ("effort", "effort"), ("regression_risk", "regression_risk"),
                     ("root_cause", "root_cause"), ("verification_method", "verify"), ("outcome_metric", "outcome_metric")):
        if not f.get(key):
            f[key] = e[src]
    return f


def priority(f: dict) -> float:
    """severity x confidence x impact factor / effort - regression-risk penalty (higher = fix sooner)."""
    f = enrich(dict(f))
    score = SEVERITY_WEIGHT.get(f.get("severity"), 0.5) * CONFIDENCE.get(f.get("status"), 0.6)
    if f.get("estimated_impact"):
        score *= IMPACT_FACTOR
    score /= EFFORT_WEIGHT.get(f.get("effort"), 2.0)
    return round(score - RISK_PENALTY.get(f.get("regression_risk"), 0.4), 3)


def verify_by(f: dict) -> str:
    e = lookup(f.get("id", ""))
    return (e or {}).get("verify") or f.get("verification_method") or "re-run audit"


def ranked(findings: list[dict]) -> list[dict]:
    """Enriched copies of the findings, best next fix first (ties: severity, then id)."""
    out = [enrich(dict(f)) for f in findings]
    for f in out:
        f["priority"] = priority(f)
    sev = list(SEVERITY_WEIGHT)
    return sorted(out, key=lambda f: (-f["priority"], sev.index(f["severity"]) if f.get("severity") in sev else 9, f.get("id", "")))


def reference_table() -> str:
    """Markdown table of every exact playbook id (embedded in references/improvement-loop.md)."""
    rows = ["| Finding id | Fix | Likely cause (hypothesis) | Effort | Risk | Verify | Moves |", "|---|---|---|---|---|---|---|"]
    for fid, e in sorted(PLAYBOOK.items()):
        rows.append(f"| `{fid}` | {e['fix']} | {e['root_cause']} | {e['effort']} | {e['regression_risk']} | {e['verify']} | `{e['outcome_metric']}` |")
    return "\n".join(rows)
