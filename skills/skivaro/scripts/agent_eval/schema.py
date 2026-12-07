"""Runtime-independent data model. The core reads only these types.

Conventions:
- ``None`` means "not available from this runtime's log" and renders as N/A. It is never 0.
- Token fields are normalised: ``input`` is *uncached* input, ``cache_read`` / ``cache_write``
  are reported separately, ``reasoning`` is informational (assumed to be a subset of ``output``).
- ``source_ref`` is ``<path>:<line>`` so every number and finding can be traced to the raw log.
- No prompt/response text is stored, only metadata. ``ToolCall.command`` / ``target`` are kept in memory
  for deterministic checks (re-reads, test runs) and are never rendered into reports.
"""

from __future__ import annotations

from dataclasses import dataclass, field

SCHEMA_VERSION = "2.0"

# The 14 evaluation groups of the Universal Evaluation Standard: (key, layer, title).
CATEGORIES: list[tuple[str, str, str]] = [
    ("structure", "static", "Structure & Specification"),
    ("instruction_quality", "static", "Instruction Quality"),
    ("context_efficiency", "static", "Context Efficiency"),
    ("architecture", "static", "Architecture & Responsibilities"),
    ("portability", "static", "Portability & Compatibility"),
    ("security", "static", "Security & Safety"),
    ("task_effectiveness", "runtime", "Task Effectiveness"),
    ("instruction_adherence", "runtime", "Instruction Adherence"),
    ("tool_efficiency", "runtime", "Tool Efficiency"),
    ("token_cost", "runtime", "Token, Cost & Performance"),
    ("reliability", "runtime", "Reliability & Error Recovery"),
    ("trigger", "experimental", "Skill Trigger & Selection"),
    ("skill_impact", "experimental", "Skill Impact & Regression"),
    ("cross_model", "experimental", "Cross-model Robustness"),
]
CATEGORY_KEYS = [c[0] for c in CATEGORIES]

# Data status of a metric (PLAN section V). Never invent a value: use unavailable / not_tested.
METRIC_STATUSES = ("measured", "calculated", "estimated", "inferred", "unavailable", "not_applicable", "not_tested")

# Default category of findings whose producer did not set one (matched by exact id, then by prefix).
_CATEGORY_BY_ID = {
    "broken-link": "structure", "broken-symlink": "structure", "reference-chain": "structure",
    "duplicate-skill-name": "structure", "non-spec-keys": "portability", "hardcoded-path": "portability",
    "duplicate-paragraph": "context_efficiency", "skill-too-long": "context_efficiency",
    "skill-body-large": "context_efficiency", "agent-prompt-large": "context_efficiency",
    "description-overlap": "trigger", "description-short": "trigger", "description-no-trigger": "trigger",
    "agent-tools-unspecified": "security",
    "repeated-tool-call": "tool_efficiency", "tool-failure-rate": "tool_efficiency",
    "failed-model-calls": "reliability", "cache-not-reused": "token_cost", "parser-notes": "reliability",
    "subagent-logs-missing": "token_cost",
}
_CATEGORY_BY_PREFIX = [
    ("frontmatter-", "structure"), ("name-", "structure"), ("description-", "structure"),
    ("compatibility-", "structure"), ("metadata-", "structure"), ("no-frontmatter", "structure"),
    ("agent-", "architecture"), ("security-", "security"), ("portability-", "portability"),
    ("context-", "context_efficiency"), ("instruction-", "instruction_quality"), ("arch-", "architecture"),
    ("structure-", "structure"), ("tool-", "tool_efficiency"), ("cost-", "token_cost"),
    ("reliability-", "reliability"), ("adherence-", "instruction_adherence"), ("task-", "task_effectiveness"),
    ("trigger-", "trigger"), ("impact-", "skill_impact"), ("cross-model-", "cross_model"),
]


def categorize(finding_id: str) -> str:
    if finding_id in _CATEGORY_BY_ID:
        return _CATEGORY_BY_ID[finding_id]
    for prefix, cat in _CATEGORY_BY_PREFIX:
        if finding_id.startswith(prefix):
            return cat
    return "structure"


# Tool-name -> category, shared by every runtime (names compared lower-case).
TOOL_CATEGORIES = {
    "read": {"read", "view", "cat", "encoded_read", "notebookread", "read_file", "open",
             "read_many_files"},
    "search": {"grep", "glob", "find", "search", "ls", "list", "ast_grep", "codebase_search", "list_dir",
               "file_search", "lsp", "list_directory", "search_file_content"},
    "edit": {"edit", "write", "multiedit", "notebookedit", "apply_patch", "encoded_edit", "ast_edit",
             "write_file", "str_replace", "create", "replace"},
    "exec": {"bash", "shell", "exec", "exec_command", "local_shell", "run", "eval", "terminal", "shell_command", "run_shell_command"},
    "subagent": {"task", "agent", "spawn", "delegate"},
    "web": {"webfetch", "websearch", "web_search", "fetch", "browser", "web_fetch"},
}


def tool_category(name: str) -> str:
    n = (name or "").lower()
    for cat, names in TOOL_CATEGORIES.items():
        if n in names:
            return cat
    return "other"


@dataclass
class ModelCall:
    session_id: str
    source_ref: str
    model: str | None = None
    provider: str | None = None
    ts: float | None = None  # epoch seconds
    input: int | None = None
    output: int | None = None
    cache_read: int | None = None
    cache_write: int | None = None
    reasoning: int | None = None
    cost_usd: float | None = None  # as written in the log; an estimate from list prices, not a bill
    duration_ms: float | None = None
    ttft_ms: float | None = None
    kind: str = "main"  # "main" = part of the conversation, "side" = title/judge/etc.
    is_error: bool | None = None
    is_subagent: bool = False


@dataclass
class ToolCall:
    session_id: str
    source_ref: str
    name: str
    call_id: str | None = None
    ts: float | None = None
    args_hash: str | None = None
    is_error: bool | None = None  # None = result not observed / runtime does not say
    is_subagent: bool = False
    duration_ms: float | None = None  # result timestamp - call timestamp, when both are logged
    target: str | None = None  # file path argument (read/edit/search tools); in memory only, never reported
    command: str | None = None  # shell command (exec tools), first 300 chars; in memory only, never reported


@dataclass
class SkillRead:
    session_id: str
    source_ref: str
    skill: str
    # "skill_tool": runtime's dedicated skill tool. "file_read" / "skill_uri" / "bash_read": a read-type tool or a
    # pure-read shell command loaded the SKILL.md. "file_edit" / "bash_write": it was changed. "mention": other tools.
    via: str = "file_read"
    is_subagent: bool = False
    # What the tool call did with the skill file: "activation" (read-type tool, the skill was loaded),
    # "authoring" (edit/write/mkdir/... on it) or "mention" (task/grep/glob/... that only names it).
    intent: str = "activation"
    call_id: str | None = None  # id of the tool call that made the read (links it to the tool result)
    # Result of that call: "ok" (result not an error), "failed" (result isError), "unknown" (no result logged, or the
    # runtime does not flag errors). Failed reads are not activations.
    outcome: str = "unknown"


@dataclass
class Session:
    id: str
    runtime: str
    path: str
    cwd: str | None = None
    runtime_version: str | None = None
    start: float | None = None
    end: float | None = None
    is_subagent: bool = False
    parent_id: str | None = None
    model_calls: list[ModelCall] = field(default_factory=list)
    tool_calls: list[ToolCall] = field(default_factory=list)
    skill_reads: list[SkillRead] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)  # parser warnings (kept, never silent)
    bad_lines: int = 0
    compactions: int | None = None  # None = runtime log does not record compaction
    reference_reads: list[str] = field(default_factory=list)  # "<skill>/<relative path>" of non-SKILL.md skill files read
    # Subagent sessions only: the agent name taken from the spawning call or the runtime's own metadata; "unknown"
    # when it cannot be derived (never guessed). ``agent_source`` says where the name came from.
    agent_name: str | None = None
    agent_source: str | None = None


@dataclass
class Finding:
    id: str  # rule id, e.g. "security-secret"
    title: str
    status: str  # confidence: "confirmed" = directly observed fact; "suspected" = heuristic, needs review
    severity: str  # "info" | "low" | "medium" | "high" | "critical"
    detail: str
    evidence: list[str] = field(default_factory=list)  # source_ref / file paths (path or path:line)
    recommendation: str | None = None
    category: str = ""  # one of CATEGORY_KEYS; filled from the id when empty
    target: str | None = None  # skill / agent / session / variant the finding is about
    impact: str | None = None  # potential impact
    root_cause: str | None = None  # root-cause hypothesis
    expected_benefit: str | None = None
    evidence_type: str = "file"  # "file" | "trace" | "benchmark"
    verification_method: str | None = None  # e.g. "re-run audit", "controlled_benchmark"
    verification_status: str = "not_tested"  # "not_tested" | "verified" | "failed" | "not_applicable"
    effort: str | None = None  # "low" | "medium" | "high": work needed to fix (filled from the playbook if unset)
    regression_risk: str | None = None  # "low" | "medium" | "high": chance the fix breaks something
    estimated_impact: str | None = None  # quantified when known, e.g. "~1,200 tokens/session"

    def __post_init__(self):
        if not self.category:
            self.category = categorize(self.id)


@dataclass
class Metric:
    """One measured / computed value with its data status (PLAN section V)."""
    metric: str  # snake_case id, e.g. "input_tokens"
    value: float | int | str | None
    unit: str  # "tokens" | "count" | "%" | "usd" | "ms" | "s" | "bytes" | "lines" | "ratio" | "text"
    status: str  # one of METRIC_STATUSES
    group: str  # one of CATEGORY_KEYS
    label: str | None = None  # human-readable name for tables
    source: str | None = None  # where it came from (file, "trace", "benchmark", "pricing table <date>")
    sample_size: int | None = None
    coverage: str | None = None  # "x/y" items that had data
    runtime: str | None = None
    provider: str | None = None
    model: str | None = None
    target: str | None = None  # skill / agent / variant
