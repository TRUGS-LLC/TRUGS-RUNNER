"""Read ordinary gateway-content records through the unchanged runner test seam.

No socket or provider is opened here. Fixtures supply captured wire bytes to the
record publisher; the existing runner writes intents, observations, gates/stops.
"""

import base64
import json
from pathlib import Path
from unittest.mock import patch

import pytest
from test_actions_v2 import action_fixture, write_action
from test_model_v2 import model_fixture, retained
from test_record_erasure import erase_confirmed, store_bytes

from executable_trug import maintenance, rail
from executable_trug.actions_record import NAMESPACE
from executable_trug.content import json_bytes, reference_key
from executable_trug.gateway_client import GatewayClientError
from executable_trug.gateway_protocol import CAPTURE_FIELDS, GatewayProtocolError
from executable_trug.gateway_transport import message
from executable_trug.model_call_record import retain_gateway_call
from executable_trug.record import read_record
from executable_trug.record_schema import RecordError

FIXTURES = Path(__file__).parent / "fixtures/model-gateway/captures.json"


# AGENT developer SHALL IMPLEMENT FUNCTION gateway_record.
def gateway_record(root, row):
    entry, install, document = action_fixture(root / "install", "model")
    write_action(entry, document)
    run = root / "run"
    start = rail.start(
        entry,
        install,
        "reviewed λ",
        run,
        snapshot_store=root / "store",
        actions_v2=True,
    )

    def captured_call(writer, node, intent, task, token, adapter=None):
        intent_entry = next(e for e in writer.view.entries if e["digest"] == intent)
        checks = {
            field: intent_entry["extensions"][NAMESPACE][field]
            for field in ("input_ref", "pre_state_ref", "post_state_ref", "output_ref")
        }
        binding = {
            "run_id": writer.view.entries[0]["run_id"],
            "action_id": node.id,
            "attempt": writer.view.position["invocations"][node.id],
            "intent_digest": intent,
            "invocation_token": token,
        }
        registration = message(
            "registered",
            gateway_instance_id="fixture-instance",
            binding_id="fixture-binding",
            attempt_socket="/fixture/attempt",
            binding=binding,
        )
        if row.get("failure"):
            failure = GatewayClientError(
                "completion" if row["failure"] == "lost" else "registration",
                invoked=row["failure"] == "lost",
                cause=GatewayProtocolError(
                    "incomplete_gateway_frame", b"partial-frame"
                ),
            )
            return retain_gateway_call(
                writer,
                binding,
                "offline-model",
                task,
                checks=checks,
                registration=registration if row["failure"] == "lost" else None,
                failure=failure,
            )
        captures = dict.fromkeys(CAPTURE_FIELDS)
        invoked = row["reason"] not in {"model_unavailable", "gateway_key_missing"}
        execution = {
            "timeout_seconds": 300,
            "elapsed_seconds": 0.01,
            "invocation_may_have_begun": invoked,
            "capture_complete": row["status"] != "timed_out",
            "truncated": False,
            "bytes_seen": {},
            "bytes_kept": {},
        }
        if row["status"] == "timed_out":
            execution.update(exit_code=-15, signal=15, spawned=True, cancelled=False)
        if invoked:
            captures.update(
                provider_request=json_bytes(
                    {"task": task, "response_schema": {"type": "object"}}
                ),
                provider_capture=json_bytes(
                    {
                        "provenance": "scripted-gateway-test",
                        "metadata": {"extra_metric": 9},
                        "stderr": "",
                        "events": "fixture-event\n",
                    }
                ),
            )
        captures["execution"] = json_bytes(execution)
        if row["raw"] is not None:
            captures["raw_response"] = row["raw"].encode()
        if row["final"]:
            captures["final_response"] = json_bytes(
                {
                    "step_protocol_version": 2,
                    "invocation_token": token,
                    "evidence_refs": {},
                    **json.loads(row["raw"]),
                }
            )
        completion = message(
            "completion",
            gateway_instance_id="fixture-instance",
            binding_id="fixture-binding",
            provider_id="local-vllm",
            requested_model="offline-model",
            attempted_model="offline-model",
            reported_model=row["reported_model"],
            status=row["status"],
            provider_status=row["provider_status"],
            token_usage=row["token_usage"],
            invocation_may_have_begun=invoked,
            capture_complete=execution["capture_complete"],
            reason_code=None if row["status"] == "ok" else row["reason"],
            captures={
                name: None if raw is None else base64.b64encode(raw).decode("ascii")
                for name, raw in captures.items()
            },
        )
        return retain_gateway_call(
            writer,
            binding,
            "offline-model",
            task,
            checks=checks,
            registration=registration,
            completion=completion,
        )

    with patch("executable_trug.model.call_model", captured_call):
        try:
            result = rail.continue_run(run, start["head"])
        except RecordError as exc:
            assert exc.reason == row["reason"]
            result = exc.evidence
    view = read_record(run)
    completion = next(
        e for e in reversed(view.entries) if e["kind"] in {"observation", "halt"}
    )
    evidence = retained(view, completion["extensions"][NAMESPACE]["model_calls_ref"])
    return run, result, view, completion, evidence


# AGENT developer SHALL IMPLEMENT FUNCTION gateway_records.
@pytest.fixture(scope="module")
def gateway_records(tmp_path_factory):
    rows = json.loads(FIXTURES.read_text())
    rows.update(
        missing={"failure": "missing", "reason": "gateway_unreachable"},
        lost={"failure": "lost", "reason": "gateway_unreachable"},
    )
    root = tmp_path_factory.mktemp("gateway-records")
    return {name: (row, gateway_record(root / name, row)) for name, row in rows.items()}


# AGENT SHALL VALIDATE RECORD test_gateway_record_preserves_each_field_and_absence.
def test_gateway_record_preserves_each_field_and_absence(gateway_records):
    for name, (row, (_, result, view, completion, evidence)) in gateway_records.items():
        assert set(evidence) == {
            "schema_version",
            "provenance",
            "gateway",
            "calls",
            "checks",
        }
        assert (
            evidence["schema_version"] == 1
            and evidence["provenance"] == "model-gateway"
        )
        call = evidence["calls"][0]
        assert set(call) == {
            "action_id",
            "intent_digest",
            "attempt",
            "provider_id",
            "requested_model",
            "attempted_model",
            "reported_model",
            "token_usage",
            "status",
            "provider_status",
            "fallback_cause",
            "request_ref",
            "provider_request_ref",
            "raw_response_ref",
            "provider_capture_ref",
            "transport",
            "final_response_ref",
            "execution_ref",
        }
        intent = next(e for e in view.entries if e["kind"] == "step_intent")
        assert call["action_id"] == "act" and call["intent_digest"] == intent["digest"]
        assert call["attempt"] == intent["data"]["attempt"] == 1
        assert call["requested_model"] == call["attempted_model"] == "offline-model"
        assert call["transport"] == "final" and call["fallback_cause"] is None
        assert evidence["gateway"] == {
            "gateway_protocol_version": 1,
            "gateway_instance_id": None if name == "missing" else "fixture-instance",
            "binding_id": None if name == "missing" else "fixture-binding",
            "run_id": completion["run_id"],
            "action_id": "act",
            "attempt": 1,
            "intent_digest": intent["digest"],
        }
        invoked = "failure" not in row and row["reason"] not in {
            "model_unavailable",
            "gateway_key_missing",
        }
        expected_references = {
            "request_ref": True,
            "provider_request_ref": invoked,
            "raw_response_ref": "failure" not in row and row["raw"] is not None,
            "provider_capture_ref": "failure" in row or invoked or row["final"],
            "final_response_ref": name in {"reported", "absent", "state_invalid"},
            "execution_ref": True,
        }
        for field, present in expected_references.items():
            assert (call[field] is not None) is present, (name, field)
        assert (
            retained(view, call["request_ref"])
            == retained(view, intent["data"]["request_ref"])["model_request"]
        )
        execution = retained(view, call["execution_ref"])
        assert execution["reason_code"] == (
            None if name == "state_invalid" else row["reason"]
        )
        if "failure" in row:
            assert (
                call["status"] == "gateway_unreachable" and call["provider_id"] is None
            )
            assert all(
                call[key] is None
                for key in (
                    "raw_response_ref",
                    "provider_request_ref",
                    "reported_model",
                    "token_usage",
                    "provider_status",
                    "final_response_ref",
                )
            )
            assert execution["invocation_may_have_begun"] is (name == "lost")
        else:
            assert (
                call["status"] == row["status"] and call["provider_id"] == "local-vllm"
            )
            for field in ("reported_model", "token_usage", "provider_status"):
                assert call[field] == row[field]
            assert execution["reported_model_absent"] is (row["reported_model"] is None)
            if row["raw"] is not None:
                assert retained(view, call["raw_response_ref"]) == row["raw"].encode()
            if invoked:
                assert retained(view, call["provider_request_ref"]) == json_bytes(
                    {
                        "task": retained(view, call["request_ref"]),
                        "response_schema": {"type": "object"},
                    }
                )
            if name == "timeout":
                assert execution["exit_code"] == -15 and execution["signal"] == 15
            assert (
                execution["internal_model_calls"] is None
                and execution["observation_scope"] is None
            )
        if row["reason"] is None:
            assert result["status"] == "terminal"
        else:
            assert (
                completion["kind"] == "halt"
                and completion["data"]["reason_code"] == row["reason"]
            )
        # Every absent execution observation remains null, rather than a default.
        assert execution["spawned"] is (True if name == "timeout" else None)


# AGENT SHALL VALIDATE RECORD test_gateway_record_links_intent_completion_and_nested_content.
def test_gateway_record_links_intent_completion_and_nested_content(gateway_records):
    for name, (_, (_, _, view, completion, evidence)) in gateway_records.items():
        member = completion["extensions"][NAMESPACE]
        call = evidence["calls"][0]
        assert evidence["checks"] == {
            field: member[field]
            for field in ("input_ref", "pre_state_ref", "post_state_ref", "output_ref")
        }
        assert evidence["checks"]["input_ref"] is not None
        assert evidence["checks"]["pre_state_ref"] is not None
        if completion["kind"] == "halt":
            assert (
                retained(view, completion["data"]["detail_ref"])["model_calls_ref"]
                == member["model_calls_ref"]
            )
        else:
            final = retained(view, call["final_response_ref"])
            assert final == {
                "step_protocol_version": 2,
                "invocation_token": final["invocation_token"],
                "evidence_refs": {},
                **json.loads(retained(view, call["raw_response_ref"])),
            }
            assert completion["data"]["response_ref"] == call["final_response_ref"]
            assert evidence["checks"] == {
                field: member[field]
                for field in (
                    "input_ref",
                    "pre_state_ref",
                    "post_state_ref",
                    "output_ref",
                )
            }
            transition = view.entries[-1]
            assert transition["data"]["observation_digest"] == completion["digest"]
            assert (
                transition["extensions"][NAMESPACE]["model_calls_ref"]
                == member["model_calls_ref"]
            )
            assert transition["extensions"][NAMESPACE]["selected_edge"] == "route"
            if name == "reported":
                assert view.state == {"count": 0}
        execution = retained(view, call["execution_ref"])
        if execution["provider_execution_ref"] is not None:
            assert (
                json.loads(retained(view, execution["provider_execution_ref"]))[
                    "timeout_seconds"
                ]
                == 300
            )
        if call["provider_capture_ref"] is not None:
            capture = retained(view, call["provider_capture_ref"])
            if capture["capture_ref"] is not None:
                assert (
                    json.loads(retained(view, capture["capture_ref"]))["provenance"]
                    == "scripted-gateway-test"
                )
            if capture["diagnostics_ref"] is not None:
                diagnostics = retained(view, capture["diagnostics_ref"])
                assert retained(view, diagnostics["received_ref"]) == b"partial-frame"
            if capture["final_capture_ref"] is not None:
                assert (
                    json.loads(retained(view, capture["final_capture_ref"]))[
                        "step_protocol_version"
                    ]
                    == 2
                )


# AGENT SHALL VALIDATE RECORD test_gateway_and_stage2_records_read_without_version_change.
def test_gateway_and_stage2_records_read_without_version_change(
    tmp_path, gateway_records
):
    views = [item[1][2] for item in gateway_records.values()]
    for frames in (False, True):
        run, head, stub, _ = model_fixture(tmp_path / str(frames), frames=frames)
        assert rail.continue_run(run, head, _model_adapter=stub)["status"] == "terminal"
        view = read_record(run)
        assert (
            retained(
                view, view.entries[-2]["extensions"][NAMESPACE]["model_calls_ref"]
            )["provenance"]
            == "scripted-local-test"
        )
        views.append(view)
    entry, install, document = action_fixture(
        tmp_path / "unconfigured-install", "model"
    )
    write_action(entry, document)
    run = tmp_path / "unconfigured"
    head = rail.start(
        entry,
        install,
        "reviewed λ",
        run,
        snapshot_store=tmp_path / "store",
        actions_v2=True,
    )["head"]

    # Reproduce the historical unconfigured producer through the private seam.
    # Ordinary production calls now retain a gateway_unreachable attempt instead.
    def unconfigured(requested, task, token, action):
        return {
            "status": "unavailable",
            "reported_model": None,
            "raw": b"",
            "transport": "final",
            "token_usage": None,
            "adapter": None,
        }

    with pytest.raises(RecordError, match="model_unavailable"):
        rail.continue_run(run, head, _model_adapter=unconfigured)
    view = read_record(run)
    assert (
        retained(view, view.entries[-1]["extensions"][NAMESPACE]["model_calls_ref"])[
            "provenance"
        ]
        == "unconfigured"
    )
    views.append(view)
    for view in views:
        assert view.entries[0]["data"]["step_protocol_version"] == 2
        assert all(entry["record_version"] == 1 for entry in view.entries)
        assert view.content_status == "available"


# AGENT SHALL VALIDATE RECORD test_gateway_call_content_erasure_uses_existing_run_scope.
def test_gateway_call_content_erasure_uses_existing_run_scope(gateway_records):
    _, (run, _, view, _, evidence) = gateway_records["reported"]
    _, (separate_run, _, _, _, _) = gateway_records["absent"]
    separate_before = store_bytes(separate_run)
    snapshot_store = Path(view.entries[0]["data"]["program"]["snapshot_store"])
    snapshot_before = store_bytes(snapshot_store)
    inspected = maintenance.inspect_record(run)
    references = {
        reference_key(ref)
        for ref in inspected["references"] + inspected["content_references"]
    }
    call = evidence["calls"][0]
    nested = [
        *retained(view, call["provider_capture_ref"]).values(),
        retained(view, call["execution_ref"])["provider_execution_ref"],
    ]
    assert all(reference_key(ref) in references for ref in nested if ref is not None)
    assert all(key in references for key in view.values)
    result = erase_confirmed(run, view.head, processes_stopped=True)
    assert result["content_status"] == "content_erased"
    assert not any(path.is_file() for path in (run / "content").rglob("*"))
    assert read_record(run).content_status == "content_erased"
    assert store_bytes(separate_run) == separate_before
    assert store_bytes(snapshot_store) == snapshot_before
