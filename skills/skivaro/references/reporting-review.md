# Reporting and review workflows

## Scope and plan

Audit scopes are **Agent** (one agent file), **Skill** (one skill folder), **System** (all skills, agents and relations through default roots), and **Comparative** (`compare` or benchmark baseline/current/candidate variants). The default evaluation uses `audit`, `trace`, `semantic`, an independent judge and `report` under the consent rules in [SKILL.md](../SKILL.md); explicit quick audit is local only. Test triggering with approved `bench` cases; verify changes with `audit`, `compare`, paired `bench` and a separate holdout. Semantic findings are suspected file-backed observations, not proof of runtime impact. Scoring is optional, not a substitute for evidence.

## Semantic review

1. Run `audit --deep` and save its output outside the project; read the whole output, never pipe it through `head` or `tail`. The semantic review queue orders the work; it does not limit scope.
2. Make one checklist item per discovered skill or agent before reading. Mark each `read` (open SKILL.md; for bodies over ~2000 tokens also read the sections tied to findings) or `static-only` with a reason. Model and subagent reviews must remain within the requested evaluation and data limits in [SKILL.md](../SKILL.md); quick/offline/no-model requests exclude them.
3. Apply the full instruction quality and architecture checklists in [review-methodology.md](review-methodology.md), including trigger quality, dead weight, hard-coded project paths in global skills and description overlap.
4. Attach `path:line` or trace `source_ref` to every claim; mark `confirmed` only when directly observed. Propose the smallest fix and its verification (`audit`, `compare`, or `bench` for behaviour).
5. Check coverage before reporting. Never say “no problems” for an unread skill: say “no static findings; not reviewed”.

Format each finding as **title** (`id`, status/severity, group) · location `path:line` · cause · impact · fix · verification status (confirmed / suspected / benchmarked). Behaviour results cite event IDs and remain suspected, not verified.

## Graph interpretation

Use exactly the requested paths, or omit paths for audit's default discovery. Present Mermaid in chat or provide the local HTML file. Distinguish static `declared` and `referenced` links from `observed` links, available only with `--trace`: these mean the skill file was read by that subagent N times in M sessions, not that it was followed. Explain unresolved or ambiguous names and include unconnected nodes. Without `--trace`, do not infer runtime use. Failed reads are excluded from activations and edges (`failed_refs`); reads without a logged result count but are `inferred` / outcome unknown.

## Interactive report and Apply

`skivaro report [paths] --format html [-o file] [--open] [--lang auto|en|vi] [--improvements improvements.json] [--serve [--port N] [--url-file F]]` writes one self-contained HTML file (default system temp directory, path printed; no network or CDN) opening on an Optimize list (proposals, LLM-review findings, then static/heuristic findings; each opens a drawer with evidence, diff and Apply/Undo when served); Usage, Map and Benchmark tabs appear only when the report has that data. Choose `vi` for a Vietnamese user message and `en` otherwise; `auto` uses `SKIVARO_LANG`, `LC_ALL`/`LANG`, then `en`. `skivaro trace --format html` produces the same page for a trace alone.

`--serve` runs a temporary server on 127.0.0.1 for Apply, Backup and Undo; a static file disables them. Run it in the background without waiting and without `--open` (add `--open` only when the user passed it): it prints `skivaro: report ready at http://127.0.0.1:<port>/ (idle shutdown after 30 min; Ctrl-C or the Stop button ends it)` and, with `--url-file F`, writes the URL to F (removed on exit). Use a fresh temp directory per invocation (`mktemp -d`); the command deletes a stale F at start and on SIGTERM/SIGHUP/Ctrl-C, but still verify the URL answers HTTP 200 (`curl -fsS URL`) before presenting it. Read the URL from F or that line and end the reply with a clickable `[Open report](URL)` link, saying it is served locally, stops after 30 minutes idle, and that Apply/Backup/Undo work only through this link. If the server cannot start, fall back to the static HTML path and say Apply is disabled. The user reviews the proposal and clicks Apply; the agent must not apply it. Apply backs up first; use the report's Backup/Undo controls for review and restore. After generating the interactive report, summarise in at most eight lines in the user's language (the link counts as one) using the printed `report:`, `skills:`, `findings:` and `proposals:` lines, and disclose missing semantic or judge steps. Static analysis and trace counts do not prove a skill or agent “is active” or “works”; judge support is not proof of behavioral improvement, and token figures are estimates unless labelled measured.

`skivaro install-commands [--runtime claude|omp|codex|all] [--project] [--yes] [--force]` copies the `/skivaro` command from `assets/commands/` after asking; it never overwrites without `--force`.

## Reading and sharing results

- `N/A` means the source does not provide the data; never replace it with an estimate. `(data in x/y)` means partial coverage; say so. Metric statuses are `measured`, `calculated`, `estimated`, `inferred`, `unavailable`, `not_applicable`, `not_tested`; dashboard group statuses are `measured`, `static`, `partial`, `not_tested`, `unavailable`.
- Cost is a list-price estimate, not a bill; static token counts are chars/4 estimates. `confirmed` means checked directly in files, spec or logs; `suspected` is heuristic and needs verification. Recommendations are not verified improvements without a benchmark or before/after trace. Never claim unmeasured savings; there is no 0–100 score.
- `context-unused-skill` is suspected when a skill is never activated in at least seven days of logs; its metadata costs tokens each session. Confirm before removal.
- For terminal output use `skivaro report --color always --format text`; `--detail full` adds long tables. `--format json` feeds CI, and `--fail-on high` exits 1.
- CI suppression: `.skivaro.json` (cwd or `--config`) can contain `{"ignore": [{"id": "rule or prefix*", "path": "glob", "reason": "..."}], "fail_on": "high"}`. Suppressed findings are counted separately with reasons. `--baseline old.json` lists and gates only findings new since that report.
- Before sharing output, add `--redact` to `report`, `audit`, `trace` or `compare` to hide home, project and other absolute directories, session IDs, usernames, email addresses and secrets. It is best effort: relative paths and names in free text remain, so tell the user to review it before sharing.
