# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""PR7 explicitly selected ordinary v2 cursor; preserved v1 tests stay separate."""

from pathlib import Path

import pytest
from test_actions_v2 import action_fixture, action_properties, write_action

from executable_trug import rail, runner
from executable_trug.actions_record import NAMESPACE
from executable_trug.identity import bytes_sha256
from executable_trug.json_codec import clone
from executable_trug.record import OperationWriter, read_record
from executable_trug.record_schema import RecordError


# AGENT developer SHALL IMPLEMENT FUNCTION continue_fixture.
def continue_fixture(
    tmp_path, *, kind="program", edit=None, response=None, no_bindings=False
):
    entry, root, document = action_fixture(tmp_path / "install", kind)
    if kind in {"program", "tool"}:
        # Marker is a selected run artifact; the capability inspects the already
        # durable record at launch. No git history, home path or ambient marker.
        action_properties(document)["command_surface"]["files"].append(
            {"run_artifact": "effect", "path": "effect.txt"}
        )
        code = """import json, pathlib, sys
from executable_trug.record import read_record
request = json.load(sys.stdin)
evidence = pathlib.Path(request["evidence_workspace_ref"]["evidence_dir"])
view = read_record(evidence.parents[1])
assert view.entries[-1]["kind"] == "step_intent"
marker = evidence / "effect.txt"
with marker.open("a") as stream:
    stream.write("effect\\n")
response = {"step_protocol_version": 2, "invocation_token": request["invocation_token"],
            "result": {"answer": "λ"}, "evidence_refs": {}, "state_patch": {"count": 1}}
"""
        code += (
            (response or "")
            + """
print(json.dumps({"step_protocol_version": 2, "invocation_token": request["invocation_token"],
                  "sequence": 0, "kind": "final", "response": response}))
"""
        )
        endpoint = next(n for n in document["nodes"] if n["id"] == "endpoint")
        endpoint["properties"]["path"] = "endpoint.py"
        target = root / endpoint["properties"]["path"]
        target.write_text(code, encoding="utf-8")
        endpoint["properties"]["digest"] = bytes_sha256(target.read_bytes())
    if no_bindings:
        action_properties(document)["command_surface"]["bindings"] = []
        document["edges"] = [e for e in document["edges"] if e["relation"] != "BINDS"]
    if edit is not None:
        edit(document)
    write_action(entry, document)
    run = tmp_path / "run"
    started = rail.start(
        entry, root, "input λ", run, snapshot_store=tmp_path / "store", actions_v2=True
    )
    assert started["chain_integrity"] is None
    assert started["step_protocol_version"] == 2
    assert started["action_kind"] == kind and started["gate_id"] == "gate"
    assert started["available_routes"] == {
        "done": next(e["to_id"] for e in document["edges"] if e.get("id") == "route")
    }
    assert started["capability"]["id"] == "endpoint"
    assert started["environment"] == "host"
    assert started["unenforced_controls"][0]["status"] == "not_enforced"
    return run, started["head"], root


# AGENT developer SHALL IMPLEMENT FUNCTION retained_value.
def retained_value(view, ref):
    return view.values[
        (ref["object_id"], ref["codec"], ref["byte_length"], ref["media_type"])
    ]


# AGENT developer SHALL IMPLEMENT FUNCTION effect_path.
def effect_path(run):
    return Path(run) / "content/evidence/effect.txt"


# AGENT SHALL VALIDATE RECORD test_intent_before_effect_observation_before_gate.
@pytest.mark.parametrize("kind", ["program", "tool"])
def test_intent_before_effect_observation_before_gate(tmp_path, monkeypatch, kind):
    run, head, _ = continue_fixture(tmp_path, kind=kind)
    append = OperationWriter.append
    boundaries = []

    def track(writer, kind, data, extensions=None):
        if kind == "step_intent":
            assert not effect_path(run).exists()
            assert writer.view.state == {"count": 0}
        if kind == "observation":
            assert effect_path(run).read_text() == "effect\n"
            assert writer.view.state == {"count": 0}
        if kind == "transition":
            assert writer.view.entries[-1]["kind"] == "observation"
            assert writer.view.state == {"count": 1}
            assert data["outcome"] == "done"
        boundaries.append(kind)
        return append(writer, kind, data, extensions)

    monkeypatch.setattr(OperationWriter, "append", track)
    result = rail.continue_run(run, head)
    view = read_record(run)
    assert result["status"] == "terminal" and result["programme_state"] == {"count": 1}
    assert boundaries == ["step_intent", "observation", "transition"]
    assert result["sequence_interval"] == [1, 3]
    assert view.entries[0]["data"]["step_protocol_version"] == 2
    assert view.entries[0]["record_version"] == 1
    assert view.entries[-2]["data"]["outcome"] == "accepted"
    assert view.entries[-1]["extensions"][NAMESPACE]["selected_edge"] == "route"
    assert view.entries[-1]["data"]["selected"] is False
    evidence = retained_value(
        view, view.entries[-2]["extensions"][NAMESPACE]["runner_evidence_ref"]
    )
    assert retained_value(view, evidence["transport"]["response_ref"]).endswith(b"\n")
    assert retained_value(view, evidence["transport"]["chunks_ref"]) == []
    assert result["work_used"] == 1


# AGENT SHALL VALIDATE RECORD test_intents_charge_work_and_zero_budget_observation_can_transition.
def test_intents_charge_work_and_zero_budget_observation_can_transition(tmp_path):
    def budget(document):
        document["nodes"][0]["properties"]["max_steps"] = 1
        # Route to a second ordinary node: two actions but only one work unit.
        extra = clone(next(n for n in document["nodes"] if n["id"] == "act"))
        extra["id"] = "next"
        extra["properties"]["gate_id"] = "next-gate"
        extra["properties"]["command_surface"]["bindings"] = []
        gate = clone(next(n for n in document["nodes"] if n["id"] == "gate"))
        gate["id"] = "next-gate"
        case = gate["properties"]["route_gate"]["cases"][0]
        case.update(id="next-case", edge="next-route")
        document["nodes"].extend([extra, gate])
        document["nodes"][0]["contains"].extend(["next", "next-gate"])
        next(e for e in document["edges"] if e.get("id") == "route")["to_id"] = "next"
        document["edges"].extend(
            [
                {"from_id": "next", "to_id": "endpoint", "relation": "TO"},
                {
                    "id": "next-route",
                    "from_id": "next",
                    "to_id": "done",
                    "relation": "ROUTES",
                    "properties": {"on": "done"},
                },
            ]
        )

    run, head, _ = continue_fixture(tmp_path, edit=budget)
    advanced = rail.continue_run(run, head)
    assert advanced["position"]["cursor"] == "next"
    assert advanced["position"]["steps"] == 1
    assert advanced["work_used"] == 1
    with pytest.raises(RecordError) as caught:
        rail.continue_run(run, advanced["head"])
    assert caught.value.reason == "step_budget_exceeded"
    view = read_record(run)
    assert sum(e["kind"] == "step_intent" for e in view.entries) == 1
    assert effect_path(run).read_text() == "effect\n"
    detail = retained_value(view, view.entries[-1]["data"]["detail_ref"])
    assert detail["work_used"] == detail["max_steps"] == 1 and detail["citations"]
    assert rail.continue_run(run, view.head)["head"] == view.head


# AGENT SHALL VALIDATE RECORD test_continue_exact_head_on_every_operation_path.
@pytest.mark.parametrize(
    "path", ["cursor", "observed", "pause", "terminal", "halt", "error"]
)
@pytest.mark.parametrize(
    "field",
    [
        "run_id",
        "record_version",
        "sequence",
        "entry_digest",
        "extra",
        "missing",
        "typed_sequence",
    ],
)
def test_continue_exact_head_on_every_operation_path(
    tmp_path, monkeypatch, path, field
):
    from test_gate_replay import leave_observed

    run, head, _ = continue_fixture(
        tmp_path, kind="person" if path == "pause" else "program"
    )
    if path == "observed":
        head = leave_observed(run, head, monkeypatch)
    elif path == "terminal":
        head = rail.continue_run(run, head)["head"]
    elif path == "halt":
        with OperationWriter(run, head, actions_v2_operation=True) as writer:
            with pytest.raises(RecordError):
                runner._execution_halt(writer, "step_budget_exceeded", {"work_used": 0})
            head = writer.head
    elif path == "error":
        # Missing payload would also refuse, but full head comparison comes first.
        view = read_record(run)
        ref = view.entries[0]["data"]["input_ref"]
        (run / "content/objects" / (ref["object_id"] + ".blob")).unlink()
    if path == "pause":
        for _ in range(2):
            paused = rail.continue_run(run, head)
            assert paused["head"] == head and paused["recorded"] is False
            assert paused["work_used"] == 0 and paused["pending_person"] is not None
    before = read_record(run, verify_payloads=False)
    stale = clone(head)
    if field == "extra":
        stale["extra"] = 0
    elif field == "missing":
        stale.pop("sequence")
    elif field == "typed_sequence":
        stale["sequence"] = float(stale["sequence"])
    elif field == "run_id":
        stale[field] = "00000000-0000-0000-0000-000000000000"
    elif field == "entry_digest":
        stale[field] = "tg1:" + "0" * 64
    else:
        stale[field] += 1

    def forbidden(*args, **kwargs):
        pytest.fail("stale caller reached snapshot admission or launch")

    monkeypatch.setattr(runner, "readmit_binding", forbidden)
    with pytest.raises(RecordError) as caught:
        rail.continue_run(run, stale)
    assert caught.value.reason == "stale_head"
    assert caught.value.evidence["expected"] == stale
    assert caught.value.evidence["observed"] == before.head
    assert caught.value.evidence["recorded"] is False
    assert read_record(run, verify_payloads=False).entries == before.entries


# AGENT SHALL VALIDATE RECORD test_v2_start_selected_supply_and_installed_edits.
@pytest.mark.parametrize("no_bindings", [False, True])
def test_v2_start_selected_supply_and_installed_edits(tmp_path, no_bindings):
    run, head, root = continue_fixture(tmp_path, no_bindings=no_bindings)
    (root / "endpoint.py").write_text("raise RuntimeError('installed edit')")
    result = rail.continue_run(run, head)
    assert result["status"] == "terminal"
    view = read_record(run)
    request = retained_value(view, view.entries[1]["data"]["request_ref"])
    assert request["input"] == (
        {} if no_bindings else {"data": 7, "state": 0, "run_input": "input λ"}
    )
    assert request["pre_state"] == ({} if no_bindings else {"count": 0})
    launch = retained_value(
        view, view.entries[1]["extensions"][NAMESPACE]["environment_ref"]
    )
    assert "HOME" not in launch["environment"]
    assert launch["unenforced_controls"][0]["status"] == "not_enforced"


# AGENT SHALL VALIDATE RECORD test_v2_permission_binding_response_and_state_refusals.
@pytest.mark.parametrize(
    "fault", ["permission", "forbidden", "binding", "response", "state", "incomplete"]
)
def test_v2_permission_binding_response_and_state_refusals(tmp_path, fault):
    def edit(document):
        if fault == "permission":
            document["edges"] = [e for e in document["edges"] if e["relation"] != "MAY"]
        elif fault == "forbidden":
            document["edges"] = [e for e in document["edges"] if e["relation"] != "MAY"]
            document["edges"].append(
                {"from_id": "actor", "to_id": "endpoint", "relation": "SHALL_NOT"}
            )
        elif fault == "binding":
            next(e for e in document["edges"] if e.get("id") == "bind-input")[
                "properties"
            ]["path"] = ["missing"]

    response = {
        "response": 'response["outcome"] = "done"',
        "state": 'response["state_patch"] = {"unknown": 1}',
        "incomplete": "sys.exit(0)",
    }.get(fault)
    run, head, _ = continue_fixture(tmp_path, edit=edit, response=response)
    with pytest.raises(RecordError) as caught:
        rail.continue_run(run, head)
    assert (
        caught.value.reason
        == {
            "permission": "permission_refused",
            "forbidden": "permission_refused",
            "binding": "binding_unresolved",
            "response": "step_response_invalid",
            "state": "state_result_invalid",
            "incomplete": "step_response_incomplete",
        }[fault]
    )
    view = read_record(run)
    assert view.state == {"count": 0} and view.position["steps"] == 0
    assert not any(e["kind"] in {"observation", "transition"} for e in view.entries)
    detail = retained_value(view, view.entries[-1]["data"]["detail_ref"])
    assert detail["citations"]
    if fault in {"permission", "forbidden", "binding"}:
        assert not effect_path(run).exists() and not any(
            e["kind"] == "step_intent" for e in view.entries
        )
    else:
        assert effect_path(run).read_text() == "effect\n"
        assert (
            view.position["pending_intent"] is not None
            if fault == "incomplete"
            else view.position["pending_intent"] is None
        )


# AGENT SHALL VALIDATE RECORD test_v2_prestate_excludes_unbound_nested_values.
@pytest.mark.parametrize(
    "path, expected",
    [
        (["count", "public"], {"count": {"public": 0}}),
        (["count", "items", 1], {"count": {"items": [None, 7]}}),
    ],
)
def test_v2_prestate_excludes_unbound_nested_values(tmp_path, path, expected):
    def edit(document):
        props = document["nodes"][0]["properties"]
        props["state"] = {
            "count": {"public": 0, "secret": "private", "items": ["hidden", 7]},
            "other": "private too",
        }
        props["state_rules"] = {
            key: {
                "schema": {"type": "object" if key == "count" else "string"},
                "merge": "replace",
            }
            for key in props["state"]
        }
        next(e for e in document["edges"] if e.get("id") == "bind-state")["properties"][
            "path"
        ] = path

    run, head, _ = continue_fixture(
        tmp_path, edit=edit, response='response.pop("state_patch")'
    )
    result = rail.continue_run(run, head)
    assert result["status"] == "terminal"
    view = read_record(run)
    request = retained_value(view, view.entries[1]["data"]["request_ref"])
    assert request["pre_state"] == expected
    assert request["input"]["state"] == (0 if path[-1] == "public" else 7)
    assert view.state["count"]["secret"] == "private"
