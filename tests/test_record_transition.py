# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Candidate route publication, resume, snapshot refusal and exact heads."""

from executable_trug import runner
from executable_trug.record import read_record


# AGENT SHALL VALIDATE RECORD test_v2_transition_uses_gate_not_caller_outcome.
def test_v2_transition_uses_gate_not_caller_outcome(tmp_path, monkeypatch):
    from test_continue_v2 import continue_fixture, effect_path
    from test_gate_replay import leave_observed

    run, head, _ = continue_fixture(tmp_path)
    head = leave_observed(run, head, monkeypatch)
    before = read_record(run)
    result = runner.continue_run(run, head)
    assert result["position"]["cursor"] == "done"
    assert result["sequence_interval"] == [3, 3]
    after = read_record(run)
    assert after.entries[:-1] == before.entries
    assert after.entries[-1]["data"]["outcome"] == "done"
    assert after.entries[-2]["data"]["outcome"] == "accepted"
    assert after.position["steps"] == 1
    assert effect_path(run).read_text() == "effect\n"
