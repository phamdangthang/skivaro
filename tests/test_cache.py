import gzip
import json
import stat
import os
from pathlib import Path

import pytest

from agent_eval import cache
from agent_eval.trace.adapters import builtin_adapters

FX = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def cache_root(tmp_path):
    cache.configure(True, tmp_path / "c")
    yield tmp_path / "c"
    cache.configure(True, None)


def entries(root):
    return sorted(root.glob("*.json.gz")) if root.exists() else []


def test_second_parse_comes_from_cache_and_equals_fresh(cache_root, monkeypatch):
    ad = builtin_adapters()["omp"]
    first = ad.parse(FX / "omp_main.jsonl")
    assert len(entries(cache_root)) == 1
    monkeypatch.setattr(type(ad), "_parse", lambda self, p: pytest.fail("re-parsed despite a valid cache entry"))
    assert ad.parse(FX / "omp_main.jsonl") == first


def test_changed_file_or_adapter_version_invalidates(cache_root, tmp_path, monkeypatch):
    p = tmp_path / "rollout.jsonl"
    p.write_text((FX / "codex_main.jsonl").read_text())
    ad = builtin_adapters()["codex"]
    n = len(ad.parse(p).model_calls)
    with open(p, "a") as fh:
        fh.write(open(FX / "codex_main.jsonl").readlines()[5])  # a new token_count line
    st = os.stat(p)
    assert len(ad.parse(p).model_calls) >= n  # size changed: re-parsed, entry overwritten
    calls = []
    monkeypatch.setattr(type(ad), "version", ad.version + 1)
    monkeypatch.setattr(type(ad), "_parse", lambda self, q, orig=type(ad)._parse: calls.append(1) or orig(self, q))
    ad.parse(p)
    assert calls == [1] and st.st_size == os.stat(p).st_size


def test_corrupt_entry_is_ignored_and_overwritten(cache_root):
    ad = builtin_adapters()["omp"]
    ad.parse(FX / "omp_main.jsonl")
    (entry,) = entries(cache_root)
    entry.write_bytes(b"not gzip at all")
    s = ad.parse(FX / "omp_main.jsonl")
    assert len(s.model_calls) == 3
    with gzip.open(entry, "rt") as fh:
        assert fh.read().startswith("{")


def test_disabled_cache_writes_nothing(cache_root):
    cache.configure(False, cache_root)
    builtin_adapters()["omp"].parse(FX / "omp_main.jsonl")
    assert entries(cache_root) == []


def test_generic_adapter_is_never_cached(cache_root, tmp_path):
    from agent_eval.trace.adapters import GenericAdapter

    p = tmp_path / "g.jsonl"
    p.write_text('{"k": "z"}\n')
    GenericAdapter({"runtime": "x", "rules": [{"when": {"k": "z"}, "emit": "compaction"}]}).parse(p)
    assert entries(cache_root) == []


def test_claude_cache_hit_keeps_cross_file_dedupe(cache_root):
    """Cold and warm runs over the same two files (the second replays the first) give the same totals."""
    def totals(ad, files):
        ss = [ad.parse(f) for f in files]
        return [(len(s.model_calls), len(s.tool_calls)) for s in ss]

    files = [FX / "claude_main.jsonl", FX / "claude_main.jsonl"]
    cold = totals(builtin_adapters()["claude"], files)
    warm = totals(builtin_adapters()["claude"], files)
    assert cold == warm == [(2, 2), (0, 0)]
    # the file alone is cached; a fresh adapter that already saw its ids must not reuse the entry
    ad = builtin_adapters()["claude"]
    ad.parse(files[0])
    assert len(ad.parse(files[0]).model_calls) == 0


def test_cache_holds_no_secret_commands_and_is_private(cache_root, tmp_path):
    secret = "sk-ant-api03-" + "A1b2C3d4E5" * 4
    p = tmp_path / "rollout.jsonl"
    p.write_text(json.dumps({"timestamp": "2026-01-01T00:00:00Z", "type": "response_item", "payload": {
        "type": "function_call", "name": "shell", "call_id": "a",
        "arguments": json.dumps({"command": f"curl -H 'x-api-key: {secret}' https://x && pytest -q"})}}) + "\n")
    ad = builtin_adapters()["codex"]
    cmd = ad.parse(p).tool_calls[0].command
    assert secret not in cmd and "pytest -q" in cmd
    (entry,) = entries(cache_root)
    assert secret.encode() not in gzip.open(entry).read()
    assert stat.S_IMODE(entry.stat().st_mode) == 0o600 and stat.S_IMODE(cache_root.stat().st_mode) == 0o700
    assert ad.parse(p).tool_calls[0].command == cmd
