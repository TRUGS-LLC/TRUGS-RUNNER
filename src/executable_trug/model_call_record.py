"""Gateway call content v1, retained in the existing private run store.

Wire captures remain byte objects. Engine envelopes name their nested references;
provider JSON stays opaque, so only declared storage positions are traversed.
"""

import math

from .admission import AdmissionError
from .content import decode_content, json_bytes
from .gates import json_equal
from .gateway_protocol import (
    PHASES,
    PROVIDERS,
    REASONS,
    STATUSES,
    VERSION,
    capture_bytes,
    validate_binding,
    validate_message,
)
from .json_codec import clone, loads
from .record_schema import RecordError, address, validate_reference
from .step_protocol import accept_model_response

CHECK_FIELDS = ("input_ref", "pre_state_ref", "post_state_ref", "output_ref")
GATEWAY_FIELDS = {
    "gateway_protocol_version",
    "gateway_instance_id",
    "binding_id",
    "run_id",
    "action_id",
    "attempt",
    "intent_digest",
}
CALL_FIELDS = {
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
EXECUTION_FIELDS = {
    "timeout_seconds",
    "elapsed_seconds",
    "spawned",
    "exit_code",
    "signal",
    "cancelled",
    "capture_complete",
    "truncated",
    "bytes_seen",
    "bytes_kept",
    "invocation_may_have_begun",
    "reported_model_absent",
    "observation_scope",
    "internal_model_calls",
    "phase",
    "reason_code",
    "provider_execution_ref",
}
# These layouts extend the existing reference-position table (Actions §12 S3).
REFERENCE_LAYOUTS = {
    "gateway-capture": (
        (("capture_ref",), "content", "Actions §12"),
        (("diagnostics_ref",), "gateway-diagnostics", "Actions §12"),
        (("final_capture_ref",), "content", "Actions §12"),
    ),
    "gateway-diagnostics": ((("received_ref",), "content", "Actions §12"),),
    "gateway-execution": ((("provider_execution_ref",), "content", "Actions §12"),),
}
CALL_REFERENCES = (
    (("calls", "*", "provider_request_ref"), "content", "Actions §12"),
    (("calls", "*", "provider_capture_ref"), "gateway-capture", "Actions §12"),
    (("calls", "*", "execution_ref"), "gateway-execution", "Actions §12"),
)


# AGENT developer SHALL IMPLEMENT FUNCTION normalized_response.
def normalized_response(raw, token):
    """Derive closed step v2 from exact provider task-answer bytes."""
    if raw is None:
        raise RecordError("step_response_incomplete")
    try:
        answer = loads(raw.decode("utf-8"), reject_duplicates=True)
    except (ValueError, UnicodeError) as exc:
        raise RecordError("step_response_invalid") from exc
    if (
        not isinstance(answer, dict)
        or "result" not in answer
        or set(answer) - {"result", "state_patch"}
        or ("state_patch" in answer and not isinstance(answer["state_patch"], dict))
    ):
        raise RecordError("step_response_invalid")
    return accept_model_response(
        json_bytes(
            {
                "step_protocol_version": 2,
                "invocation_token": token,
                "evidence_refs": {},
                **answer,
            }
        ),
        token,
        "final",
    )


# AGENT developer SHALL IMPLEMENT FUNCTION retain_gateway_call.
def retain_gateway_call(
    writer,
    binding,
    requested_model,
    task,
    *,
    checks,
    registration=None,
    completion=None,
    failure=None,
):
    """Publish available captures before returning the call envelope to its caller.

    The caller supplies its durable intent binding, known check references and a
    checked lease result or GatewayClientError. No runner advancement occurs.
    """
    validate_binding(binding)
    if not isinstance(checks, dict) or set(checks) != set(CHECK_FIELDS):
        raise ValueError("gateway_check_fields_required")
    for ref in checks.values():
        if ref is not None:
            validate_reference(ref)
    gateway = {
        key: binding[key] for key in ("run_id", "action_id", "attempt", "intent_digest")
    }
    gateway.update(
        gateway_protocol_version=VERSION, gateway_instance_id=None, binding_id=None
    )
    if registration is not None:
        validate_message(registration)
        if registration["kind"] != "registered" or registration["binding"] != binding:
            raise RecordError("gateway_unreachable", phase="registration")
        gateway.update(
            {key: registration[key] for key in ("gateway_instance_id", "binding_id")}
        )
    if completion is None and failure is not None:
        completion = failure.completion
    captures = {}
    if completion is not None:
        validate_message(completion)
        if (
            completion["kind"] != "completion"
            or registration is None
            or any(
                completion[key] != gateway[key]
                for key in ("gateway_instance_id", "binding_id")
            )
            or completion["requested_model"] != requested_model
        ):
            raise RecordError("gateway_unreachable", phase="completion")
        captures = {
            name: capture_bytes(raw) for name, raw in completion["captures"].items()
        }
    if completion is None and failure is None:
        raise ValueError("gateway_call_result_required")

    def object_value(value):
        return writer.object(json_bytes(value), "json-utf8-v1", "application/json")

    def captured(name):
        raw = captures.get(name)
        return None if raw is None else writer.object(raw)

    reason = failure.reason_code if failure is not None else completion["reason_code"]
    execution_raw = captures.get("execution")
    try:
        provider_execution = (
            {}
            if execution_raw is None
            else loads(execution_raw.decode("utf-8"), reject_duplicates=True)
        )
        if not isinstance(provider_execution, dict):
            provider_execution = {}
    except (ValueError, UnicodeError):
        provider_execution = {}
    execution = {name: provider_execution.get(name) for name in EXECUTION_FIELDS}
    execution.update(
        provider_execution_ref=captured("execution"),
        invocation_may_have_begun=(
            failure.invocation_may_have_begun
            if failure is not None
            else completion["invocation_may_have_begun"]
        ),
        capture_complete=False
        if failure is not None
        else completion["capture_complete"],
        reported_model_absent=completion is None
        or completion["reported_model"] is None,
        phase=failure.phase if failure is not None else "completion",
        reason_code=reason,
    )
    # Sol's external-call scope remains explicit even when its collector omitted it.
    provider_id = (
        failure.provider_id if completion is None else completion["provider_id"]
    )
    if provider_id == "sol":
        execution.update(
            observation_scope="external-codex-exec", internal_model_calls="unobserved"
        )
    diagnostics = None
    if failure is not None:
        diagnostics = object_value(
            {
                "reason_code": failure.reason_code,
                "phase": failure.phase,
                "diagnostic_code": failure.diagnostic_code,
                "received_ref": writer.object(failure.received),
                "bytes_seen": failure.bytes_seen,
                "truncated": failure.truncated,
            }
        )
    provider_capture_ref = None
    capture_ref = captured("provider_capture")
    final_capture_ref = captured("final_response")
    if (
        capture_ref is not None
        or diagnostics is not None
        or final_capture_ref is not None
    ):
        provider_capture_ref = object_value(
            {
                "capture_ref": capture_ref,
                "diagnostics_ref": diagnostics,
                "final_capture_ref": final_capture_ref,
            }
        )
    call = {
        **{key: binding[key] for key in ("action_id", "intent_digest", "attempt")},
        "provider_id": provider_id,
        "requested_model": requested_model,
        "attempted_model": requested_model,
        "reported_model": None if completion is None else completion["reported_model"],
        "token_usage": None if completion is None else clone(completion["token_usage"]),
        "status": "gateway_unreachable"
        if failure is not None
        else completion["status"],
        "provider_status": None
        if completion is None
        else completion["provider_status"],
        "fallback_cause": None,
        "request_ref": object_value(task),
        "provider_request_ref": captured("provider_request"),
        "raw_response_ref": captured("raw_response"),
        "provider_capture_ref": provider_capture_ref,
        "transport": "final",
        "final_response_ref": None,
        "execution_ref": None,
    }
    response = None
    final_raw = captures.get("final_response")
    if final_raw is not None:
        try:
            derived = normalized_response(
                captures.get("raw_response"), binding["invocation_token"]
            )
            supplied = accept_model_response(
                final_raw, binding["invocation_token"], "final"
            )
            if not json_equal(derived, supplied):
                raise RecordError("step_response_invalid")
            call["final_response_ref"] = object_value(derived)
            response = derived
        except AdmissionError:
            reason = reason or "model_route_disobedience"
        except RecordError as exc:
            reason = reason or exc.reason
    elif reason is None:
        reason = "step_response_incomplete"
    if (
        reason is None
        and call["reported_model"] is not None
        and call["reported_model"] != requested_model
    ):
        reason = "model_identity_mismatch"
    execution["reason_code"] = reason
    call["execution_ref"] = object_value(execution)
    evidence = {
        "schema_version": 1,
        "provenance": "model-gateway",
        "gateway": gateway,
        "calls": [call],
        "checks": clone(checks),
    }
    return (
        (None if reason else response),
        evidence,
        (RecordError(reason) if reason else None),
    )


# AGENT developer SHALL IMPLEMENT FUNCTION validate_gateway_calls.
def validate_gateway_calls(entry, history, member, action, evidence, value, check):
    from .actions_record import invocation_request

    check(
        set(evidence) == {"schema_version", "provenance", "gateway", "calls", "checks"},
        "model.fields",
    )
    check(
        type(evidence["schema_version"]) is int and evidence["schema_version"] == 1,
        "model.schema_version",
    )
    gateway = evidence["gateway"]
    check(
        isinstance(gateway, dict) and set(gateway) == GATEWAY_FIELDS,
        "model.gateway_fields",
    )
    check(
        type(gateway["gateway_protocol_version"]) is int
        and gateway["gateway_protocol_version"] == VERSION,
        "model.wire_version",
    )
    for key in ("gateway_instance_id", "binding_id"):
        check(
            gateway[key] is None
            or isinstance(gateway[key], str)
            and bool(gateway[key]),
            "model." + key,
        )
    check(
        (gateway["binding_id"] is None) == (gateway["gateway_instance_id"] is None),
        "model.binding_presence",
    )
    check(
        isinstance(evidence["calls"], list) and len(evidence["calls"]) == 1,
        "model.stop_first",
    )
    call = evidence["calls"][0]
    check(isinstance(call, dict) and set(call) == CALL_FIELDS, "model.call_fields")
    check(
        isinstance(evidence["checks"], dict)
        and set(evidence["checks"]) == set(CHECK_FIELDS),
        "model.check_fields",
    )
    check(
        evidence["checks"] == {field: member[field] for field in CHECK_FIELDS},
        "model.check_refs",
    )
    association = entry["data"].get("intent_digest")
    observation_digest = entry["data"].get("observation_digest") or entry["data"][
        "position"
    ].get("pending_observation")
    if association is None and observation_digest is not None:
        association = history[observation_digest]["data"]["intent_digest"]
    check(
        address(call["intent_digest"]) and call["intent_digest"] == association,
        "model.current_intent",
    )
    intent = history.get(association)
    check(
        intent is not None
        and intent["kind"] == "step_intent"
        and intent["data"]["node"] == action.id,
        "model.intent",
    )
    for key, expected in {
        "run_id": entry["run_id"],
        "action_id": action.id,
        "intent_digest": association,
        "attempt": intent["data"]["attempt"],
    }.items():
        check(
            gateway[key] == expected
            and (key != "attempt" or type(gateway[key]) is int),
            "model.gateway_" + key,
        )
        if key != "run_id":
            check(
                call[key] == expected and (key != "attempt" or type(call[key]) is int),
                "model.call_" + key,
            )
    check(
        call["requested_model"]
        == call["attempted_model"]
        == action.command_surface["model"]
        and call["fallback_cause"] is None,
        "model.selection",
    )
    check(
        call["provider_id"] is None or call["provider_id"] in PROVIDERS,
        "model.provider",
    )
    check(
        call["reported_model"] is None
        or isinstance(call["reported_model"], str)
        and bool(call["reported_model"]),
        "model.reported_model",
    )
    check(
        call["status"] in STATUSES and call["transport"] == "final",
        "model.status_transport",
    )
    check(
        call["provider_status"] is None or type(call["provider_status"]) in {str, int},
        "model.provider_status",
    )
    usage = call["token_usage"]
    check(
        usage is None
        or isinstance(usage, dict)
        and set(usage) <= {"input", "output", "total"}
        and all(type(n) is int and n >= 0 for n in usage.values()),
        "model.token_usage",
    )
    content = value(intent["data"]["request_ref"])
    request = invocation_request(content)
    for name in (
        "request_ref",
        "provider_request_ref",
        "raw_response_ref",
        "provider_capture_ref",
        "final_response_ref",
        "execution_ref",
    ):
        ref = call[name]
        if ref is not None:
            validate_reference(ref)
            value(ref)
    check(
        json_equal(value(call["request_ref"]), content["model_request"]),
        "model.request",
    )
    raw = None if call["raw_response_ref"] is None else value(call["raw_response_ref"])
    check(raw is None or isinstance(raw, bytes), "model.raw")
    execution = value(call["execution_ref"])
    check(
        isinstance(execution, dict) and set(execution) == EXECUTION_FIELDS,
        "model.execution_fields",
    )
    check(
        type(execution["invocation_may_have_begun"]) is bool
        and type(execution["capture_complete"]) is bool,
        "model.execution_state",
    )
    check(
        execution["reported_model_absent"] is (call["reported_model"] is None),
        "model.identity_absence",
    )
    check(
        execution["phase"] in PHASES
        and (execution["reason_code"] is None or execution["reason_code"] in REASONS),
        "model.execution_reason",
    )
    for name in ("timeout_seconds", "elapsed_seconds"):
        number = execution[name]
        check(
            number is None
            or type(number) in {int, float}
            and math.isfinite(number)
            and number >= 0,
            "model.execution_" + name,
        )
    for name in ("spawned", "cancelled", "truncated"):
        check(
            execution[name] is None or type(execution[name]) is bool,
            "model.execution_" + name,
        )
    for name in ("exit_code", "signal"):
        check(
            execution[name] is None or type(execution[name]) is int,
            "model.execution_" + name,
        )
    for name in ("bytes_seen", "bytes_kept"):
        counts = execution[name]
        check(
            counts is None
            or isinstance(counts, dict)
            and all(
                isinstance(key, str) and type(n) is int and n >= 0
                for key, n in counts.items()
            ),
            "model.execution_" + name,
        )
    if execution["provider_execution_ref"] is not None:
        provider_raw = value(execution["provider_execution_ref"])
        check(isinstance(provider_raw, bytes), "model.provider_execution")
        try:
            provider_execution = decode_content(provider_raw, "json-utf8-v1")
        except RecordError:
            provider_execution = None
        if isinstance(provider_execution, dict):
            for name in EXECUTION_FIELDS - {
                "provider_execution_ref",
                "invocation_may_have_begun",
                "capture_complete",
                "reported_model_absent",
                "phase",
                "reason_code",
                "observation_scope",
                "internal_model_calls",
            }:
                check(
                    json_equal(execution[name], provider_execution.get(name)),
                    "model.execution_" + name,
                )
    else:
        check(
            all(
                execution[name] is None
                for name in EXECUTION_FIELDS
                - {
                    "provider_execution_ref",
                    "invocation_may_have_begun",
                    "capture_complete",
                    "reported_model_absent",
                    "phase",
                    "reason_code",
                    "observation_scope",
                    "internal_model_calls",
                }
            ),
            "model.execution_absence",
        )
    if call["provider_id"] == "sol":
        check(
            execution["observation_scope"] == "external-codex-exec"
            and execution["internal_model_calls"] == "unobserved",
            "model.external_scope",
        )
    if call["provider_capture_ref"] is not None:
        capture = value(call["provider_capture_ref"])
        check(
            isinstance(capture, dict)
            and set(capture) == {"capture_ref", "diagnostics_ref", "final_capture_ref"},
            "model.capture_fields",
        )
        for name in ("capture_ref", "final_capture_ref"):
            if capture[name] is not None:
                check(isinstance(value(capture[name]), bytes), "model.capture_bytes")
        if capture["diagnostics_ref"] is not None:
            diagnostics = value(capture["diagnostics_ref"])
            check(
                isinstance(diagnostics, dict)
                and set(diagnostics)
                == {
                    "reason_code",
                    "phase",
                    "diagnostic_code",
                    "received_ref",
                    "bytes_seen",
                    "truncated",
                },
                "model.diagnostic_fields",
            )
            check(
                diagnostics["reason_code"] == "gateway_unreachable"
                and diagnostics["phase"] in PHASES
                and isinstance(diagnostics["diagnostic_code"], str),
                "model.diagnostic_code",
            )
            check(
                isinstance(value(diagnostics["received_ref"]), bytes)
                and type(diagnostics["bytes_seen"]) is int
                and diagnostics["bytes_seen"] >= 0
                and type(diagnostics["truncated"]) is bool,
                "model.diagnostic_capture",
            )
    if gateway["binding_id"] is None:
        check(
            call["status"] == "gateway_unreachable"
            and not execution["invocation_may_have_begun"],
            "model.unregistered",
        )
    if call["final_response_ref"] is not None:
        try:
            response = normalized_response(raw, request["invocation_token"])
        except (RecordError, AdmissionError) as exc:
            raise RecordError(
                "invalid_record_schema", field="actions_v2.model.raw_response"
            ) from exc
        check(
            json_equal(response, value(call["final_response_ref"])),
            "model.response_derivation",
        )
        check(
            call["provider_capture_ref"] is not None
            and capture["final_capture_ref"] is not None,
            "model.final_capture",
        )
        supplied = accept_model_response(
            value(capture["final_capture_ref"]), request["invocation_token"], "final"
        )
        check(json_equal(supplied, response), "model.gateway_normalization")
    accepted = (
        entry["kind"] in {"observation", "transition"} or observation_digest is not None
    )
    if accepted:
        check(
            call["status"] == "ok"
            and call["provider_id"] is not None
            and call["final_response_ref"] is not None
            and execution["capture_complete"]
            and execution["invocation_may_have_begun"]
            and execution["reason_code"] is None
            and (
                call["reported_model"] is None
                or call["reported_model"] == call["attempted_model"]
            ),
            "model.accepted_identity",
        )
        observation = (
            entry if entry["kind"] == "observation" else history[observation_digest]
        )
        check(
            call["final_response_ref"] == observation["data"]["response_ref"],
            "model.response_link",
        )
    elif entry["kind"] in {"refusal", "halt"}:
        reason = entry["data"]["reason_code"]
        if reason in REASONS:
            check(execution["reason_code"] == reason, "model.stop_reason")
            detail = value(entry["data"]["detail_ref"])
            check(
                detail["model_calls_ref"] == member["model_calls_ref"],
                "model.stop_detail",
            )
        if reason == "model_unavailable":
            check(call["status"] == "unavailable", "model.unavailable_status")
        if reason == "model_identity_mismatch":
            check(
                call["reported_model"] is not None
                and call["reported_model"] != call["attempted_model"],
                "model.mismatch_status",
            )
        if reason == "gateway_unreachable":
            check(
                call["status"] == "gateway_unreachable"
                and not execution["capture_complete"],
                "model.gateway_status",
            )
        if reason == "gateway_key_missing":
            check(
                call["provider_id"] is not None
                and not execution["invocation_may_have_begun"],
                "model.key_missing",
            )
        if reason == "model_call_failed":
            check(
                call["status"] in {"failed", "timed_out", "cancelled", "interrupted"},
                "model.failed_status",
            )
        if reason in {
            "step_response_incomplete",
            "step_response_invalid",
            "model_route_disobedience",
        }:
            derived_reason = None
            try:
                normalized_response(raw, request["invocation_token"])
                if (
                    call["provider_capture_ref"] is None
                    or capture["final_capture_ref"] is None
                ):
                    derived_reason = "step_response_incomplete"
                else:
                    supplied = accept_model_response(
                        value(capture["final_capture_ref"]),
                        request["invocation_token"],
                        "final",
                    )
                    if not json_equal(
                        supplied, normalized_response(raw, request["invocation_token"])
                    ):
                        derived_reason = "step_response_invalid"
            except AdmissionError:
                derived_reason = "model_route_disobedience"
            except RecordError as exc:
                derived_reason = exc.reason
            check(derived_reason == reason, "model.response_stop_derivation")
