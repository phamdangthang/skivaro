from pathlib import Path

from agent_eval.audit.instructions import cross_file_conflicts
from agent_eval.audit.instructions import scan

P = Path("x.md")
FILLER = "\n".join(f"Line {i} explains the topic." for i in range(20))


def ids(fs):
    return {f.id for f in fs}


def test_vague_needs_three_hits_and_skips_code():
    assert "instruction-vague" not in ids(scan(P, "Do it properly as needed.\n", 0))
    got = [f for f in scan(P, "Do it properly.\nUse relevant files.\nAs needed, stop.\n```\nproperly relevant etc.\n```\n", 10)
           if f.id == "instruction-vague"][0]
    assert got.status == "suspected" and got.evidence == ["x.md:11", "x.md:12", "x.md:13"]


def test_conflict_within_file_quotes_both_lines():
    body = "Always run the migration tests before release.\nSome text.\nNever run migration tests before release on prod.\n"
    got = [f for f in scan(P, body, 4) if f.id == "instruction-conflict-candidate"][0]
    assert got.evidence == ["x.md:5", "x.md:7"] and "Always run" in got.detail
    assert "instruction-conflict-candidate" not in ids(scan(P, "Always run tests.\nNever delete branches.\n", 0))


def test_cross_file_conflict_and_anchors():
    a = (Path("a.md"), "You must commit changes after validation passes.", 0)
    b = (Path("b.md"), "Never commit changes without validation.", 0)
    c = (Path("c.md"), "Never commit changes without validation.", 0)
    assert len(cross_file_conflicts([a, b])) == 1
    got = cross_file_conflicts([a, b, c], anchors={Path("c.md")})
    assert len(got) == 1 and got[0].evidence[1].startswith("c.md")
    assert cross_file_conflicts([a, a]) == []


def test_missing_sections_only_for_substantial_bodies():
    assert ids(scan(P, "Short body.\n", 0)) == set()
    got = ids(scan(P, FILLER, 0))
    assert {"instruction-no-stop-condition", "instruction-no-success-criteria", "instruction-no-error-handling",
            "instruction-no-output-contract"} <= got
    full = FILLER + "\nStop when done. Verify it passes. On error use the fallback. Report the output format.\n"
    assert not ids(scan(P, full, 0)) & {"instruction-no-stop-condition", "instruction-no-success-criteria",
                                        "instruction-no-error-handling", "instruction-no-output-contract"}


def test_priority_unclear():
    many = "\n".join(f"NEVER do thing {i}." for i in range(8))
    assert "instruction-priority-unclear" in ids(scan(P, many, 0))
    assert "instruction-priority-unclear" not in ids(scan(P, many + "\nRule priority: the first wins.", 0))


def test_field_lists_and_identifiers_are_not_conflicts():
    body = ("- `model_call` fields: model, provider, input, output, cache_read, cache_write, reasoning, cost_usd (required)\n"
            "- `tool_call` fields: name, call_id, args, duration_ms, target (never rendered), command, session_id\n")
    assert "instruction-conflict-candidate" not in ids(scan(P, body, 0))
    assert "instruction-conflict-candidate" not in ids(cross_file_conflicts(
        [(Path("a.md"), body.split("\n")[0], 0), (Path("b.md"), "Always run `skivaro bench` with output files.", 0)]))


def test_reference_docs_skip_missing_section_hints_and_frontmatter():
    body = "---\ntitle: Best Practices\n---\n" + FILLER + "\nUse relevant files.\nSet it properly.\n"
    assert not {"instruction-no-stop-condition", "instruction-no-output-contract"} & ids(scan(P, body, 0, primary=False))
    assert "instruction-no-stop-condition" in ids(scan(P, FILLER, 0))
    assert "instruction-vague" not in ids(scan(P, "---\ntitle: appropriate relevant properly\n---\nok\n", 0))
    assert "instruction-no-error-handling" not in ids(scan(P, FILLER + "\nIf the file is unreadable, skip it.\n", 0))


def conflicts(*bodies):
    files = [(Path(f"f{i}.md"), b, 0) for i, b in enumerate(bodies)]
    return [f for f in cross_file_conflicts(files) if f.id == "instruction-conflict-candidate"]


def test_clear_contradiction_reports_as_low_suspected():
    got = conflicts("Always run lint before commit.", "Never run lint before commit.")
    assert len(got) == 1 and got[0].status == "suspected" and got[0].severity == "low"
    assert got[0].evidence == ["f0.md:1", "f1.md:1"]
    got = [f for f in scan(P, "Always run X before commit.\nNever run X before commit.\n", 0)
           if f.id == "instruction-conflict-candidate"]
    assert len(got) == 1


def test_different_verbs_about_overlapping_words_do_not_conflict():
    # shape of a "verify before writing" rule vs a "do not emit unverified code" rule
    verify = "Fetch the docs first. Memorized signatures in this reference file MUST be confirmed against live docs first."
    emit = "Do not emit any of these examples without confirming in current docs."
    assert conflicts(verify, emit) == []
    # shape of "records are wrong for entities" vs "do not retrofit an entity into a record"
    record = "A record is wrong for entities, or where two instances with equal fields must still be distinct."
    retrofit = "Do not retrofit a managed entity into a record, which has structural equality."
    assert conflicts(record, retrofit) == []


def test_same_verb_different_object_or_circumstance_does_not_conflict():
    assert conflicts("Always run lint before commit.", "Never run migrations before commit.") == []
    assert conflicts("Always run the tests before commit.", "Never run the tests against production.") == []
    assert conflicts("Always use the shared client.", "Never use a global singleton.") == []
    # same verb, but each rule is about a different object that only shares one noun
    assert conflicts("An interrupted write must leave the store readable at its previous state.",
                     "## Secrets Never Leave The Secure Store") == []
