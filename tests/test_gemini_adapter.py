"""Gemini CLI adapter. Shapes follow google-gemini/gemini-cli chatRecordingTypes.ts (ConversationRecord,
MessageRecord, ToolCallRecord, TokensSummary) and local legacy session-*.json files."""
import json

import pytest

from agent_eval import cache
from agent_eval.trace.adapters import builtin_adapters
from agent_eval.trace.adapters import sniff_adapter
from agent_eval.trace.adapters.gemini import GeminiAdapter


@pytest.fixture(autouse=True)
def _cache_in_tmp(tmp_path):
    cache.configure(True, tmp_path / "parse-cache")
    yield
    cache.configure(True, None)


META = {"sessionId": "S1", "projectHash": "abc", "startTime": "2026-05-05T01:00:00.000Z",
        "lastUpdated": "2026-05-05T01:05:00.000Z"}
MSGS = [
    {"id": "u1", "timestamp": "2026-05-05T01:00:01.000Z", "type": "user", "content": [{"text": "fix the bug"}]},
    {"id": "g1", "timestamp": "2026-05-05T01:00:05.000Z", "type": "gemini", "content": "", "model": "gemini-2.5-pro",
     "thoughts": [], "tokens": {"input": 10292, "output": 36, "cached": 3877, "thoughts": 789, "tool": 0, "total": 11117},
     "toolCalls": [
         {"id": "t1", "name": "activate_skill", "args": {"name": "demo-skill"}, "status": "success",
          "timestamp": "2026-05-05T01:00:06.000Z", "result": []},
         {"id": "t2", "name": "run_shell_command", "args": {"command": "ls -la token=sk-abcdefghijklmnop1234"},
          "status": "error", "timestamp": "2026-05-05T01:00:07.000Z"},
         {"id": "t3", "name": "read_file", "args": {"file_path": "/x/skills/demo-skill/references/guide.md"},
          "status": "cancelled", "timestamp": "2026-05-05T01:00:08.000Z"}]},
    {"id": "g2", "timestamp": "2026-05-05T01:00:09.000Z", "type": "gemini", "content": "done"},  # no tokens
    {"id": "e1", "timestamp": "2026-05-05T01:00:10.000Z", "type": "error", "content": "quota"},
]


def check(s):
    assert (s.id, s.runtime) == ("S1", "gemini")
    assert len(s.model_calls) == 1  # g2 has no tokens: no invented usage
    m = s.model_calls[0]
    assert (m.input, m.cache_read, m.output, m.reasoning) == (10292 - 3877, 3877, 36, 789)
    assert (m.model, m.provider, m.cost_usd, m.duration_ms, m.ttft_ms) == ("gemini-2.5-pro", "google", None, None, None)
    assert [t.name for t in s.tool_calls] == ["activate_skill", "run_shell_command", "read_file"]
    assert [t.is_error for t in s.tool_calls] == [False, True, None]  # cancelled is not an error
    assert all(t.duration_ms is None for t in s.tool_calls)
    assert "sk-abcdefghijklmnop1234" not in s.tool_calls[1].command and s.tool_calls[1].command.startswith("ls -la")
    assert [(r.skill, r.via, r.outcome) for r in s.skill_reads[:1]] == [("demo-skill", "skill_tool", "ok")]
    assert s.reference_reads == ["demo-skill/references/guide.md"]
    assert s.compactions is None and s.cwd is None and not s.is_subagent
    assert s.start is not None and s.end > s.start


def test_legacy_json(tmp_path):
    p = tmp_path / "session-2026-05-05T01-00-abcd1234.json"
    p.write_text(json.dumps({**META, "messages": MSGS}, indent=2))
    check(GeminiAdapter().parse(p))
    assert GeminiAdapter().first_user_prompt(p) == "fix the bug"
    assert sniff_adapter(p, builtin_adapters()).name == "gemini"


def test_jsonl_replay_patch_rewind_set(tmp_path):
    p = tmp_path / "session-2026-05-05T01-00-abcd1234.jsonl"
    stale = {"id": "g1", "timestamp": "2026-05-05T01:00:04.000Z", "type": "gemini", "content": "draft"}
    lines = [META, MSGS[0], stale, MSGS[1], MSGS[2],
             {"$patch": {"id": "g1", "toolCalls": [{"id": "t1", "result": [{"text": "ok"}]}]}},
             MSGS[3], {"id": "x1", "type": "gemini", "timestamp": "2026-05-05T01:00:11.000Z", "content": "oops",
                       "tokens": {"input": 1, "output": 1, "cached": 0, "total": 2}},
             {"$rewindTo": "x1"}, {"$set": {"kind": "subagent", "summary": "s"}}]
    p.write_text("\n".join(json.dumps(x) for x in lines) + "\nnot json\n")
    s = GeminiAdapter().parse(p)
    assert len(s.model_calls) == 1 and s.bad_lines == 1  # g1 replaced (not doubled), x1 rewound away
    assert s.is_subagent and all(t.is_subagent for t in s.tool_calls)
    assert sniff_adapter(p, builtin_adapters()).name == "gemini"  # not mistaken for Claude (also has sessionId)


def test_tool_use_tokens_are_noted_not_hidden(tmp_path):
    p = tmp_path / "session-x.json"
    msg = {"id": "g", "type": "gemini", "timestamp": "2026-05-05T01:00:05.000Z", "content": "",
           "tokens": {"input": 10, "output": 2, "cached": 0, "tool": 7, "total": 19}}
    p.write_text(json.dumps({**META, "messages": [msg]}))
    s = GeminiAdapter().parse(p)
    assert s.model_calls[0].input == 10 and any("toolUsePromptTokenCount" in n for n in s.notes)


def test_discover_only_session_files(tmp_path):
    chats = tmp_path / "tmp" / "hash" / "chats"
    chats.mkdir(parents=True)
    (chats / "session-a.json").write_text("{}")
    (chats / "session-a.jsonl").write_text("{}")  # supersedes same-stem .json
    (chats / "session-b.json").write_text("{}")
    (chats / "notes.json").write_text("{}")
    (tmp_path / "tmp" / "hash" / "logs.json").write_text("[]")
    (tmp_path / "tmp" / "bin").mkdir()
    (tmp_path / "tmp" / "bin" / "config.json").write_text("{}")
    names = sorted(p.name for p in GeminiAdapter().discover([tmp_path / "tmp"]))
    assert names == ["session-a.jsonl", "session-b.json"]


def test_unreadable_file_is_counted_not_fatal(tmp_path):
    p = tmp_path / "session-bad.json"
    p.write_text("{truncated")
    s = GeminiAdapter().parse(p)
    assert s.bad_lines == 1 and s.model_calls == [] and s.notes


def test_capabilities_are_truthful():
    c = GeminiAdapter.capabilities
    assert c["token_usage"] and c["tool_errors"] and c["skill_reads"]
    assert not any(c[k] for k in ("cost_reported", "duration", "ttft", "tool_duration", "compaction", "subagents"))


def test_gemini_tool_names_are_categorised_and_shell_stays_dynamic():
    from agent_eval.trace.adapters.base import classify_skill_ref
    from agent_eval.schema import tool_category
    assert [tool_category(n) for n in ("run_shell_command", "replace", "write_file", "read_file", "read_many_files",
                                       "list_directory", "search_file_content", "glob", "web_fetch")] == \
        ["exec", "edit", "edit", "read", "read", "search", "search", "search", "web"]
    # a shell call is an activation only when the command is a pure read, authoring only when it writes
    sk = "/s/skills/demo/SKILL.md"
    assert classify_skill_ref("run_shell_command", {"command": f"cat {sk}"}) == ("activation", "bash_read")
    assert classify_skill_ref("run_shell_command", {"command": f"echo x > {sk}"}) == ("authoring", "bash_write")
    assert classify_skill_ref("run_shell_command", {"command": f"python {sk}"})[0] == "mention"
    assert classify_skill_ref("read_many_files", {"paths": [sk]})[0] == "activation"
    assert classify_skill_ref("replace", {"file_path": sk})[0] == "authoring"
