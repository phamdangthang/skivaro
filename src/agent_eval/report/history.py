"""Run history: one compact, redacted record per `report --history`, and trend tables over the records."""

from __future__ import annotations

import json
import os
from pathlib import Path

from agent_eval.report import dashboard
from agent_eval.redact import redact_bundle

DEFAULT_METRICS = ["total_tokens", "estimated_cost_usd", "tool_failure_rate", "duplicate_file_reads", "findings_total", "findings_high"]


def path() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / "skivaro" / "history.jsonl"


def record(bundle: dict) -> dict:
    """Compact record: created, key metrics (untargeted numbers), finding counts, bench verdict, fingerprint."""
    b = dashboard.normalize(bundle)
    metrics = {}
    for m in dashboard._metrics(b):
        if m.get("target") is None and isinstance(m.get("value"), (int, float)) and not isinstance(m["value"], bool):
            metrics.setdefault(m["metric"], m["value"])
    fs = dashboard._findings(b)
    sev = {s: sum(1 for f in fs if f.get("severity") == s) for s in dashboard.SEV}
    metrics["findings_total"] = len(fs)
    metrics["findings_high"] = sev["critical"] + sev["high"]
    bench = b.get("bench") or {}
    t = dashboard._tables(bench)
    stats = t.get("stats") or {}
    mv = dashboard._main_variant(stats)
    rec = {"created": bundle.get("created") or "", "metrics": metrics, "findings": {k: v for k, v in sev.items() if v},
           "bench": {"verdict": (t.get("verdict") or {}).get("verdict"), "success_rate": (stats.get(mv) or {}).get("rate") if mv else None}
           if bench else None, "fingerprint": bench.get("fingerprint")}
    return redact_bundle(rec)


def append(bundle: dict, p: Path | None = None) -> Path:
    p = p or path()
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record(bundle), ensure_ascii=False) + "\n")
    return p


def load(p: Path | None = None) -> list[dict]:
    p = p or path()
    if not p.is_file():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def trend(records: list[dict], metrics: list[str] | None = None, last: int | None = None) -> tuple[list[str], list[list[str]]]:
    """Header and rows: value per run with the delta vs the previous run in the same column."""
    metrics = metrics or DEFAULT_METRICS
    prev: dict[str, float] = {}
    rows = []
    for r in records:
        row = [str(r.get("created") or "?")]
        for m in metrics:
            v = (r.get("metrics") or {}).get(m)
            if v is None:
                row.append("N/A")
                continue
            d = f" ({v - prev[m]:+,.4g})" if m in prev and v != prev[m] else ""
            row.append(dashboard._num(v) + d)
            prev[m] = v
        rows.append(row)
    return ["Run"] + metrics, rows[-last:] if last else rows
