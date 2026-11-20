"""Runner operations through the separate offline gateway and retained content."""

import base64
import json
import socket
from pathlib import Path

import pytest
from test_actions_v2 import action_fixture, action_properties, write_action
from test_gateway_lifecycle import gateway, unix_socket_runtime  # noqa: F401
from test_model_v2 import retained

from executable_trug import authoring, rail
from executable_trug.actions_record import NAMESPACE
from executable_trug.content import json_bytes
from executable_trug.gateway_client import GatewayLease
from executable_trug.program import load_program
from executable_trug.record import OperationWriter, read_record
from executable_trug.record_schema import RecordError
from executable_trug.views import action_presentations


# AGENT developer SHALL IMPLEMENT FUNCTION model_run.
def model_run(tmp_path, *, kind="model"):
    entry, root, document = action_fixture(tmp_path / "install", kind)
    if kind == "model":
        action_properties(document)["command_surface"]["model"] = "exact-local"
        document["nodes"][0]["properties"]["fallback_models"] = ["fallback-model"]
    write_action(entry, document)
    program = load_program(entry, root, actions_v2=True)
    task = (
        action_presentations(
            program, program.nodes["act"], {"returns": {}}, "reviewed λ", {"count": 0}
        )["agent"]
        if kind == "model"
        else None
    )
    run = tmp_path / "run"
    start = rail.start(
        entry,
        root,
        "reviewed λ",
        run,
        snapshot_store=tmp_path / "store",
        actions_v2=True,
    )
    row = {
        "name": "runner",
        "model": "exact-local",
        "task": task,
        "raw": '{"result":7}',
        "reported_model": "exact-local",
        "token_usage": {"input": 3, "output": 1},
    }
    return run, start, row, entry, root


# AGENT developer SHALL IMPLEMENT FUNCTION call_evidence.
def call_evidence(run):
    view = read_record(run)
    entry = next(
        e for e in reversed(view.entries) if e["kind"] in {"observation", "halt"}
    )
    calls = retained(view, entry["extensions"][NAMESPACE]["model_calls_ref"])
    return view, entry, calls, calls["calls"][0]


@pytest.mark.usefixtures("unix_socket_runtime")
@pytest.mark.parametrize("result", [7, 8])
# AGENT SHALL VALIDATE RECORD test_model_gateway_call_observation_gate_and_retained_replay.
def test_model_gateway_call_observation_gate_and_retained_replay(
    tmp_path, monkeypatch, result
):
    run, start, row, _, _ = model_run(tmp_path)
    row["raw"] = json.dumps({"result": result})
    append = OperationWriter.append
    registrations = []
    original_init = GatewayLease.__init__

    def register(lease, control, binding, **kwargs):
        # The intent is already on disk at the registration boundary.
        entries = [
            json.loads(p.read_bytes())
            for p in sorted((run / "record/entries").glob("*.json"))
        ]
        assert entries[-1]["kind"] == "step_intent"
        assert entries[-1]["digest"] == binding["intent_digest"]
        original_init(lease, control, binding, **kwargs)
        registrations.append(dict(lease.registration))

    def pause(writer, kind, data, extensions=None):
        value = append(writer, kind, data, extensions)
        if kind == "observation":
            raise RuntimeError("retained observation")
        return value

    monkeypatch.setattr(GatewayLease, "__init__", register)
    monkeypatch.setattr(OperationWriter, "append", pause)
    with gateway(tmp_path, [row]) as daemon:
        with pytest.raises(RuntimeError, match="retained observation"):
            rail.continue_run(run, start["head"], gateway_socket=daemon.control)
        assert daemon.event("called")["task"] == row["task"]
        assert not Path(registrations[0]["attempt_socket"]).exists()
    monkeypatch.setattr(OperationWriter, "append", append)
    view, observation, calls, call = call_evidence(run)
    assert view.state == {"count": 0}
    assert retained(view, call["request_ref"]) == row["task"]
    assert retained(view, call["raw_response_ref"]) == row["raw"].encode()
    assert retained(view, call["final_response_ref"])["result"] == result
    assert call["token_usage"] == {"input": 3, "output": 1}
    assert call["reported_model"] == "exact-local"
    assert call["intent_digest"] == view.entries[1]["digest"]
    assert call["final_response_ref"] == observation["data"]["response_ref"]
    assert calls["checks"] == {
        f: observation["extensions"][NAMESPACE][f]
        for f in ("input_ref", "pre_state_ref", "post_state_ref", "output_ref")
    }
    # Continue with the daemon stopped and the old locator supplied again.
    if result == 7:
        assert (
            rail.continue_run(run, view.head, gateway_socket=daemon.control)["status"]
            == "terminal"
        )
    else:
        with pytest.raises(RecordError, match="gate_result_invalid"):
            rail.continue_run(run, view.head, gateway_socket=daemon.control)
    final = read_record(run)
    assert len(registrations) == 1
    assert final.state == view.state
    if result == 7:
        transition = final.entries[-1]
        assert transition["data"]["outcome"] == "done"
        assert (
            transition["extensions"][NAMESPACE]["model_calls_ref"]
            == observation["extensions"][NAMESPACE]["model_calls_ref"]
        )


@pytest.mark.usefixtures("unix_socket_runtime")
# AGENT SHALL VALIDATE RECORD test_interrupted_model_retry_retains_task_and_renews_gateway.
def test_interrupted_model_retry_retains_task_and_renews_gateway(tmp_path, monkeypatch):
    run, start, row, _, _ = model_run(tmp_path)
    registrations = []
    original_init = GatewayLease.__init__

    def register(lease, control, binding):
        entries = sorted((run / "record/entries").glob("*.json"))
        intent = json.loads(entries[-1].read_bytes())
        assert intent["kind"] == "step_intent"
        assert intent["digest"] == binding["intent_digest"]
        original_init(lease, control, binding)
        registrations.append(dict(lease.registration))

    monkeypatch.setattr(GatewayLease, "__init__", register)
    interrupted = dict(
        row,
        name="interrupted",
        status="interrupted",
        reason_code="step_response_incomplete",
        raw=None,
    )
    with gateway(tmp_path, [interrupted, row]) as daemon:
        with pytest.raises(RecordError, match="step_response_incomplete"):
            rail.continue_run(run, start["head"], gateway_socket=daemon.control)
        before = read_record(run)
        assert before.position["pending_intent"] is not None
        assert daemon.event("called")["task"] == row["task"]
        assert not Path(registrations[0]["attempt_socket"]).exists()
        with pytest.raises(RecordError, match="invocation_unresolved") as stopped:
            rail.continue_run(run, before.head, processes_stopped=True)
        assert stopped.value.evidence["detail"]["accepted_resolutions"] == [
            "retry",
            "abandon",
        ]
        before = read_record(run)
        result = rail.continue_run(
            run,
            before.head,
            processes_stopped=True,
            operator_choice="retry",
            gateway_socket=daemon.control,
        )
        assert result["status"] == "terminal" and result["work_used"] == 2
        assert daemon.event("called")["task"] == row["task"]
        assert not Path(registrations[1]["attempt_socket"]).exists()
    view = read_record(run)
    intents = [e for e in view.entries if e["kind"] == "step_intent"]
    assert [e["data"]["attempt"] for e in intents] == [1, 2]
    original, retry = [retained(view, e["data"]["request_ref"]) for e in intents]
    assert retry["operator_choice"] == "retry"
    assert retry["retry_of_intent_digest"] == intents[0]["digest"]
    assert original["model_request"] == retry["model_request"] == row["task"]
    first, second = original["invocation_request"], retry["invocation_request"]
    assert first["invocation_token"] != second["invocation_token"]
    assert {k: v for k, v in first.items() if k != "invocation_token"} == {
        k: v for k, v in second.items() if k != "invocation_token"
    }
    attempts = [
        retained(view, e["extensions"][NAMESPACE]["model_calls_ref"])
        for e in view.entries
        if e["kind"] in {"halt", "observation"} and NAMESPACE in e["extensions"]
    ]
    assert len(attempts) == len(registrations) == 2
    assert len({r["binding_id"] for r in registrations}) == 2
    assert len({r["attempt_socket"] for r in registrations}) == 2
    for intent, calls, registration in zip(intents, attempts, registrations):
        assert calls["gateway"]["binding_id"] == registration["binding_id"]
        assert calls["gateway"]["intent_digest"] == intent["digest"]
        assert calls["gateway"]["attempt"] == intent["data"]["attempt"]
        assert retained(view, calls["calls"][0]["request_ref"]) == row["task"]
        assert calls["calls"][0]["requested_model"] == "exact-local"


FAULTS = {
    "unavailable": (
        {
            "status": "unavailable",
            "reason_code": "model_unavailable",
            "raw": None,
            "invoked": False,
        },
        "model_unavailable",
    ),
    "key_missing": (
        {
            "status": "failed",
            "reason_code": "gateway_key_missing",
            "raw": None,
            "invoked": False,
        },
        "gateway_key_missing",
    ),
    "provider_failed": ({"mode": "failed", "raw": "partial"}, "model_call_failed"),
    "timeout": ({"mode": "wait"}, "model_call_failed"),
    "cancelled": (
        {
            "status": "cancelled",
            "reason_code": "model_call_failed",
            "execution": {"cancelled": True},
        },
        "model_call_failed",
    ),
    "signal": (
        {
            "status": "interrupted",
            "reason_code": "model_call_failed",
            "execution": {"exit_code": -15, "signal": 15},
        },
        "model_call_failed",
    ),
    "mismatch": ({"reported_model": "fallback-model"}, "model_identity_mismatch"),
    "absent_telemetry": (
        {"reported_model": None, "token_usage": None, "provider_status": None},
        None,
    ),
    "missing_final": ({"raw": None}, "step_response_incomplete"),
    "invalid": ({"raw": "{"}, "step_response_invalid"),
    "control": ({"raw": '{"result":{"route":"done"}}'}, "model_route_disobedience"),
    "state_invalid": (
        {"raw": '{"result":7,"state_patch":{"count":"bad"}}'},
        "state_result_invalid",
    ),
    "lost": ({"mode": "wait"}, "gateway_unreachable"),
}


@pytest.mark.usefixtures("unix_socket_runtime")
@pytest.mark.parametrize("fault", FAULTS)
# AGENT SHALL VALIDATE RECORD test_gateway_stops_preserve_refusal_evidence.
def test_gateway_stops_preserve_refusal_evidence(tmp_path, monkeypatch, fault):
    run, start, row, _, _ = model_run(tmp_path)
    changes, reason = FAULTS[fault]
    row.update(changes)
    with gateway(tmp_path, [row], timeout=0.3 if fault == "timeout" else 2) as daemon:
        if fault == "lost":
            dispatch = GatewayLease.dispatch

            def disconnect(lease, *args):
                dispatch(lease, *args)
                daemon.event("started")
                lease.attempt.shutdown(socket.SHUT_RDWR)

            monkeypatch.setattr(GatewayLease, "dispatch", disconnect)
        if reason:
            with pytest.raises(RecordError) as caught:
                rail.continue_run(run, start["head"], gateway_socket=daemon.control)
            assert caught.value.reason == reason
        else:
            assert (
                rail.continue_run(run, start["head"], gateway_socket=daemon.control)[
                    "status"
                ]
                == "terminal"
            )
        if fault == "timeout":
            daemon.event("started")
            daemon.event("stopped")
        elif fault == "lost":
            daemon.event("stopped")
        else:
            assert daemon.event("called")["model"] == "exact-local"
        assert list(daemon.runtime.iterdir()) == [Path(daemon.control)]
    view, entry, calls, call = call_evidence(run)
    execution = retained(view, call["execution_ref"])
    assert calls["provenance"] == "model-gateway"
    assert retained(view, call["request_ref"]) == row["task"]
    assert call["attempted_model"] == call["requested_model"] == "exact-local"
    assert call["fallback_cause"] is None
    assert calls["gateway"]["intent_digest"] == view.entries[1]["digest"]
    if reason:
        assert not any(e["kind"] in {"observation", "transition"} for e in view.entries)
        detail = retained(view, entry["data"]["detail_ref"])
        assert (
            detail["model_calls_ref"]
            == entry["extensions"][NAMESPACE]["model_calls_ref"]
        )
        assert execution["reason_code"] == (
            None if fault == "state_invalid" else reason
        )
        assert view.state == {"count": 0}
    if fault == "absent_telemetry":
        assert (
            call["reported_model"]
            is call["token_usage"]
            is call["provider_status"]
            is None
        )
        assert execution["reported_model_absent"] is True
    elif fault == "lost":
        assert execution["invocation_may_have_begun"] is True
        assert execution["capture_complete"] is False
        capture = retained(view, call["provider_capture_ref"])
        assert retained(view, capture["diagnostics_ref"])["phase"] == "completion"
    elif fault == "timeout":
        assert retained(view, call["raw_response_ref"]) == b"partial-answer\n"
        assert execution["capture_complete"] is False
        assert execution["exit_code"] < 0
    elif row.get("raw") is not None:
        assert retained(view, call["raw_response_ref"]) == row["raw"].encode()
    if fault == "signal":
        assert execution["signal"] == 15 and execution["exit_code"] == -15
    if fault == "cancelled":
        assert execution["cancelled"] is True
    if fault == "mismatch":
        assert call["reported_model"] == "fallback-model"
    if fault in {"key_missing", "unavailable"}:
        assert execution["invocation_may_have_begun"] is False


@pytest.mark.parametrize("locator", [None, "absent.sock"])
# AGENT SHALL VALIDATE RECORD test_gateway_absent_retains_request.
def test_gateway_absent_retains_request(tmp_path, locator):
    run, start, row, _, _ = model_run(tmp_path)
    with pytest.raises(RecordError, match="gateway_unreachable"):
        rail.continue_run(run, start["head"], gateway_socket=locator)
    view, entry, calls, call = call_evidence(run)
    assert calls["gateway"]["binding_id"] is None
    assert retained(view, call["request_ref"]) == row["task"]
    assert call["raw_response_ref"] is call["provider_id"] is None
    execution = retained(view, call["execution_ref"])
    assert execution["phase"] == "registration"
    assert execution["invocation_may_have_begun"] is False
    assert entry["data"]["reason_code"] == "gateway_unreachable"


# AGENT SHALL VALIDATE RECORD test_gateway_requests_only_requested_model.
@pytest.mark.usefixtures("unix_socket_runtime")
def test_gateway_requests_only_requested_model(tmp_path):
    run, start, row, _, _ = model_run(tmp_path)
    # Registry knows exact-local; the captured action requests a different model.
    # The provider's available row stays unused, rather than substituting it.
    entry, root, document = action_fixture(tmp_path / "other", "model")
    document["nodes"][0]["properties"]["fallback_models"] = ["exact-local"]
    write_action(entry, document)
    other = tmp_path / "unknown-run"
    head = rail.start(
        entry, root, "reviewed λ", other, snapshot_store=tmp_path / "other-store"
    )["head"]
    with gateway(tmp_path, [row]) as daemon:
        with pytest.raises(RecordError, match="model_unavailable"):
            rail.continue_run(other, head, gateway_socket=daemon.control)
        _, _, _, call = call_evidence(other)
        assert call["requested_model"] == call["attempted_model"] == "offline-model"
        assert call["provider_id"] is None and call["fallback_cause"] is None
        assert call["provider_request_ref"] is None
        assert (
            rail.continue_run(run, start["head"], gateway_socket=daemon.control)[
                "status"
            ]
            == "terminal"
        )
        assert daemon.event("called")["model"] == "exact-local"
    _, _, evidence, _ = call_evidence(run)
    assert evidence["gateway"]["binding_id"] is not None


@pytest.mark.parametrize(
    "operation", ["continue", "retry", "abandon", "person", "discussion"]
)
# AGENT SHALL VALIDATE RECORD test_gateway_operations_compare_complete_expected_head.
def test_gateway_operations_compare_complete_expected_head(
    tmp_path, monkeypatch, operation
):
    run, start, _, _, _ = model_run(
        tmp_path, kind="person" if operation == "person" else "model"
    )
    head = start["head"]
    if operation == "discussion":
        from test_discussion_v2 import discussion_fixture

        run, head, stub, _, _, _ = discussion_fixture(tmp_path / "discussion")
        head = rail.continue_run(run, head, _model_adapter=stub)["head"]
        head = rail.continue_run(
            run, head, person_input={"source": "person", "value": "DENY"}
        )["head"]
    before = {
        str(p.relative_to(run)): p.read_bytes() for p in run.rglob("*") if p.is_file()
    }

    def registration(*args, **kwargs):
        pytest.fail("registration occurred before stale-head comparison")

    monkeypatch.setattr(GatewayLease, "__init__", registration)
    options = {"gateway_socket": "/absent/control"}
    if operation in {"retry", "abandon"}:
        options["operator_choice"] = operation
        options["processes_stopped"] = True
    if operation == "person":
        options["person_input"] = {"accepted": True}
    for field, old in head.items():
        stale = dict(head)
        stale[field] = old + 1 if type(old) is int else "different"
        with pytest.raises(RecordError, match="stale_head"):
            rail.continue_run(run, stale, **options)
    assert before == {
        str(p.relative_to(run)): p.read_bytes() for p in run.rglob("*") if p.is_file()
    }


# AGENT SHALL VALIDATE RECORD test_gateway_authoring_and_cli_thread_locator.
def test_gateway_authoring_and_cli_thread_locator(tmp_path):
    from executable_trug.cli import main

    run, start, _, entry, root = model_run(tmp_path)
    locator = tmp_path / "missing.sock"
    # Public authoring wrappers retain the same durable production stop.
    result = authoring.run(
        entry,
        "reviewed λ",
        tmp_path / "auth-run",
        install_root=root,
        snapshot_store=tmp_path / "auth-store",
        gateway_socket=locator,
    )
    assert result["position"]["halt_reason"] == "gateway_unreachable"
    samples = [
        {
            "input": "reviewed λ",
            "person_inputs": [],
            "expected_routes": [],
            "expected_cursor": "act",
            "expected_stop_reason": "gateway_unreachable",
        }
    ]
    assert authoring.test_samples(
        entry, samples, install_root=root, gateway_socket=locator
    )["passed"]
    head_file, input_file, samples_file = (
        tmp_path / n for n in ("head.json", "input.json", "samples.json")
    )
    head_file.write_bytes(json_bytes(start["head"]))
    input_file.write_bytes(json_bytes("reviewed λ"))
    samples_file.write_bytes(json_bytes(samples))
    assert (
        main(
            [
                "continue",
                "--run-dir",
                str(run),
                "--expected-head",
                str(head_file),
                "--gateway-socket",
                str(locator),
            ]
        )
        == 2
    )
    assert (
        main(
            [
                "run",
                str(entry),
                "--run-dir",
                str(tmp_path / "cli-run"),
                "--input-file",
                str(input_file),
                "--snapshot-store",
                str(tmp_path / "cli-store"),
                "--gateway-socket",
                str(locator),
            ]
        )
        == 21
    )
    assert (
        main(
            [
                "test",
                str(entry),
                "--samples",
                str(samples_file),
                "--gateway-socket",
                str(locator),
            ]
        )
        == 0
    )


@pytest.mark.parametrize("outcome", ["ok", "cleanup_failed", "lost", "incomplete"])
# AGENT SHALL VALIDATE RECORD test_gateway_completion_publication_follows_lease_closure.
def test_gateway_completion_publication_follows_lease_closure(
    tmp_path, monkeypatch, outcome
):
    """Socket-free completion/closure paths complement the separate daemon tests."""
    from executable_trug.gateway_client import GatewayClientError
    from executable_trug.gateway_protocol import CAPTURE_FIELDS, GatewayProtocolError
    from executable_trug.gateway_transport import message

    run, start, row, _, _ = model_run(tmp_path)
    events = []

    class Lease:
        def __init__(self, locator, binding):
            self.binding = binding
            self.registration = message(
                "registered",
                gateway_instance_id="offline-instance",
                binding_id="offline-binding",
                binding=binding,
                attempt_socket="/offline/attempt",
            )
            self.dispatched = False

        def call(self, requested, task):
            assert requested == row["model"] and task == row["task"]
            self.dispatched = True
            events.append("call")
            if outcome in {"lost", "incomplete"}:
                raise GatewayClientError(
                    "completion",
                    invoked=True,
                    cause=GatewayProtocolError("incomplete_gateway_frame", b"partial"),
                )
            raw = row["raw"].encode()
            final = json_bytes(
                {
                    "step_protocol_version": 2,
                    "invocation_token": self.binding["invocation_token"],
                    "evidence_refs": {},
                    "result": 7,
                }
            )
            captures = dict.fromkeys(CAPTURE_FIELDS)
            for key, value in {
                "provider_request": json_bytes(task),
                "raw_response": raw,
                "final_response": final,
            }.items():
                captures[key] = base64.b64encode(value).decode()
            self.completion = message(
                "completion",
                gateway_instance_id="offline-instance",
                binding_id="offline-binding",
                provider_id="local-vllm",
                requested_model=requested,
                attempted_model=requested,
                reported_model=None,
                token_usage=None,
                provider_status=None,
                status="ok",
                reason_code=None,
                invocation_may_have_begun=True,
                capture_complete=outcome != "incomplete",
                captures=captures,
            )
            return self.completion

        def close(self, cause):
            events.append("closed")
            if outcome == "cleanup_failed":
                raise GatewayClientError(
                    "closure",
                    invoked=True,
                    completion=self.completion,
                    provider_id="local-vllm",
                    cause=GatewayProtocolError(
                        "gateway_cleanup_incomplete", b"closure"
                    ),
                )

    append = OperationWriter.append

    def publish(writer, kind, data, extensions=None):
        if kind in {"observation", "halt"}:
            assert events == ["call", "closed"]
        return append(writer, kind, data, extensions)

    monkeypatch.setattr("executable_trug.gateway_client.GatewayLease", Lease)
    monkeypatch.setattr(OperationWriter, "append", publish)
    if outcome == "ok":
        assert (
            rail.continue_run(run, start["head"], gateway_socket="/offline/control")[
                "status"
            ]
            == "terminal"
        )
    else:
        with pytest.raises(RecordError, match="gateway_unreachable"):
            rail.continue_run(run, start["head"], gateway_socket="/offline/control")
    view, entry, _, call = call_evidence(run)
    assert events == ["call", "closed"]
    if outcome == "cleanup_failed":
        detail = retained(view, entry["data"]["detail_ref"])
        assert (
            retained(view, detail["protocol_detail_ref"])["cleanup"]["phase"]
            == "closure"
        )
    if outcome == "ok":
        assert retained(view, call["final_response_ref"])["result"] == 7
        assert retained(view, call["execution_ref"])["reported_model_absent"]
