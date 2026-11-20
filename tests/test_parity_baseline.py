# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Stage-2 representation 3 parity and retained stage-1 class mappings.

See baseline/v2-review.json and v2-classes.json for the review and mapping tables.
Goldens are never updated by pytest. The command-line authoring mode writes to
an explicitly selected destination for review, never to tests/baseline itself.
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest
from record_compare import (
    V1_STEP_V2_CLASSES,
    candidate_semantics,
    legacy_semantics,
    verified_fixture,
)

from executable_trug.pin import pin_graph
from executable_trug.record import read_record

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"
BASELINE = Path(__file__).with_name("baseline")
CASES = [
    (family, name)
    for family, row in V1_STEP_V2_CLASSES.items()
    for name in row["names"]
]


@pytest.mark.parametrize(("kind", "name"), CASES, ids=[f"{k}-{n}" for k, n in CASES])
# AGENT SHALL VALIDATE RECORD run SUBJECT_TO INTERFACE baseline.
def test_retained_stage1_parity_baseline(kind, name, tmp_path):
    reference = verified_fixture(ROOT / "tests/fixtures/pr14-reference")
    actual = json.loads((BASELINE / f"{kind}-{name}.json").read_text())
    assert actual["representation_version"] == 2
    assert all(c["files"]["representation_version"] == 2 for c in actual["checkpoints"])
    key = f"baseline/{kind}-{name}.json"
    if key in reference:
        legacy = legacy_semantics(json.loads(reference[key]))
        if kind == "development" and name.startswith("invalid-response-"):
            # J §2 and plan PR13 require whole-object replacement: v1 retained
            # the rejected response when the validator returned an empty object.
            assert (
                legacy[-1]["runs"]["run"]["state"]["error"]["kind"]
                == "response_invalid"
            )
            legacy[-1]["runs"]["run"]["state"]["response"] = {}
        assert candidate_semantics(actual) == legacy


@pytest.mark.parametrize(
    "name",
    [
        "budget",
        "forbidden",
        "no-permission",
        "bad-outcome",
        "undeclared-state",
        "unresolved",
        "installed-edit",
        "captured-edit",
        "append-merge",
        "resume-terminal",
        "resume-absent",
        "legacy-refusal",
    ],
)
# AGENT SHALL VALIDATE RECORD letter_v2_retained_refusal_and_snapshot_cases.
def test_letter_v2_retained_refusal_and_snapshot_cases(tmp_path, name):
    """Independent domain assertions; the cross-protocol comparator stays with PR17."""
    from letter_v2 import advance, drive, start

    from executable_trug.record_schema import RecordError

    retained = verified_fixture(ROOT / "tests/fixtures/pr14-reference")

    def edit(document, root):
        if name == "budget":
            document["nodes"][0]["properties"]["max_steps"] = 2
        elif name in {"forbidden", "no-permission"}:
            document["edges"] = [
                e
                for e in document["edges"]
                if not (
                    e["from_id"] == "orchestrator" and e["to_id"] == "read_character"
                )
            ]
            if name == "forbidden":
                document["edges"].append(
                    {
                        "from_id": "orchestrator",
                        "to_id": "read_character",
                        "relation": "SHALL_NOT",
                    }
                )
        elif name in {"bad-outcome", "undeclared-state", "unresolved", "append-merge"}:
            path = root / "capabilities/read_character.py"
            if name == "bad-outcome":
                path.write_text(
                    'import json,sys\nr=json.load(sys.stdin)\ns={"step_protocol_version":2,"invocation_token":r["invocation_token"],"result":{},"evidence_refs":{},"outcome":"wat"}\nprint(json.dumps({"step_protocol_version":2,"invocation_token":r["invocation_token"],"sequence":0,"kind":"final","response":s}))\n'
                )
            elif name == "unresolved":
                path.write_text("raise SystemExit(0)\n")
            else:
                patch = (
                    {"cursor": "passed"}
                    if name == "undeclared-state"
                    else {"seen": ["R"]}
                )
                path.write_text(
                    path.read_text().replace(
                        "emit(wire, reply)", f"emit(wire, reply, {patch!r})"
                    )
                )
                if name == "append-merge":
                    props = document["nodes"][0]["properties"]
                    props["state"]["seen"] = []
                    props["state_rules"]["seen"] = {
                        "schema": {"type": "array", "items": {"type": "string"}},
                        "merge": "append",
                    }

    run, view, adapter, installed = start(tmp_path, edit=edit)
    if name in {"installed-edit", "captured-edit"}:
        from conftest import captured_root

        target = (
            installed if name == "installed-edit" else captured_root(run)
        ) / "capabilities/read_character.py"
        target.chmod(0o644)
        target.write_text("raise RuntimeError('substituted capability must not run')\n")
        if name == "captured-edit":
            target.chmod(0o444)
    before = read_record(run, verify_payloads=name != "captured-edit")
    if name == "legacy-refusal":
        legacy = tmp_path / "legacy"
        legacy.mkdir()
        source = json.dumps(
            json.loads(retained["baseline/letter-correct-R.json"])[0]["files"][
                "run.json"
            ]
        ).encode()
        (legacy / "run.json").write_bytes(source)
        with pytest.raises(RecordError) as caught:
            __import__("executable_trug.rail", fromlist=["continue_run"]).continue_run(
                legacy, view["head"]
            )
        assert caught.value.reason == "legacy_record_requires_original_runner"
        assert (legacy / "run.json").read_bytes() == source and not (
            legacy / "record"
        ).exists()
        return
    if name == "resume-absent":
        from executable_trug import rail as api

        absent = tmp_path / "absent"
        with pytest.raises(RecordError) as caught:
            api.continue_run(absent, view["head"])
        assert caught.value.evidence["os_code"] == 2
        assert caught.value.evidence["last_verified_head"] is None
        assert not absent.exists()
        return
    errors = {
        "budget": "step_budget_exceeded",
        "forbidden": "permission_refused",
        "no-permission": "permission_refused",
        "bad-outcome": "step_response_invalid",
        "undeclared-state": "state_result_invalid",
        "unresolved": "step_response_incomplete",
        "captured-edit": "snapshot_readmission_refused",
    }
    if name in errors:
        if name == "budget":
            view = advance(run, view, adapter)
            view = advance(run, view, adapter)
        with pytest.raises(RecordError) as caught:
            advance(run, view, adapter)
        assert caught.value.reason == errors[name]
        after = read_record(run, verify_payloads=name != "captured-edit")
        if name == "captured-edit":
            assert after.entries == before.entries
            check = caught.value.evidence["snapshot_check"]
            assert check["relative_path"] and check["expected"] and check["observed"]
        else:
            assert after.entries[-1]["kind"] in {"halt", "refusal"}
            assert after.entries[-1]["data"]["detail_ref"]
        if name in {"forbidden", "no-permission"}:
            assert (
                after.position == before.position
                and not (run / "content/evidence/receipt-000000.json").exists()
            )
        if name == "unresolved":
            assert (
                after.position["pending_intent"]
                and after.position["pending_observation"] is None
            )
            from executable_trug import rail as api

            with pytest.raises(RecordError) as stopped:
                api.continue_run(run, after.head, processes_stopped=True)
            assert stopped.value.reason == "invocation_unresolved"
        return
    if name == "append-merge":
        advance(run, view, adapter)
        assert read_record(run).state["seen"] == ["R"]
    else:
        ended = drive(run, view, adapter)
        assert ended["position"]["cursor"] == "passed"
        if name == "resume-terminal":
            frozen = read_record(run)
            again = advance(run, ended, adapter)
            assert (
                again["head"] == frozen.head
                and read_record(run).entries == frozen.entries
            )


# AGENT developer SHALL IMPLEMENT FUNCTION exercise_v2.
def exercise_v2(kind, name, case):
    """Produce the ordinary letter original used by comparison tests."""
    from executable_trug import rail as api

    assert (kind, name) == ("letter", "correct-R")
    example = "letter-classification"
    root = case / example
    shutil.copytree(EXAMPLES / example, root)
    graph = root / f"{example}.trug.json"
    run = case / "run"
    document = json.loads(graph.read_text())
    worker = f"{sys.executable} {root}/workers/deterministic_worker.py"
    word = "R"
    checkpoints = []
    operations = []
    graph.write_text(json.dumps(document))
    pin_graph(graph, root)
    adapter = {"EXECUTABLE_TRUG_AGENT": worker}
    view = api.start(
        graph, root, word, run, snapshot_store=case / "store", actions_v2=True
    )
    checkpoints.append(view["head"])
    for _ in range(1000):
        if view["position"]["phase"] != "running":
            break
        view = api.continue_run(run, view["head"], adapter_values=adapter)
        checkpoints.append(view["head"])
    else:
        raise AssertionError("v2 case did not finish")
    runs = sorted(
        (p.parent.parent for p in run.rglob("record/entries")),
        key=lambda p: (-len(p.parts), str(p)),
    )
    return {
        "operations": operations,
        "originals": [(p, read_record(p).head) for p in runs],
        "returned_heads": checkpoints,
    }
