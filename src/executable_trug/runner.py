# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""V2 start and continue, with retained record inspection helpers."""

from pathlib import Path

from trugs_tools import digest as sdk

from . import snapshot
from .bindings import action_declaration, supply_boundary
from .captured import load_captured_program
from .content import json_bytes
from .discussion import context_position, observed_evidence, view_recorded
from .json_codec import clone
from .person import ABSENT, retain_person_value, retained_person_value
from .record import OperationWriter
from .record_schema import SHA256, RecordError, address, safe_integer
from .state import StateError, validate_state

CAPABILITY_TIMEOUT = 300


# AGENT developer SHALL IMPLEMENT FUNCTION prepare_action_supply.
@supply_boundary(action_declaration)
def prepare_action_supply(
    program,
    node,
    position,
    run_input,
    pre_state,
    *,
    definition_root,
    artifact_root,
    runner_root,
    adapter_values=None,
    driver=None,
    recorded=None,
):
    """Build retained v2 launch content and presentations without invoking work.

    Continue owns head locking, content publication and the v2 launch. The caller
    provides verified captured definitions and start-selected adapter resources.
    """
    from .process import snapshot_launch
    from .views import action_presentations, surface_resources

    presentations = action_presentations(
        program, node, position, run_input, pre_state, driver=driver, recorded=recorded
    )
    resources = surface_resources(program, node, definition_root, artifact_root)
    launch = None
    if node.action.kind in {"program", "tool"}:
        capability = program.capabilities[node.action.endpoint]
        argv, env = snapshot_launch(
            Path(definition_root) / capability.path,
            definition_root,
            runner_root,
            adapter_values=adapter_values,
        )
        launch = {
            "argv": argv,
            "environment": env,
            "resources": resources,
            "unenforced_controls": presentations["driver"]["unenforced_controls"],
        }
    presentations["driver"]["resources"] = resources
    if node.action.kind in {"program", "tool"}:
        presentations["program"]["resources"] = resources
    return {"presentations": presentations, "launch_content": launch}


def _detail(exc):
    if isinstance(exc, snapshot.SnapshotError):
        return {
            "message": str(exc),
            **{
                key: getattr(exc, key)
                for key in (
                    "check",
                    "relative_path",
                    "expected",
                    "observed",
                    "missing_or_unreadable",
                )
            },
            **({"citations": exc.citations} if exc.citations else {}),
        }
    return {"message": str(exc), **getattr(exc, "detail", getattr(exc, "evidence", {}))}


def _object(writer, value):
    return writer.object(json_bytes(value), "json-utf8-v1", "application/json")


# AGENT developer SHALL IMPLEMENT FUNCTION snapshot_binding.
def snapshot_binding(published):
    path = published.manifest["entry_rail"]
    rail = next(r for r in published.manifest["rails"] if r["path"] == path)
    member = next(f for f in published.manifest["files"] if f["path"] == path)
    return {
        "snapshot_store": str(published.snapshot_store),
        "snapshot_id": published.snapshot_id,
        "rail_path": path,
        "rail_id": rail["rail_id"],
        "rail_l1": rail["rail_l1"],
        "rail_bytes_sha256": member["sha256"],
        "name": published.programs[path].name,
    }


# AGENT developer SHALL IMPLEMENT FUNCTION readmit_binding.
def readmit_binding(binding, *, actions_v2=False):
    # Historical compilation serves verified inspection and comparison only.
    published = snapshot._readmit_retained_snapshot(
        binding["snapshot_store"], binding["snapshot_id"], actions_v2=actions_v2
    )
    path = binding["rail_path"]
    rail = next((r for r in published.manifest["rails"] if r["path"] == path), None)
    member = next((f for f in published.manifest["files"] if f["path"] == path), None)
    observed = (
        None
        if rail is None or member is None
        else {
            "rail_id": rail["rail_id"],
            "rail_l1": rail["rail_l1"],
            "rail_bytes_sha256": member["sha256"],
        }
    )
    expected = {
        key: binding[key] for key in ("rail_id", "rail_l1", "rail_bytes_sha256")
    }
    if expected != observed:
        raise snapshot.SnapshotError(
            "retained rail binding differs from manifest",
            check="binding_identity",
            relative_path="tree/" + path,
            expected=expected,
            observed=observed,
        )
    return published.programs[path]


# AGENT developer SHALL IMPLEMENT FUNCTION start.
def start(
    graph_path, install_root, word, run_dir, *, snapshot_store=None, actions_v2=True
):
    """Capture first, then durably publish genesis; never invoke a capability."""
    if actions_v2 is not True:
        raise RecordError(
            "invalid_actions_v2", expected=True, observed=actions_v2, recorded=False
        )
    writer = OperationWriter(run_dir, None, create=True, runtime=True)
    known = {"snapshot_id": None, "rail_id": None, "rail_path": None}
    failure = None
    try:
        input_bytes = json_bytes(word)
        candidate = snapshot.capture_snapshot(
            Path(graph_path),
            Path(install_root),
            snapshot_store,
            actions_v2=True,
        )
        known = {
            "snapshot_id": sdk.content_address(candidate.manifest),
            "rail_path": candidate.manifest["entry_rail"],
            "rail_id": candidate.programs[candidate.manifest["entry_rail"]].rail_id,
        }
        published = snapshot.publish_snapshot(candidate)
        binding = snapshot_binding(published)
        program = readmit_binding(binding, actions_v2=True)
        validate_state(program, program.initial_state)
    except (snapshot.SnapshotError, StateError, RecordError) as exc:
        failure = exc
        if isinstance(exc, snapshot.SnapshotError) and exc.candidate is not None:
            known = exc.candidate
    if failure is not None:
        reason = getattr(failure, "reason", "snapshot_start_refused")
        detail = _detail(failure)
        try:
            with writer:
                writer.append(
                    "failed_start",
                    {
                        "attempted_operation": "start",
                        "candidate": known,
                        "parent": None,
                        "reason_code": reason,
                        "detail_ref": _object(writer, detail),
                    },
                )
                result = writer.result
        except RecordError as storage:
            raise RecordError(
                storage.reason,
                **(
                    storage.evidence
                    | {
                        "start_failure": {
                            "reason_code": reason,
                            "candidate": known,
                            "detail": detail,
                        },
                    }
                ),
            ) from storage
        raise RecordError(
            reason,
            **result,
            run_locator=str(writer.run),
            candidate=known,
            detail=detail,
            position=None,
        ) from failure
    with writer:
        input_ref = writer.object(input_bytes, "json-utf8-v1", "application/json")
        position = {
            "cursor": program.entry,
            "phase": "running",
            "steps": 0,
            "returns": {},
            "invocations": {},
            "pending_intent": None,
            "pending_observation": None,
            "state_ref": _object(writer, program.initial_state),
            "halt_reason": None,
            "halt_node": None,
        }
        writer.append(
            "start",
            {
                "program": binding,
                "step_protocol_version": program.step_protocol_version,
                "input_ref": input_ref,
                "position": position,
                "parent": None,
            },
        )
        return _v2_result(writer, program)


# AGENT developer SHALL IMPLEMENT FUNCTION materialize_driver.
def _materialize(view):
    return {
        "head": clone(view.head),
        "status": view.status,
        "position": clone(view.position),
        "programme_state": clone(view.state),
        "word": clone(view.input),
        "content_status": view.content_status,
        "content_evidence": clone(view.content_evidence),
        "chain_integrity": view.chain_integrity,
    }


def _metadata(value):
    return (
        value
        if (
            address(value)
            or safe_integer(value)
            or isinstance(value, str)
            and SHA256.fullmatch(value)
        )
        else None
    )


def _snapshot_check(binding, exc):
    return {
        "snapshot_id": binding["snapshot_id"],
        "rail_id": binding["rail_id"],
        "check": exc.check,
        "relative_path": None if exc.relative_path == "." else exc.relative_path,
        "json_location": "." if exc.relative_path == "." else None,
        "expected": _metadata(exc.expected),
        "observed": _metadata(exc.observed),
        "missing_or_unreadable": True if exc.missing_or_unreadable else None,
    }


# AGENT developer SHALL IMPLEMENT FUNCTION execution_refusal.
def _execution_refusal(
    writer, reason, detail, *, halt=False, intent=None, check=None, operation="continue"
):
    if check is not None:
        raise RecordError(reason, detail=detail, snapshot_check=check, **writer.result)
    position = clone(writer.view.position)
    node = None if position is None else position["cursor"]
    if operation == "continue":
        detail = {
            "citations": [
                "SPEC/SPEC-261005-actions-gates-and-step-protocol.md §§2–3,8–9,11–12"
            ],
            **detail,
        }
    if halt:
        position.update(phase="halted", halt_reason=reason, halt_node=node)
        if intent is not None:
            position["pending_intent"] = None
    try:
        # Exception details may include a rejected, unencodable worker value.
        # Escaping it retains that evidence in valid UTF-8 detail content.
        from .json_codec import dumps

        detail_ref = writer.object(
            dumps(detail, ensure_ascii=True).encode("utf-8"),
            "json-utf8-v1",
            "application/json",
        )
        writer.append(
            "refusal",
            {
                "attempted_operation": operation,
                "node": node,
                "reason_code": reason,
                "detail_ref": detail_ref,
                "snapshot_check": check,
                "intent_digest": intent,
                "position": position,
            },
        )
    except RecordError as storage:
        storage.evidence["refusal_failure"] = {
            "attempted_operation": operation,
            "node": node,
            "position": clone(writer.view.position),
            "intent_digest": intent,
            "reason_code": reason,
            "snapshot_check": check,
            "detail": detail,
        }
        raise
    raise RecordError(
        reason,
        **writer.result,
        run_locator=str(writer.run),
        attempted_operation=operation,
        node=node,
        position=clone(writer.view.position),
        detail=detail,
        snapshot_check=check,
    )


# AGENT developer SHALL IMPLEMENT FUNCTION execution_halt.
def _execution_halt(writer, reason, detail, *, extensions=None, program=None):
    if writer.actions_v2_operation:
        detail = {
            "citations": [
                "SPEC/SPEC-261005-actions-gates-and-step-protocol.md §§8–9,11–12"
            ],
            **detail,
        }
    position = clone(writer.view.position)
    position.update(phase="halted", halt_reason=reason, halt_node=position["cursor"])
    try:
        writer.append(
            "halt",
            {
                "reason_code": reason,
                "node": position["cursor"],
                "detail_ref": _object(writer, detail),
                "intent_digest": position["pending_intent"],
                "position": position,
            },
            extensions,
        )
    except RecordError as storage:
        storage.evidence["halt_failure"] = {"reason_code": reason, "detail": detail}
        raise
    raise RecordError(
        reason,
        **writer.result,
        run_locator=str(writer.run),
        detail=detail,
        **(
            {"driver": _v2_driver_view(writer.view, program)}
            if program is not None
            else {}
        ),
    )


# AGENT developer SHALL IMPLEMENT FUNCTION check_step_files.
def _check_step_files(writer, binding):
    try:
        snapshot.compare_snapshot_files(binding)
    except snapshot.SnapshotError as exc:
        raise RecordError(
            "snapshot_readmission_refused",
            recorded=False,
            head=clone(writer.head),
            snapshot_check=_snapshot_check(binding, exc),
            detail=_detail(exc),
        ) from exc


# AGENT developer SHALL IMPLEMENT FUNCTION action_work.
def _action_work(view):
    return sum(view.position["invocations"].values())


# AGENT developer SHALL IMPLEMENT FUNCTION continue_run.
def continue_run(
    run_dir,
    expected_head,
    *,
    processes_stopped=False,
    adapter_values=None,
    operator_choice=None,
    operator_note=None,
    person_input=ABSENT,
    _model_adapter=None,
    gateway_socket=None,
):
    """Advance one v2 action and gate, or replay a retained observation.

    Models use the operator gateway or the private test seam. Person submission is driver-only; inspection
    has no effect or work charge. Retained observations never launch or merge.
    """
    from .actions_record import safe_repeat

    with OperationWriter(
        run_dir,
        expected_head,
        processes_stopped=processes_stopped,
        actions_v2_operation=True,
        runtime=True,
    ) as writer:
        view = writer.view
        binding = view.entries[0]["data"]["program"]
        try:
            program = load_captured_program(binding, actions_v2=True)
        except snapshot.SnapshotError as exc:
            # The action kind is unavailable, so this may be a view. Stop here;
            # only a classified step path compares the captured files.
            raise RecordError(
                "snapshot_load_failed", detail=_detail(exc), **writer.result
            ) from exc
        if person_input is not ABSENT:
            from .person import validate_submission

            try:
                person_input = validate_submission(person_input)
            except RecordError as exc:
                exc.evidence.update(
                    head=clone(writer.head), last_verified_head=clone(writer.head)
                )
                raise
            current = program.nodes[view.position["cursor"]]
            if (
                current.action is None
                or current.action.kind != "person"
                or view.position["phase"] != "running"
                or view.position["pending_intent"] is not None
                or view.position["pending_observation"] is not None
                or operator_choice is not None
            ):
                raise RecordError(
                    "person_input_not_available",
                    head=writer.head,
                    recorded=False,
                    citations=[
                        "SPEC/SPEC-261005-actions-gates-and-step-protocol.md §6"
                    ],
                )
        if operator_choice not in (None, "retry", "abandon"):
            raise RecordError(
                "operator_choice_invalid",
                head=writer.head,
                recorded=False,
                citations=["SPEC/SPEC-261003-state-children-journal.md §7"],
            )
        if (
            view.position["phase"] == "terminal"
            or view.position["halt_reason"] == "operator_abandoned"
        ):
            return _v2_result(writer, program)
        if operator_choice == "abandon":
            _execution_halt(
                writer,
                "operator_abandoned",
                {
                    "operator_choice": "abandon",
                    "operator_note": operator_note,
                    "citations": ["SPEC/SPEC-261003-state-children-journal.md §7"],
                },
            )
        validate_state(program, view.state)
        node = program.nodes[view.position["cursor"]]
        interrupted = view.position["pending_intent"] is not None and view.position[
            "halt_reason"
        ] in (None, "invocation_unresolved", "step_response_incomplete")
        if operator_choice == "retry" and (
            not interrupted or node.action.kind == "person"
        ):
            raise RecordError(
                "retry_not_available",
                head=writer.head,
                recorded=False,
                citations=["SPEC/SPEC-261003-state-children-journal.md §§6–7"],
            )
        if interrupted and node.action.kind == "person":
            # Person actions launch no process. Complete only the submitted value
            # already durable in this intent, without a new intent/work charge.
            if not (processes_stopped is True):
                raise RecordError(
                    "process_quiescence_unknown",
                    head=writer.head,
                    recorded=False,
                    citations=["SPEC/SPEC-261003-run-record.md §4"],
                )
            _check_step_files(writer, binding)
            _observe_person(writer, binding, program, node)
            interrupted = False
        if interrupted:
            if processes_stopped is not True:
                raise RecordError(
                    "process_quiescence_unknown",
                    head=writer.head,
                    recorded=False,
                    citations=["SPEC/SPEC-261003-run-record.md §4"],
                )
            if not safe_repeat(program, node) and operator_choice != "retry":
                if view.position["halt_reason"] == "invocation_unresolved":
                    return _v2_result(writer, program)
                _execution_halt(
                    writer,
                    "invocation_unresolved",
                    {
                        "intent_digest": view.position["pending_intent"],
                        "accepted_resolutions": _recovery_choices(view, program),
                        "citations": [
                            "SPEC/SPEC-261003-state-children-journal.md §§6–7"
                        ],
                    },
                )
            _invoke_action(
                writer,
                binding,
                program,
                node,
                adapter_values,
                retry=True,
                operator_choice=operator_choice,
                model_adapter=_model_adapter,
                gateway_socket=gateway_socket,
            )
        elif view.position["phase"] == "halted":
            return _v2_result(writer, program)
        if writer.view.position["pending_observation"] is None:
            if node.action.kind == "person" and person_input is ABSENT:
                if node.action.discussion and _action_work(view) >= program.max_steps:
                    _execution_halt(
                        writer,
                        "step_budget_exceeded",
                        {
                            "max_steps": program.max_steps,
                            "work_used": _action_work(view),
                            "citations": [
                                "SPEC/SPEC-261005-actions-gates-and-step-protocol.md §6"
                            ],
                        },
                    )
                from .bindings import BindingError
                from .views import action_presentations, retained_model_call_summary

                try:
                    presentation = action_presentations(
                        program,
                        node,
                        view.position,
                        view.input,
                        view.state,
                        driver={"head": writer.head},
                        recorded=view_recorded(node.action, view),
                    )
                except BindingError as exc:
                    _execution_refusal(
                        writer, exc.reason, _detail(exc), operation="continue"
                    )
                return (
                    _materialize(view)
                    | writer.result
                    | presentation["driver"]
                    | {
                        "model_call_summary": retained_model_call_summary(
                            view, program
                        ),
                        "work_used": _action_work(view),
                        "work_remaining": max(
                            0, program.max_steps - _action_work(view)
                        ),
                        "pending_person": presentation["person"],
                    }
                )
            if node.action.kind not in {"tool", "program", "person", "model"}:
                _execution_refusal(
                    writer,
                    "execution_not_available",
                    {
                        "action_kind": node.action.kind,
                        "citations": [
                            "SPEC/SPEC-261005-actions-gates-and-step-protocol.md §§7,9",
                            "PLAN PR7; model dispatch belongs to PR11",
                        ],
                    },
                    operation="continue",
                )
            _invoke_action(
                writer,
                binding,
                program,
                node,
                adapter_values,
                person_input=person_input,
                model_adapter=_model_adapter,
                gateway_socket=gateway_socket,
            )
        _route_observation(writer, binding, program, node)
        return _v2_result(writer, program)


# AGENT developer SHALL IMPLEMENT FUNCTION invoke_action.
def _invoke_action(
    writer,
    binding,
    program,
    node,
    adapter_values,
    *,
    retry=False,
    operator_choice=None,
    person_input=ABSENT,
    model_adapter=None,
    gateway_socket=None,
):
    from uuid import uuid4

    from .actions_record import FIELDS, NAMESPACE, PREDICATE_VERSION, selected_pre_state
    from .bindings import BindingError
    from .content import evidence_workspace
    from .process import collect_step_process, publish_step_capture
    from .step_protocol import candidate_state, validate_request

    _check_step_files(writer, binding)
    view = writer.view
    capability = program.capabilities[node.action.endpoint]
    if not program.may_invoke(program.actor, capability.id):
        _execution_refusal(
            writer,
            "permission_refused",
            {
                "actor": program.actor,
                "capability": capability.id,
                "forbidden": program.forbids(program.actor, capability.id),
                "citations": ["SPEC/SPEC-261005-actions-gates-and-step-protocol.md §2"],
            },
            operation="continue",
        )
    work = _action_work(view)
    if work >= program.max_steps:
        _execution_halt(
            writer,
            "step_budget_exceeded",
            {
                "max_steps": program.max_steps,
                "work_used": work,
                "citations": [
                    "SPEC/SPEC-261003-state-children-journal.md §4",
                    "SPEC/SPEC-261005-actions-gates-and-step-protocol.md §§8,12",
                ],
            },
        )
    position = clone(view.position)
    attempt = position["invocations"].get(node.id, 0) + 1
    if not safe_integer(attempt):
        _execution_refusal(
            writer, "counter_overflow", {"attempt": attempt}, operation="continue"
        )
    definition_root = Path(binding["snapshot_store"]) / binding["snapshot_id"] / "tree"
    try:
        workspace = evidence_workspace(writer.run)
    except OSError as exc:
        raise RecordError(
            "record_write_failed",
            stage="evidence_workspace",
            os_code=exc.errno,
            **writer.result,
        ) from exc
    if retry:
        from .actions_record import invocation_request

        original = next(
            e
            for e in reversed(view.entries)
            if e["digest"] == position["pending_intent"]
        )
        ref = original["data"]["request_ref"]
        content = retained_person_value(view.values, ref)
        request = clone(invocation_request(content))
        request["invocation_token"] = str(uuid4())
        member = clone(original["extensions"][NAMESPACE])
        request_content = {
            "invocation_request": request,
            "operator_choice": operator_choice,
            "retry_of_intent_digest": original["digest"],
        }
        if node.action.kind == "model":
            request_content["model_request"] = clone(content["model_request"])
        else:
            ref = member["environment_ref"]
            launch = view.values[
                (ref["object_id"], ref["codec"], ref["byte_length"], ref["media_type"])
            ]
            supply = {"launch_content": launch}
    else:
        try:
            supply = prepare_action_supply(
                program,
                node,
                position,
                view.input,
                view.state,
                definition_root=definition_root,
                artifact_root=workspace["evidence_dir"],
                runner_root=Path(__file__).resolve().parents[1],
                adapter_values=adapter_values,
                recorded=view_recorded(node.action, view),
            )
        except BindingError as exc:
            _execution_refusal(writer, exc.reason, _detail(exc), operation="continue")
        request = {
            "step_protocol_version": 2,
            "action_id": node.id,
            "action_kind": node.action.kind,
            "input": supply["presentations"]["program"]["input"],
            "surface": clone(node.action.command_surface),
            "environment": node.action.command_surface["environment"],
            "pre_state": selected_pre_state(node.action, view.state),
            "response_contract": supply["presentations"]["program"][
                "response_contract"
            ],
            "evidence_workspace_ref": {
                **{k: workspace[k] for k in ("evidence_dir", "tickets_dir")},
                "run_id": view.head["run_id"],
                "graph_sha256": binding["rail_bytes_sha256"],
            },
            "invocation_token": str(uuid4()),
        }
        request = validate_request(request, request["invocation_token"])
        member = dict.fromkeys(FIELDS)
        member.update(
            gate_id=node.action.gate_id,
            rail_id=binding["rail_id"],
            snapshot_id=binding["snapshot_id"],
            predicate_version=PREDICATE_VERSION,
            input_ref=(
                retain_person_value(writer, request["input"], "output")
                if node.action.discussion
                else _object(writer, request["input"])
            ),
            pre_state_ref=position["state_ref"],
            environment_ref=(
                None
                if node.action.kind in {"person", "model"}
                else _object(writer, supply["launch_content"])
            ),
        )
        request_content = (
            {"invocation_request": request, "person_submission": person_input}
            if node.action.kind == "person"
            else request
        )
    if node.action.kind == "model" and not retry:
        request_content = {
            "invocation_request": request,
            "model_request": supply["presentations"]["agent"],
        }
    request_ref = (
        retain_person_value(
            writer, request_content, "discussion-" + node.action.kind + "-request"
        )
        if node.action.discussion
        else retain_person_value(writer, request_content, "request")
        if node.action.kind == "person"
        else _object(writer, request_content)
    )
    position.update(phase="running", halt_reason=None, halt_node=None)
    position["invocations"][node.id] = attempt
    position["pending_intent"] = "self"
    writer.append(
        "step_intent",
        {
            "node": node.id,
            "capability": capability.id,
            "capability_bytes_sha256": capability.digest,
            "attempt": attempt,
            "request_ref": request_ref,
            "position": position,
        },
        {NAMESPACE: member},
    )
    intent = writer.head["entry_digest"]
    if node.action.kind == "person":
        _observe_person(writer, binding, program, node)
        return
    if node.action.kind == "model":
        _observe_model(writer, binding, program, node, model_adapter, gateway_socket)
        return
    launch = supply["launch_content"]
    capture = collect_step_process(
        launch["argv"],
        request,
        intent_digest=intent,
        timeout_seconds=(
            node.action.timeout_seconds
            if node.action.kind == "program" and node.action.timeout_seconds is not None
            else CAPABILITY_TIMEOUT
        ),
        cwd=definition_root,
        env=launch["environment"],
    )
    try:
        refs = publish_step_capture(writer, capture)
    except RecordError as exc:
        if exc.reason not in {
            "step_response_invalid",
            "step_response_incomplete",
            "unsupported_step_protocol",
            "missing_capture",
            "evidence_capture_failed",
        }:
            raise
        if exc.reason == "step_response_incomplete":
            # No final proves completion: preserve the unresolved intent.
            _execution_halt(writer, exc.reason, _detail(exc))
        _execution_refusal(
            writer,
            exc.reason,
            _detail(exc),
            halt=True,
            intent=intent,
            operation="continue",
        )
    try:
        pre_ref = member["pre_state_ref"]
        original_state = view.values[
            (
                pre_ref["object_id"],
                pre_ref["codec"],
                pre_ref["byte_length"],
                pre_ref["media_type"],
            )
        ]
        candidate = candidate_state(
            program,
            node,
            original_state,
            capture.response,
            definition_root,
            token=request["invocation_token"],
        )
    except (StateError, RecordError) as exc:
        _execution_refusal(
            writer,
            exc.reason,
            {**refs, **_detail(exc)},
            halt=True,
            intent=intent,
            operation="continue",
        )
    state_ref = _object(writer, candidate)
    counts = dict(view.position["returns"])
    counts.setdefault(node.id, 0)
    member.update(
        output_ref=_object(writer, capture.response["result"]),
        post_state_ref=state_ref,
        runner_evidence_ref=_object(
            writer, {"return_counts": counts, "transport": refs}
        ),
    )
    position = clone(writer.view.position)
    position.update(
        pending_intent=None, pending_observation="self", state_ref=state_ref
    )
    writer.append(
        "observation",
        {
            "intent_digest": intent,
            "node": node.id,
            "capability": capability.id,
            "outcome": "accepted",
            "response_ref": refs["final_response_ref"],
            "evidence_manifest_ref": refs["evidence_manifest_ref"],
            "diagnostics_ref": refs["diagnostics_ref"],
            "position": position,
        },
        {NAMESPACE: member},
    )


# AGENT developer SHALL IMPLEMENT FUNCTION observe_model.
def _observe_model(writer, binding, program, node, adapter, gateway_socket=None):
    from .actions_record import NAMESPACE, invocation_request
    from .model import call_model
    from .step_protocol import candidate_state

    view = writer.view
    intent = next(
        e
        for e in reversed(view.entries)
        if e["digest"] == view.position["pending_intent"]
    )
    ref = intent["data"]["request_ref"]
    content = retained_person_value(view.values, ref)
    request = invocation_request(content)
    member = clone(intent["extensions"][NAMESPACE])
    if adapter is None and gateway_socket is not None:
        from functools import partial

        from .model import call_gateway_model

        call = partial(
            call_gateway_model,
            gateway_socket=gateway_socket,
            before_dispatch=lambda: _check_step_files(writer, binding),
        )
    else:
        # Preserve the historical private Python seam, including fixture publishers.
        call = lambda *args: call_model(*args, adapter)
    response, calls, error = call(
        writer,
        node,
        intent["digest"],
        content["model_request"],
        request["invocation_token"],
    )
    member["model_calls_ref"] = _object(writer, calls)
    if error is None:
        try:
            candidate = candidate_state(
                program,
                node,
                view.state,
                response,
                Path(binding["snapshot_store"]) / binding["snapshot_id"] / "tree",
                token=request["invocation_token"],
            )
        except (StateError, RecordError) as exc:
            error = exc
    if error is not None:
        member["model_calls_ref"] = _object(writer, calls)
        _execution_halt(
            writer,
            error.reason,
            {**_detail(error), "model_calls_ref": member["model_calls_ref"]},
            extensions={NAMESPACE: member},
            program=program,
        )
    state_ref = _object(writer, candidate)
    member.update(
        output_ref=(
            retain_person_value(writer, response["result"], "output")
            if node.action.discussion
            else _object(writer, response["result"])
        ),
        post_state_ref=state_ref,
    )
    calls["checks"] = {
        field: member[field]
        for field in ("input_ref", "pre_state_ref", "post_state_ref", "output_ref")
    }
    member["model_calls_ref"] = _object(writer, calls)
    member["runner_evidence_ref"] = _object(
        writer,
        observed_evidence(node.action, view.position, view_recorded(node.action, view)),
    )
    position = clone(view.position)
    position.update(
        pending_intent=None, pending_observation="self", state_ref=state_ref
    )
    writer.append(
        "observation",
        {
            "intent_digest": intent["digest"],
            "node": node.id,
            "capability": node.action.endpoint,
            "outcome": "accepted",
            "response_ref": calls["calls"][0]["final_response_ref"],
            "evidence_manifest_ref": _object(writer, {}),
            "diagnostics_ref": _object(writer, {}),
            "position": position,
        },
        {NAMESPACE: member},
    )


# AGENT developer SHALL IMPLEMENT FUNCTION observe_person.
def _observe_person(writer, binding, program, node):
    from .actions_record import NAMESPACE, invocation_request
    from .person import validate_submission
    from .step_protocol import validate_response

    view = writer.view
    intent = next(
        e
        for e in reversed(view.entries)
        if e["digest"] == view.position["pending_intent"]
    )
    ref = intent["data"]["request_ref"]
    content = retained_person_value(view.values, ref)
    submission = validate_submission(content["person_submission"])
    request = invocation_request(content)
    response = validate_response(
        {
            "step_protocol_version": 2,
            "invocation_token": request["invocation_token"],
            "result": submission["value"],
            "evidence_refs": {},
        },
        request["invocation_token"],
    )
    member = clone(intent["extensions"][NAMESPACE])
    member.update(
        output_ref=retain_person_value(writer, response["result"], "output"),
        post_state_ref=member["pre_state_ref"],
        runner_evidence_ref=_object(
            writer,
            observed_evidence(
                node.action, view.position, view_recorded(node.action, view)
            ),
        ),
    )
    response_ref = retain_person_value(writer, response, "response")
    position = clone(view.position)
    position.update(pending_intent=None, pending_observation="self")
    evidence_manifest_ref = _object(writer, {})
    diagnostics_ref = _object(writer, {})
    writer.append(
        "observation",
        {
            "intent_digest": intent["digest"],
            "node": node.id,
            "capability": node.action.endpoint,
            "outcome": "accepted",
            "response_ref": response_ref,
            "evidence_manifest_ref": evidence_manifest_ref,
            "diagnostics_ref": diagnostics_ref,
            "position": position,
        },
        {NAMESPACE: member},
    )


# AGENT developer SHALL IMPLEMENT FUNCTION route_observation.
def _route_observation(writer, binding, program, node):
    from .actions_record import NAMESPACE
    from .gates import GateError, evaluate_gate
    from .program import available_routes

    view = writer.view
    observation = next(
        e
        for e in reversed(view.entries)
        if e["digest"] == view.position["pending_observation"]
    )
    member = clone(observation["extensions"][NAMESPACE])

    def value(field):
        ref = member[field]
        return retained_person_value(view.values, ref)

    outcomes = available_routes(
        node, context_position(view.position, view_recorded(node.action, view))
    )
    available = {
        c["edge"] for c in node.action.gate["cases"] if c["outcome"] in outcomes
    }
    sources = {
        "result": value("output_ref"),
        "input": value("input_ref"),
        "pre_state": value("pre_state_ref"),
        "post_state": value("post_state_ref"),
        "runner_evidence": value("runner_evidence_ref"),
        "person_input": value("output_ref") if node.action.kind == "person" else None,
    }
    try:
        selected = evaluate_gate(
            node.action,
            sources,
            available,
            {c["edge"] for c in node.action.gate["cases"]},
        )
    except GateError as exc:
        member["available_routes"] = sorted(available)
        _execution_halt(
            writer,
            exc.reason,
            {
                **exc.evidence,
                "citations": [
                    "SPEC/SPEC-261005-actions-gates-and-step-protocol.md §§2–3,11–12"
                ],
            },
            extensions={NAMESPACE: member},
            program=program,
        )
    position = clone(view.position)
    outcome = selected.route_outcome
    target = node.routes[outcome]
    if outcome in node.returning:
        position["returns"][node.id] = position["returns"].get(node.id, 0) + 1
    position.update(
        cursor=target,
        steps=position["steps"] + 1,
        pending_observation=None,
        phase="terminal" if program.nodes[target].is_terminal() else "running",
    )
    member.update(
        available_routes=sorted(available),
        matched_case=selected.matched_case,
        route_outcome=outcome,
        selected_edge=selected.selected_edge,
    )
    writer.append(
        "transition",
        {
            "from": node.id,
            "to": target,
            "outcome": outcome,
            "selected": node.action.kind == "person",
            "observation_digest": observation["digest"],
            "position": position,
        },
        {NAMESPACE: member},
    )


# AGENT developer SHALL IMPLEMENT FUNCTION recovery_choices.
def _recovery_choices(view, program):
    if (
        view.position["phase"] == "terminal"
        or view.position["halt_reason"] == "operator_abandoned"
    ):
        return []
    choices = ["abandon"]
    if (
        program.nodes[view.position["cursor"]].action.kind
        in {"tool", "program", "model"}
        and view.position["pending_intent"] is not None
        and view.position["halt_reason"]
        in (None, "invocation_unresolved", "step_response_incomplete")
        and _action_work(view) < program.max_steps
    ):
        choices.insert(0, "retry")
    return choices


# AGENT developer SHALL IMPLEMENT FUNCTION v2_result.
def _v2_result(writer, program):
    return _v2_driver_view(writer.view, program) | writer.result


# AGENT developer SHALL IMPLEMENT FUNCTION v2_driver_view.
def _v2_driver_view(view, program):
    """Driver metadata for the returned recorded position (Actions §8).

    Describing a next action reads no live input and does not pre-admit work.
    Selected program/person input is resolved when that action is presented.
    """
    from .program import available_routes
    from .views import inactive_fallbacks, retained_model_call_summary

    node = program.nodes[view.position["cursor"]]
    action = node.action
    active = action is not None
    surface = action.command_surface if active else {}
    recorded = view_recorded(action, view) if active else None
    route_position = context_position(view.position, recorded)
    routes = (
        {
            outcome: node.routes[outcome]
            for outcome in sorted(available_routes(node, route_position))
        }
        if active
        else {}
    )
    capability = program.capabilities[action.endpoint] if active else None
    return _materialize(view) | {
        "step_protocol_version": 2,
        **(
            {
                "discussion": {
                    "limit": action.discussion["limit"],
                    **recorded["context"],
                }
            }
            if active and action.discussion
            else {}
        ),
        "accepted_resolutions": _recovery_choices(view, program),
        "work_used": _action_work(view),
        "cursor": node.id,
        "kind": node.kind,
        "operation": node.operation,
        "action_kind": action.kind if active else None,
        "gate_id": action.gate_id if active else None,
        "available_routes": routes,
        "allowed_outcomes": sorted(routes),
        "rail_id": program.rail_id,
        "snapshot_id": view.entries[0]["data"]["program"]["snapshot_id"],
        "capability": {
            "id": capability.id,
            "path": capability.path,
            "digest": capability.digest,
        }
        if capability
        else None,
        "work_remaining": max(0, program.max_steps - _action_work(view)),
        "environment": surface.get("environment"),
        "environment_requirement": surface.get("environment_requirement"),
        "model": surface.get("model"),
        "fallback_models": inactive_fallbacks(program, node.id),
        "model_call_summary": retained_model_call_summary(view, program),
        "gate_evaluation_status": view.position["halt_reason"]
        if view.position["pending_observation"]
        else None,
        "unenforced_controls": [
            {
                "control": {
                    "environment": surface["environment"],
                    "environment_requirement": surface["environment_requirement"],
                },
                "actions": [node.id],
                "status": "not_enforced",
                "reason": "host supply does not enforce process confinement",
            }
        ]
        if active
        else [],
    }
