# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Person transport and pause contract (Actions §§3,6,8,12).

The internal driver submits a closed {source: "person", value: JSON} envelope.
This is a caller declaration, not human authentication. Model outputs never
enter this seam. Absence uses a sentinel so JSON null remains a real denial.
Exact matching uses the existing type-exact captured predicate interpreter;
there is no string normalization or response-schema filtering of person values.
Expected-head compare-and-swap reuses the existing OperationWriter.
No external source code is carried.
"""

from .json_codec import clone, dumps, loads
from .record_schema import RecordError
from .step_protocol import json_value

ABSENT = object()
SPEC = "SPEC/SPEC-261005-actions-gates-and-step-protocol.md §§3,6,8,12"


# AGENT developer SHALL IMPLEMENT FUNCTION validate_submission.
def validate_submission(envelope):
    if (
        not isinstance(envelope, dict)
        or set(envelope) != {"source", "value"}
        or envelope["source"] != "person"
    ):
        raise RecordError("person_input_invalid", citations=[SPEC], recorded=False)
    try:
        json_value(envelope["value"])
    except RecordError as exc:
        raise RecordError(
            "person_input_invalid", citations=[SPEC], recorded=False
        ) from exc
    return clone(envelope)


# AGENT developer SHALL IMPLEMENT FUNCTION pause_contract.
def pause_contract(action, routes):
    """Expose captured predicates and available destinations without guessing.

    The grammar declares exact tokens/finite maps in equals/in predicates with
    an authored denial fallback. Return-count predicates remain visible beside
    them. PR10 owns graph-wide cycle/limit-path admission.
    """
    from .gates import resolve_captured

    cases = clone(action.gate["cases"])
    for case in cases:
        pending = [case["predicate"]]
        while pending:
            rule = pending.pop()
            operator, argument = next(iter(rule.items()))
            if operator == "all":
                pending.extend(argument)
            elif operator in {"equals", "in", "schema_valid"}:
                key = {"equals": "constant", "in": "set", "schema_valid": "schema"}[
                    operator
                ]
                argument[key] = {
                    "value": clone(resolve_captured(argument[key], action.definitions))
                }
    return {
        "submission": {"source": "person", "value": "any JSON value"},
        "cases": cases,
        "available_routes": clone(routes),
    }


# These media types describe engine-authored storage layouts, not user keys.
# Retained programme values are JSON strings on disk. Engine-authored envelopes
# and genuine links outside those values remain recursively verified JSON.
PERSON_CONTENT_PATHS = {
    "application/vnd.executable-trug.person-request.v1+json": (
        ("person_submission", "value"),
    ),
    "application/vnd.executable-trug.person-response.v1+json": (("result",),),
    "application/vnd.executable-trug.person-output.v1+json": ((),),
    "application/vnd.executable-trug.person-discussion-person-request.v1+json": (
        ("person_submission", "value"),
        ("invocation_request", "input"),
    ),
    "application/vnd.executable-trug.person-discussion-model-request.v1+json": (
        ("invocation_request", "input"),
        ("model_request", "input"),
    ),
    "application/vnd.executable-trug.person-discussion-call-request.v1+json": (
        ("input",),
    ),
}


# AGENT developer SHALL IMPLEMENT FUNCTION retain_person_value.
def retain_person_value(writer, value, kind):
    from .content import json_bytes

    media_type = f"application/vnd.executable-trug.person-{kind}.v1+json"
    stored = clone(value)
    for path in PERSON_CONTENT_PATHS[media_type]:
        if path:
            parent = stored
            for key in path[:-1]:
                parent = parent[key]
            parent[path[-1]] = dumps(parent[path[-1]])
        else:
            stored = dumps(stored)
    return writer.object(json_bytes(stored), "json-utf8-v1", media_type)


# AGENT developer SHALL IMPLEMENT FUNCTION retained_person_value.
def retained_person_value(values, ref):
    """Project verified storage into programme JSON exactly once, never rescan it.

    The storage reference selects the layout; no key or media_type occurring
    inside a submitted value can select a layout. Legacy ordinary JSON remains
    readable. Genuine evidence_refs and extension links are outside the encoded
    value, so their validation is unchanged.
    """
    from .content import reference_key

    stored = values[reference_key(ref)]
    paths = PERSON_CONTENT_PATHS.get(ref["media_type"])
    if paths is None:
        return stored
    if ref["codec"] != "json-utf8-v1":
        raise RecordError("invalid_content_encoding", detail="person content codec")
    value = clone(stored)
    try:
        for path in paths:
            if path:
                parent = value
                for key in path[:-1]:
                    parent = parent[key]
                parent[path[-1]] = loads(parent[path[-1]], reject_duplicates=True)
            else:
                value = loads(value, reject_duplicates=True)
    except (KeyError, TypeError, ValueError) as exc:
        raise RecordError(
            "invalid_content_encoding", detail="person content layout"
        ) from exc
    return value
