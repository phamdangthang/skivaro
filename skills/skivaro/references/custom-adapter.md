# Custom runtime adapter (declarative)

For a runtime that writes JSONL logs, describe the mapping in a JSON file. The spec is data only; nothing in it is executed.

```json
{
  "runtime": "my-agent",
  "roots": ["~/.my-agent/logs"],
  "glob": "*.jsonl",
  "session": {"id": "sessionId", "cwd": "cwd", "version": "version", "ts": "timestamp"},
  "rules": [
    {"when": {"type": "assistant"}, "emit": "model_call",
     "map": {"model": "message.model", "input": "message.usage.input", "output": "message.usage.output"}},
    {"when": {"type": "tool_use"}, "emit": "tool_call",
     "map": {"name": "name", "call_id": "id", "args": "input"}},
    {"when": {"type": "tool_result"}, "emit": "tool_result",
     "map": {"call_id": "id", "is_error": "is_error"}}
  ]
}
```

- `map` values are dotted paths (`a.b.0.c`) into each JSON line. `when` is an exact match on dotted paths.
- `model_call` fields: model, provider, input, output, cache_read, cache_write, reasoning, cost_usd, duration_ms, ttft_ms. Input must be *uncached* input tokens; map cached tokens to `cache_read`.
- `tool_call` fields: name, call_id, args, `duration_ms`, `target` (file path argument, used for duplicate-read detection) and `command` (shell command, first 300 chars; held in memory only, never printed). Mapping `target`/`command` enables duplicate-read and retry detection; unmapped = N/A.
- `"dedupe": "<dotted path>"` on a rule counts each distinct key once (use for streamed responses written as several lines, for example `message.id`).
- Unmapped fields are reported as N/A.
- Run: `skivaro trace --adapter my-agent.json` (or add `--path <file-or-dir>`).
- Verify against a few real sessions by hand before trusting totals: check that a streamed response is not counted twice.
