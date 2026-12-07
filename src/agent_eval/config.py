"""`.skivaro.json`: suppression of accepted findings, CI threshold and baseline filtering.

{"ignore": [{"id": "rule-id or prefix*", "path": "glob", "reason": "why"}], "fail_on": "high", "objective": {...}}
"""

from __future__ import annotations

import fnmatch
import json
from pathlib import Path

SEVERITIES = ["info", "low", "medium", "high", "critical"]
DEFAULT_NAME = ".skivaro.json"
_KEYS = {"ignore", "fail_on", "objective"}


class ConfigError(ValueError):
    pass


def load(path: str | None = None, cwd: Path | None = None) -> dict:
    """Read the config (explicit path, else ./.skivaro.json when present, else empty) and validate it."""
    p = Path(path).expanduser() if path else (cwd or Path.cwd()) / DEFAULT_NAME
    if not path and not p.is_file():
        return {"ignore": [], "fail_on": None, "objective": None}
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ConfigError(f"cannot read {p}: {e}") from e
    if not isinstance(raw, dict) or set(raw) - _KEYS:
        raise ConfigError(f"{p}: expected an object with keys {sorted(_KEYS)}")
    ignore = raw.get("ignore") or []
    if not isinstance(ignore, list):
        raise ConfigError(f"{p}: `ignore` must be a list")
    for r in ignore:
        if not isinstance(r, dict) or not isinstance(r.get("id"), str) or set(r) - {"id", "path", "reason"}:
            raise ConfigError(f"{p}: each ignore rule needs `id` (optional `path`, `reason`)")
    if raw.get("fail_on") is not None and raw["fail_on"] not in SEVERITIES:
        raise ConfigError(f"{p}: fail_on must be one of {SEVERITIES}")
    if raw.get("objective") is not None and not isinstance(raw["objective"], dict):
        raise ConfigError(f"{p}: objective must be an object")
    return {"ignore": ignore, "fail_on": raw.get("fail_on"), "objective": raw.get("objective")}


def _paths(f: dict) -> list[str]:
    return [str(e).partition(":")[0] for e in (f.get("evidence") or [])] or [""]


def _matches(rule: dict, f: dict) -> bool:
    if not fnmatch.fnmatchcase(f.get("id", ""), rule["id"]):
        return False
    glob = rule.get("path")
    return not glob or any(fnmatch.fnmatch(p, glob) or fnmatch.fnmatch(p, "*/" + glob) for p in _paths(f))


def _key(f: dict) -> tuple:
    return (f.get("id"), (f.get("evidence") or [""])[0])


def baseline_keys(bundle: dict) -> set:
    from agent_eval.report.dashboard import normalize

    b = normalize(bundle)
    return {_key(f) for part in ("audit", "trace", "bench") for f in ((b.get(part) or {}).get("findings") or [])}


def apply(parts: list[dict], cfg: dict, baseline: set | None = None) -> dict:
    """Filter `findings` of every part in place. Returns {"suppressed": [{id, reason, count}], "baseline_hidden": n}.

    Suppressed findings are dropped from all counts; with a baseline only findings absent from it stay (marked new)."""
    rules = cfg.get("ignore") or []
    counts: dict[tuple, int] = {}
    hidden = 0
    for part in parts:
        kept = []
        for f in (part or {}).get("findings") or []:
            rule = next((r for r in rules if _matches(r, f)), None)
            if rule:
                k = (rule["id"], rule.get("reason") or "no reason given")
                counts[k] = counts.get(k, 0) + 1
            elif baseline is not None and _key(f) in baseline:
                hidden += 1
            else:
                kept.append({**f, "new": True} if baseline is not None else f)
        if part is not None and "findings" in part:
            part["findings"] = kept
    return {"suppressed": [{"id": i, "reason": r, "count": n} for (i, r), n in counts.items()], "baseline_hidden": hidden}
