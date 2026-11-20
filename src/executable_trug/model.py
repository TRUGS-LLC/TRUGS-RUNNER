# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Runner model calls and retained checks, including the private test seam.

The operator supplies a gateway control locator on the production path. A Python
test driver may supply the historical adapter directly.
"""

from .admission import AdmissionError
from .content import json_bytes
from .json_codec import clone
from .person import retain_person_value, retained_person_value
from .record_schema import RecordError
from .step_protocol import accept_model_response

CITATIONS = [
    "SPEC/SPEC-261005-actions-gates-and-step-protocol.md §§4,7,9,11–12",
    "SPEC/SPEC-261006-oracle-and-receipt-contract.md",
]


# AGENT developer SHALL IMPLEMENT FUNCTION call_model.
def call_model(writer, node, intent, model_request, token, adapter=None):
    """Archive the single attempted call before interpreting any returned content."""
    if adapter is None:
        return call_gateway_model(writer, node, intent, model_request, token)
    requested = node.action.command_surface["model"]
    request_ref = (
        retain_person_value(writer, model_request, "discussion-call-request")
        if node.action.discussion
        else writer.object(
            json_bytes(model_request), "json-utf8-v1", "application/json"
        )
    )
    adapter_error = None
    try:
        reply = adapter(requested, clone(model_request), token, node.action)
    except RecordError as exc:
        if exc.reason not in {
            "scripted_model_exhausted",
            "scripted_model_request_mismatch",
        }:
            raise
        adapter_error = exc
        reply = {
            "status": exc.reason,
            "reported_model": None,
            "raw": json_bytes({"reason": exc.reason}),
            "transport": "final",
            "token_usage": None,
            "adapter": exc.evidence["adapter"],
        }
    if reply["adapter"] is not None:
        for label in ("source", "script"):
            identity = reply["adapter"][label]
            reply["adapter"][label + "_ref"] = writer.object(
                node.action.definitions[identity]
            )
    raw_ref = writer.object(reply["raw"])
    call = {
        "action_id": node.id,
        "intent_digest": intent,
        "requested_model": requested,
        "attempted_model": requested,
        "reported_model": reply["reported_model"],
        "status": reply["status"],
        "token_usage": reply["token_usage"],
        "fallback_cause": None,
        "request_ref": request_ref,
        "raw_response_ref": raw_ref,
        "transport": reply["transport"],
        "adapter": reply["adapter"],
        "final_response_ref": None,
    }
    evidence = {
        "provenance": "unconfigured"
        if reply["adapter"] is None
        else "scripted-local-test",
        "gateway": None,
        "calls": [call],
        "checks": {
            "input_ref": None,
            "pre_state_ref": None,
            "post_state_ref": None,
            "output_ref": None,
        },
    }
    error = None
    response = None
    if adapter_error is not None:
        error = RecordError(adapter_error.reason, citations=CITATIONS)
    elif reply["status"] == "unavailable":
        error = RecordError("model_unavailable", citations=CITATIONS)
    elif reply["reported_model"] != requested:
        error = RecordError("model_identity_mismatch", citations=CITATIONS)
    elif reply["status"] != "ok":
        error = RecordError("model_call_failed", citations=CITATIONS)
    else:
        try:
            response = accept_model_response(reply["raw"], token, reply["transport"])
            call["final_response_ref"] = (
                retain_person_value(writer, response, "response")
                if node.action.discussion
                else writer.object(
                    json_bytes(response), "json-utf8-v1", "application/json"
                )
            )
        except AdmissionError as exc:
            error = RecordError(
                "model_route_disobedience",
                finding=vars(exc.evidence),
                citations=CITATIONS,
            )
        except RecordError as exc:
            error = exc
    return response, evidence, error


# AGENT developer SHALL IMPLEMENT FUNCTION call_gateway_model.
def call_gateway_model(
    writer,
    node,
    intent,
    model_request,
    token,
    *,
    gateway_socket=None,
    before_dispatch=None,
):
    """Close the operation lease before publishing its checked completion."""
    from .actions_record import NAMESPACE, invocation_request
    from .gateway_client import GatewayClientError, GatewayLease
    from .gateway_protocol import GatewayProtocolError
    from .model_call_record import CHECK_FIELDS, retain_gateway_call

    intent_entry = next(
        e for e in reversed(writer.view.entries) if e["digest"] == intent
    )
    binding = {
        "run_id": writer.head["run_id"],
        "action_id": node.id,
        "attempt": intent_entry["data"]["attempt"],
        "intent_digest": intent,
        "invocation_token": token,
    }
    checks = {
        field: intent_entry["extensions"][NAMESPACE][field] for field in CHECK_FIELDS
    }
    requested = node.action.command_surface["model"]
    # The standalone request object is durable before registration/dispatch.
    model_request = clone(model_request)
    writer.object(json_bytes(model_request), "json-utf8-v1", "application/json")
    lease = registration = completion = failure = cleanup = operation_error = None
    try:
        if gateway_socket is None:
            raise GatewayClientError(
                "registration", cause=GatewayProtocolError("gateway_locator_absent")
            )
        lease = GatewayLease(gateway_socket, binding)
        registration = clone(lease.registration)
        if before_dispatch is not None:
            before_dispatch()
        completion = lease.call(requested, clone(model_request))
        # Check the operation's retained intent again after the transport gap.
        current = writer.view
        recorded = retained_person_value(
            current.values, intent_entry["data"]["request_ref"]
        )
        if (
            current.position["pending_intent"] != intent
            or intent_entry["digest"] != intent
            or intent_entry["data"]["node"] != binding["action_id"]
            or intent_entry["data"]["attempt"] != binding["attempt"]
            or current.head["run_id"] != binding["run_id"]
            or current.position["invocations"][node.id] != binding["attempt"]
            or invocation_request(recorded)["invocation_token"] != token
            or registration["binding"] != binding
            or lease.registration != registration
            or (
                completion["reason_code"] is None
                and (
                    completion["status"] != "ok"
                    or not completion["capture_complete"]
                    or not completion["invocation_may_have_begun"]
                )
            )
        ):
            raise GatewayClientError(
                "completion",
                invoked=lease.dispatched,
                completion=completion,
                provider_id=completion["provider_id"],
                cause=GatewayProtocolError("gateway_completion_incomplete"),
            )
    except GatewayClientError as exc:
        failure = exc
    except RecordError as exc:
        operation_error = exc
    finally:
        if lease is not None:
            try:
                lease.close("completed" if completion is not None else "refused")
            except GatewayClientError as exc:
                cleanup = exc
                if failure is None:
                    failure = exc
    if operation_error is not None:
        if cleanup is not None:
            operation_error.evidence["gateway_cleanup"] = {
                "phase": cleanup.phase,
                "diagnostic_code": cleanup.diagnostic_code,
                "received_hex": cleanup.received.hex(),
                "bytes_seen": cleanup.bytes_seen,
                "truncated": cleanup.truncated,
            }
        raise operation_error
    response, calls, error = retain_gateway_call(
        writer,
        binding,
        requested,
        model_request,
        checks=checks,
        registration=registration,
        completion=completion,
        failure=failure,
    )
    if error is not None:
        error.evidence["citations"] = CITATIONS
        if cleanup is not None:
            error.evidence["protocol_detail_ref"] = writer.object(
                json_bytes(
                    {
                        "cleanup": {
                            "phase": cleanup.phase,
                            "diagnostic_code": cleanup.diagnostic_code,
                            "received_hex": cleanup.received.hex(),
                            "bytes_seen": cleanup.bytes_seen,
                            "truncated": cleanup.truncated,
                        }
                    }
                ),
                "json-utf8-v1",
                "application/json",
            )
    return response, calls, error


# AGENT developer SHALL IMPLEMENT FUNCTION validate_calls.
def validate_calls(entry, history, member, action, value, check):
    """Replay archived call identity, raw transport, checks and captured provenance."""
    from .actions_record import invocation_request
    from .gates import json_equal
    from .gateway_protocol import REASONS
    from .identity import bytes_sha256

    evidence = value(member["model_calls_ref"])
    if entry["kind"] in {"refusal", "halt"} and entry["data"][
        "reason_code"
    ] in REASONS | {"state_result_invalid"}:
        detail = value(entry["data"]["detail_ref"])
        check(
            detail["model_calls_ref"] == member["model_calls_ref"], "model.stop_detail"
        )
    if evidence.get("provenance") == "model-gateway":
        from .model_call_record import validate_gateway_calls

        validate_gateway_calls(entry, history, member, action, evidence, value, check)
        return
    check(set(evidence) == {"provenance", "gateway", "calls", "checks"}, "model.fields")
    check(evidence["gateway"] is None, "model.no_gateway")
    check(
        evidence["provenance"] in {"unconfigured", "scripted-local-test"},
        "model.provenance",
    )
    check(
        isinstance(evidence["calls"], list) and len(evidence["calls"]) == 1,
        "model.stop_first",
    )
    call = evidence["calls"][0]
    check(
        set(call)
        == {
            "action_id",
            "intent_digest",
            "requested_model",
            "attempted_model",
            "reported_model",
            "status",
            "token_usage",
            "fallback_cause",
            "request_ref",
            "raw_response_ref",
            "transport",
            "adapter",
            "final_response_ref",
        },
        "model.call_fields",
    )
    association = entry["data"].get("intent_digest")
    observation_digest = entry["data"].get("observation_digest") or entry["data"][
        "position"
    ].get("pending_observation")
    if association is None and observation_digest is not None:
        association = history[observation_digest]["data"]["intent_digest"]
    check(call["intent_digest"] == association, "model.current_intent")
    check(
        isinstance(evidence["checks"], dict)
        and set(evidence["checks"])
        == {"input_ref", "pre_state_ref", "post_state_ref", "output_ref"},
        "model.check_fields",
    )
    intent = history.get(call["intent_digest"])
    check(
        intent is not None
        and intent["kind"] == "step_intent"
        and intent["data"]["node"] == action.id,
        "model.intent",
    )
    content = value(intent["data"]["request_ref"])
    request = invocation_request(content)
    check(
        call["action_id"] == action.id
        and call["requested_model"]
        == call["attempted_model"]
        == action.command_surface["model"]
        and call["fallback_cause"] is None,
        "model.selection",
    )
    check(
        json_equal(value(call["request_ref"]), content["model_request"]),
        "model.request",
    )
    raw = value(call["raw_response_ref"])
    check(isinstance(raw, bytes), "model.raw")
    adapter = call["adapter"]
    if evidence["provenance"] == "unconfigured":
        check(
            adapter is None and call["status"] == "unavailable" and raw == b"",
            "model.unconfigured",
        )
    else:
        check(
            isinstance(adapter, dict)
            and set(adapter)
            == {
                "source",
                "script",
                "source_ref",
                "script_ref",
                "source_sha256",
                "script_sha256",
                "row",
            },
            "model.adapter",
        )
        for label in ("source", "script"):
            source = value(adapter[label + "_ref"])
            check(
                adapter[label] in action.command_surface["files"]
                and source == action.definitions[adapter[label]]
                and bytes_sha256(source) == adapter[label + "_sha256"],
                "model.captured_" + label,
            )
        check(type(adapter["row"]) is int and adapter["row"] >= 0, "model.row")
        from .json_codec import loads

        rows = loads(
            value(adapter["script_ref"]).decode("utf-8"), reject_duplicates=True
        )["rows"]
        if call["status"] == "scripted_model_exhausted":
            check(adapter["row"] == len(rows), "model.exhausted")
        elif call["status"] == "scripted_model_request_mismatch":
            check(adapter["row"] < len(rows), "model.mismatch_row")
            row = rows[adapter["row"]]
            check(
                row["requested_model"] != call["requested_model"]
                or not json_equal(row["request"], content["model_request"]),
                "model.request_mismatch",
            )
        else:
            check(adapter["row"] < len(rows), "model.row_range")
            row = rows[adapter["row"]]
            check(
                row["requested_model"] == call["requested_model"]
                and json_equal(row["request"], content["model_request"])
                and row["status"] == call["status"]
                and row["reported_model"] == call["reported_model"]
                and json_equal(row["token_usage"], call["token_usage"])
                and row["transport"] == call["transport"],
                "model.script_row",
            )
            expected_raw = (
                row["raw"]
                .replace("$TOKEN", request["invocation_token"])
                .encode("utf-8")
            )
            check(raw == expected_raw, "model.script_raw")
        previous = {
            value(e["extensions"]["org.trugs.actions-gates-v2"]["model_calls_ref"])[
                "calls"
            ][0]["intent_digest"]
            for e in history.values()
            if e["extensions"]
            .get("org.trugs.actions-gates-v2", {})
            .get("model_calls_ref")
            is not None
            and e["data"].get("node", e["data"].get("from")) == action.id
        } - {call["intent_digest"]}
        check(adapter["row"] == len(previous), "model.progression")
    usage = call["token_usage"]
    check(
        usage is None
        or (
            isinstance(usage, dict)
            and set(usage) <= {"input", "output", "total"}
            and all(type(n) is int and n >= 0 for n in usage.values())
        ),
        "model.token_usage",
    )
    if entry["kind"] == "halt" and entry["data"]["reason_code"].startswith("model_"):
        reason = entry["data"]["reason_code"]
        if reason == "model_unavailable":
            check(call["status"] == "unavailable", "model.unavailable_status")
        elif reason == "model_identity_mismatch":
            check(
                call["status"] != "unavailable"
                and call["reported_model"] != call["attempted_model"],
                "model.mismatch_status",
            )
        check(
            all(ref is None for ref in evidence["checks"].values()),
            "model.failed_checks",
        )
    if entry["kind"] in {"observation", "transition"}:
        check(
            call["status"] == "ok"
            and call["reported_model"] == call["attempted_model"]
            and call["final_response_ref"] is not None,
            "model.accepted_identity",
        )
        try:
            response = accept_model_response(
                raw, request["invocation_token"], call["transport"]
            )
        except (RecordError, AdmissionError) as exc:
            raise RecordError(
                "invalid_record_schema",
                field="actions_v2.model.raw_response",
                citations=CITATIONS,
            ) from exc
        check(json_equal(response, value(call["final_response_ref"])), "model.response")
        observation = (
            entry
            if entry["kind"] == "observation"
            else history[entry["data"]["observation_digest"]]
        )
        check(
            call["final_response_ref"] == observation["data"]["response_ref"],
            "model.response_link",
        )
        check(
            evidence["checks"]
            == {
                field: member[field]
                for field in (
                    "input_ref",
                    "pre_state_ref",
                    "post_state_ref",
                    "output_ref",
                )
            },
            "model.check_refs",
        )
