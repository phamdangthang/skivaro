"""Import an explicitly supplied local promptfoo results file (``promptfoo eval -o results.json``); offline only.

Accepts the file written by promptfoo (``{"results": {"results": [...]}}``) or a bare ``{"results": [...]}``.
The output is a ``skivaro.promptfoo-import`` table, not telemetry events: promptfoo rows are graded
prompt x provider cells with no spans, so they do not fit ``skivaro.telemetry``, and they carry no arms or
repeats, so they are not a bench result either.

Lossy mapping (deliberate):
  * ``success`` is copied only when the row states a boolean ``success`` (or, absent that, a boolean
    ``gradingResult.pass``). It is never recomputed from components, scores or errors; otherwise it is ``null``.
    Per-assertion ``pass`` / ``score`` are copied the same way. A row with ``error`` is reported with
    ``has_error=true`` and is never counted as a pass or a fail.
  * Prompt text, responses, variables, grader reasons and error messages are not copied (they may be private).
    Rows keep the prompt ``label`` and a SHA-256 of ``prompt.raw`` so repeats can be grouped, plus
    ``response_present``.
  * Provider is ``provider.id`` (or the provider string); ``label`` is kept separately. Missing latency, token
    and cost values stay ``null`` and are never replaced by 0; summary totals state their row coverage.
  * The summary pass rate (with a Wilson interval) uses only rows with an explicit ``success`` and says so; it
    is descriptive of this export on model-written or hand-written promptfoo tests, not a Skivaro verification.
  * ``source_ref`` is ``<file>#<JSON pointer>`` of the row. Unknown row fields are ignored.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path

from agent_eval import stats

SCHEMA_ID = "skivaro.promptfoo-import"
SCHEMA_VERSION = "1.0"
_TOKEN_FIELDS = ("total", "prompt", "completion", "cached", "reasoning")


def _reject_constant(value):
    raise ValueError("non-finite JSON number")


def _number(obj: dict, key: str, where: str, *, integer: bool = False) -> float | int | None:
    v = obj.get(key)
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0:
        raise ValueError(f"{where}: {key} must be a non-negative number")
    if integer and int(v) != v:
        raise ValueError(f"{where}: {key} must be an integer")
    return int(v) if integer else v


def _bool(obj: dict, key: str, where: str) -> bool | None:
    v = obj.get(key)
    if v is not None and not isinstance(v, bool):
        raise ValueError(f"{where}: {key} must be a boolean")
    return v


def _obj(obj: dict, key: str, where: str) -> dict:
    v = obj.get(key)
    if v is None:
        return {}
    if not isinstance(v, dict):
        raise ValueError(f"{where}: {key} must be an object")
    return v


def _text(obj: dict, key: str, where: str) -> str | None:
    v = obj.get(key)
    if v is None:
        return None
    if not isinstance(v, str):
        raise ValueError(f"{where}: {key} must be a string")
    return v


def _tokens(*candidates: tuple[dict, str]) -> dict:
    """First candidate object that is a mapping wins; absent fields stay null."""
    for usage, where in candidates:
        if usage:
            return {k: _number(usage, k, where, integer=True) for k in _TOKEN_FIELDS}
    return {k: None for k in _TOKEN_FIELDS}


def _assertions(grading: dict, where: str) -> list[dict]:
    comps = grading.get("componentResults")
    if comps is None:
        return []
    if not isinstance(comps, list):
        raise ValueError(f"{where}/gradingResult: componentResults must be an array")
    out = []
    for i, comp in enumerate(comps):
        loc = f"{where}/gradingResult/componentResults/{i}"
        if not isinstance(comp, dict):
            raise ValueError(f"{loc}: component result must be an object")
        assertion = _obj(comp, "assertion", loc)
        out.append({"type": _text(assertion, "type", loc + "/assertion"), "pass": _bool(comp, "pass", loc),
                    "score": _number(comp, "score", loc), "source_ref": loc})
    return out


def _row(row, where: str) -> dict:
    if not isinstance(row, dict):
        raise ValueError(f"{where}: result row must be an object")
    provider = row.get("provider")
    if isinstance(provider, str):
        pid, plabel = provider, None
    elif isinstance(provider, dict):
        pid, plabel = _text(provider, "id", where + "/provider"), _text(provider, "label", where + "/provider")
    elif provider is None:
        pid = plabel = None
    else:
        raise ValueError(f"{where}: provider must be a string or object")
    prompt = row.get("prompt")
    if isinstance(prompt, str):
        raw, label = prompt, None
    elif isinstance(prompt, dict):
        raw, label = _text(prompt, "raw", where + "/prompt"), _text(prompt, "label", where + "/prompt")
    elif prompt is None:
        raw = label = None
    else:
        raise ValueError(f"{where}: prompt must be a string or object")
    grading = _obj(row, "gradingResult", where)
    success = _bool(row, "success", where)
    if success is None:
        success = _bool(grading, "pass", where + "/gradingResult")
    response = row.get("response")
    if response is not None and not isinstance(response, (dict, str)):
        raise ValueError(f"{where}: response must be an object or string")
    resp = response if isinstance(response, dict) else {}
    latency = _number(row, "latencyMs", where)
    if latency is None:
        latency = _number(resp, "latencyMs", where + "/response")
    cost = _number(row, "cost", where)
    if cost is None:
        cost = _number(resp, "cost", where + "/response")
    return {
        "source_ref": where,
        "test_idx": _number(row, "testIdx", where, integer=True),
        "prompt_idx": _number(row, "promptIdx", where, integer=True),
        "description": _text(_obj(row, "testCase", where), "description", where + "/testCase"),
        "prompt_label": label, "prompt_sha256": hashlib.sha256(raw.encode()).hexdigest() if raw is not None else None,
        "provider": pid, "provider_label": plabel,
        "success": success, "score": _number(row, "score", where), "failure_reason": _number(row, "failureReason", where, integer=True),
        "has_error": row.get("error") not in (None, ""), "response_present": response not in (None, "", {}),
        "latency_ms": latency, "cost_usd": cost,
        "tokens": _tokens((_obj(row, "tokenUsage", where), where + "/tokenUsage"),
                          (_obj(resp, "tokenUsage", where + "/response"), where + "/response/tokenUsage")),
        "assertions": _assertions(grading, where),
    }


def normalize(data, source: str = "<memory>") -> dict:
    """Validate promptfoo results data and return the import table; ValueError on malformed input."""
    if not isinstance(data, dict) or "results" not in data:
        raise ValueError(f"{source}: expected a promptfoo results object with a results key")
    inner, prefix = data["results"], "/results"
    if isinstance(inner, dict):
        inner, prefix = inner.get("results"), "/results/results"
    if not isinstance(inner, list):
        raise ValueError(f"{source}: results.results must be an array")
    rows = [_row(r, f"{source}#{prefix}/{i}") for i, r in enumerate(inner)]
    return {"schema": SCHEMA_ID, "schema_version": SCHEMA_VERSION, "generated_by": "skivaro promptfoo-import",
            "rows": rows, "summary": summarize(rows)}


def _total(rows: list[dict], get) -> dict:
    vals = [v for v in map(get, rows) if v is not None]
    return {"value": sum(vals) if vals else None, "coverage": f"{len(vals)}/{len(rows)}"}


def summarize(rows: list[dict]) -> dict:
    """Counts over explicit values only; unknown stays unknown."""
    graded = [r for r in rows if r["success"] is not None and not r["has_error"]]
    passed = sum(r["success"] for r in graded)
    ci = stats.wilson(passed, len(graded)) if graded else None
    return {
        "rows": len(rows), "passed": passed, "failed": len(graded) - passed,
        "ungraded": len(rows) - len(graded), "errored": sum(r["has_error"] for r in rows),
        "pass_rate": {"value": passed / len(graded) if graded else None, "n": len(graded),
                      "wilson95": list(ci) if ci else None,
                      "note": "Rows with an explicit success flag and no error only; descriptive, not a Skivaro verification."},
        "latency_ms": _total(rows, lambda r: r["latency_ms"]), "cost_usd": _total(rows, lambda r: r["cost_usd"]),
        "tokens": {k: _total(rows, lambda r, k=k: r["tokens"][k]) for k in _TOKEN_FIELDS},
    }


def cmd_import(args) -> int:
    try:
        data = json.loads(Path(args.path).read_text(encoding="utf-8"), parse_constant=_reject_constant)
        text = json.dumps(normalize(data, args.path), indent=2, allow_nan=False) + "\n"
        if args.output:
            Path(args.output).write_text(text, encoding="utf-8")
        else:
            sys.stdout.write(text)
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"error: cannot import local promptfoo results: {exc}", file=sys.stderr)
        return 2
    return 0


def register(subparsers) -> argparse.ArgumentParser:
    """Register the local-file-only promptfoo import command with a parent CLI."""
    parser = subparsers.add_parser("promptfoo-import", help="import a local promptfoo results JSON (offline)")
    parser.add_argument("path", metavar="FILE", help="explicit local `promptfoo eval -o` JSON; no network")
    parser.add_argument("-o", "--output", help="write the normalized table to a local file (default: stdout)")
    parser.set_defaults(fn=cmd_import)
    return parser
