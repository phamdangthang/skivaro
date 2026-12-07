# skivaro improve

LLM-proposed edits to your agent/skill files. Every edit comes from a model call through **your own agent CLI**
(`claude`, `omp`, `codex`); code only picks targets, gates, checks the judge's quotes and reports.

```
skivaro improve [paths] [--runtime claude|omp|codex] [--model M] [--judge-runtime R --judge-model M]
                [--max-proposals 5] [--call-cap 40] [--no-canary] [--exclude GLOB] [--yes] [-o improvements.json]
```

- No `--yes`: dry run. Prints files, bytes, estimated tokens, call count, cost bound (claude only; omp/codex: "not bounded").
- Content goes to your model provider via your CLI. Skivaro itself makes no network calls. Secrets are masked by pattern (not a guarantee); a masked region cannot be edited.
- The CLI runs with no tools, a temp cwd, an env allowlist and a 120 s timeout. Skivaro never writes the target files here; Apply is `skivaro serve`.
- Judge on the proposer's model family: every claim is capped at `suspected`. Pass `--judge-runtime/--judge-model` for another family.

## Whole-set campaign (`--all`, the default flow)

```
skivaro improve [paths] --all --plan                         # ranks EVERY audited file, prints waves + estimated calls/cost, sends nothing
skivaro improve [paths] --all --yes [--wave-size 5] [--max-waves N] [--call-cap-total 400] [--call-cap PER_WAVE]
                [--max-total-usd 10] [--abort-usd 0.45] [--min-score 1] [--no-set-level] [--state PATH] [--retry-failed] [--restart]
skivaro verify improvements.json --all [--call-cap-total 600] [--yes]
```

Default flow: **plan -> campaign waves -> verify -> report**. The user's invocation of the evaluation already authorizes the calls, within the disclosed caps; cost scales with the set (about 6 model calls per analysed file, up to 73 per verified proposal), so the plan prints the total before anything is sent. Without `--all`/`--plan`, `improve` keeps the older behaviour (top `--max-proposals` targets, `--call-cap 40`).

**Ranking** (`campaign.rank_targets`, deterministic, no model; every term appears in `--plan` next to the file):

```
score = findings + always + loaded + usage + size
findings = min(20, sum over static findings touching the file of CATEGORY x SEVERITY)
           CATEGORY: conflict 3, duplicate 2, overlap 2, vague 1, no-stop 1, oversize 1
           SEVERITY: info/low 1, medium 2, high 3, critical 4
always   = min(10, description tokens / 25)                 (skill/agent description, loaded in every session; estimate)
loaded   = min(10, file tokens / 200), halved for reference files   (loaded when the skill/agent is used; estimate)
usage    = 5 if the skill has no activation in a non-empty trace window ("unused"), else min(5, 1.5 x log2(1 + activations))
size     = min(3, lines / 150)
```

Token figures are `characters / 4` estimates. Ties sort by path. Files whose score is below `--min-score` (default 1) are listed but not sent (`no_evidence`); unreadable, CRLF, oversize and excluded files are listed with their reason (`unsupported_file`, `excluded`). Files with no finding carry a `rank-whole-set` compress hint.

**Set-level items** (`consolidate_or_remove`, skip with `--no-set-level`): a skill never activated in the trace window, or a skill/agent whose description overlaps another's (`description-overlap`, `arch-responsibility-overlap`), gets one extra target whose score is 6 (not read) + 2 per overlapping peer (max 8) + `always`. Code only assembles the evidence (counts, window sessions, overlapping names and their descriptions); the **LLM proposer** decides `keep | consolidate | remove` from it and may propose one edit of the frontmatter `description` only (for example "Deprecated: use X"). A gate rejects any other change. Nothing is deleted, ever: Apply can only edit the description, a decision without an edit is stored as an advisory (`advisories[]`, advisory only, no Apply), the claim never exceeds `needs_human_review`, and `verify` treats it like a description edit (trigger tasks). Unread in a short window is not proof the skill is unused.

**Waves**: targets run in waves of `--wave-size` proposals (default 5). Each wave prints its own line (calls, cap, estimated input tokens, Claude cost bound) before it starts; `--call-cap` is per wave (default wave size x 6, plus 9 canary calls in the first wave); `--call-cap-total` (default 400) and `--max-waves` are hard global caps. The judge canaries run once per judge identity (runtime, model, prompt) and are reused by later waves and reruns from the state file. The run stops cleanly when a cap is reached, when one call reports more than `--abort-usd`, or when the run's reported spend passes `--max-total-usd`; the remaining targets are recorded as `over_budget`. Costs are only what the CLI reports (`$` per call, Claude); calls without a reported cost are counted but not priced.

**State** (`.skivaro/campaign.json`, or `<-o stem>.campaign.json`, or `--state`): written after every target. Per target: `status` (`proposed` | `judged` | `verified` | `skipped`) and, for skipped, `reason`: `no_edit_needed` (the proposer changed nothing), `over_budget`, `unsupported_location` (verify: file outside a skill folder), `rejected` (gate or judge), `failed_call`, plus `no_evidence`, `excluded`, `unsupported_file`. A rerun repeats no paid work for a target whose file hash is unchanged and whose status is final; `over_budget` targets run again, `failed_call` ones only with `--retry-failed`; a changed file is analysed again; `--restart` sets the old state aside. A corrupt state file is moved aside (`.corrupt-<time>`), never deleted, and the campaign starts fresh with a warning. The improvements JSON gains `campaign` (coverage: files analysed of total, skipped by reason, waves, cost), `advisories` and `plan.files[]` (the full ranked list with `score_parts` and `reasons`).

**Verify --all** verifies every proposal that passed the gates, one after another, with a cost line per proposal on stderr, the same resume (already verified proposals are skipped; proposals that do not fit `--call-cap-total` are left unrecorded as `not_run` so a rerun picks them up) and `unsupported_location` for proposals whose file is not inside a skill folder (agent files, loose files): reported, not dropped. The result is also copied into the campaign state. Needs `--judge-runtime`/`--judge-model` from another model family for `judge_supported` to be reachable.

## Pipeline per target file

1. **Targets** (`build_targets`): audit findings (conflict candidates, duplicate paragraphs, description overlap, no-stop/vague wording, oversize) and trace data (unused / costliest skills). Only files the audit covers. Duplicates keep the first copy. CRLF, non-UTF-8, secret-named files and files over 40 000 chars are skipped.
2. **Propose** (`propose-v1`): one call, whole file + hints, returns anchored `old_text -> new_text` edits. Stored as whole-line hunks with line ranges.
3. **Gates** (no model): edits apply to `base_sha256` text; `name` unchanged (description only for kind `description`, and then `needs_human_review`); every MUST/NEVER/ALWAYS/DO NOT line survives verbatim or gets a judge verdict; headings kept; code/path/flag tokens kept (loss = review); no new URL, env var, path, shell line, blob (reject); compress/dedupe must save tokens; change over 30% of lines = review; no newly repeated sentence.
4. **Judge** (separate calls, never sees the rationale or savings): requirements = directive lines + extractor items whose quote is verbatim in the file; coverage x2 (wording A/B, reversed order) with a verbatim quote per verdict, checked by code; pairwise x2 order-swapped on neutral "version 1/2" labels, also listing obligations only in one version and contradictions inside one version.
5. **Decision**: any gate reject, a dropped pinned/directive requirement, a `conflicting` item, or an unresolved conflict = `rejected`. Weakened/disputed/unverified items, swap flips, failed calls, added obligations (except kind `clarify`), partial context = `needs_human_review`. All clean = `judge_supported` ("no dropped requirement found; behaviour not measured"). `verified` only comes from paired behavioural evidence: `skivaro verify`, bench or ablate.
6. **Canaries** (9 calls, before proposals): identity x2, directive deletion x3, negation flip x2, padding x2, built from your own file. Any miss = all proposals `suspected`. Not run (`--no-canary`, cap too low, no suitable file) = capped at `needs_human_review`. Printed as a sanity gate with its Wilson lower bound, not an accuracy.

Calls per proposal: propose + extract (cached per file hash) + 2 coverage + 2 pairwise = 6. `--call-cap` is hard and counts canaries; targets that do not fit are listed in `skipped_targets`.

## Output (`kind: improvements`)

`proposals[]`: `id`, `target_path`, `base_sha256`, `target{path,kind,sha256,bytes}`, `kind` (`remove_conflict|dedupe|compress|clarify|description|consolidate_or_remove`), `edits[]` (`op,start_line,end_line,old_text,old_sha256,new_text`; the source of truth for Apply, `improve_gates.apply_edits`), `patch{start_line,end_line,old,new,diff}` (for display), `result_sha256`, `token_delta` (= `static`: before/after/saved, `estimated: true`, optional `projected_tokens` from observed activations), `gates[]` (`passed: null` = pending judge), `requirements{counts, items[]}`, `judgement_id`, `status` (= `claim_level`), `status_reasons[]`, `risk`, `rationale` (proposer's claim, untrusted), `claims`, `origin`, `apply{allowed,requires_review,...}`. Also `judgements[]` (`skivaro.judgement/1`), `canary`, `calls{used,cap,log[],usd}` (`usd` only if the CLI reported it), `skipped_targets[]`, `limitations[{id,text}]`, `privacy`, `dry_run`.

Names follow the judge memo; where the task contract used another name both are present (`status`/`claim_level`, `static`/`token_delta`, `target.path`/`target_path`, `target.sha256`/`base_sha256`).


## Verify

`skivaro verify improvements.json [--skill-dir D] [--only ID] [--runtime R --model M] [--judge-runtime R --judge-model M] [--cases 12] [--repeat 2] [--call-cap 80] [--max-usd 0.20] [--max-total-usd 10] [--abort-usd 0.45] [--margin-pp 20] [--yes] [-o out.json]`

Dry run unless `--yes` (prints tasks, runs, call count and cost bound). The default flow runs it after `improve`; the user's invocation of the evaluation already authorizes these model calls and agent runs, within the disclosed caps. Proposals that are `rejected`, already verified, or outside `--skill-dir` are skipped. Per proposal:

1. **Tasks**: one call asks a model for `--cases` small realistic tasks built from the file's requirement list (the directives the edit touched first). Each task has deterministic assertions (`contains`, `not_contains`, `regex`, `json_valid`, `file_exists`, `file_contains`) and, where those cannot check it, a rubric of yes/no questions; each task lists the requirement ids it `exercises`. Unsafe or unchecked tasks are dropped and counted. Description edits get trigger tasks (should / should not activate). The tasks are saved in `verification.cases` for human review.
2. **Paired runs**: the skill folder is copied twice into a temp dir (original, and edited via the proposal's own `edits`; stale or inconsistent proposals run nothing). Both arms run the same tasks, model and settings through bench's runner, `--repeat` (>= 2, default 2) times. Repeats of one task are correlated, so they only reduce noise within that task: the **task** is the unit of analysis, never the run. Your files are only read. If a same-named user-level skill exists, both copies are renamed so neither arm can load it. Agent runs use a temp directory, not an OS sandbox; tools default to Read/Write/Edit/Glob/Grep/Skill (+Bash only if the skill ships scripts). Agent files outside a skill folder are `unsupported`.
3. **Grading**: deterministic assertions first. Rubric items go to a judge that sees both answers as X and Y, never a variant name, with the edited answer's position alternating; a case failing its assertions in both arms costs no judge call.
4. **Decision** (`verification.status`):
   - `verified`: per task and arm the pass rate over its graded repeats is computed (on the repeats graded in both arms); a task is a **loss** if the edited rate is lower, a **win** if higher, a tie otherwise (ties are not losses). Gradable tasks >= the minimum for the margin (11 at 20 pp, so the default 12 tasks leave room for one ungraded task), and the one-sided 95% Wilson upper bound on the loss rate L/n (L = lost tasks, n = gradable tasks) is within `--margin-pp`; wins never offset losses, and no task may be lost. Every touched requirement must be exercised by a task that really ran with the skill active in both arms, the original passes >= 50% of its tasks and >= 80% of planned tasks were gradable. Raises the claim to `verified`; `apply.requires_review` stays only if a deterministic gate asked for review. The user still clicks Apply.
   - `regression`: exact sign test over won/lost tasks p <= 0.05 with more losses than wins. Claim becomes `rejected`, `apply.allowed` false.
   - `inconclusive`: anything else, with `reason`/`reasons` (small sample, errors, requirement not exercised, ...). The claim is unchanged.
5. **Evidence** (`verification`): `cases`, `touched_requirements[].exercised_by`, `tasks` (`unit` = `task`, `n_tasks`, `wins`, `losses`, `ties`, `repeats`, `graded_runs`, `method`, `loss_rate`, `loss_rate_upper95`, `margin_pp`, `min_tasks`, `loss_cases`, `sign_test_p`), `arms.original|edited` (run-level counts: runs, graded, passed, rate, Wilson CI, avg tokens/latency/cost), `delta` (tokens, tokens_pct, latency_s, cost_usd, success_pp: measured, not part of the verdict), `grading`, `isolation`, `usd`, `calls`. No answer text is stored. The top-level `verify` block holds the plan, call log, outcome counts and totals.

`--call-cap` covers generation + agent runs + rubric calls and is hard (a suite that does not fit shrinks, then is skipped). `--max-total-usd` stops launching runs; a single call above `--abort-usd` aborts the whole run cleanly. Limits: tasks are model-written and few, repeats are not independent samples (so they never count as extra tasks), the judge may share the runner's model family; `verified` applies only to the model-generated tasks, not to your real workload. A default run is 1 + 3 x 12 x 2 = 73 calls at most; with fewer than the minimum number of tasks `verified` cannot be reached.
