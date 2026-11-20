# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Example-local composition of seven standalone role TRUGs.

The adapter starts or resumes each role in its own application run and carries
its validated response into the parent state. Role outputs are deterministic
fixture data. Each reuse checks the role's record, snapshot, input and head.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from typing import Any

from executable_trug.json_codec import clone as clone_json
from executable_trug.json_codec import dumps as json_dumps
from executable_trug.json_codec import loads as json_loads

HERE = Path(__file__).resolve().parent
EXAMPLE_ROOT = HERE.parent
if str(EXAMPLE_ROOT) not in sys.path:
    sys.path.insert(0, str(EXAMPLE_ROOT))

from capabilities.role_runtime import (
    BUILDABILITY_FAILURES,
    PROTOCOL,
    ROLES,
    RoleProtocolError,
    _validate_unicode_scalars,
    digest,
    semantic_outcome,
    validate_request,
    validate_response,
)

PROJECT_PROTOCOL = "executable-trug.development-project.v1"
REGISTRY_PROTOCOL = "executable-trug.role-registry.v1"
REVIEW_PROTOCOL = "executable-trug.development-review.v1"
CHILD_FAILURE_TERMINALS = ("invalid_request", "role_failed", "response_invalid")


# AGENT developer SHALL DEFINE RECORD orchestration_error.
class OrchestrationError(ValueError):
    """The example-local composition adapter refused an invalid transition."""

    def __init__(self, message, **evidence):
        super().__init__(message)
        self.evidence = evidence


# AGENT developer SHALL DEFINE RECORD child_role_failure.
class ChildRoleFailure(OrchestrationError):
    """A pinned child graph reached one of its typed failure terminals."""

    def __init__(self, role: str, terminal: str, error: dict[str, str]) -> None:
        super().__init__(f"role {role!r} ended at {terminal!r}: {error['message']}")
        self.failure = {
            "role": role,
            "terminal": terminal,
            "error": clone_json(error),
        }


def _canonical(value: Any) -> str:
    return json_dumps(value, sort_keys=True, ensure_ascii=False)


def _sha256_bytes(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _closed(value: Any, required: set[str], where: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise OrchestrationError(f"{where} must be an object")
    missing = required - set(value)
    unknown = set(value) - required
    if missing:
        raise OrchestrationError(f"{where} is missing {sorted(missing)}")
    if unknown:
        raise OrchestrationError(f"{where} has unknown fields {sorted(unknown)}")
    return value


def _string(value: Any, where: str) -> str:
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise OrchestrationError(f"{where} must be a non-empty NUL-free string")
    return value


def _strings(value: Any, where: str) -> list[str]:
    if not isinstance(value, list):
        raise OrchestrationError(f"{where} must be an array")
    result = [_string(item, f"{where}[{index}]") for index, item in enumerate(value)]
    if len(set(result)) != len(result):
        raise OrchestrationError(f"{where} contains duplicates")
    return result


# AGENT developer SHALL IMPLEMENT FUNCTION load_registry.
def load_registry() -> dict[str, Any]:
    """Load the registry whose bytes the parent graph pins at admission."""

    path = EXAMPLE_ROOT / "role-registry.json"
    try:
        document = json_loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise OrchestrationError(f"role registry is unavailable: {exc}") from exc
    registry = _closed(document, {"protocol", "roles"}, "role registry")
    if registry["protocol"] != REGISTRY_PROTOCOL:
        raise OrchestrationError(
            f"role registry protocol must be {REGISTRY_PROTOCOL!r}"
        )
    if not isinstance(registry["roles"], dict) or set(registry["roles"]) != set(ROLES):
        raise OrchestrationError(
            "role registry must contain exactly the seven public roles"
        )
    for role in ROLES:
        entry = _closed(
            registry["roles"][role],
            {"graph", "sha256", "terminals"},
            f"registry.{role}",
        )
        from executable_trug.snapshot import canonical_relative_path

        relative = canonical_relative_path(
            _string(entry["graph"], f"registry.{role}.graph")
        )
        if relative != f"role-{role}.trug.json":
            raise OrchestrationError(
                f"registry.{role}.graph must name its directly declared role rail"
            )
        graph = EXAMPLE_ROOT / relative
        try:
            actual = _sha256_bytes(graph.read_bytes())
        except OSError as exc:
            raise OrchestrationError(
                f"role graph {role!r} is unavailable: {exc}"
            ) from exc
        if actual != entry["sha256"]:
            raise OrchestrationError(
                f"role graph {role!r} is {actual}, registry requires {entry['sha256']}"
            )
        _strings(entry["terminals"], f"registry.{role}.terminals")
        source_graph = json_loads(graph.read_text(encoding="utf-8"))
        terminals = [
            item["id"]
            for item in source_graph["nodes"]
            if item["properties"].get("kind") == "terminal"
        ]
        if entry["terminals"] != terminals:
            raise OrchestrationError(
                f"registry.{role}.terminals differs from its role graph"
            )
    return registry


# AGENT developer SHALL VALIDATE RECORD project.
def validate_project(document: Any) -> dict[str, Any]:
    """Validate the explicit project state from which role requests are derived."""

    project = _closed(
        document,
        {
            "protocol",
            "subject",
            "objective",
            "explore",
            "discussion",
            "recommendation",
            "proposal",
            "surfaces",
            "specifications",
            "environment",
            "fixture_changes",
        },
        "project",
    )
    if project["protocol"] != PROJECT_PROTOCOL:
        raise OrchestrationError(f"project.protocol must be {PROJECT_PROTOCOL!r}")
    _string(project["subject"], "project.subject")
    _string(project["objective"], "project.objective")
    if type(project["explore"]) is not bool:
        raise OrchestrationError("project.explore must be boolean")
    if not all(
        isinstance(project[key], dict)
        for key in ("discussion", "recommendation", "proposal", "environment")
    ):
        raise OrchestrationError(
            "project discussion, recommendation, proposal, and environment must be objects"
        )
    if not all(
        isinstance(project[key], list)
        for key in ("surfaces", "specifications", "fixture_changes")
    ):
        raise OrchestrationError(
            "project surfaces, specifications, and fixture_changes must be arrays"
        )
    return clone_json(project)


def _prior_context(role: str, workflow: dict[str, Any]) -> list[dict[str, Any]]:
    responses = workflow["responses"]
    context: list[dict[str, Any]] = []
    for prior_role in ("discussion",) if role == "recommend" else ():
        if prior_role in responses:
            context.append(
                {
                    "id": f"role:{prior_role}",
                    "kind": "role_response",
                    "value": {
                        "role": prior_role,
                        "response": responses[prior_role],
                    },
                }
            )
    return context


def _role_input(role: str, workflow: dict[str, Any]) -> dict[str, Any]:
    project = workflow["project"]
    if role == "discussion":
        return clone_json(project["discussion"])
    if role == "recommend":
        return clone_json(project["recommendation"])
    if role == "propose":
        return clone_json(project["proposal"])
    if role == "feasibility":
        return {
            "search_mode": "caller_asserted",
            "declared_surfaces": clone_json(project["surfaces"]),
        }
    if role == "spec":
        reconciled = project["objective"]
        feasibility = workflow["responses"].get("feasibility")
        if isinstance(feasibility, dict):
            reconciled = feasibility.get("result", {}).get(
                "reconciled_objective", reconciled
            )
        return {
            "reconciled_objective": reconciled,
            "specifications": clone_json(project["specifications"]),
        }
    if role == "code":
        specs = project["specifications"]
        spec_response = workflow["responses"].get("spec")
        if isinstance(spec_response, dict):
            specs = spec_response.get("result", {}).get("specifications", specs)
        return {
            "contract": {"kind": "spec", "items": clone_json(specs)},
            "environment": clone_json(project["environment"]),
            "fixture_changes": clone_json(project["fixture_changes"]),
        }
    if role == "audit":
        spec_response = workflow["responses"].get("spec") or {}
        code_response = workflow["responses"].get("code") or {}
        return {
            "obligations": clone_json(
                spec_response.get("result", {}).get(
                    "specifications", project["specifications"]
                )
            ),
            "candidate_changes": clone_json(
                code_response.get("result", {}).get("changes", [])
            ),
            "independence_asserted": True,
        }
    raise OrchestrationError(f"no request builder exists for role {role!r}")


# AGENT developer SHALL IMPLEMENT FUNCTION make_role_request.
def make_role_request(role: str, workflow: dict[str, Any]) -> dict[str, Any]:
    """Build the same closed request consumed by the standalone role command."""

    if role not in ROLES:
        raise OrchestrationError(f"unknown role {role!r}")
    core = {
        "protocol": PROTOCOL,
        "role": role,
        "subject": workflow["project"]["subject"],
        "task": workflow["project"]["objective"],
        "context": _prior_context(role, workflow),
        "limits": {"max_output_bytes": 1 << 20},
        "input": _role_input(role, workflow),
    }
    request = {"request_id": digest(core), **core}
    validate_request(request, role)
    return request


# AGENT developer SHALL IMPLEMENT FUNCTION initial_workflow.
def initial_workflow(project: dict[str, Any]) -> dict[str, Any]:
    return {"project": validate_project(project), "responses": {}, "trace": []}


_UNSUPPLIED_HEAD = object()


def _child_state(run_dir: Path, expected_head=_UNSUPPLIED_HEAD) -> dict[str, Any]:
    from executable_trug.record import read_record, run_lock, same_head

    with run_lock(run_dir, exclusive=False):
        view = read_record(
            run_dir, None if expected_head is _UNSUPPLIED_HEAD else expected_head
        )
        if expected_head is not _UNSUPPLIED_HEAD and not same_head(
            expected_head, view.head
        ):
            raise OrchestrationError(
                "subrun head differs from current head",
                check="subrun.current_head",
                run_locator=str(run_dir),
                head=view.head,
                expected=expected_head,
                observed=view.head,
            )
    return dict(
        view.position,
        state=view.state,
        word=view.input,
        program=view.entries[0]["data"]["program"],
        head=view.head,
    )


# AGENT developer SHALL IMPLEMENT FUNCTION run_child_role.
def run_child_role(
    role: str, workflow: dict[str, Any], parent_run: Path
) -> tuple[str, dict[str, Any], dict[str, Any]]:
    """Start or resume one pinned standalone role TRUG and return its response."""

    from executable_trug import runner
    from executable_trug.program import load_program

    registry = load_registry()
    entry = registry["roles"][role]
    graph = EXAMPLE_ROOT / entry["graph"]
    request = make_role_request(role, workflow)
    encoded = _canonical(request)
    role_index = ROLES.index(role) + 1
    child_run = parent_run / "roles" / f"{role_index:02d}-{role}"
    if child_run.exists():
        state = _child_state(child_run)
        declared = state.get("program")
        if not isinstance(declared, dict):
            raise OrchestrationError(
                f"existing child run for {role!r} has no programme identity"
            )
        selected = load_program(graph, EXAMPLE_ROOT, actions_v2=True)
        runner.readmit_binding(declared, actions_v2=True)
        if (
            declared.get("rail_bytes_sha256") != entry["sha256"]
            or declared.get("rail_id") != selected.rail_id
            or declared.get("rail_l1") != selected.rail_l1
            or declared.get("rail_path") != entry["graph"]
        ):
            raise OrchestrationError(
                f"existing child run for {role!r} does not match its pinned graph",
                run_locator=str(child_run),
                head=state["head"],
                expected={
                    "rail_path": entry["graph"],
                    "rail_bytes_sha256": entry["sha256"],
                    "rail_id": selected.rail_id,
                    "rail_l1": selected.rail_l1,
                },
                observed=declared,
            )
        if state.get("word") != encoded:
            raise OrchestrationError(
                f"existing child run for {role!r} has a different request",
                run_locator=str(child_run),
                head=state["head"],
                expected_input=encoded,
                observed_input=state.get("word"),
            )
    else:
        child_run.parent.mkdir(parents=True, exist_ok=True)
        started = runner.start(
            graph,
            EXAMPLE_ROOT,
            encoded,
            child_run,
            snapshot_store=(parent_run.parent / "store").resolve(),
            actions_v2=True,
        )
        state = _child_state(child_run, started["head"])
    if state["phase"] == "running":
        while state["phase"] == "running":
            finished = runner.continue_run(child_run, state["head"])
            state = _child_state(child_run, finished["head"])
    state = _child_state(child_run, state["head"])
    runner.readmit_binding(state["program"], actions_v2=True)
    if (
        state["program"]["rail_bytes_sha256"] != entry["sha256"]
        or state["program"]["rail_path"] != entry["graph"]
        or state["word"] != encoded
    ):
        raise OrchestrationError(
            "completed subrun differs from its original binding/input",
            run_locator=str(child_run),
            head=state["head"],
        )
    terminal = state["cursor"]
    if terminal not in entry["terminals"]:
        raise OrchestrationError(
            f"role {role!r} stopped at undeclared terminal {terminal!r}"
        )
    if terminal in CHILD_FAILURE_TERMINALS:
        child_state = state.get("state")
        if not isinstance(child_state, dict):
            raise OrchestrationError(
                f"role {role!r} stopped at {terminal!r} without declared state"
            )
        error = _closed(
            child_state.get("error"),
            {"kind", "message"},
            f"role {role!r} failure",
        )
        if error["kind"] != terminal:
            raise OrchestrationError(
                f"role {role!r} terminal {terminal!r} disagrees with error kind "
                f"{error['kind']!r}"
            )
        _string(error["message"], f"role {role!r} failure.message")
        raise ChildRoleFailure(role, terminal, error)
    response = state.get("state", {}).get("response")
    if not isinstance(response, dict):
        raise OrchestrationError(f"role {role!r} produced no response")
    validated_request = validate_request(request, role)
    validated_response = validate_response(response, validated_request)
    semantic = semantic_outcome(validated_response)
    if terminal != semantic:
        raise OrchestrationError(
            f"role {role!r} terminal {terminal!r} disagrees with response {semantic!r}"
        )
    updated = clone_json(workflow)
    if role in updated["responses"]:
        raise OrchestrationError(
            f"workflow already contains a response for role {role!r}"
        )
    updated["responses"][role] = validated_response
    updated["trace"].append(
        {
            "role": role,
            "request_sha256": digest(validated_request),
            "response_sha256": digest(validated_response),
            "terminal": terminal,
            "child_run": str(child_run.relative_to(parent_run)),
            "child_head": state["head"],
        }
    )
    evidence = {
        "role": role,
        "request_sha256": digest(validated_request),
        "response_sha256": digest(validated_response),
        "child_terminal": terminal,
        "child_run": str(child_run.relative_to(parent_run)),
        "child_head": state["head"],
    }
    return semantic, updated, evidence


# AGENT developer SHALL IMPLEMENT FUNCTION verify_workflow.
def verify_workflow(workflow, application_root):
    """Reverify every reused application response at its actual use boundary.

    Each trace projection is compared with the subrun's current head,
    captured definitions, original input and validated response.
    """
    prefix = initial_workflow(workflow["project"])
    registry = load_registry()
    expected = list(ROLES if workflow["project"]["explore"] else ROLES[2:])
    if set(workflow) != {"project", "responses", "trace"}:
        raise OrchestrationError("workflow has undeclared keys")
    if [entry["role"] for entry in workflow["trace"]] != expected[
        : len(workflow["trace"])
    ]:
        raise OrchestrationError("workflow role order differs")
    for entry in workflow["trace"]:
        role = entry["role"]
        locator = f"roles/{ROLES.index(role) + 1:02d}-{role}"
        if entry["child_run"] != locator:
            raise OrchestrationError("workflow subrun locator differs")
        state = _child_state(application_root / locator, entry["child_head"])
        from executable_trug import runner
        from executable_trug.program import load_program

        selected = load_program(
            EXAMPLE_ROOT / registry["roles"][role]["graph"],
            EXAMPLE_ROOT,
            actions_v2=True,
        )
        binding = state["program"]
        runner.readmit_binding(binding, actions_v2=True)
        if (
            binding["rail_bytes_sha256"] != registry["roles"][role]["sha256"]
            or binding["rail_id"] != selected.rail_id
            or binding["rail_l1"] != selected.rail_l1
            or binding["rail_path"] != registry["roles"][role]["graph"]
        ):
            raise OrchestrationError("workflow subrun binding differs")
        request = make_role_request(role, prefix)
        response = validate_response(state["state"]["response"], request)
        if (
            state["word"] != _canonical(request)
            or state["phase"] != "terminal"
            or state["cursor"] != entry["terminal"]
            or state["cursor"] != semantic_outcome(response)
            or entry["request_sha256"] != digest(request)
            or entry["response_sha256"] != digest(response)
            # The iterative encoder preserves JSON scalar types and admits
            # deeply nested responses independently of Python's recursion limit.
            or _canonical(workflow["responses"].get(role)) != _canonical(response)
        ):
            raise OrchestrationError("workflow projection differs from verified subrun")
        prefix["responses"][role] = response
    if set(workflow["responses"]) != set(prefix["responses"]):
        raise OrchestrationError("workflow contains untraced responses")


# AGENT developer SHALL IMPLEMENT FUNCTION prepare_review.
def prepare_review(workflow: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Deterministically bind the completed response chain for human disposition."""

    trace = workflow.get("trace")
    responses = workflow.get("responses")
    if not isinstance(trace, list) or not isinstance(responses, dict) or not trace:
        raise OrchestrationError("workflow contains no role evidence")
    expected = list(ROLES if workflow["project"]["explore"] else ROLES[2:])
    observed = [entry.get("role") for entry in trace]
    if observed != expected[: len(observed)]:
        raise OrchestrationError(
            f"role trace is not an ordered lifecycle prefix: observed {observed}, expected {expected}"
        )
    last_role = observed[-1]
    last_response = responses.get(last_role)
    if not isinstance(last_response, dict):
        raise OrchestrationError("the final trace entry has no response")
    semantic = semantic_outcome(last_response)
    if last_role == "audit":
        mapping = {
            "accept": "accept_ready",
            "repair_required": "repair_ready",
            "replan_required": "replan_ready",
        }
        outcome = mapping.get(semantic, "replan_ready")
    elif last_role == "code" and semantic in {
        name.lower() for name in BUILDABILITY_FAILURES
    }:
        outcome = "replan_ready"
    else:
        outcome = "replan_ready"
    review = {
        "protocol": REVIEW_PROTOCOL,
        "subject": workflow["project"]["subject"],
        "role_order": observed,
        "responses": [
            {
                "role": entry["role"],
                "sha256": entry["response_sha256"],
                "terminal": entry["terminal"],
            }
            for entry in trace
        ],
        "recommended_gate": outcome,
        "nonclaims": [
            "This packet is not a human decision.",
            "An ACCEPT audit response is not owner acceptance.",
            "The trace is trust-local and proves neither authorship nor custody.",
        ],
    }
    return outcome, review


# AGENT developer SHALL IMPLEMENT FUNCTION application_root.
def application_root(request):
    """Explicit application locator selected by BINDS from driver run input."""
    locator = request["input"]["application_root"]
    if not isinstance(locator, str) or not Path(locator).is_absolute():
        raise OrchestrationError("application_root must be an absolute locator")
    return Path(locator)


def _parent_rail_main(request: dict[str, Any]) -> dict[str, Any]:
    cursor = request["action_id"]
    state = request["input"]
    if not isinstance(state, dict):
        raise OrchestrationError("parent rail state must be an object")
    if cursor == "route_input":
        try:
            project = json_loads(state["document"])
            _validate_unicode_scalars(project, "project")
            project = validate_project(project)
        except (
            json.JSONDecodeError,
            OrchestrationError,
            RoleProtocolError,
            TypeError,
        ) as exc:
            return {"outcome": "invalid_request", "evidence": {"reason": str(exc)}}
        workflow = initial_workflow(project)
        outcome = "exploration_requested" if project["explore"] else "proposal_ready"
        return {
            "outcome": outcome,
            "state": {"workflow": workflow},
            "evidence": {
                "project_sha256": digest(project),
                "explore": project["explore"],
            },
        }
    if cursor in ROLES:
        try:
            parent_run = application_root(request)
            verify_workflow(state["workflow"], parent_run)
            outcome, workflow, evidence = run_child_role(
                cursor, state.get("workflow"), parent_run
            )
        except ChildRoleFailure as exc:
            return {
                "outcome": "failed",
                "state": {"child_failure": exc.failure},
                "evidence": clone_json(exc.failure),
            }
        except (OSError, OrchestrationError, RoleProtocolError, ValueError) as exc:
            return {
                "outcome": "failed",
                "evidence": {
                    "role": cursor,
                    "reason": str(exc),
                    **getattr(exc, "evidence", {}),
                    **{
                        key: getattr(exc, key)
                        for key in (
                            "check",
                            "relative_path",
                            "expected",
                            "observed",
                            "missing_or_unreadable",
                            "candidate",
                        )
                        if hasattr(exc, key)
                    },
                },
            }
        return {
            "outcome": outcome,
            "state": {"workflow": workflow},
            "evidence": evidence,
        }
    if cursor == "prepare_review":
        try:
            verify_workflow(state["workflow"], application_root(request))
            outcome, review = prepare_review(state.get("workflow"))
        except (OrchestrationError, RoleProtocolError, ValueError) as exc:
            return {
                "outcome": "evidence_invalid",
                "evidence": {
                    "reason": str(exc),
                    **getattr(exc, "evidence", {}),
                    **{
                        key: getattr(exc, key)
                        for key in (
                            "check",
                            "relative_path",
                            "expected",
                            "observed",
                            "missing_or_unreadable",
                            "candidate",
                        )
                        if hasattr(exc, key)
                    },
                },
            }
        return {
            "outcome": outcome,
            "state": {"review": review},
            "evidence": {"review_sha256": digest(review), "recommended_gate": outcome},
        }
    raise OrchestrationError(f"parent capability does not implement cursor {cursor!r}")


# AGENT developer SHALL IMPLEMENT FUNCTION main.
def main() -> int:
    try:
        request = json_loads(sys.stdin.read())
        reply = _parent_rail_main(request)
    except (json.JSONDecodeError, OrchestrationError, TypeError) as exc:
        reply = {"outcome": "failed", "evidence": {"reason": str(exc)}}
    from capabilities.protocol import emit

    emit(request, reply)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
