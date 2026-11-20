# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""PR6 semantic replay of real captured v2 records; no production execution."""

import pytest
from record_builder import RecordBuilder
from test_actions_v2 import action_fixture

from executable_trug import snapshot
from executable_trug.actions_record import FIELDS, NAMESPACE
from executable_trug.json_codec import clone
from executable_trug.record import read_record
from executable_trug.record_schema import RecordError, entry_digest


# AGENT developer SHALL IMPLEMENT FUNCTION v2_record.
def v2_record(tmp_path, kind="program", through="transition", edit=None):
    entry, root, document = action_fixture(tmp_path / "install", kind)
    if kind == "model":
        # PR10: retain this record fixture's original result, and independently
        # bind the expected value so its transition satisfies model admission.
        from test_actions_v2 import write_action

        from executable_trug.identity import bytes_sha256
        from executable_trug.json_codec import dumps

        raw = dumps({"value": {"answer": "λ"}}).encode()
        (root / "file.txt").write_bytes(raw)
        next(n for n in document["nodes"] if n["id"] == "file")["properties"][
            "digest"
        ] = bytes_sha256(raw)
        write_action(entry, document)
    if edit is not None:
        from test_actions_v2 import write_action

        edit(document)
        write_action(entry, document)
    if kind == "model":
        from pathlib import Path

        from test_actions_v2 import action_properties

        from executable_trug.program import load_program
        from executable_trug.views import action_presentations

        program = load_program(entry, root, actions_v2=True)
        request = action_presentations(
            program, program.nodes["act"], {"returns": {}}, None, {"count": 0}
        )["agent"]
        script = {
            "rows": [
                {
                    "requested_model": "offline-model",
                    "request": request,
                    "status": "ok",
                    "reported_model": "offline-model",
                    "token_usage": {"input": 3, "output": 1},
                    "transport": "final",
                    "raw": dumps(
                        {
                            "step_protocol_version": 2,
                            "invocation_token": "$TOKEN",
                            "result": {"answer": "λ"},
                            "evidence_refs": {},
                        }
                    ),
                }
            ]
        }
        for identity, content in {
            "stub-source": (
                Path(__file__).parent / "support/scripted_model.py"
            ).read_bytes(),
            "stub-script": dumps(script).encode(),
        }.items():
            (root / (identity + ".txt")).write_bytes(content)
            resource = clone(document["nodes"][-1])
            resource.update(
                id=identity,
                properties={"path": identity + ".txt", "digest": bytes_sha256(content)},
            )
            document["nodes"].append(resource)
            action_properties(document)["command_surface"]["files"].append(identity)
        document["nodes"][0]["contains"] = [n["id"] for n in document["nodes"][1:]]
        write_action(entry, document)
    published = snapshot.publish_snapshot(
        snapshot.capture_snapshot(entry, root, tmp_path / "store", actions_v2=True)
    )
    builder = RecordBuilder(tmp_path / "run")
    builder.start_v2(published)
    builder.intent_v2(person_input={"answer": "λ"})
    if through != "intent":
        builder.observation_v2({"answer": "λ"}, optional=True)
    if through == "transition":
        builder.transition_v2()
    return builder, published


# AGENT developer SHALL IMPLEMENT FUNCTION rewrite_last.
def rewrite_last(builder, entry):
    entry["digest"] = entry_digest(entry)
    builder.entries[-1] = entry
    builder.write(entry)


# AGENT SHALL VALIDATE RECORD test_v2_extension_closed_fields_stage_nulls_and_core_agreement.
@pytest.mark.parametrize("kind", ["tool", "program", "model", "person"])
@pytest.mark.parametrize(
    "fault",
    [
        "missing_member",
        "missing_field",
        "unknown_field",
        "inline",
        "case",
        "edge",
        "outcome",
        "selected",
        "null_link",
        "routes",
        "predicate_bool",
    ],
)
def test_v2_extension_closed_fields_stage_nulls_and_core_agreement(
    tmp_path, kind, fault
):
    builder, _ = v2_record(tmp_path, kind)
    valid = read_record(builder.run)
    assert valid.status == "terminal" and valid.state == {"count": 0}
    assert valid.entries[-1]["data"]["selected"] == (kind == "person")
    assert valid.entries[-2]["data"]["outcome"] == "accepted"
    if fault == "missing_member":
        # Remove the namespace at intent, before other v2 core differences can
        # mask a disabled required-member check with a legacy transition error.
        for later in builder.entries[2:]:
            (builder.run / "record/entries" / f"{later['seq']:020d}.json").unlink()
        builder.entries = builder.entries[:2]
    entry = clone(builder.entries[-1])
    member = entry["extensions"][NAMESPACE]
    if fault == "missing_member":
        del entry["extensions"][NAMESPACE]
    elif fault == "missing_field":
        del member["model_calls_ref"]
    elif fault == "unknown_field":
        member["payload"] = {"task": "secret"}
    elif fault == "inline":
        member["output_ref"] = {"result": "secret"}
    elif fault == "case":
        member["matched_case"] = "invented"
    elif fault == "edge":
        member["selected_edge"] = "invented"
        member["available_routes"] = ["invented"]
    elif fault == "outcome":
        entry["data"]["outcome"] = "invented"
    elif fault == "selected":
        entry["data"]["selected"] = kind != "person"
    elif fault == "null_link":
        entry["data"]["observation_digest"] = None
    elif fault == "routes":
        member["available_routes"] = ["route", "route"]
    else:
        member["predicate_version"] = True
    rewrite_last(builder, entry)
    if fault == "inline":
        from executable_trug.record_schema import validate_entry

        with pytest.raises(RecordError, match="invalid_record_schema") as caught:
            validate_entry(entry)
        assert (
            "SPEC/SPEC-261005-actions-gates-and-step-protocol.md §§3,12"
            in caught.value.evidence["citations"]
        )
        return
    with pytest.raises(RecordError, match="invalid_record_schema") as caught:
        read_record(builder.run)
    assert caught.value.evidence["field"]


# AGENT SHALL VALIDATE RECORD test_v2_stage_specific_nulls_and_required_refs.
@pytest.mark.parametrize("stage", ["intent", "observation"])
@pytest.mark.parametrize("field", sorted(FIELDS))
def test_v2_stage_specific_nulls_and_required_refs(tmp_path, stage, field):
    builder, _ = v2_record(tmp_path, through=stage)
    assert read_record(builder.run).content_status == "available"
    entry = clone(builder.entries[-1])
    member = entry["extensions"][NAMESPACE]
    if member[field] is not None:
        del member[field]
    elif field.endswith("_ref"):
        member[field] = builder.object({"inapplicable": True})
        if field in {"model_calls_ref", "environment_ref"}:
            return  # Optional references are checked by the reference fault matrix.
    elif field == "available_routes":
        member[field] = ["route"]
    else:
        member[field] = "invented"
    rewrite_last(builder, entry)
    with pytest.raises(RecordError, match="invalid_record_schema"):
        read_record(builder.run)


# AGENT SHALL VALIDATE RECORD test_v2_endpoint_and_every_nonnull_reference_verified.
@pytest.mark.parametrize("kind", ["model", "person", "program"])
@pytest.mark.parametrize(
    "fault",
    [
        "endpoint_bytes",
        "descriptor",
        "model_calls_ref",
        "environment_ref",
        "runner_evidence_ref",
        "input_ref",
        "pre_state_ref",
        "post_state_ref",
        "output_ref",
        "nested_optional",
    ],
)
def test_v2_endpoint_and_every_nonnull_reference_verified(tmp_path, kind, fault):
    builder, published = v2_record(tmp_path, kind, "observation")
    assert read_record(builder.run).content_status == "available"
    if fault in {"endpoint_bytes", "descriptor"}:
        endpoint = published.tree / builder.v2_program.capabilities["endpoint"].path
        endpoint.chmod(0o600)
        endpoint.write_bytes(b'{"action_id":"wrong","action_kind":"person"}')
        with pytest.raises(RecordError, match="invalid_record_schema") as caught:
            read_record(builder.run)
        assert caught.value.evidence["snapshot_evidence"]["citations"]
    else:
        if fault == "model_calls_ref" and kind != "model":
            return
        entry = clone(builder.entries[-1])
        member = entry["extensions"][NAMESPACE]
        if fault == "nested_optional":
            bad = clone(member["output_ref"])
            bad["byte_length"] += 1
            # Recorder §2 and R §7 define this optional transitive link.
            outer = builder.object(
                [{"path": "attachment", "object_ref": bad, "executable": False}]
            )
            outer["codec"] = "evidence-manifest-v1"
            entry["extensions"]["org.trugs.secure-runner"] = {
                "version": 1,
                "metadata": {},
                "content_refs": {"attachment": outer},
                "head_evidence": [],
            }
        else:
            member[fault]["byte_length"] += 1
        rewrite_last(builder, entry)
        with pytest.raises(RecordError) as caught:
            read_record(builder.run)
        assert caught.value.reason in {
            "covering_digest_mismatch",
            "invalid_record_schema",
        }


# AGENT SHALL VALIDATE RECORD test_v2_reader_validates_recovered_operands_and_identity.
@pytest.mark.parametrize(
    "stage,fault",
    [
        ("intent", "snapshot"),
        ("intent", "rail"),
        ("intent", "capability"),
        ("intent", "endpoint_digest"),
        ("intent", "length"),
        ("intent", "input"),
        ("intent", "pre_state"),
        ("intent", "request_identity"),
        ("observation", "output"),
        ("observation", "post_state"),
        ("observation", "token"),
        ("observation", "outcome"),
        ("transition", "destination"),
        ("transition", "retained_input"),
    ],
)
def test_v2_reader_validates_recovered_operands_and_identity(tmp_path, stage, fault):
    builder, _ = v2_record(tmp_path, through=stage)
    assert read_record(builder.run).content_status == "available"
    entry = clone(builder.entries[-1])
    member = entry["extensions"][NAMESPACE]
    if fault in {"snapshot", "rail"}:
        member[fault + "_id"] = builder.object(b"other", raw=True)["object_id"]
    elif fault in {"capability", "endpoint_digest", "outcome", "destination"}:
        field = {"endpoint_digest": "capability_bytes_sha256", "destination": "to"}.get(
            fault, fault
        )
        entry["data"][field] = (
            "sha256:" + "0" * 64 if fault == "endpoint_digest" else "wrong"
        )
        if fault == "destination":
            entry["data"]["position"]["cursor"] = "wrong"
    elif fault == "length":
        member["input_ref"]["byte_length"] += 1
    elif fault in {"request_identity", "token"}:
        field = "request_ref" if fault == "request_identity" else "response_ref"
        from executable_trug.content import decode_content, read_object

        ref = entry["data"][field]
        payload = decode_content(read_object(builder.run, ref), ref["codec"])
        payload["action_id" if fault == "request_identity" else "invocation_token"] = (
            "wrong"
        )
        entry["data"][field] = builder.object(payload)
    else:
        field = {
            "input": "input_ref",
            "pre_state": "pre_state_ref",
            "output": "output_ref",
            "post_state": "post_state_ref",
            "retained_input": "input_ref",
        }[fault]
        member[field] = builder.object({"forged": True})
        if fault == "post_state":
            entry["data"]["position"]["state_ref"] = member[field]
    rewrite_last(builder, entry)
    with pytest.raises(RecordError) as caught:
        read_record(builder.run)
    assert caught.value.reason in {"invalid_record_schema", "covering_digest_mismatch"}


# AGENT SHALL VALIDATE RECORD test_v2_gate_stops_require_evidence_without_selection.
@pytest.mark.parametrize(
    "reason",
    [
        "gate_result_invalid",
        "gate_evaluation_failed",
        "gate_replay_unavailable",
        "agent_call_limit_reached",
    ],
)
def test_v2_gate_stops_require_evidence_without_selection(tmp_path, reason):
    builder, _ = v2_record(tmp_path, through="observation")
    before = builder.position
    entry = builder.halt()
    entry["data"]["reason_code"] = reason
    entry["data"]["position"]["halt_reason"] = reason
    entry["extensions"][NAMESPACE] = clone(builder.entries[-2]["extensions"][NAMESPACE])
    rewrite_last(builder, entry)
    view = read_record(builder.run)
    assert view.position["pending_observation"] == before["pending_observation"]
    assert view.state == {"count": 0}
    del entry["extensions"][NAMESPACE]
    rewrite_last(builder, entry)
    with pytest.raises(RecordError, match="invalid_record_schema"):
        read_record(builder.run)


# AGENT developer SHALL IMPLEMENT FUNCTION forged_gate_selection.
def forged_gate_selection(tmp_path, source, count_only=False):
    def edit(document):
        gate = next(
            n["properties"]["route_gate"]
            for n in document["nodes"]
            if n["id"] == "gate"
        )
        path, constant = {
            "result": (["answer"], "λ"),
            "person_input": (["answer"], "λ"),
            "input": (["data"], 7),
            "pre_state": (["count"], 0),
            "post_state": (["count"], 0),
            # A whole-object operand requires retained content. Unlike a direct
            # return-count path, it leaves both cases available before replay.
            "runner_evidence": ([], {"return_counts": {"act": 0}}),
        }[source]
        if count_only:
            path, constant = ["return_counts", "act"], 0
        gate["cases"][0]["predicate"] = {
            "equals": {
                "field": {"source": source, "path": path},
                "constant": {"value": constant},
            }
        }
        gate["cases"].append(
            {
                "id": "other-case",
                "edge": "other-edge",
                "outcome": "other-outcome",
                "predicate": {"otherwise": True},
            }
        )
        document["edges"].append(
            {
                "id": "other-edge",
                "from_id": "act",
                "to_id": "done",
                "relation": "ROUTES",
                "properties": {"on": "other-outcome"},
            }
        )

    builder, _ = v2_record(
        tmp_path, "person" if source == "person_input" else "program", edit=edit
    )
    view = read_record(builder.run)
    assert view.entries[-1]["extensions"][NAMESPACE]["matched_case"] == "case"
    assert view.state == {"count": 0}
    entry = clone(builder.entries[-1])
    # All forged ids are authored and agree with core data. Count-only gates
    # already exclude the default; all other cases need retained evaluation.
    assert entry["extensions"][NAMESPACE]["available_routes"] == (
        ["route"] if count_only else ["other-edge", "route"]
    )
    entry["extensions"][NAMESPACE].update(
        matched_case="other-case",
        selected_edge="other-edge",
        route_outcome="other-outcome",
    )
    entry["data"]["outcome"] = "other-outcome"
    rewrite_last(builder, entry)
    return builder


# AGENT SHALL VALIDATE RECORD test_v2_gate_replay_uses_recovered_operands_not_just_membership.
@pytest.mark.parametrize(
    "source",
    ["result", "input", "pre_state", "post_state", "person_input", "runner_evidence"],
)
def test_v2_gate_replay_uses_recovered_operands_not_just_membership(tmp_path, source):
    builder = forged_gate_selection(tmp_path, source)
    with pytest.raises(RecordError, match="invalid_record_schema") as caught:
        read_record(builder.run)
    assert caught.value.evidence["field"] == "actions_v2.selection.captured"


# AGENT SHALL VALIDATE RECORD test_v2_gate_replay_rejects_unavailable_runner_evidence_edge.
def test_v2_gate_replay_rejects_unavailable_runner_evidence_edge(tmp_path):
    builder = forged_gate_selection(tmp_path, "runner_evidence", count_only=True)
    with pytest.raises(RecordError, match="invalid_record_schema") as caught:
        read_record(builder.run)
    assert caught.value.evidence["field"] == "actions_v2.transition.available_edge"


# AGENT SHALL VALIDATE RECORD test_v2_captured_start_binding_is_checked_even_with_matching_member.
@pytest.mark.parametrize(
    "field",
    ["rail_l1", "rail_bytes_sha256", "snapshot_id", "snapshot_store", "rail_path"],
)
def test_v2_captured_start_binding_is_checked_even_with_matching_member(
    tmp_path, field
):
    builder, _ = v2_record(tmp_path, through="intent")
    assert read_record(builder.run).content_status == "available"
    start, intent = clone(builder.entries)
    binding = start["data"]["program"]
    if field == "snapshot_store":
        binding[field] = str(tmp_path / "missing-store")
    elif field == "rail_path":
        binding[field] = "missing.json"
    elif field == "rail_bytes_sha256":
        binding[field] = "sha256:" + "0" * 64
    else:
        binding[field] = builder.object(b"other-identity", raw=True)["object_id"]
    if field == "snapshot_id":
        intent["extensions"][NAMESPACE][field] = binding[field]
    start["digest"] = entry_digest(start)
    builder.write(start)
    intent["previous"] = start["digest"]
    rewrite_last(builder, intent)
    with pytest.raises(RecordError, match="invalid_record_schema") as caught:
        read_record(builder.run)
    assert caught.value.evidence["field"] in {
        "actions_v2.snapshot",
        "actions_v2.captured_binding",
        "actions_v2.rail_path",
    }


# AGENT SHALL VALIDATE RECORD test_v2_missing_optional_operands_block_runnable_read.
@pytest.mark.parametrize(
    "field", ["model_calls_ref", "environment_ref", "runner_evidence_ref"]
)
def test_v2_missing_optional_operands_block_runnable_read(tmp_path, field):
    from executable_trug.record import read_runnable

    builder, _ = v2_record(tmp_path, "model", "observation")
    assert read_runnable(builder.run).content_status == "available"
    member = builder.entries[-1]["extensions"][NAMESPACE]
    ref = member[field]
    (builder.run / "content/objects" / (ref["object_id"] + ".blob")).unlink()
    view = read_record(builder.run)
    assert view.head == builder.head and view.content_status == "content_lost"
    assert view.state is None and not view.values
    with pytest.raises(RecordError, match="content_lost"):
        read_runnable(builder.run)


# AGENT SHALL VALIDATE RECORD test_v2_action_kind_applicability_at_every_stage.
@pytest.mark.parametrize("kind", ["tool", "program", "person"])
@pytest.mark.parametrize(
    "stage", ["intent", "observation", "transition", "refusal", "halt"]
)
def test_v2_action_kind_applicability_at_every_stage(tmp_path, kind, stage):
    from executable_trug.actions_record import validate_payloads
    from executable_trug.content import verify_content
    from executable_trug.record import read_runnable

    builder, _ = v2_record(tmp_path, kind, "intent")
    if stage != "intent":
        builder.observation_v2({"answer": "λ"}, optional=True)
    if stage == "transition":
        builder.transition_v2()
    elif stage in {"refusal", "halt"}:
        entry = getattr(builder, stage)()
        entry["data"]["reason_code"] = "gate_result_invalid"
        if stage == "halt":
            entry["data"]["position"]["halt_reason"] = "gate_result_invalid"
        entry["extensions"][NAMESPACE] = clone(
            builder.entries[-2]["extensions"][NAMESPACE]
        )
        rewrite_last(builder, entry)
    assert read_runnable(builder.run).content_status == "available"
    entry = clone(builder.entries[-1])
    entry["extensions"][NAMESPACE]["model_calls_ref"] = builder.object({"calls": []})
    rewrite_last(builder, entry)
    _, values = verify_content(str(builder.run), builder.entries)
    # Exercise this stage itself, without the earlier context equality check
    # masking kind applicability on transitions and gate stops.
    with pytest.raises(RecordError, match="invalid_record_schema") as caught:
        validate_payloads(builder.entries, values)
    assert caught.value.evidence["field"] == "actions_v2.model_calls.applicability"
    if stage == "intent":
        with pytest.raises(RecordError, match="invalid_record_schema"):
            read_runnable(builder.run)
    assert caught.value.evidence["citations"]


# AGENT SHALL VALIDATE RECORD test_v2_inconsistent_retained_binds_is_schema_failure.
@pytest.mark.parametrize("bad_input", [{}, [], {"required": {}}])
def test_v2_inconsistent_retained_binds_is_schema_failure(
    tmp_path, monkeypatch, bad_input
):
    from test_actions_v2 import write_action

    from executable_trug import bindings
    from executable_trug.record import read_runnable

    entry, root, document = action_fixture(tmp_path / "install")
    edge = next(e for e in document["edges"] if e.get("id") == "bind-input")
    edge["properties"]["path"] = ["required", "value"]
    write_action(entry, document)
    published = snapshot.publish_snapshot(
        snapshot.capture_snapshot(entry, root, tmp_path / "store", actions_v2=True)
    )
    builder = RecordBuilder(tmp_path / "run")
    good_input = {"required": {"value": 7}}
    builder.start_v2(published, good_input)
    select_inputs = bindings.select_inputs
    with monkeypatch.context() as patch:
        patch.setattr(
            bindings,
            "select_inputs",
            lambda action, run_input, state: select_inputs(action, good_input, state),
        )
        builder.intent_v2()
    assert read_runnable(builder.run).content_status == "available"
    start, intent = clone(builder.entries)
    start["data"]["input_ref"] = builder.object(bad_input)
    start["digest"] = entry_digest(start)
    builder.write(start)
    intent["previous"] = start["digest"]
    rewrite_last(builder, intent)
    with pytest.raises(RecordError, match="invalid_record_schema") as caught:
        read_runnable(builder.run)
    assert caught.value.evidence["field"] == "actions_v2.bound_input"
    evidence = caught.value.evidence["binding_evidence"]
    assert evidence["binding"] == edge
    assert evidence["cause"] == "selected field missing or incompatible path"
    assert (
        "SPEC/SPEC-261005-actions-gates-and-step-protocol.md §§5,8"
        in evidence["citations"]
    )
    assert (
        "SPEC/SPEC-261005-actions-gates-and-step-protocol.md §§3,12"
        in caught.value.evidence["citations"]
    )
    assert (
        "SPEC/SPEC-261003-run-record.md §§3,5,10" in caught.value.evidence["citations"]
    )


# AGENT SHALL VALIDATE RECORD test_v2_response_state_failure_retains_evidence.
def test_v2_response_state_failure_retains_evidence(tmp_path):
    from executable_trug.content import decode_content

    builder, _ = v2_record(tmp_path, through="observation")
    assert read_record(builder.run).content_status == "available"
    entry = clone(builder.entries[-1])
    ref = entry["data"]["response_ref"]
    response = decode_content(
        (builder.run / "content/objects" / (ref["object_id"] + ".blob")).read_bytes(),
        ref["codec"],
    )
    response["state_patch"] = {"count": "invalid integer"}
    entry["data"]["response_ref"] = builder.object(response)
    rewrite_last(builder, entry)
    with pytest.raises(RecordError, match="invalid_record_schema") as caught:
        read_record(builder.run)
    assert caught.value.evidence["field"] == "actions_v2.response_state"
    assert caught.value.evidence["response_evidence"]["key"] == "count"
    assert (
        caught.value.evidence["response_evidence"]["failing_value"] == "invalid integer"
    )
    assert caught.value.evidence["response_evidence"]["diagnostics"]
    assert (
        "SPEC/SPEC-261003-run-record.md §§3,5,10" in caught.value.evidence["citations"]
    )


# AGENT developer SHALL IMPLEMENT FUNCTION run_pr6_mutations.
def run_pr6_mutations():
    """python tests/test_actions_record.py --mutations; no history/network dependency.

    Every test has a passing control in a disposable source copy. A kill requires
    pytest exit 1 and an actual failed test, never collection/import failure.
    Copies and pytest scratch are under TMPDIR and removed after every mutation.
    """
    import json
    import os
    import shutil
    import subprocess
    import sys
    import tempfile
    from pathlib import Path

    repo = Path(__file__).resolve().parents[1]
    scratch = Path(tempfile.mkdtemp(prefix="pr6-mutations-"))
    closed_test = "test_v2_extension_closed_fields_stage_nulls_and_core_agreement"
    endpoint_test = "test_v2_endpoint_and_every_nonnull_reference_verified"
    operand_test = "test_v2_reader_validates_recovered_operands_and_identity"
    mutations = [
        (
            "response-state-diagnostic",
            "test_v2_response_state_failure_retains_evidence",
            "actions_record.py",
            'response_evidence=getattr(\n                            exc, "evidence", getattr(exc, "detail", {})\n                        )',
            "response_evidence={}",
        ),
        (
            "all-stage-kind-applicability",
            "test_v2_action_kind_applicability_at_every_stage",
            "actions_record.py",
            'action.kind in {"model", "agent_program"}\n                or member["model_calls_ref"] is None',
            "True",
        ),
        (
            "retained-binding-diagnostic",
            "test_v2_inconsistent_retained_binds_is_schema_failure",
            "actions_record.py",
            "except BindingError as exc:\n                    raise RecordError(",
            "except BindingError as exc:\n                    raise exc\n                    raise RecordError(",
        ),
        (
            "missing-member",
            closed_test + " and missing_member",
            "actions_record.py",
            'check(not v2 or not mandatory or member is not None, "required_member")',
            'check(True, "required_member")',
        ),
        (
            "unknown-inline-payload",
            closed_test + " and unknown_field",
            "actions_record.py",
            'check(isinstance(member, dict) and set(member) == FIELDS, "fields")',
            'check(isinstance(member, dict), "fields")',
        ),
        (
            "invented-case",
            closed_test + " and case",
            "actions_record.py",
            "member[field] == getattr(selected, field) for field in SELECTION",
            "True for field in SELECTION",
        ),
        (
            "wrong-selected",
            closed_test + " and selected",
            "actions_record.py",
            'check(data["selected"] == (action.kind == "person"), "selected")',
            'check(True, "selected")',
        ),
        (
            "intent-stage-nulls",
            "test_v2_stage_specific_nulls_and_required_refs and intent and output_ref",
            "actions_record.py",
            "member[field] is None\n                for field in (",
            "True\n                for field in (",
        ),
        (
            "endpoint-bytes",
            operand_test + " and endpoint_digest",
            "actions_record.py",
            'data["capability_bytes_sha256"]\n                    == program.capabilities[action.endpoint].digest',
            "True",
        ),
        (
            "captured-endpoint-descriptor",
            endpoint_test + " and descriptor",
            "actions_record.py",
            "published = readmit_snapshot(",
            "published = cached_readmit_snapshot(",
        ),
        (
            "start-snapshot",
            operand_test + " and snapshot",
            "actions_record.py",
            'all(member[field] == binding[field] for field in ("rail_id", "snapshot_id"))',
            "True",
        ),
        (
            "intent-endpoint",
            operand_test + " and capability",
            "actions_record.py",
            'check(data["capability"] == action.endpoint, "capability")',
            'check(True, "capability")',
        ),
        (
            "recovered-input",
            operand_test + " and input and not retained_input",
            "actions_record.py",
            'json_equal(value(member["input_ref"]), expected_input)',
            "True",
        ),
        (
            "recovered-pre-state",
            operand_test + " and pre_state",
            "actions_record.py",
            'json_equal(\n                        value(member["pre_state_ref"]), value(prior["state_ref"])\n                    )',
            "True",
        ),
        (
            "recovered-output",
            operand_test + " and output",
            "actions_record.py",
            'json_equal(response["result"], value(member["output_ref"]))',
            "True",
        ),
        (
            "recovered-post-state",
            operand_test + " and post_state",
            "actions_record.py",
            'check(json_equal(post, value(member["post_state_ref"])), "post_state")',
            'check(True, "post_state")',
        ),
        (
            "optional-model-ref",
            endpoint_test + " and model_calls_ref",
            "content.py",
            "if observed != ref:",
            "if False:",
        ),
        (
            "optional-environment-ref",
            endpoint_test + " and environment_ref",
            "content.py",
            "if observed != ref:",
            "if False:",
        ),
        (
            "runner-evidence-ref",
            endpoint_test + " and runner_evidence_ref",
            "content.py",
            "if observed != ref:",
            "if False:",
        ),
        (
            "forged-content-length",
            operand_test + " and length",
            "content.py",
            "if observed != ref:",
            "if False:",
        ),
        (
            "erasure-reopens-execution",
            "test_v2_erasure_inspection_never_reopens_execution",
            "record.py",
            'if not self.maintenance and self.view.content_status != "available":',
            'if not self.maintenance and self.view.content_status not in {"available", "content_erased", "erasure_pending"}:',
        ),
        (
            "erasure-requires-deleted-operands",
            "test_v2_erasure_inspection_never_reopens_execution",
            "record.py",
            "if erasure is not None:\n            content_status = (",
            "if False:\n            content_status = (",
        ),
    ]
    # To disable snapshot verification without an installation fallback, use the
    # freshly admitted control's frozen Program solely in this disposable mutant.
    # Patch the readmit call by memoizing its first successful result; the test's
    # second read follows an actual captured byte edit across that identity gap.
    mutations.extend(
        [
            (
                "erasure-runnable-reader",
                "test_v2_erasure_inspection_never_reopens_execution",
                "record.py",
                'if view.content_status != "available":',
                'if view.content_status not in {"available", "content_erased", "erasure_pending"}:',
            ),
            (
                "invented-edge",
                closed_test + " and edge",
                "actions_record.py",
                'require(condition, "actions_v2." + field)',
                'require(condition or field in {"authored_routes", "available_routes.captured", "selection.captured", "transition.available_edge"}, "actions_v2." + field)',
            ),
            (
                "person-null-observation-link",
                closed_test + " and null_link and person",
                "actions_record.py",
                'check(entry["data"]["observation_digest"] is not None, "transition.observation")',
                'check(True, "transition.observation")',
            ),
            (
                "inline-reference",
                closed_test + " and inline",
                "actions_record.py",
                "validate_reference(member[field])",
                "pass",
            ),
            (
                "runner-evidence-operand-recovery",
                "test_v2_gate_replay_uses_recovered_operands_not_just_membership and runner_evidence",
                "actions_record.py",
                "selected = evaluate_gate(action, sources, available, edges)",
                (
                    "from types import SimpleNamespace\n"
                    "                    selected = SimpleNamespace(**{field: member[field] for field in SELECTION})"
                ),
            ),
            (
                "evaluated-selection",
                "test_v2_gate_replay_uses_recovered_operands_not_just_membership",
                "actions_record.py",
                "member[field] == getattr(selected, field) for field in SELECTION",
                "True for field in SELECTION",
            ),
        ]
    )
    results = []
    try:
        for name, test, file, before, after in mutations:
            copy = scratch / name
            shutil.copytree(
                repo / "src", copy / "src", ignore=shutil.ignore_patterns("__pycache__")
            )
            shutil.copytree(
                repo / "examples",
                copy / "examples",
                ignore=shutil.ignore_patterns("__pycache__"),
            )
            (copy / "tests").mkdir()
            for source in (repo / "tests").glob("*.py"):
                shutil.copyfile(source, copy / "tests" / source.name)
            env = dict(
                os.environ, PYTHONPATH=str(copy / "src"), PYTHONDONTWRITEBYTECODE="1"
            )
            env.pop("PYTEST_ADDOPTS", None)
            command = [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "tests/test_actions_record.py",
                "tests/test_record_read.py",
                "tests/test_record_erasure.py",
                "-k",
                test,
                "--basetemp=" + str(copy / "temp"),
            ]
            control = subprocess.run(
                command, cwd=copy, env=env, capture_output=True, text=True, check=False
            )
            (scratch / (name + ".control.log")).write_text(
                control.stdout + control.stderr
            )
            if control.returncode != 0:
                raise RuntimeError(f"control failed: {name}; {scratch}")
            path = copy / "src/executable_trug" / file
            source = path.read_text()
            if source.count(before) != 1:
                raise RuntimeError(f"mutation target not unique: {name}; {scratch}")
            source = source.replace(before, after)
            if name == "runner-evidence-operand-recovery":
                # Trust recorded selection without recovering gate operands;
                # retain authored/available-edge and selection equality checks.
                begin = source.index("                sources = {")
                end = source.index("                try:\n", begin)
                source = source[:begin] + source[end:]
            if name == "retained-binding-diagnostic":
                # Disable both translations so the original BindingError again
                # escapes into the reader's storage/layout classification.
                old = "except (ValueError, TypeError, KeyError, AttributeError) as exc:"
                assert source.count(old) == 1
                source = source.replace(
                    old, "except (TypeError, KeyError, AttributeError) as exc:"
                )
            if name == "recovered-pre-state":
                # The BINDS repair now rejects an unresolved forged pre-state
                # too. Disable all reads that validate this retained operand,
                # as a group, so this remains a disabling mutation.
                for old, new in (
                    (
                        'value(member["pre_state_ref"]),\n                    )',
                        'value(prior["state_ref"]),\n                    )',
                    ),
                    (
                        'request["pre_state"], value(member["pre_state_ref"])',
                        'request["pre_state"], value(prior["state_ref"])',
                    ),
                ):
                    assert source.count(old) == 1
                    source = source.replace(old, new)
            if name == "captured-endpoint-descriptor":
                source += "\n_cached = {}\ndef cached_readmit_snapshot(*args, **kwargs):\n    from .snapshot import readmit_snapshot\n    key = tuple(args)\n    if key not in _cached:\n        _cached[key] = readmit_snapshot(*args, **kwargs)\n    return _cached[key]\n"
            if name == "person-null-observation-link":
                # Disable the three layers together, reinstating the legacy
                # observation-free selected transition for a v2 person.
                old = '    if kind == "transition":\n        observation = history.get(data["observation_digest"])'
                assert source.count(old) == 1
                source = source.replace(
                    old,
                    '    if kind == "transition" and data["observation_digest"] is None:\n        return\n'
                    + old,
                )
                record_path = copy / "src/executable_trug/record.py"
                record_source = record_path.read_text()
                old = 'data["observation_digest"] == prior["pending_observation"]'
                assert record_source.count(old) == 1
                record_path.write_text(
                    record_source.replace(
                        old, '(v2 and data["observation_digest"] is None) or ' + old
                    )
                )
            path.write_text(source)
            mutant = subprocess.run(
                command, cwd=copy, env=env, capture_output=True, text=True, check=False
            )
            output = mutant.stdout + mutant.stderr
            (scratch / (name + ".mutant.log")).write_text(output)
            killed = (
                mutant.returncode == 1
                and "FAILED tests/" in output
                and "ERROR collecting" not in output
            )
            results.append(
                {
                    "mutation": name,
                    "test": test,
                    "control_exit": control.returncode,
                    "mutant_exit": mutant.returncode,
                    "killed": killed,
                }
            )
            print(json.dumps(results[-1]), flush=True)
            for directory, _, _ in os.walk(copy):
                Path(directory).chmod(0o700)
            shutil.rmtree(copy)
        (scratch / "report.json").write_text(json.dumps({"results": results}, indent=2))
        print("Mutation logs: " + str(scratch), flush=True)
        return 0 if all(result["killed"] for result in results) else 1
    except BaseException:
        print("Incomplete mutation evidence: " + str(scratch), flush=True)
        raise


if __name__ == "__main__":
    import sys

    if sys.argv[1:] != ["--mutations"]:
        raise SystemExit("usage: python tests/test_actions_record.py --mutations")
    raise SystemExit(run_pr6_mutations())
