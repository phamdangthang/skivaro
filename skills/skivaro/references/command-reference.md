# Command reference

Full request-to-command map. Placeholders: `<tmp>` is a temporary directory outside the user's project; `skivaro` is `python3 <skill_dir>/scripts/skivaro.py` or the installed command. Every command that can call a model is a dry run until `--yes`.

| Request | Command |
|---|---|
| Audit named path / default skills and agents | `skivaro audit <path>` / `skivaro audit --skills --agents` |
| Token or tool-call waste | `skivaro trace --since 7d --format json -o <file>`; optionally `--cwd <project>`, `--limit 50`, `--pricing prices.json` |
| Dashboard | `skivaro report [paths] --format md -o <tmp>/dashboard.md` |
| Local interactive report | `skivaro report --format html --serve --url-file <tmp>/report.url --lang <vi\|en>` in the background (no `--open` unless the user asked); give the user the URL as a clickable link, state the 30 min idle stop; `/skivaro` after `skivaro install-commands` |
| Agent–skill map | `skivaro graph [paths]`; offline HTML: `skivaro graph [paths] --format html -o <tmp>/map.html`; observed reads: add `--trace [--runtime R --since 14d --limit N]` |
| Trigger, impact or cross-model test | `skivaro bench <suite> --dry-run`, then `--yes` only with consent |
| Before/after | `skivaro compare old.json new.json` (saved `report --format json`; `--fail-on-regression` for CI) |
| Skill / agent ablation | `skivaro ablate <suite>` / `skivaro ablate-agents <suite>` (dry run first; `--yes` only with consent) |
| Test suite from sessions | `skivaro bench-gen --skill NAME -o suite.json` |
| Judge calibration | `skivaro judge-calibrate labels.jsonl --suite suite.json` |
| Trends | `skivaro report --history`, then `skivaro history --metric total_tokens` |
| Custom runtime | `skivaro trace --adapter my-runtime.json --path <logs>` |
| Model-judged instructions | `skivaro semantic <path> -o <tmp>/semantic.json` (preview; use `--yes` for the requested full evaluation after disclosure), then `skivaro report <path> --semantic-json <tmp>/semantic.json` |
| Offline telemetry | `skivaro telemetry --help` (normalized, OTLP or Langfuse JSON) |
| User-weighted score | `skivaro score <input.json>` (explicit opt-in and quality gate) |
| Review-only test leads | `skivaro case-candidates --skill NAME --skill-dir <path> -o <tmp>/leads.json` (not an approved suite) |
| Local Langfuse export | `skivaro langfuse-import <export.json> -o <tmp>/history.json` (offline, no credentials) |
| Tune a description | `skivaro tune-description <suite>` (dry run; `--yes -o <tmp>/improvements.json` only with consent; final holdout = cases with `split=holdout`; then `verify`) |
| Local OTLP / promptfoo results | `skivaro otel-import <spans.json> -o <tmp>/events.json`; `skivaro promptfoo-import <results.json> -o <tmp>/table.json` (offline, lossy, no success inferred) |
| Judge behaviour | `skivaro behavior <telemetry.json> --summaries <summaries.json> --criteria <criteria.json> -o <tmp>/behavior.json` (dry run; `--yes` only with consent); add results with `report --behavior-json <tmp>/behavior.json` |
| Improvement campaign | `skivaro improve --all --plan [paths]` (ranked list of ALL targets, waves, estimated calls/cost; nothing sent), then `skivaro improve --all --yes` (waves, resumable; never applies edits) |
| Verify proposals | `skivaro verify --all improvements.json` (preview), then `--yes` (per-proposal cost lines, resumes; files outside a skill folder are reported `unsupported_location`): paired original-vs-edited runs; part of the default flow after `improve` |
