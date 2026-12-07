"""Precision/recall of the static audit rules on the labeled corpus in tests/corpus.

Usage: python scripts/rule_precision.py [--json] [--corpus DIR]

tests/corpus/labels.json lists, per skill directory / agent file, the finding ids the audit must emit (`expect`) and ids that
are acceptable either way (`may`); `groups` are audited together (cross-skill and cross-agent rules). An emitted id that is
neither expected nor allowed is a false positive, an expected id that is missing a false negative. Exit status 1 when a
`confirmed` rule has precision below CONFIRMED_MIN_PRECISION, any rule has precision below MIN_PRECISION or recall below
MIN_RECALL. `broken-symlink` needs scan roots and is not part of the corpus.
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from agent_eval.audit import static_audit  # noqa: E402

CORPUS = ROOT / "tests" / "corpus"
CONFIRMED_MIN_PRECISION = 0.95
MIN_PRECISION = 0.7
MIN_RECALL = 0.7


def _audit(corpus: Path, skills: list[str], agents: list[str]) -> list[dict]:
    return static_audit.audit_paths([corpus / s for s in skills], [corpus / a for a in agents])["findings"]


def evaluate(corpus: Path = CORPUS) -> dict:
    """{"rules": {id: {tp, fp, fn, precision, recall, status}}, "overall": {...}, "targets": [...], "violations": [...]}."""
    labels = json.loads((corpus / "labels.json").read_text(encoding="utf-8"))
    runs = [(t, [t], [], lab) for t, lab in labels["skills"].items()]
    runs += [(t, [], [t], lab) for t, lab in labels["agents"].items()]
    runs += [(f"group:{g}", lab["skills"], lab["agents"], lab) for g, lab in labels["groups"].items()]
    counts: dict[str, dict] = {}
    targets = []
    for name, skills, agents, lab in runs:
        found = _audit(corpus, skills, agents)
        emitted = {f["id"] for f in found}
        expect, may = set(lab["expect"]), set(lab.get("may", []))
        for f in found:
            c = counts.setdefault(f["id"], {"tp": 0, "fp": 0, "fn": 0, "confirmed": True})
            c["confirmed"] &= f["status"] == "confirmed"
        for rid in expect | emitted:
            c = counts.setdefault(rid, {"tp": 0, "fp": 0, "fn": 0, "confirmed": False})
            if rid in expect and rid in emitted:
                c["tp"] += 1
            elif rid in emitted and rid not in may:
                c["fp"] += 1
            elif rid in expect:
                c["fn"] += 1
        fp, fn = sorted(emitted - expect - may), sorted(expect - emitted)
        if fp or fn:
            targets.append({"target": name, "false_positives": fp, "false_negatives": fn})
    rules = {}
    for rid, c in sorted(counts.items()):
        tp, fp, fn = c["tp"], c["fp"], c["fn"]
        rules[rid] = {"tp": tp, "fp": fp, "fn": fn, "precision": tp / (tp + fp) if tp + fp else None,
                      "recall": tp / (tp + fn) if tp + fn else None, "status": "confirmed" if c["confirmed"] else "suspected"}
    tp, fp, fn = (sum(r[k] for r in rules.values()) for k in ("tp", "fp", "fn"))
    overall = {"tp": tp, "fp": fp, "fn": fn, "precision": tp / (tp + fp) if tp + fp else None,
               "recall": tp / (tp + fn) if tp + fn else None}
    violations = []
    for rid, r in rules.items():
        p, rc = r["precision"], r["recall"]
        if p is not None and r["status"] == "confirmed" and p < CONFIRMED_MIN_PRECISION:
            violations.append(f"{rid}: confirmed rule precision {p:.2f} < {CONFIRMED_MIN_PRECISION}")
        if p is not None and p < MIN_PRECISION:
            violations.append(f"{rid}: precision {p:.2f} < {MIN_PRECISION}")
        if rc is not None and rc < MIN_RECALL:
            violations.append(f"{rid}: recall {rc:.2f} < {MIN_RECALL}")
    return {"rules": rules, "overall": overall, "targets": targets, "violations": violations,
            "corpus": {"skills": len(labels["skills"]), "agents": len(labels["agents"]), "groups": len(labels["groups"])}}


def _fmt(v: float | None) -> str:
    return "  n/a" if v is None else f"{v:5.2f}"


def render(res: dict) -> str:
    out = [f"{'rule':44s} {'status':9s} {'TP':>3s} {'FP':>3s} {'FN':>3s}  prec  recall"]
    for rid, r in res["rules"].items():
        out.append(f"{rid:44s} {r['status']:9s} {r['tp']:3d} {r['fp']:3d} {r['fn']:3d}  {_fmt(r['precision'])}  {_fmt(r['recall'])}")
    o = res["overall"]
    out.append(f"{'overall':44s} {'':9s} {o['tp']:3d} {o['fp']:3d} {o['fn']:3d}  {_fmt(o['precision'])}  {_fmt(o['recall'])}")
    for t in res["targets"]:
        out.append(f"mismatch {t['target']}: false positives {t['false_positives'] or '-'}, false negatives {t['false_negatives'] or '-'}")
    out += [f"FAIL {v}" for v in res["violations"]]
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--json", action="store_true", help="print the result as JSON")
    ap.add_argument("--corpus", type=Path, default=CORPUS)
    args = ap.parse_args(argv)
    res = evaluate(args.corpus)
    print(json.dumps(res, indent=1) if args.json else render(res))
    return 1 if res["violations"] else 0


if __name__ == "__main__":
    sys.exit(main())
