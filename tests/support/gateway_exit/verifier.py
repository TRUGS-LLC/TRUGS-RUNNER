"""Independent retained-record checks. Imports no driver or provider implementation.

The reader verifies the full chain and nested content bytes. The snapshot is
read explicitly at its relocated store; original record locators stay intact.
Task, response, state, gate and provider evidence are then checked from those
retained values. Expectations are supplied by the caller, separately from a
previous report. No action executes during verification.
"""

import base64
import json
from contextlib import contextmanager
from pathlib import Path

from executable_trug.actions_record import NAMESPACE, REFS, invocation_request
from executable_trug.bindings import select_inputs
from executable_trug.content import json_bytes
from executable_trug.discussion import context_position, recorded_values
from executable_trug.gates import GateError, evaluate_gate, json_equal
from executable_trug.identity import bytes_sha256
from executable_trug.model import validate_calls
from executable_trug.person import retained_person_value
from executable_trug.program import available_routes
from executable_trug.record import head_of, read_record, resolved_position
from executable_trug.snapshot import readmit_snapshot
from executable_trug.step_protocol import candidate_state, validate_response

from .layout import digest, read_bytes

SOL_ARGV = [
    "<absolute-codex>",
    "exec",
    "--model",
    "<requested-model>",
    "--sandbox",
    "read-only",
    "--cd",
    "<fresh-empty-folder>",
    "--skip-git-repo-check",
    "--ephemeral",
    "--ignore-user-config",
    "--ignore-rules",
    "--output-schema",
    "<schema-file-outside-folder>",
    "--color",
    "never",
    "--json",
    "-",
]


# AGENT developer SHALL DEFINE RECORD checks.
class Checks:
    def __init__(self):
        self.rows = []
        self.incomplete = set()

    # AGENT developer SHALL IMPLEMENT FUNCTION equal.
    def equal(self, field, actual, expected):
        if field in self.incomplete:
            return False
        passed = json_equal(actual, expected)
        row = {"field": field, "status": "passed" if passed else "mismatch"}
        if not passed:
            # Reports describe the comparison without duplicating free-form output.
            row.update(
                actual_sha256=digest(
                    actual if isinstance(actual, bytes) else json_bytes(actual)
                ),
                expected_sha256=digest(
                    expected if isinstance(expected, bytes) else json_bytes(expected)
                ),
            )
        self.rows.append(row)
        return passed

    # AGENT developer SHALL IMPLEMENT FUNCTION absent.
    def absent(self, field, ref):
        self.rows.append({"field": field, "status": "absent", "source_ref": ref})

    # AGENT developer SHALL IMPLEMENT FUNCTION failed.
    def failed(self, field, exc):
        self.rows.append(
            {"field": field, "status": "mismatch", "error_type": type(exc).__name__}
        )

    @contextmanager
    # AGENT developer SHALL IMPLEMENT FUNCTION group.
    def group(self, field, dependent):
        """A decoder failure leaves independent comparisons runnable."""
        try:
            yield
        except Exception as exc:  # noqa: BLE001 - Report parser differences safely.
            self.failed(field, exc)
            for name in dependent:
                self.incomplete.add(name)
                self.rows.append(
                    {"field": name, "status": "incomplete", "cause": field}
                )


# AGENT developer SHALL IMPLEMENT FUNCTION value.
def value(view, ref):
    return None if ref is None else retained_person_value(view.values, ref)


# AGENT developer SHALL IMPLEMENT FUNCTION document.
def document(view, ref):
    raw = value(view, ref)
    return json.loads(raw) if isinstance(raw, bytes) else raw


# AGENT developer SHALL IMPLEMENT FUNCTION task_for.
def task_for(program, node, selected):
    action = node.action
    descriptor = json.loads(action.definitions[action.endpoint])
    return {
        "step": {"id": node.id, "operation": node.operation},
        "program": action.endpoint,
        "input": selected,
        "instructions": {
            field: {
                identity: action.definitions[identity].decode("utf-8")
                for identity in action.command_surface[field]
            }
            for field in ("skills", "instruction_files")
        },
        "prompt": descriptor.get("prompt"),
        "response_contract": descriptor.get("response_contract"),
    }


# AGENT developer SHALL IMPLEMENT FUNCTION provider_evidence.
def provider_evidence(
    view, call, task, checks, prefix, *, stopped=False, scripted=False
):
    provider = call["provider_id"]
    execution = value(view, call["execution_ref"])
    execution_fields = ["socket_removed"]
    if provider == "sol" and not scripted:
        execution_fields += [
            "argv",
            "version_check_exit",
            "version_check_drained",
            "empty_working_folder",
            "scope",
            "internal_calls",
            "codex_version.present",
            "executable_sha256.present",
            "child_pid.present",
            "stdin_complete",
            "pipes_drained",
            "events_complete",
            "temporary_removed",
            "exit_code",
        ]
    elif provider == "local-vllm" and not scripted:
        execution_fields += ["http_complete"]
    observed = {}
    with checks.group(
        prefix + ".execution_decode",
        [prefix + "." + field for field in execution_fields],
    ):
        decoded = document(view, execution["provider_execution_ref"]) or {}
        if not isinstance(decoded, dict):
            raise TypeError("provider execution object required")
        observed = decoded
    wrapper = value(view, call["provider_capture_ref"]) or {}
    capture_fields = ["reported_model_source", "usage_source", "answer_source"]
    if scripted:
        capture_fields = ["scripted_provenance"]
    elif provider == "sol":
        capture_fields += [
            "decoder_version",
            "decode_error",
            "event_vocabulary",
            "complete_jsonl",
            "completed_event",
            "provider_status_source",
        ]
    elif provider == "local-vllm":
        capture_fields += ["http_status"]
    capture = {}
    with checks.group(
        prefix + ".capture_decode", [prefix + "." + field for field in capture_fields]
    ):
        decoded = document(view, wrapper.get("capture_ref")) or {}
        if not isinstance(decoded, dict):
            raise TypeError("provider capture object required")
        capture = decoded
    provider_ran = (
        provider is not None
        and execution["invocation_may_have_begun"]
        and execution["provider_execution_ref"] is not None
    )
    if provider_ran or observed:
        checks.equal(prefix + ".socket_removed", observed.get("socket_removed"), True)
    if not provider_ran:
        for field in ("provider_request_ref", "raw_response_ref", "final_response_ref"):
            checks.equal(
                prefix + "." + field.removesuffix("_ref") + "_absent", call[field], None
            )
        for field in ("capture_ref", "final_capture_ref"):
            checks.equal(prefix + "." + field + "_absent", wrapper.get(field), None)
        for field in ("reported_model", "token_usage", "provider_status"):
            checks.equal(prefix + "." + field + "_absent", call[field], None)
        checks.equal(prefix + ".provider_capture_absent", capture, {})
        return observed
    for field in ("reported_model", "provider_status"):
        if call[field] is None:
            checks.absent(prefix + "." + field, call["provider_capture_ref"])
    for field in ("input", "output", "total"):
        if field not in (call["token_usage"] or {}):
            checks.absent(prefix + ".usage." + field, call["provider_capture_ref"])
    if scripted:
        checks.equal(
            prefix + ".scripted_provenance",
            capture.get("provenance"),
            "scripted-gateway-test",
        )
        checks.equal(
            prefix + ".scripted_task",
            document(view, call["provider_request_ref"]),
            task,
        )
        return observed
    request = None
    request_fields = ["prompt_task", "prompt_instruction", "schema"]
    if provider == "local-vllm":
        request_fields += ["request_model", "stream"]
    with checks.group(
        prefix + ".request_decode",
        [prefix + "." + field for field in request_fields],
    ):
        request = document(view, call["provider_request_ref"])
        if request is not None and not isinstance(request, dict):
            request = None
            raise ValueError("provider request object required")
    if request is None:
        checks.absent(prefix + ".provider_request", call["execution_ref"])
    if request is not None:
        with checks.group(
            prefix + ".prompt_decode",
            [prefix + ".prompt_task", prefix + ".prompt_instruction"],
        ):
            prompt = (
                request.get("prompt")
                if provider == "sol"
                else request["messages"][1]["content"]
            )
            prompt = json.loads(prompt)
            checks.equal(prefix + ".prompt_task", prompt.get("task"), task)
            checks.equal(
                prefix + ".prompt_instruction",
                prompt.get("instruction"),
                "Return only the task JSON object: required result and optional state_patch.",
            )
        contract = task["response_contract"]
        result_schema = (
            contract.get("result", contract)
            if isinstance(contract, dict)
            else contract
            if type(contract) is bool
            else {}
        )
        schema = {
            "type": "object",
            "required": ["result"],
            "additionalProperties": False,
            "properties": {"result": result_schema, "state_patch": {"type": "object"}},
        }
        if provider == "sol":
            schema["required"] = ["result", "state_patch"]
            schema["properties"]["state_patch"] = {"type": ["object", "null"]}
        with checks.group(prefix + ".schema_decode", [prefix + ".schema"]):
            schema_raw = (
                request.get("output_schema")
                if provider == "sol"
                else request["messages"][0]["content"].removeprefix(
                    "Return the task JSON object matching this output schema: "
                )
            )
            checks.equal(prefix + ".schema", json.loads(schema_raw), schema)
    if provider == "sol":
        checks.equal(prefix + ".argv", observed.get("argv_shape"), SOL_ARGV)
        checks.equal(
            prefix + ".version_check_exit", observed.get("version_check_exit_code"), 0
        )
        checks.equal(
            prefix + ".version_check_drained",
            observed.get("version_check_pipes_drained"),
            True,
        )
        checks.equal(
            prefix + ".empty_working_folder",
            observed.get("working_folder_initially_empty"),
            True,
        )
        checks.equal(
            prefix + ".scope", observed.get("observation_scope"), "external-codex-exec"
        )
        checks.equal(
            prefix + ".internal_calls",
            observed.get("internal_model_calls"),
            "unobserved",
        )
        for field in ("codex_version", "executable_sha256", "child_pid"):
            checks.equal(
                prefix + "." + field + ".present", observed.get(field) is not None, True
            )
        checks.equal(
            prefix + ".decoder_version",
            capture.get("decoder_version"),
            "codex-jsonl-v1",
        )
        if not stopped:
            for field in (
                "stdin_complete",
                "pipes_drained",
                "events_complete",
                "temporary_removed",
            ):
                checks.equal(prefix + "." + field, observed.get(field), True)
            checks.equal(prefix + ".exit_code", observed.get("exit_code"), 0)
            checks.equal(prefix + ".decode_error", capture.get("decode_error"), None)
        if capture.get("redacted"):
            checks.rows.append(
                {
                    "field": prefix + ".events_redacted",
                    "status": "omitted",
                    "source_ref": wrapper.get("capture_ref"),
                }
            )
            checks.equal(
                prefix + ".redacted_capture_incomplete",
                execution.get("capture_complete"),
                False,
            )
        events, partial, events_raw = [], False, None
        with checks.group(
            prefix + ".events_decode",
            [
                prefix + ".event_vocabulary",
                prefix + ".reported_model_source",
                prefix + ".provider_status_source",
                prefix + ".usage_source",
                prefix + ".answer_source",
            ],
        ):
            events_raw = base64.b64decode(
                capture.get("events_base64", ""), validate=True
            )
            for line in events_raw.splitlines():
                try:
                    event = json.loads(line)
                    if not isinstance(event, dict) or not isinstance(
                        event.get("type"), str
                    ):
                        raise TypeError("unsupported event structure")
                    events.append(event)
                except ValueError as exc:
                    partial = True
                    if not stopped:
                        checks.failed(prefix + ".provider_decode", exc)
                except TypeError as exc:
                    partial = True
                    checks.failed(prefix + ".provider_decode", exc)
        if events_raw is None:
            return observed
        vocabulary = {e.get("type") for e in events}
        allowed = {
            "thread.started",
            "turn.started",
            "item.started",
            "item.updated",
            "item.completed",
            "turn.completed",
            "turn.failed",
            "error",
        }
        checks.equal(prefix + ".event_vocabulary", vocabulary <= allowed, True)
        if not stopped:
            checks.equal(prefix + ".complete_jsonl", partial, False)
            checks.equal(
                prefix + ".completed_event", "turn.completed" in vocabulary, True
            )
        metadata = [
            e
            for e in events
            if e.get("type") in {"thread.started", "turn.started", "turn.completed"}
        ]
        models = [e["model"] for e in metadata if e.get("model") is not None]
        checks.equal(
            prefix + ".reported_model_source",
            call["reported_model"],
            models[-1] if models else None,
        )
        status_events = [
            e["type"]
            for e in events
            if e.get("type") in {"turn.completed", "turn.failed", "error"}
        ]
        checks.equal(
            prefix + ".provider_status_source",
            call["provider_status"],
            status_events[-1] if status_events else None,
        )
        with checks.group(prefix + ".usage_decode", [prefix + ".usage_source"]):
            usage = next((e["usage"] for e in reversed(metadata) if "usage" in e), None)
            expected_usage = (
                None
                if usage is None
                else {
                    target: usage[source]
                    for source, target in (
                        ("input_tokens", "input"),
                        ("output_tokens", "output"),
                        ("total_tokens", "total"),
                    )
                    if source in usage
                }
            )
            checks.equal(prefix + ".usage_source", call["token_usage"], expected_usage)
        with checks.group(prefix + ".answer_decode", [prefix + ".answer_source"]):
            answers = [
                e["item"]["text"].encode()
                for e in events
                if e.get("type") == "item.completed"
                and e.get("item", {}).get("type") == "agent_message"
            ]
            if answers:
                answer = answers[-1]
                # Collection failures retain the original bytes. A later
                # identity stop still follows successful answer collection.
                collected = (
                    observed.get("exit_code") == 0
                    and observed.get("diagnostic_code") is None
                    and call["provider_status"] not in {"error", "turn.failed"}
                    and observed.get("events_complete") is True
                    and observed.get("stdin_complete") is True
                )
                if collected:
                    try:
                        decoded = json.loads(answer)
                    except ValueError:
                        decoded = None
                    if (
                        isinstance(decoded, dict)
                        and decoded.get("state_patch", False) is None
                    ):
                        del decoded["state_patch"]
                        answer = json_bytes(decoded)
                checks.equal(
                    prefix + ".answer_source",
                    value(view, call["raw_response_ref"]),
                    answer,
                )
    elif provider == "local-vllm":
        if request is not None:
            checks.equal(
                prefix + ".request_model", request.get("model"), call["attempted_model"]
            )
            checks.equal(prefix + ".stream", request.get("stream"), False)
        checks.equal(
            prefix + ".http_status", capture.get("http_status"), call["provider_status"]
        )
        if not stopped:
            checks.equal(
                prefix + ".http_complete", observed.get("http_body_complete"), True
            )
            checks.equal(prefix + ".http_success", call["provider_status"], 200)
        if capture.get("body_base64") is not None:
            body = None
            with checks.group(
                prefix + ".body_decode",
                [
                    prefix + ".reported_model_source",
                    prefix + ".usage_source",
                    prefix + ".answer_source",
                ],
            ):
                body = json.loads(
                    base64.b64decode(capture["body_base64"], validate=True)
                )
                if not isinstance(body, dict):
                    body = None
                    raise TypeError("HTTP body object required")
            if body is None:
                return observed
            checks.equal(
                prefix + ".reported_model_source",
                call["reported_model"],
                body.get("model"),
            )
            with checks.group(prefix + ".usage_decode", [prefix + ".usage_source"]):
                usage = body.get("usage")
                expected_usage = (
                    None
                    if usage is None
                    else {
                        target: usage[source]
                        for source, target in (
                            ("prompt_tokens", "input"),
                            ("completion_tokens", "output"),
                            ("total_tokens", "total"),
                        )
                        if source in usage
                    }
                )
                checks.equal(
                    prefix + ".usage_source", call["token_usage"], expected_usage
                )
            with checks.group(prefix + ".answer_decode", [prefix + ".answer_source"]):
                if body.get("choices"):
                    checks.equal(
                        prefix + ".answer_source",
                        value(view, call["raw_response_ref"]),
                        body["choices"][0]["message"]["content"].encode(),
                    )
    return observed


# AGENT developer SHALL IMPLEMENT FUNCTION verify.
def verify(directory, expected):
    directory = Path(directory).resolve()
    checks = Checks()
    calls, accounted = [], []
    try:
        view = read_record(
            directory / "run", verify_payloads=True, validate_actions=False
        )
        checks.equal(
            "record.full_chain_and_content",
            view.chain_integrity is True and view.content_status == "available",
            True,
        )
        checks.equal("record.staging", list(view.unpublished_tail), [])
        start = view.entries[0]
        binding = start["data"]["program"]
        published = readmit_snapshot(
            directory / "snapshots", binding["snapshot_id"], actions_v2=True
        )
        program = published.programs[binding["rail_path"]]
        for field in ("rail_id", "rail_l1", "rail_bytes_sha256"):
            checks.equal("snapshot." + field, getattr(program, field), binding[field])
        raw = read_bytes(published.tree / binding["rail_path"])
        checks.equal("snapshot.bytes", bytes_sha256(raw), binding["rail_bytes_sha256"])
        checks.equal("start.input", view.input, expected["input"])
        checks.equal(
            "start.state",
            value(view, start["data"]["position"]["state_ref"]),
            dict(program.initial_state),
        )
        history, tokens, stopped_intents, seen_calls = {}, set(), set(), set()
        prior = resolved_position(start)
        observed_count = 0
        for entry in view.entries:
            kind, data = entry["kind"], entry["data"]
            prefix = str(entry["seq"])
            accounted.append({"seq": entry["seq"], "kind": kind})
            member = entry["extensions"].get(NAMESPACE)
            try:
                if member is not None:
                    node = program.nodes[data.get("from", data.get("node"))]
                    action = node.action
                    recorded = (
                        recorded_values(
                            action, list(history.values()), lambda ref: value(view, ref)
                        )
                        if history
                        else None
                    )
                    route_position = context_position(prior, recorded)
                    selected = select_inputs(
                        action,
                        view.input,
                        value(view, member["pre_state_ref"]),
                        recorded=recorded,
                    )
                    checks.equal(
                        prefix + ".bound_input",
                        value(view, member["input_ref"]),
                        selected,
                    )
                    checks.equal(prefix + ".gate_id", member["gate_id"], action.gate_id)
                    checks.equal(
                        prefix + ".snapshot_id",
                        member["snapshot_id"],
                        binding["snapshot_id"],
                    )
                    if kind == "step_intent":
                        content = value(view, data["request_ref"])
                        request = invocation_request(content)
                        token = request["invocation_token"]
                        checks.equal(prefix + ".fresh_token", token not in tokens, True)
                        tokens.add(token)
                        checks.equal(
                            prefix + ".endpoint_bytes",
                            data["capability_bytes_sha256"],
                            program.capabilities[action.endpoint].digest,
                        )
                        checks.equal(
                            prefix + ".request_identity",
                            [request["action_id"], request["action_kind"]],
                            [node.id, action.kind],
                        )
                        checks.equal(
                            prefix + ".request_surface",
                            request["surface"],
                            dict(action.command_surface),
                        )
                        checks.equal(
                            prefix + ".request_input", request["input"], selected
                        )
                        checks.equal(
                            prefix + ".pre_state",
                            value(view, member["pre_state_ref"]),
                            value(view, prior["state_ref"]),
                        )
                        if action.kind == "model":
                            checks.equal(
                                prefix + ".agent_task",
                                content["model_request"],
                                task_for(program, node, selected),
                            )
                    if member["model_calls_ref"] is not None:
                        evidence = value(view, member["model_calls_ref"])
                        checks.equal(
                            prefix + ".gateway_provenance",
                            evidence.get("provenance"),
                            "model-gateway",
                        )
                        # Engine's complete call-content check adds nested-reference,
                        # attribution and normalization checks to the independent task oracle.
                        validate_calls(
                            entry,
                            history,
                            member,
                            action,
                            lambda ref: value(view, ref),
                            lambda condition, field, prefix=prefix: checks.equal(
                                prefix + "." + field, bool(condition), True
                            ),
                        )
                        if kind != "transition":
                            for call in evidence["calls"]:
                                if call["intent_digest"] in seen_calls:
                                    continue
                                seen_calls.add(call["intent_digest"])
                                intent = history[call["intent_digest"]]
                                task = value(view, intent["data"]["request_ref"])[
                                    "model_request"
                                ]
                                checks.equal(
                                    prefix + ".exact_task",
                                    value(view, call["request_ref"]),
                                    task,
                                )
                                checks.equal(
                                    prefix + ".provider",
                                    call["provider_id"],
                                    expected["provider"]
                                    if expected.get("reason") != "model_unavailable"
                                    else None,
                                )
                                checks.equal(
                                    prefix + ".requested_model",
                                    call["requested_model"],
                                    expected["model"],
                                )
                                checks.equal(
                                    prefix + ".attempted_model",
                                    call["attempted_model"],
                                    expected["model"],
                                )
                                checks.equal(
                                    prefix + ".call_status",
                                    call["status"],
                                    expected.get("call_status", "ok"),
                                )
                                checks.equal(
                                    prefix + ".no_fallback",
                                    call["fallback_cause"],
                                    None,
                                )
                                if (
                                    kind in {"halt", "refusal"}
                                    and expected.get("reason")
                                    == "model_identity_mismatch"
                                ):
                                    checks.equal(
                                        prefix + ".reported_model",
                                        call["reported_model"] is not None
                                        and not json_equal(
                                            call["reported_model"],
                                            call["attempted_model"],
                                        ),
                                        True,
                                    )
                                    checks.equal(
                                        prefix + ".observation_after_stop",
                                        any(
                                            e["kind"] == "observation"
                                            and e["data"]["intent_digest"]
                                            == call["intent_digest"]
                                            for e in view.entries
                                        ),
                                        False,
                                    )
                                elif call["reported_model"] is not None:
                                    checks.equal(
                                        prefix + ".reported_model",
                                        call["reported_model"],
                                        call["attempted_model"],
                                    )
                                if kind in {"halt", "refusal"}:
                                    stopped_intents.add(call["intent_digest"])
                                try:
                                    execution = provider_evidence(
                                        view,
                                        call,
                                        task,
                                        checks,
                                        prefix,
                                        stopped=kind in {"halt", "refusal"},
                                        scripted=expected.get("scripted", False),
                                    )
                                except Exception as exc:  # noqa: BLE001 - Keep checking observation and gate evidence.
                                    checks.failed(prefix + ".provider_decode", exc)
                                    execution = (
                                        document(
                                            view,
                                            value(view, call["execution_ref"])[
                                                "provider_execution_ref"
                                            ],
                                        )
                                        or {}
                                    )
                                calls.append(
                                    {
                                        "call_ref": member["model_calls_ref"],
                                        "binding": evidence["gateway"],
                                        "execution": execution,
                                        "reported_model": call["reported_model"],
                                        "token_usage": call["token_usage"],
                                        "status": call["status"],
                                        "provider_status": call["provider_status"],
                                        "provider_id": call["provider_id"],
                                        "capture_ref": call["provider_capture_ref"],
                                        "reason_code": value(
                                            view, call["execution_ref"]
                                        )["reason_code"],
                                    }
                                )
                    if kind == "observation":
                        intent = history[data["intent_digest"]]
                        content = value(view, intent["data"]["request_ref"])
                        token = invocation_request(content)["invocation_token"]
                        response = value(view, data["response_ref"])
                        validate_response(response, token)
                        checks.equal(
                            prefix + ".observation_after_stop",
                            data["intent_digest"] in stopped_intents,
                            False,
                        )
                        checks.equal(
                            prefix + ".output",
                            value(view, member["output_ref"]),
                            response["result"],
                        )
                        oracle_outputs = expected.get("outputs", {})
                        if "observations" in expected:
                            oracle = expected["observations"][observed_count]
                            checks.equal(
                                prefix + ".oracle_action", node.id, oracle["action"]
                            )
                            oracle_outputs = {node.id: oracle["result"]}
                        observed_count += 1
                        checks.equal(
                            prefix + ".task_oracle_present",
                            node.id in oracle_outputs,
                            True,
                        )
                        if node.id in oracle_outputs:
                            checks.equal(
                                prefix + ".task_oracle",
                                response["result"],
                                oracle_outputs[node.id],
                            )
                        post = candidate_state(
                            program,
                            node,
                            value(view, member["pre_state_ref"]),
                            response,
                            published.tree,
                            token=token,
                        )
                        checks.equal(
                            prefix + ".atomic_post_state",
                            value(view, member["post_state_ref"]),
                            post,
                        )
                        if action.kind == "person":
                            checks.equal(
                                prefix + ".exact_person",
                                response["result"],
                                content["person_submission"]["value"],
                            )
                    gate_stop = kind in {"halt", "refusal"} and data[
                        "reason_code"
                    ].startswith("gate_")
                    if gate_stop:
                        observation = history[prior["pending_observation"]]
                        original = observation["extensions"][NAMESPACE]
                        checks.equal(
                            prefix + ".gate_stop.retained_operands",
                            {field: member[field] for field in ("gate_id", *REFS)},
                            {field: original[field] for field in ("gate_id", *REFS)},
                        )
                    if kind == "transition" or gate_stop:
                        available = {
                            c["edge"]
                            for c in action.gate["cases"]
                            if c["outcome"] in available_routes(node, route_position)
                        }
                        checks.equal(
                            prefix + ".available_edges",
                            sorted(member["available_routes"]),
                            sorted(available),
                        )
                        sources = {
                            "result": value(view, member["output_ref"]),
                            "person_input": value(view, member["output_ref"])
                            if action.kind == "person"
                            else None,
                            "input": selected,
                            "pre_state": value(view, member["pre_state_ref"]),
                            "post_state": value(view, member["post_state_ref"]),
                            "runner_evidence": value(
                                view, member["runner_evidence_ref"]
                            ),
                        }
                        gate, failure = None, None
                        try:
                            gate = evaluate_gate(
                                action,
                                sources,
                                available,
                                {c["edge"] for c in action.gate["cases"]},
                            )
                        except GateError as exc:
                            if not gate_stop:
                                raise
                            failure = exc
                        if gate_stop:
                            checks.equal(
                                prefix + ".gate_stop.failed", failure is not None, True
                            )
                            checks.equal(
                                prefix + ".gate_stop.reason",
                                failure.reason if failure else None,
                                data["reason_code"],
                            )
                            detail = value(view, data["detail_ref"])
                            checks.equal(
                                prefix + ".gate_stop.evidence",
                                {
                                    key: val
                                    for key, val in detail.items()
                                    if key != "citations"
                                },
                                failure.evidence if failure else None,
                            )
                            checks.equal(
                                prefix + ".gate_stop.selection",
                                [
                                    member[field]
                                    for field in (
                                        "matched_case",
                                        "route_outcome",
                                        "selected_edge",
                                    )
                                ],
                                [None, None, None],
                            )
                    if kind == "transition":
                        for field in ("matched_case", "route_outcome", "selected_edge"):
                            checks.equal(
                                prefix + "." + field,
                                member[field],
                                getattr(gate, field),
                            )
                        checks.equal(
                            prefix + ".destination",
                            data["to"],
                            node.routes[gate.route_outcome],
                        )
                        checks.equal(
                            prefix + ".terminal_phase",
                            data["position"]["phase"] == "terminal",
                            program.nodes[data["to"]].is_terminal(),
                        )
                        counts = dict(prior["returns"])
                        if gate.route_outcome in node.returning:
                            counts[node.id] = counts.get(node.id, 0) + 1
                        checks.equal(
                            prefix + ".bounds", data["position"]["returns"], counts
                        )
            except Exception as exc:  # noqa: BLE001 - Collect all available case/entry findings.
                checks.failed(prefix + ".entry_verification", exc)
            history[entry["digest"]] = entry
            if "position" in data:
                prior = resolved_position(entry)
        if "observations" in expected:
            checks.equal(
                "expected.observation_count",
                observed_count,
                len(expected["observations"]),
            )
        trace = [
            [e["data"]["from"], e["data"]["outcome"]]
            for e in view.entries
            if e["kind"] == "transition"
        ]
        checks.equal("expected.trace", trace, expected["trace"])
        checks.equal(
            "expected.reason", view.position["halt_reason"], expected.get("reason")
        )
        checks.equal("expected.cursor", view.position["cursor"], expected["cursor"])
        expected_phase = expected.get(
            "phase",
            "halted"
            if expected.get("reason")
            else "terminal"
            if program.nodes[expected["cursor"]].is_terminal()
            else "running",
        )
        checks.equal("expected.phase", view.position["phase"], expected_phase)
        checks.equal(
            "record.work_budget",
            sum(e["kind"] == "step_intent" for e in view.entries) <= program.max_steps,
            True,
        )
        checks.equal("expected.state", view.state, expected["state"])
        checks.equal("expected.call_count", len(calls), expected.get("call_count", 1))
        receipt = json.loads(read_bytes(directory / "receipt.json"))
        checks.equal("receipt.initial_head", receipt["initial_head"], head_of(start))
        checks.equal("receipt.final_head", receipt["final_head"], view.head)
        checks.equal("receipt.stop", receipt["reason"], expected.get("reason"))
        head = view.head
    except Exception as exc:  # noqa: BLE001 - Collect all available case/entry findings.
        checks.failed("record_verification", exc)
        head = None
    return {
        "status": "mismatch"
        if any(r["status"] == "mismatch" for r in checks.rows)
        else "passed",
        "checks": checks.rows,
        "entries": accounted,
        "calls": calls,
        "head": head,
    }
