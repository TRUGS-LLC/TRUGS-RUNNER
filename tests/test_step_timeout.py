# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Declared program limits through creation, launch, capture and routing."""

import pytest
from test_actions_v2 import action_fixture, action_properties, write_action
from test_continue_v2 import continue_fixture, retained_value

from executable_trug import rail
from executable_trug.actions_record import NAMESPACE
from executable_trug.record import read_record
from executable_trug.record_schema import RecordError


# AGENT developer SHALL VALIDATE RECORD test_program_declared_timeout_stops_and_reports.
def test_program_declared_timeout_stops_and_reports(tmp_path):
    run, head, _ = continue_fixture(
        tmp_path,
        edit=lambda d: action_properties(d).update(timeout_seconds=1),
        response="import time; time.sleep(2)",
    )
    with pytest.raises(RecordError, match="step_response_incomplete"):
        rail.continue_run(run, head)
    view = read_record(run)
    assert view.position["phase"] == "halted"
    assert view.position["pending_intent"] is not None
    assert view.state == {"count": 0}
    assert [e["kind"] for e in view.entries] == [
        "start",
        "step_intent",
        "halt",
    ]
    detail = retained_value(view, view.entries[-1]["data"]["detail_ref"])
    diagnostic = retained_value(view, detail["diagnostics_ref"])
    assert diagnostic["timeout_seconds"] == 1
    assert diagnostic["timed_out"] is True
    assert diagnostic["failure_code"] == "timeout"
    assert diagnostic["failure_reason"] == "execution timed out after 1s"
    assert diagnostic["signal"] == 9
    assert diagnostic["intent_digest"] == view.entries[1]["digest"]


# AGENT developer SHALL VALIDATE RECORD test_completed_step_records_applied_limit_and_routes.
@pytest.mark.parametrize(
    "kind,declared,applied",
    [("program", 2, 2), ("program", None, 300), ("tool", 2, 300)],
)
def test_completed_step_records_applied_limit_and_routes(
    tmp_path, kind, declared, applied
):
    def edit(document):
        if declared is not None:
            action_properties(document)["timeout_seconds"] = declared

    run, head, _ = continue_fixture(tmp_path, kind=kind, edit=edit)
    result = rail.continue_run(run, head)
    assert result["status"] == "terminal"
    view = read_record(run)
    observation, transition = view.entries[-2:]
    evidence = retained_value(
        view, observation["extensions"][NAMESPACE]["runner_evidence_ref"]
    )
    diagnostic = retained_value(view, evidence["transport"]["diagnostics_ref"])
    assert diagnostic["timeout_seconds"] == applied
    assert diagnostic["timed_out"] is False
    assert diagnostic["exit_code"] == 0
    assert transition["extensions"][NAMESPACE]["selected_edge"] == "route"
    assert view.state == {"count": 1}


# AGENT developer SHALL VALIDATE RECORD test_creation_refuses_malformed_timeout.
@pytest.mark.parametrize("limit", [0, -1, 1.5, "2", True, None])
def test_creation_refuses_malformed_timeout(tmp_path, limit):
    entry, root, document = action_fixture(tmp_path / "install")
    action_properties(document)["timeout_seconds"] = limit
    write_action(entry, document)
    with pytest.raises(RecordError) as caught:
        rail.start(
            entry,
            root,
            {},
            tmp_path / "run",
            snapshot_store=tmp_path / "store",
            actions_v2=True,
        )
    assert caught.value.evidence["detail"]["check"] == "action_declaration"
    assert (
        caught.value.evidence["detail"]["relative_path"]
        == "tree/nodes/act/properties/timeout_seconds"
    )


# AGENT developer SHALL VALIDATE RECORD test_declared_timeout_changes_rail_identity.
def test_declared_timeout_changes_rail_identity(tmp_path):
    entry, root, document = action_fixture(tmp_path / "install")
    identities = []
    for limit in (1, 2):
        action_properties(document)["timeout_seconds"] = limit
        write_action(entry, document)
        run = tmp_path / f"run-{limit}"
        rail.start(
            entry, root, {}, run, snapshot_store=tmp_path / "store", actions_v2=True
        )
        binding = read_record(run).entries[0]["data"]["program"]
        identities.append((binding["rail_id"], binding["rail_bytes_sha256"]))
    assert identities[0][0] != identities[1][0]
    assert identities[0][1] != identities[1][1]
