"""Cross-check the omp adapter against `omp stats --json` (which covers the last 24h of this machine).

Usage: python scripts/crosscheck_omp.py   (needs omp installed; read-only)
"""
import json, subprocess, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from agent_eval.trace.adapters.omp import OmpAdapter

raw = subprocess.run(["omp", "stats", "--json"], capture_output=True, text=True).stdout
ov = json.loads(raw[raw.index("{"):])["overall"]
lo, hi = ov["firstTimestamp"] / 1000, ov["lastTimestamp"] / 1000
ad = OmpAdapter()
files = [f for f in ad.discover() if f.stat().st_mtime >= lo - 86400]
calls = [c for f in files for c in ad.parse(f).model_calls if c.ts and lo - 1 <= c.ts <= hi + 1]

def agg(cs):
    return dict(requests=len(cs), input=sum(c.input or 0 for c in cs), output=sum(c.output or 0 for c in cs),
                cacheRead=sum(c.cache_read or 0 for c in cs), cacheWrite=sum(c.cache_write or 0 for c in cs),
                cost=round(sum(c.cost_usd or 0 for c in cs), 4))
rows = {"stats": dict(requests=ov["totalRequests"], input=ov["totalInputTokens"], output=ov["totalOutputTokens"],
                      cacheRead=ov["totalCacheReadTokens"], cacheWrite=ov["totalCacheWriteTokens"],
                      cost=round(ov["totalCost"], 4)),
        "main+side": agg(calls), "main only": agg([c for c in calls if c.kind == "main"]),
        "main, no subagent": agg([c for c in calls if c.kind == "main" and not c.is_subagent])}
for k, v in rows.items():
    print(f"{k:20}", v)
