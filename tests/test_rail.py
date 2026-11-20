# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Checks on the interlocking that bounds what an actor's action can effect."""

from __future__ import annotations

import pytest
from test_record_start import value

from executable_trug.record import read_record
from executable_trug.record_schema import RecordError


# AGENT SHALL VALIDATE RECORD test_letter_recovery_person_map_preserves_routes.
def test_letter_recovery_person_map_preserves_routes(tmp_path):
    from letter_v2 import advance, drive, start

    for choice in ["retry", "give_up", None, True, "RETRY", {"outcome": "retry"}]:
        run, view, adapter, _root = start(tmp_path / str(choice), worker="")
        view = drive(run, view, adapter)
        assert (
            view["position"]["cursor"] == "decide_recovery" and view["pending_person"]
        )
        before = read_record(run)
        for _ in range(2):
            paused = advance(run, view, adapter)
            assert (
                paused["head"] == before.head
                and read_record(run).entries == before.entries
            )
        with pytest.raises(RecordError) as caught:
            advance(
                run, view, adapter, person_input={"source": "model", "value": "retry"}
            )
        assert (
            caught.value.reason == "person_input_invalid"
            and caught.value.evidence["citations"]
        )
        assert read_record(run).head == before.head
        selected = advance(
            run, view, adapter, person_input={"source": "person", "value": choice}
        )
        assert selected["position"]["cursor"] == (
            "dispatch_worker" if choice == "retry" else "halted"
        )
        after = read_record(run)
        assert after.entries[-1]["data"]["selected"] is True
        assert (
            after.entries[-1]["data"]["observation_digest"]
            == after.entries[-2]["digest"]
        )
        assert after.position["steps"] == before.position["steps"] + 1
        if choice == "retry":
            for _ in range(2):
                selected = drive(run, selected, adapter)
                selected = advance(
                    run,
                    selected,
                    adapter,
                    person_input={"source": "person", "value": "retry"},
                )
            selected = drive(run, selected, adapter)
            assert selected["position"]["returns"]["decide_recovery"] == 3
            selected = advance(
                run,
                selected,
                adapter,
                person_input={"source": "person", "value": "retry"},
            )
            assert selected["position"]["cursor"] == "halted"
            assert read_record(run).entries[-1]["data"]["outcome"] == "limit"


@pytest.mark.parametrize("field", ["run_id", "graph_sha256"])
# AGENT SHALL VALIDATE RECORD letter_workspace_identity.
def test_letter_workspace_identity_is_verified_on_replay(tmp_path, field):
    from test_actions_record import rewrite_last, v2_record

    builder, _ = v2_record(tmp_path, through="intent")
    entry = builder.entries[-1]
    start = builder.entries[0]
    request = value(read_record(builder.run), entry["data"]["request_ref"])
    request["evidence_workspace_ref"].update(
        run_id=start["run_id"],
        graph_sha256=start["data"]["program"]["rail_bytes_sha256"],
    )
    entry["data"]["request_ref"] = builder.object(request)
    rewrite_last(builder, entry)
    assert read_record(builder.run).entries[-1] == entry
    request["evidence_workspace_ref"][field] = "forged"
    entry["data"]["request_ref"] = builder.object(request)
    rewrite_last(builder, entry)
    with pytest.raises(RecordError) as caught:
        read_record(builder.run)
    assert caught.value.reason == "invalid_record_schema"
    assert caught.value.evidence["field"] == "actions_v2.request.workspace_identity"
    assert caught.value.evidence["citations"]
