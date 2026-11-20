# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Deterministic stand-in for seven provider-neutral development roles.

The public boundary is a closed JSON request and response protocol.  This module
implements deterministic fixtures so every role and the composed graph can run
without provider quota.  It does not claim to model or measure an LLM.

When invoked by the rail, the cursor selects one of three mechanical operations:
load the request, invoke the fixture role, or validate the returned envelope.  The
semantic result is exposed only after the response envelope has been validated.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import PurePosixPath
from typing import Any

from executable_trug.json_codec import clone as clone_json
from executable_trug.json_codec import dumps as json_dumps
from executable_trug.json_codec import loads as json_loads

PROTOCOL = "executable-trug.role.v1"
RESPONSE_STATUSES = ("completed", "needs_input", "refused", "inconclusive")
ROLES = (
    "discussion",
    "recommend",
    "propose",
    "feasibility",
    "spec",
    "code",
    "audit",
)
BUILDABLE = "BUILDABLE"
BUILDABILITY_FAILURES = (
    "CONTRADICTORY_SPECIFICATIONS",
    "UNMEASURABLE_SPECIFICATION",
    "IMPOSSIBLE_UNDER_FROZEN_INPUTS_OR_ENVIRONMENT",
    "UNAVAILABLE_AUTHORITY_OR_CAPABILITY",
)
AUDIT_VERDICTS = ("ACCEPT", "REPAIR_REQUIRED", "REPLAN_REQUIRED")
SUPPORTED_CHECKS = ("file_absent", "file_contains", "file_text_equals")
MAX_REQUEST_BYTES = 1 << 20
MAX_OUTPUT_BYTES = 1 << 20
SURROGATE_MIN = 0xD800
SURROGATE_MAX = 0xDFFF


# AGENT developer SHALL DEFINE RECORD role_protocol_error.
class RoleProtocolError(ValueError):
    """A role request or response violates the public protocol."""


def _canonical(value: Any) -> str:
    return json_dumps(value, sort_keys=True, ensure_ascii=False)


def _validate_unicode_scalars(value: Any, where: str) -> None:
    """Reject decoded surrogate code points with an explicit traversal stack."""

    pending: list[tuple[Any, tuple[Any, str] | None]] = [(value, None)]
    seen: set[int] = set()
    while pending:
        item, path = pending.pop()
        if isinstance(item, str):
            for character in item:
                code_point = ord(character)
                if SURROGATE_MIN <= code_point <= SURROGATE_MAX:
                    segments: list[str] = []
                    cursor = path
                    while cursor is not None:
                        cursor, segment = cursor
                        segments.append(segment)
                    raise RoleProtocolError(
                        f"{where}{''.join(reversed(segments))} must contain only "
                        "Unicode scalar values; "
                        f"found surrogate U+{code_point:04X}"
                    )
        elif isinstance(item, dict):
            identity = id(item)
            if identity in seen:
                continue
            seen.add(identity)
            entries = list(item.items())
            for index, (key, nested) in reversed(list(enumerate(entries))):
                pending.append((nested, (path, f" object value[{index}]")))
                if isinstance(key, str):
                    pending.append((key, (path, f" object key[{index}]")))
        elif isinstance(item, (list, tuple)):
            identity = id(item)
            if identity in seen:
                continue
            seen.add(identity)
            for index in range(len(item) - 1, -1, -1):
                pending.append((item[index], (path, f"[{index}]")))


def _canonical_bytes(value: Any, where: str) -> bytes:
    _validate_unicode_scalars(value, where)
    try:
        return _canonical(value).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise RoleProtocolError(f"{where} is not canonical JSON: {exc}") from exc


# AGENT developer SHALL IMPLEMENT FUNCTION digest.
def digest(value: Any) -> str:
    """Return a deterministic local content identity, not a custody signature."""

    return (
        "sha256:" + hashlib.sha256(_canonical_bytes(value, "digest input")).hexdigest()
    )


def _closed(value: Any, required: set[str], where: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise RoleProtocolError(f"{where} must be an object")
    keys = set(value)
    missing = required - keys
    unknown = keys - required
    if missing:
        raise RoleProtocolError(f"{where} is missing {sorted(missing)}")
    if unknown:
        raise RoleProtocolError(f"{where} has unknown fields {sorted(unknown)}")
    return value


def _string(value: Any, where: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise RoleProtocolError(f"{where} must be a non-empty string")
    if "\x00" in value:
        raise RoleProtocolError(f"{where} contains NUL")
    return value


def _strings(value: Any, where: str) -> list[str]:
    if not isinstance(value, list):
        raise RoleProtocolError(f"{where} must be an array")
    result = [_string(item, f"{where}[{index}]") for index, item in enumerate(value)]
    if len(set(result)) != len(result):
        raise RoleProtocolError(f"{where} contains duplicates")
    return result


def _boolean(value: Any, where: str) -> bool:
    if type(value) is not bool:
        raise RoleProtocolError(f"{where} must be a boolean")
    return value


def _relative_path(value: Any, where: str) -> str:
    text = _string(value, where)
    path = PurePosixPath(text)
    canonical = path.as_posix()
    if (
        path.is_absolute()
        or not path.parts
        or any(part in {"", ".", ".."} for part in path.parts)
        or text != canonical
    ):
        raise RoleProtocolError(f"{where} must be a normalized relative POSIX path")
    return canonical


def _context(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise RoleProtocolError("request.context must be an array")
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, item in enumerate(value):
        item = _closed(item, {"id", "kind", "value"}, f"request.context[{index}]")
        identifier = _string(item["id"], f"request.context[{index}].id")
        if identifier in seen:
            raise RoleProtocolError(f"request.context repeats id {identifier!r}")
        seen.add(identifier)
        if item["kind"] not in {"text", "json", "role_response"}:
            raise RoleProtocolError(
                f"request.context[{index}].kind must be 'text', 'json', or "
                "'role_response'"
            )
        if item["kind"] == "text":
            _string(item["value"], f"request.context[{index}].value")
        elif item["kind"] == "role_response":
            declaration = _closed(
                item["value"],
                {"role", "response"},
                f"request.context[{index}].value",
            )
            if declaration["role"] not in ROLES:
                raise RoleProtocolError(
                    f"request.context[{index}].value.role must be one of {list(ROLES)}"
                )
            _validate_context_response(declaration["response"], declaration["role"])
        result.append(item)
    return result


# AGENT developer SHALL VALIDATE RECORD request SUBJECT_TO INTERFACE role_protocol.
def validate_request(document: Any, expected_role: str | None = None) -> dict[str, Any]:
    """Validate and return one closed provider-neutral role request."""

    if len(_canonical_bytes(document, "request")) > MAX_REQUEST_BYTES:
        raise RoleProtocolError("request exceeds the byte limit")
    request = _closed(
        document,
        {
            "protocol",
            "request_id",
            "role",
            "subject",
            "task",
            "context",
            "limits",
            "input",
        },
        "request",
    )
    if request["protocol"] != PROTOCOL:
        raise RoleProtocolError(f"request.protocol must be {PROTOCOL!r}")
    role = request["role"]
    if role not in ROLES:
        raise RoleProtocolError(f"request.role must be one of {list(ROLES)}")
    if expected_role is not None and role != expected_role:
        raise RoleProtocolError(
            f"request names role {role!r}, expected {expected_role!r}"
        )
    _string(request["request_id"], "request.request_id")
    _string(request["subject"], "request.subject")
    _string(request["task"], "request.task")
    _context(request["context"])
    limits = _closed(request["limits"], {"max_output_bytes"}, "request.limits")
    if (
        type(limits["max_output_bytes"]) is not int
        or not 256 <= limits["max_output_bytes"] <= MAX_OUTPUT_BYTES
    ):
        raise RoleProtocolError(
            f"request.limits.max_output_bytes must be an integer in 256..{MAX_OUTPUT_BYTES}"
        )
    if not isinstance(request["input"], dict):
        raise RoleProtocolError("request.input must be an object")
    return request


def _issue(
    code: str, message: str, required_input: str | None = None
) -> dict[str, Any]:
    return {"code": code, "message": message, "required_input": required_input}


def _response(
    request: dict[str, Any],
    status: str,
    result: dict[str, Any],
    issues: list[dict[str, Any]] | None = None,
    limitations: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "protocol": PROTOCOL,
        "request_id": request["request_id"],
        "role": request["role"],
        "status": status,
        "result": result,
        "issues": issues or [],
        "limitations": limitations or [],
    }


def _context_result(request: dict[str, Any], role: str) -> dict[str, Any] | None:
    for item in reversed(request["context"]):
        if item["kind"] != "role_response":
            continue
        declaration = item["value"]
        if declaration["role"] != role:
            continue
        response = _validate_context_response(declaration["response"], role)
        return response["result"] if response["status"] == "completed" else None
    return None


def _discussion(request: dict[str, Any]) -> dict[str, Any]:
    data = _closed(
        request["input"],
        {"facts", "inferences", "preferences", "open_questions"},
        "discussion.input",
    )
    result = {
        "message": request["task"],
        "facts": _strings(data["facts"], "discussion.input.facts"),
        "inferences": _strings(data["inferences"], "discussion.input.inferences"),
        "preferences": _strings(data["preferences"], "discussion.input.preferences"),
        "open_questions": _strings(
            data["open_questions"], "discussion.input.open_questions"
        ),
    }
    return _response(
        request,
        "completed",
        result,
        limitations=[
            "A deterministic fixture produced this discussion turn; no model was measured."
        ],
    )


def _recommend(request: dict[str, Any]) -> dict[str, Any]:
    data = _closed(
        request["input"],
        {
            "question",
            "primary",
            "confidence_percent",
            "strongest_alternative",
            "next_action",
        },
        "recommend.input",
    )
    confidence = data["confidence_percent"]
    if type(confidence) is not int or not 0 <= confidence <= 100:
        raise RoleProtocolError(
            "recommend.input.confidence_percent must be an integer in 0..100"
        )
    label = "High" if confidence >= 80 else "Moderate" if confidence >= 55 else "Low"
    alternative = _closed(
        data["strongest_alternative"],
        {"option", "why_it_loses"},
        "recommend.input.strongest_alternative",
    )
    result = {
        "question": _string(data["question"], "recommend.input.question"),
        "primary": _string(data["primary"], "recommend.input.primary"),
        "confidence_percent": confidence,
        "confidence_label": label,
        "basis": [request["task"]],
        "strongest_alternative": {
            "option": _string(
                alternative["option"], "recommend.input.strongest_alternative.option"
            ),
            "why_it_loses": _string(
                alternative["why_it_loses"],
                "recommend.input.strongest_alternative.why_it_loses",
            ),
        },
        "next_action": _string(data["next_action"], "recommend.input.next_action"),
    }
    discussion = _context_result(request, "discussion")
    if discussion is not None:
        result["basis"].extend(discussion.get("facts", []))
    return _response(
        request,
        "completed",
        result,
        limitations=["This is a recommendation, not a human decision."],
    )


def _propose(request: dict[str, Any]) -> dict[str, Any]:
    data = _closed(
        request["input"],
        {
            "mode",
            "scope",
            "reused_materials",
            "out_of_scope",
            "assumptions",
            "success_description",
        },
        "propose.input",
    )
    if data["mode"] not in {"greenfield", "revision"}:
        raise RoleProtocolError("propose.input.mode must be 'greenfield' or 'revision'")
    result = {
        "description": request["task"],
        "mode": data["mode"],
        "scope": _strings(data["scope"], "propose.input.scope"),
        "reused_materials": _strings(
            data["reused_materials"], "propose.input.reused_materials"
        ),
        "out_of_scope": _strings(data["out_of_scope"], "propose.input.out_of_scope"),
        "assumptions": _strings(data["assumptions"], "propose.input.assumptions"),
        "success_description": _string(
            data["success_description"], "propose.input.success_description"
        ),
        "nonclaims": [
            "This proposal is not authority, code, acceptance, or a security claim."
        ],
    }
    return _response(request, "completed", result)


def _feasibility(request: dict[str, Any]) -> dict[str, Any]:
    data = _closed(
        request["input"], {"search_mode", "declared_surfaces"}, "feasibility.input"
    )
    if data["search_mode"] not in {"inspect", "caller_asserted"}:
        raise RoleProtocolError(
            "feasibility.input.search_mode must be 'inspect' or 'caller_asserted'"
        )
    if not isinstance(data["declared_surfaces"], list):
        raise RoleProtocolError("feasibility.input.declared_surfaces must be an array")
    surfaces: list[dict[str, Any]] = []
    unresolved: list[dict[str, str]] = []
    for index, item in enumerate(data["declared_surfaces"]):
        item = _closed(
            item, {"name", "kind", "status", "evidence"}, f"surface[{index}]"
        )
        status = item["status"]
        if status not in {"EXISTS", "ABSENT", "UNKNOWN"}:
            raise RoleProtocolError(
                f"surface[{index}].status is not EXISTS, ABSENT, or UNKNOWN"
            )
        surface = {
            "name": _string(item["name"], f"surface[{index}].name"),
            "kind": _string(item["kind"], f"surface[{index}].kind"),
            "status": status,
            "evidence": _string(item["evidence"], f"surface[{index}].evidence"),
            "reuse": status == "EXISTS",
        }
        surfaces.append(surface)
        if status == "UNKNOWN":
            unresolved.append(
                {
                    "surface": surface["name"],
                    "reason": "caller supplied UNKNOWN",
                    "resolver": "inspect",
                }
            )
    result = {
        "search_mode": data["search_mode"],
        "surfaces": surfaces,
        "unresolved": unresolved,
        "already_exists": [
            item["name"] for item in surfaces if item["status"] == "EXISTS"
        ],
        "must_build": [item["name"] for item in surfaces if item["status"] == "ABSENT"],
        "reconciled_objective": request["task"],
    }
    status = "inconclusive" if unresolved else "completed"
    issues = [
        _issue(
            "unresolved_surface",
            f"surface {item['surface']!r} remains unknown",
            "inspection",
        )
        for item in unresolved
    ]
    return _response(request, status, result if status == "completed" else {}, issues)


def _validate_specifications(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list) or not value:
        raise RoleProtocolError("specifications must be a non-empty array")
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, raw in enumerate(value):
        spec = _closed(
            raw, {"id", "proposition", "check", "requires"}, f"specifications[{index}]"
        )
        identifier = _string(spec["id"], f"specifications[{index}].id")
        if identifier in seen:
            raise RoleProtocolError(f"specifications repeats id {identifier!r}")
        seen.add(identifier)
        check = _closed(
            spec["check"], {"kind", "path", "expected"}, f"{identifier}.check"
        )
        requires = _closed(
            spec["requires"],
            {"frozen_inputs", "environment", "capabilities", "authority"},
            f"{identifier}.requires",
        )
        result.append(
            {
                "id": identifier,
                "proposition": _string(
                    spec["proposition"], f"{identifier}.proposition"
                ),
                "check": {
                    "kind": _string(check["kind"], f"{identifier}.check.kind"),
                    "path": _relative_path(check["path"], f"{identifier}.check.path"),
                    "expected": check["expected"],
                },
                "requires": {
                    key: _strings(requires[key], f"{identifier}.requires.{key}")
                    for key in (
                        "frozen_inputs",
                        "environment",
                        "capabilities",
                        "authority",
                    )
                },
            }
        )
    return result


def _spec(request: dict[str, Any]) -> dict[str, Any]:
    data = _closed(
        request["input"], {"reconciled_objective", "specifications"}, "spec.input"
    )
    result = {
        "reconciled_objective": _string(
            data["reconciled_objective"], "spec.input.reconciled_objective"
        ),
        "specifications": _validate_specifications(data["specifications"]),
    }
    return _response(
        request,
        "completed",
        result,
        limitations=[
            "Specification structure was checked; semantic buildability is deliberately deferred to code."
        ],
    )


def _environment(value: Any) -> dict[str, list[str]]:
    env = _closed(
        value,
        {"frozen_inputs", "environment", "capabilities", "authority"},
        "code.input.environment",
    )
    return {
        key: _strings(env[key], f"code.input.environment.{key}")
        for key in ("frozen_inputs", "environment", "capabilities", "authority")
    }


def _changes(value: Any, where: str) -> list[dict[str, str]]:
    if not isinstance(value, list):
        raise RoleProtocolError(f"{where} must be an array")
    changes: list[dict[str, str]] = []
    seen: set[str] = set()
    for index, raw in enumerate(value):
        item_where = f"{where}[{index}]"
        item = _closed(raw, {"path", "operation", "content"}, item_where)
        path = _relative_path(item["path"], f"{item_where}.path")
        if path in seen:
            raise RoleProtocolError(f"{where} repeats path {path!r}")
        seen.add(path)
        if item["operation"] not in {"create", "replace"}:
            raise RoleProtocolError(f"{item_where}.operation must be create or replace")
        changes.append(
            {
                "path": path,
                "operation": item["operation"],
                "content": _string(item["content"], f"{item_where}.content"),
            }
        )
    return changes


def _validate_check(value: Any, where: str) -> dict[str, Any]:
    check = _closed(value, {"kind", "path", "expected"}, where)
    _string(check["kind"], f"{where}.kind")
    _relative_path(check["path"], f"{where}.path")
    return check


def _measurement_problem(check: dict[str, Any]) -> str | None:
    kind = check["kind"]
    if kind not in SUPPORTED_CHECKS:
        return f"check kind {kind!r} has no deterministic instrument"
    if kind in {"file_text_equals", "file_contains"} and not isinstance(
        check["expected"], str
    ):
        return f"{kind} expected value must be text"
    if kind == "file_absent" and check["expected"] is not None:
        return "file_absent expected value must be null"
    return None


def _buildability(
    specs: list[dict[str, Any]], env: dict[str, list[str]]
) -> tuple[str, list[str]]:
    findings: dict[str, list[str]] = {name: [] for name in BUILDABILITY_FAILURES}
    equals: dict[str, str] = {}
    contains: dict[str, list[tuple[str, str]]] = {}
    absent: set[str] = set()
    positive: set[str] = set()
    for spec in specs:
        identifier = spec["id"]
        check = spec["check"]
        kind, path, expected = check["kind"], check["path"], check["expected"]
        measurement_problem = _measurement_problem(check)
        if measurement_problem is not None:
            findings["UNMEASURABLE_SPECIFICATION"].append(
                f"{identifier}: {measurement_problem}"
            )
        if kind == "file_text_equals":
            if (
                isinstance(expected, str)
                and path in equals
                and equals[path] != expected
            ):
                findings["CONTRADICTORY_SPECIFICATIONS"].append(
                    f"{identifier}: {path!r} is required to equal incompatible values"
                )
            if isinstance(expected, str):
                equals[path] = expected
            positive.add(path)
        elif kind == "file_contains":
            if isinstance(expected, str):
                contains.setdefault(path, []).append((identifier, expected))
            positive.add(path)
        elif kind == "file_absent":
            absent.add(path)
        requirements = spec["requires"]
        missing_context = [
            f"{group}:{item}"
            for group in ("frozen_inputs", "environment")
            for item in requirements[group]
            if item not in env[group]
        ]
        if missing_context:
            findings["IMPOSSIBLE_UNDER_FROZEN_INPUTS_OR_ENVIRONMENT"].append(
                f"{identifier}: unavailable frozen context {missing_context}"
            )
        missing_permission = [
            f"{group}:{item}"
            for group in ("capabilities", "authority")
            for item in requirements[group]
            if item not in env[group]
        ]
        if missing_permission:
            findings["UNAVAILABLE_AUTHORITY_OR_CAPABILITY"].append(
                f"{identifier}: unavailable declared permission {missing_permission}"
            )
    for path in sorted(absent & positive):
        findings["CONTRADICTORY_SPECIFICATIONS"].append(
            f"{path!r} is required to be both absent and present"
        )
    for path, exact in equals.items():
        for identifier, required_text in contains.get(path, []):
            if required_text not in exact:
                findings["CONTRADICTORY_SPECIFICATIONS"].append(
                    f"{identifier}: {path!r} exact text cannot contain the required text"
                )
    for category in BUILDABILITY_FAILURES:
        if findings[category]:
            all_findings = [item for values in findings.values() for item in values]
            return category, all_findings
    return BUILDABLE, []


def _code(request: dict[str, Any]) -> dict[str, Any]:
    data = _closed(
        request["input"], {"contract", "environment", "fixture_changes"}, "code.input"
    )
    contract = _closed(data["contract"], {"kind", "items"}, "code.input.contract")
    if contract["kind"] not in {"spec", "repair_findings"}:
        raise RoleProtocolError(
            "code.input.contract.kind must be spec or repair_findings"
        )
    specs = _validate_specifications(contract["items"])
    env = _environment(data["environment"])
    changes = _changes(data["fixture_changes"], "code.input.fixture_changes")
    outcome, findings = _buildability(specs, env)
    result: dict[str, Any] = {
        "buildability": outcome,
        "findings": findings,
        "changes": [],
        "checks": [spec["check"] for spec in specs],
    }
    if outcome == BUILDABLE:
        result["changes"] = changes
    return _response(
        request,
        "completed",
        result,
        limitations=[
            "Changes are inert JSON proposals. This fixture performs no repository or filesystem write."
        ],
    )


def _audit_check(spec: dict[str, Any], files: dict[str, str]) -> str | None:
    check = spec["check"]
    kind, path, expected = check["kind"], check["path"], check["expected"]
    if kind == "file_absent":
        return None if path not in files else f"{path!r} exists"
    if kind == "file_text_equals":
        return (
            None
            if files.get(path) == expected
            else f"{path!r} does not equal the required text"
        )
    if kind == "file_contains":
        actual = files.get(path)
        return (
            None
            if isinstance(actual, str)
            and isinstance(expected, str)
            and expected in actual
            else f"{path!r} does not contain the required text"
        )
    return f"{spec['id']}: no deterministic instrument for {kind!r}"


def _audit(request: dict[str, Any]) -> dict[str, Any]:
    data = _closed(
        request["input"],
        {"obligations", "candidate_changes", "independence_asserted"},
        "audit.input",
    )
    independence_asserted = _boolean(
        data["independence_asserted"], "audit.input.independence_asserted"
    )
    specs = _validate_specifications(data["obligations"])
    changes = _changes(data["candidate_changes"], "audit.input.candidate_changes")
    if not independence_asserted:
        return _response(
            request,
            "refused",
            {},
            [
                _issue(
                    "independence_not_established",
                    "audit independence was not asserted",
                )
            ],
        )
    files = {item["path"]: item["content"] for item in changes}
    buildability, build_findings = _buildability(
        specs,
        {
            "frozen_inputs": sorted(
                {item for spec in specs for item in spec["requires"]["frozen_inputs"]}
            ),
            "environment": sorted(
                {item for spec in specs for item in spec["requires"]["environment"]}
            ),
            "capabilities": sorted(
                {item for spec in specs for item in spec["requires"]["capabilities"]}
            ),
            "authority": sorted(
                {item for spec in specs for item in spec["requires"]["authority"]}
            ),
        },
    )
    if buildability in {"CONTRADICTORY_SPECIFICATIONS", "UNMEASURABLE_SPECIFICATION"}:
        result = {
            "verdict": "REPLAN_REQUIRED",
            "closed": [],
            "open": build_findings,
            "inconclusive": [],
            "outside_scope": [],
        }
        return _response(request, "completed", result)
    failures: list[str] = []
    closed: list[str] = []
    for spec in specs:
        failure = _audit_check(spec, files)
        if failure is None:
            closed.append(spec["id"])
        else:
            failures.append(f"{spec['id']}: {failure}")
    referenced = {
        spec["check"]["path"]
        for spec in specs
        if spec["check"]["kind"] != "file_absent"
    }
    for path in sorted(set(files) - referenced):
        failures.append(f"unexpected candidate path {path!r}")
    verdict = "ACCEPT" if not failures else "REPAIR_REQUIRED"
    result = {
        "verdict": verdict,
        "closed": closed,
        "open": failures,
        "inconclusive": [],
        "outside_scope": [],
    }
    return _response(
        request,
        "completed",
        result,
        limitations=[
            "The deterministic fixture checks supplied bytes only; it proves no authorship."
        ],
    )


HANDLERS = {
    "discussion": _discussion,
    "recommend": _recommend,
    "propose": _propose,
    "feasibility": _feasibility,
    "spec": _spec,
    "code": _code,
    "audit": _audit,
}


# AGENT developer SHALL IMPLEMENT FUNCTION run_role.
def run_role(document: Any, expected_role: str | None = None) -> dict[str, Any]:
    """Run one deterministic role through the public protocol."""

    request = validate_request(document, expected_role)
    response = HANDLERS[request["role"]](clone_json(request))
    validate_response(response, request)
    return response


def _validate_discussion_result(value: Any) -> None:
    result = _closed(
        value,
        {"message", "facts", "inferences", "preferences", "open_questions"},
        "discussion.result",
    )
    _string(result["message"], "discussion.result.message")
    for name in ("facts", "inferences", "preferences", "open_questions"):
        _strings(result[name], f"discussion.result.{name}")


def _validate_recommend_result(value: Any) -> None:
    result = _closed(
        value,
        {
            "question",
            "primary",
            "confidence_percent",
            "confidence_label",
            "basis",
            "strongest_alternative",
            "next_action",
        },
        "recommend.result",
    )
    _string(result["question"], "recommend.result.question")
    _string(result["primary"], "recommend.result.primary")
    confidence = result["confidence_percent"]
    if type(confidence) is not int or not 0 <= confidence <= 100:
        raise RoleProtocolError(
            "recommend.result.confidence_percent must be an integer in 0..100"
        )
    expected_label = (
        "High" if confidence >= 80 else "Moderate" if confidence >= 55 else "Low"
    )
    if result["confidence_label"] != expected_label:
        raise RoleProtocolError(
            "recommend.result.confidence_label does not match confidence_percent"
        )
    _strings(result["basis"], "recommend.result.basis")
    alternative = _closed(
        result["strongest_alternative"],
        {"option", "why_it_loses"},
        "recommend.result.strongest_alternative",
    )
    _string(alternative["option"], "recommend.result.strongest_alternative.option")
    _string(
        alternative["why_it_loses"],
        "recommend.result.strongest_alternative.why_it_loses",
    )
    _string(result["next_action"], "recommend.result.next_action")


def _validate_propose_result(value: Any) -> None:
    result = _closed(
        value,
        {
            "description",
            "mode",
            "scope",
            "reused_materials",
            "out_of_scope",
            "assumptions",
            "success_description",
            "nonclaims",
        },
        "propose.result",
    )
    _string(result["description"], "propose.result.description")
    if result["mode"] not in {"greenfield", "revision"}:
        raise RoleProtocolError("propose.result.mode must be greenfield or revision")
    for name in (
        "scope",
        "reused_materials",
        "out_of_scope",
        "assumptions",
        "nonclaims",
    ):
        _strings(result[name], f"propose.result.{name}")
    _string(result["success_description"], "propose.result.success_description")


def _validate_feasibility_result(value: Any, status: str) -> None:
    result = _closed(
        value,
        {
            "search_mode",
            "surfaces",
            "unresolved",
            "already_exists",
            "must_build",
            "reconciled_objective",
        },
        "feasibility.result",
    )
    if result["search_mode"] not in {"inspect", "caller_asserted"}:
        raise RoleProtocolError(
            "feasibility.result.search_mode must be inspect or caller_asserted"
        )
    if not isinstance(result["surfaces"], list):
        raise RoleProtocolError("feasibility.result.surfaces must be an array")
    for index, raw in enumerate(result["surfaces"]):
        surface = _closed(
            raw,
            {"name", "kind", "status", "evidence", "reuse"},
            f"feasibility.result.surfaces[{index}]",
        )
        _string(surface["name"], f"feasibility.result.surfaces[{index}].name")
        _string(surface["kind"], f"feasibility.result.surfaces[{index}].kind")
        if surface["status"] not in {"EXISTS", "ABSENT", "UNKNOWN"}:
            raise RoleProtocolError(
                f"feasibility.result.surfaces[{index}].status is invalid"
            )
        _string(surface["evidence"], f"feasibility.result.surfaces[{index}].evidence")
        _boolean(surface["reuse"], f"feasibility.result.surfaces[{index}].reuse")
        if surface["reuse"] is not (surface["status"] == "EXISTS"):
            raise RoleProtocolError(
                f"feasibility.result.surfaces[{index}].reuse conflicts with status"
            )
    if not isinstance(result["unresolved"], list):
        raise RoleProtocolError("feasibility.result.unresolved must be an array")
    for index, raw in enumerate(result["unresolved"]):
        item = _closed(
            raw,
            {"surface", "reason", "resolver"},
            f"feasibility.result.unresolved[{index}]",
        )
        for name in ("surface", "reason", "resolver"):
            _string(item[name], f"feasibility.result.unresolved[{index}].{name}")
    _strings(result["already_exists"], "feasibility.result.already_exists")
    _strings(result["must_build"], "feasibility.result.must_build")
    _string(result["reconciled_objective"], "feasibility.result.reconciled_objective")
    if bool(result["unresolved"]) != (status == "inconclusive"):
        raise RoleProtocolError(
            "feasibility response status does not match unresolved surfaces"
        )


def _validate_spec_result(value: Any) -> None:
    result = _closed(value, {"reconciled_objective", "specifications"}, "spec.result")
    _string(result["reconciled_objective"], "spec.result.reconciled_objective")
    _validate_specifications(result["specifications"])


def _validate_code_result(value: Any) -> None:
    result = _closed(
        value,
        {"buildability", "findings", "changes", "checks"},
        "code.result",
    )
    buildability = result["buildability"]
    if buildability not in {BUILDABLE, *BUILDABILITY_FAILURES}:
        raise RoleProtocolError("code.result.buildability is invalid")
    findings = _strings(result["findings"], "code.result.findings")
    changes = _changes(result["changes"], "code.result.changes")
    if not isinstance(result["checks"], list) or not result["checks"]:
        raise RoleProtocolError("code.result.checks must be a non-empty array")
    measurement_problems: list[str] = []
    for index, check in enumerate(result["checks"]):
        validated = _validate_check(check, f"code.result.checks[{index}]")
        problem = _measurement_problem(validated)
        if problem is not None:
            measurement_problems.append(problem)
    if buildability == BUILDABLE and findings:
        raise RoleProtocolError("a BUILDABLE code result cannot contain findings")
    if buildability == BUILDABLE and measurement_problems:
        raise RoleProtocolError(
            "a BUILDABLE code result cannot contain an unmeasurable check"
        )
    if buildability != BUILDABLE and changes:
        raise RoleProtocolError("a non-buildable code result cannot contain changes")
    if buildability != BUILDABLE and not findings:
        raise RoleProtocolError("a non-buildable code result requires findings")


def _validate_audit_result(value: Any, _status: str) -> None:
    result = _closed(
        value,
        {"verdict", "closed", "open", "inconclusive", "outside_scope"},
        "audit.result",
    )
    if result["verdict"] not in AUDIT_VERDICTS:
        raise RoleProtocolError("audit.result.verdict is invalid")
    buckets = {
        name: _strings(result[name], f"audit.result.{name}")
        for name in ("closed", "open", "inconclusive", "outside_scope")
    }
    owners: dict[str, str] = {}
    for name, findings in buckets.items():
        for finding in findings:
            previous = owners.setdefault(finding, name)
            if previous != name:
                raise RoleProtocolError(
                    f"audit finding {finding!r} appears in both {previous} and {name}"
                )
    if result["verdict"] == "ACCEPT" and (result["open"] or result["inconclusive"]):
        raise RoleProtocolError(
            "an ACCEPT audit result cannot contain open or inconclusive findings"
        )
    if (
        result["verdict"] in {"REPAIR_REQUIRED", "REPLAN_REQUIRED"}
        and not result["open"]
    ):
        raise RoleProtocolError(
            f"an {result['verdict']} audit result requires an open finding"
        )


RESULT_VALIDATORS = {
    "discussion": lambda value, _status: _validate_discussion_result(value),
    "recommend": lambda value, _status: _validate_recommend_result(value),
    "propose": lambda value, _status: _validate_propose_result(value),
    "feasibility": _validate_feasibility_result,
    "spec": lambda value, _status: _validate_spec_result(value),
    "code": lambda value, _status: _validate_code_result(value),
    "audit": _validate_audit_result,
}


# AGENT developer SHALL VALIDATE RECORD response SUBJECT_TO INTERFACE role_protocol.
def validate_response(document: Any, request: dict[str, Any]) -> dict[str, Any]:
    """Validate one closed response and its role-specific payload."""

    if (
        len(_canonical_bytes(document, "response"))
        > request["limits"]["max_output_bytes"]
    ):
        raise RoleProtocolError("response exceeds request.limits.max_output_bytes")
    response = _closed(
        document,
        {"protocol", "request_id", "role", "status", "result", "issues", "limitations"},
        "response",
    )
    if response["protocol"] != PROTOCOL:
        raise RoleProtocolError(f"response.protocol must be {PROTOCOL!r}")
    if response["request_id"] != request["request_id"]:
        raise RoleProtocolError("response.request_id does not match the request")
    if response["role"] != request["role"]:
        raise RoleProtocolError("response.role does not match the request")
    if response["status"] not in RESPONSE_STATUSES:
        raise RoleProtocolError(
            f"response.status must be one of {list(RESPONSE_STATUSES)}"
        )
    if not isinstance(response["result"], dict):
        raise RoleProtocolError("response.result must be an object")
    if not isinstance(response["issues"], list):
        raise RoleProtocolError("response.issues must be an array")
    for index, raw in enumerate(response["issues"]):
        issue = _closed(
            raw, {"code", "message", "required_input"}, f"response.issues[{index}]"
        )
        _string(issue["code"], f"response.issues[{index}].code")
        _string(issue["message"], f"response.issues[{index}].message")
        if issue["required_input"] is not None:
            _string(issue["required_input"], f"response.issues[{index}].required_input")
    _strings(response["limitations"], "response.limitations")
    if response["status"] != "completed" and not response["issues"]:
        raise RoleProtocolError(
            f"response.status {response['status']!r} requires an issue"
        )
    if response["status"] == "completed":
        RESULT_VALIDATORS[response["role"]](response["result"], response["status"])
    else:
        _closed(response["result"], set(), f"{response['role']}.result")
    return response


def _validate_context_response(document: Any, expected_role: str) -> dict[str, Any]:
    """Validate an explicitly declared prior response before semantic use."""

    binding = {
        "request_id": document.get("request_id")
        if isinstance(document, dict)
        else None,
        "role": expected_role,
        "limits": {"max_output_bytes": MAX_OUTPUT_BYTES},
    }
    try:
        response = validate_response(document, binding)
    except (KeyError, TypeError) as exc:
        raise RoleProtocolError(f"prior response is malformed: {exc}") from exc
    _string(response["request_id"], "response.request_id")
    return response


# AGENT developer SHALL IMPLEMENT FUNCTION semantic_outcome.
def semantic_outcome(response: dict[str, Any]) -> str:
    """Expose a validated semantic result as a graph outcome."""

    status = response["status"]
    if status != "completed":
        return status
    role = response["role"]
    if role == "code":
        value = response["result"].get("buildability")
        if value not in {BUILDABLE, *BUILDABILITY_FAILURES}:
            raise RoleProtocolError("code response has no valid buildability result")
        return value.lower()
    if role == "audit":
        value = response["result"].get("verdict")
        if value not in AUDIT_VERDICTS:
            raise RoleProtocolError("audit response has no valid verdict")
        return value.lower()
    return "completed"


def _rail_main(request: dict[str, Any]) -> dict[str, Any]:
    cursor = request["action_id"]
    state = request["input"]
    if not isinstance(state, dict):
        raise RoleProtocolError("rail state must be an object")
    if cursor == "load_request":
        try:
            expected_role = state.get("expected_role")
            if expected_role not in ROLES:
                raise RoleProtocolError("role graph declares no valid expected_role")
            document = json_loads(state["document"])
            validated = validate_request(document, expected_role)
        except (json.JSONDecodeError, RoleProtocolError, TypeError) as exc:
            error = {"kind": "invalid_request", "message": str(exc)}
            return {
                "outcome": "invalid_request",
                "state": {"error": error},
                "evidence": {"reason": str(exc)},
            }
        return {
            "outcome": "request_loaded",
            "state": {"request": validated},
            "evidence": {
                "request_sha256": digest(validated),
                "role": validated["role"],
            },
        }
    if cursor == "execute_role":
        try:
            response = run_role(state.get("request"), state.get("expected_role"))
        except (RoleProtocolError, TypeError, KeyError) as exc:
            error = {"kind": "role_failed", "message": str(exc)}
            return {
                "outcome": "role_failed",
                "state": {"error": error},
                "evidence": {"reason": str(exc)},
            }
        return {
            "outcome": "response_returned",
            "state": {"response": response},
            "evidence": {
                "response_sha256": digest(response),
                "status": response["status"],
            },
        }
    if cursor == "validate_response":
        try:
            validated = validate_response(state.get("response"), state.get("request"))
            outcome = semantic_outcome(validated)
        except (RoleProtocolError, TypeError, KeyError) as exc:
            error = {"kind": "response_invalid", "message": str(exc)}
            return {
                "outcome": "response_invalid",
                # Malformed response bytes remain in prior referenced content.
                # Clear the rejected value so a surrogate cannot escape while
                # the runner encodes the accepted typed failure state.
                "state": {"error": error, "response": {}},
                "evidence": {"reason": str(exc)},
            }
        return {
            "outcome": outcome,
            "evidence": {
                "response_sha256": digest(validated),
                "semantic_outcome": outcome,
            },
        }
    raise RoleProtocolError(f"role capability does not implement cursor {cursor!r}")


# AGENT developer SHALL IMPLEMENT FUNCTION main.
def main() -> int:
    try:
        request = json_loads(sys.stdin.read())
        reply = _rail_main(request)
    except (json.JSONDecodeError, RoleProtocolError, TypeError) as exc:
        reply = {"outcome": "role_failed", "evidence": {"reason": str(exc)}}
    from capabilities.protocol import emit

    emit(request, reply)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
