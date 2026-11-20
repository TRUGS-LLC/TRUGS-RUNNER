# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Retained stage-1 comparator behavior; stage 2 uses test_v2_parity_mapping."""

import pytest

from executable_trug.json_codec import clone
from executable_trug.record_schema import RecordError


# AGENT SHALL VALIDATE RECORD test_semantic_projection_preserves_refusal_and_admission_classes.
@pytest.mark.parametrize(
    "pair",
    [
        ("letter-forbidden", "letter-no-permission"),
        ("faq-malformed-keyless", "faq-malformed-no-properties"),
        ("faq-off-faq", "faq-non-string"),
    ],
)
def test_semantic_projection_preserves_refusal_and_admission_classes(pair):
    import json
    from pathlib import Path

    from record_compare import candidate_semantics, legacy_semantics

    tests = Path(__file__).parent
    old = [
        json.loads(
            (tests / "fixtures/pr14-reference/baseline" / (n + ".json")).read_text()
        )
        for n in pair
    ]
    new = [json.loads((tests / "baseline" / (n + ".json")).read_text()) for n in pair]
    assert legacy_semantics(old[0]) != legacy_semantics(old[1])
    assert candidate_semantics(new[0]) != candidate_semantics(new[1])


# AGENT SHALL VALIDATE RECORD test_semantic_projection_detects_changed_stop_meaning.
@pytest.mark.parametrize("field", ["halt", "refusal", "admission", "cli"])
def test_semantic_projection_detects_changed_stop_meaning(field):
    import json
    from pathlib import Path

    from record_compare import candidate_semantics

    name = (
        "faq-malformed-keyless"
        if field == "admission"
        else "letter-forbidden"
        if field in {"refusal", "cli"}
        else "letter-unresolved"
    )
    original = json.loads(
        (Path(__file__).parent / "baseline" / (name + ".json")).read_text()
    )
    changed = clone(original)
    for c in changed["checkpoints"]:
        if field == "cli":
            c["stdout"]["error"] = "different_domain_failure"
        for r in c["files"]["runs"].values():
            for e in r["entries"]:
                if field == "halt" and e["data"].get("position"):
                    e["data"]["position"]["halt_reason"] = "different_domain_failure"
                if e["kind"] == {"refusal": "refusal", "admission": "failed_start"}.get(
                    field
                ):
                    e["data"]["reason_code"] = "different_domain_failure"
    assert candidate_semantics(original) != candidate_semantics(changed)


# AGENT SHALL VALIDATE RECORD test_semantic_projection_resolves_pending_reference_forms.
@pytest.mark.parametrize("kind", ["step_intent", "observation"])
def test_semantic_projection_resolves_pending_reference_forms(kind):
    import json
    from pathlib import Path

    from record_compare import candidate_semantics

    original = json.loads(
        (Path(__file__).parent / "baseline/letter-tampered-receipt.json").read_text()
    )
    # Retain a verified golden prefix at the committing entry, where R section
    # 3 uses self. A replayed position instead carries the same entry's digest.
    c = next(
        c
        for c in original["checkpoints"]
        if any(e["kind"] == kind for e in c["files"]["runs"]["run"]["entries"])
    )
    document = {"checkpoints": [clone(c)]}
    run = document["checkpoints"][0]["files"]["runs"]["run"]
    index = next(i for i, e in enumerate(run["entries"]) if e["kind"] == kind)
    run["entries"] = run["entries"][: index + 1]
    field = "pending_intent" if kind == "step_intent" else "pending_observation"
    owner = run["entries"][-1]
    assert owner["data"]["position"][field] == "self"
    resolved = clone(document)
    resolved["checkpoints"][0]["files"]["runs"]["run"]["entries"][-1]["data"][
        "position"
    ][field] = owner["digest"]
    assert candidate_semantics(document) == candidate_semantics(resolved)
    if kind == "observation":
        assert (
            candidate_semantics(document)[0]["runs"]["run"]["observation"] is not None
        )

    broken = clone(resolved)
    broken["checkpoints"][0]["files"]["runs"]["run"]["entries"][-1]["data"]["position"][
        field
    ] = "tci1-sha256-" + "0" * 64
    with pytest.raises(RecordError, match="comparison_reference_unresolvable"):
        candidate_semantics(broken)


# AGENT SHALL VALIDATE RECORD test_comparison_reference_rejects_invalid_self_and_wrong_kind.
@pytest.mark.parametrize("reference", [None, "missing", "self", "intent-digest"])
def test_comparison_reference_rejects_invalid_self_and_wrong_kind(reference):
    from record_compare import resolve_entry_reference

    intent = {"kind": "step_intent", "digest": "intent-digest"}
    with pytest.raises(RecordError, match="comparison_reference_unresolvable"):
        resolve_entry_reference(
            {"entries": [intent]},
            reference,
            "observation",
            owner=intent,
            field="pending_observation",
        )


# AGENT SHALL VALIDATE RECORD test_semantic_cli_preserves_development_results_and_routes.
@pytest.mark.parametrize("field", ["outcome", "result", "head", "child_head"])
def test_semantic_cli_preserves_development_results_and_routes(field):
    import json
    from pathlib import Path

    from record_compare import candidate_semantics

    original = json.loads(
        (Path(__file__).parent / "baseline/development-accept.json").read_text()
    )
    changed = clone(original)
    output = changed["checkpoints"][0]["stdout"]
    if field == "outcome":
        output["events"][0]["outcome"] = "different_route"
    elif field == "result":
        output["review"]["recommended_gate"] = "different_result"
    else:
        head = (
            output["head"]
            if field == "head"
            else output["workflow"]["trace"][0]["child_head"]
        )
        head["entry_digest"] = "different_head"
    if field in {"head", "child_head"}:
        with pytest.raises(AssertionError, match="head differs"):
            candidate_semantics(changed)
    else:
        assert candidate_semantics(original) != candidate_semantics(changed)


# AGENT SHALL VALIDATE RECORD test_semantic_cli_preserves_absence_and_rejects_unmapped_errors.
def test_semantic_cli_preserves_absence_and_rejects_unmapped_errors():
    import json
    from pathlib import Path

    from record_compare import candidate_semantics, legacy_semantics

    tests = Path(__file__).parent
    original = json.loads((tests / "baseline/letter-resume-absent.json").read_text())
    legacy = json.loads(
        (
            tests / "fixtures/pr14-reference/baseline/letter-resume-absent.json"
        ).read_text()
    )
    assert candidate_semantics(original) == legacy_semantics(legacy)
    changed = clone(original)
    changed["checkpoints"][0]["stdout"]["evidence"]["os_code"] = 13
    assert candidate_semantics(original) != candidate_semantics(changed)
    legacy[0]["stderr"] = "unreviewed admission failure"
    with pytest.raises(AssertionError, match="unmapped historical CLI error"):
        legacy_semantics(legacy)
