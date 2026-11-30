# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Closed v2 transport; no record completion, state mutation or route selection.

Internal PR5 seam, not the production cursor cutover. Requests use explicit
BINDS-selected maps supplied by the caller. Token allocation/intent association
belongs to the cursor; this layer checks the exact token supplied to it.
Frames are newline-delimited UTF-8 JSON, sequence zero onward. Chunk payload is
`content` (JSON) or `diagnostic_base64` (raw bytes); final payload is `response`.
Final response acceptance is delayed until EOF proves there was no trailing frame.
Closed/versioned validation follows this engine's role_runtime.py pattern at
7db79b473cbc9e57cf3b3ad4e66be68a38864b6e; no external code carried.
"""

from __future__ import annotations

import base64
import binascii
import math
from typing import Any

from .content import json_bytes
from .json_codec import clone, loads
from .record_schema import RecordError, validate_reference
from .state import merge_state

REQUEST_FIELDS = frozenset(
    {
        "step_protocol_version",
        "action_id",
        "action_kind",
        "input",
        "surface",
        "environment",
        "pre_state",
        "response_contract",
        "evidence_workspace_ref",
        "invocation_token",
    }
)
RESPONSE_FIELDS = frozenset(
    {
        "step_protocol_version",
        "invocation_token",
        "result",
        "evidence_refs",
    }
)
SPEC = "SPEC-261005-actions-gates-and-step-protocol §9"

# Byte budgets leave headroom for ordinary action results and binary diagnostics.
FRAME_LIMIT = 8 * 1024 * 1024
CONTENT_LIMIT = 16 * 1024 * 1024


def limit_exceeded(name: str, limit: int) -> RecordError:
    return RecordError(
        "step_response_incomplete",
        spec=SPEC,
        limit=name,
        limit_bytes=limit,
        detail=f"{name} exceeded ({limit} bytes)",
    )


def detached_error(error: RecordError) -> RecordError:
    """Keep protocol reason and evidence without retaining exception stacks."""
    return RecordError(error.reason, **error.evidence)


# AGENT developer SHALL IMPLEMENT FUNCTION invalid.
def invalid(detail, reason="step_response_invalid"):
    return RecordError(reason, spec=SPEC, detail=detail)


# AGENT developer SHALL IMPLEMENT FUNCTION closed.
def closed(value, required, optional=frozenset()):
    if (
        not isinstance(value, dict)
        or not required <= set(value)
        or set(value) - required - optional
    ):
        raise invalid("missing or unknown envelope fields")


# AGENT developer SHALL IMPLEMENT FUNCTION json_value.
def json_value(value):
    """Validate domain JSON iteratively, including finite numbers and string keys."""
    try:
        json_bytes(value)
    except (ValueError, TypeError, RecordError) as exc:
        raise invalid("unencodable JSON value") from exc
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            if any(not isinstance(key, str) for key in item):
                raise invalid("JSON object keys must be strings")
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
        elif isinstance(item, float):
            if not math.isfinite(item):
                raise invalid("nonfinite JSON number")
        elif item is not None and not isinstance(item, (str, bool, int)):
            raise invalid("not a JSON value")


# AGENT developer SHALL IMPLEMENT FUNCTION identity.
def identity(value, token):
    if (
        type(value["step_protocol_version"]) is not int
        or value["step_protocol_version"] != 2
    ):
        raise invalid("unsupported step protocol", "unsupported_step_protocol")
    if not isinstance(token, str) or not token or value["invocation_token"] != token:
        raise invalid("invocation token mismatch")


# AGENT developer SHALL IMPLEMENT FUNCTION validate_request.
def validate_request(value, token):
    closed(value, REQUEST_FIELDS)
    identity(value, token)
    json_value(value)
    if (
        not isinstance(value["action_id"], str)
        or not value["action_id"]
        or not isinstance(value["action_kind"], str)
        or value["action_kind"] not in {"tool", "program", "model", "person"}
    ):
        raise invalid("invalid action identity")
    for field in ("input", "pre_state", "surface"):
        if not isinstance(value[field], dict):
            raise invalid("selected maps must be objects")
    if not isinstance(value["environment"], str) or not value["environment"]:
        raise invalid("environment must name its declared selection")
    if value["response_contract"] is not None and not isinstance(
        value["response_contract"], (dict, bool)
    ):
        raise invalid("invalid response contract")
    # Workspace locators are runner-supplied paths, not content object refs.
    closed(
        value["evidence_workspace_ref"],
        {"evidence_dir", "tickets_dir"},
        {"run_id", "graph_sha256"},
    )
    if any(
        not isinstance(path, str) or not path
        for path in value["evidence_workspace_ref"].values()
    ):
        raise invalid("invalid evidence workspace")
    return clone(value)


# AGENT developer SHALL IMPLEMENT FUNCTION validate_response.
def validate_response(value, token):
    closed(value, RESPONSE_FIELDS, {"state_patch"})
    identity(value, token)
    json_value(value)
    if "state_patch" in value and not isinstance(value["state_patch"], dict):
        raise invalid("state_patch must be an object")
    if not isinstance(value["evidence_refs"], dict):
        raise invalid("evidence_refs must be a named reference map")
    for name, ref in value["evidence_refs"].items():
        if not name:
            raise invalid("empty evidence name")
        try:
            validate_reference(ref)
        except RecordError as exc:
            raise invalid("invalid declared evidence reference") from exc
    return clone(value)


# AGENT developer SHALL IMPLEMENT FUNCTION decode_response.
def decode_response(source, token):
    """Explicit non-streamed response transport; never infer/upgrade a format."""
    if len(source) > CONTENT_LIMIT:
        raise limit_exceeded("CONTENT_LIMIT", CONTENT_LIMIT)
    try:
        value = loads(source.decode("utf-8"), reject_duplicates=True)
    except (ValueError, UnicodeError) as exc:
        raise invalid("malformed UTF-8 JSON response") from exc
    if len(json_bytes(value)) > CONTENT_LIMIT:
        raise limit_exceeded("CONTENT_LIMIT", CONTENT_LIMIT)
    return validate_response(value, token)


# AGENT developer SHALL IMPLEMENT FUNCTION candidate_state.
def candidate_state(program, node, current, response, definition_root, *, token):
    """Reuse J §2's complete atomic validation; caller owns later publication."""
    final = validate_response(response, token)
    patch = final.get("state_patch", {})
    return merge_state(program, node, current, {"state": patch}, definition_root)


# AGENT developer SHALL DEFINE RECORD step_stream.
class StepStream:
    """Incremental framing. Chunks remain provisional even after a final arrives."""

    def __init__(self, token):
        if not isinstance(token, str) or not token:
            raise invalid("empty invocation token")
        self.token = token
        self.sequence = 0
        self.chunks: list[Any] = []
        self.content_bytes = 2  # Serialized empty chunk list, including brackets.
        self.diagnostics = bytearray()
        self.diagnostic_bytes_seen = 0
        self._buffer = bytearray()
        self._final: dict[str, Any] | None = None
        self.error: RecordError | None = None
        self._ended = False

    def feed(self, source):
        if self._ended:
            raise invalid("bytes after EOF")
        if self.error is not None:
            return  # Raw transport capture has its own independent byte budget.
        offset = 0
        while offset < len(source):
            newline = source.find(b"\n", offset)
            end = len(source) if newline < 0 else newline
            available = FRAME_LIMIT - len(self._buffer)
            if end - offset > available:
                self._buffer.extend(source[offset : offset + available])
                self.error = limit_exceeded("FRAME_LIMIT", FRAME_LIMIT)
                return
            self._buffer.extend(source[offset:end])
            if newline < 0:
                return
            line = bytes(self._buffer)
            self._buffer.clear()
            try:
                self._frame(line)
            except RecordError as exc:
                self.error = detached_error(exc)
                return
            offset = newline + 1

    def _retain(self, value: Any, separator: int = 0) -> None:
        size = len(json_bytes(value)) + separator
        if self.content_bytes + size > CONTENT_LIMIT:
            raise limit_exceeded("CONTENT_LIMIT", CONTENT_LIMIT)
        self.content_bytes += size

    def _frame(self, source):
        try:
            frame = loads(source.decode("utf-8"), reject_duplicates=True)
        except (ValueError, UnicodeError) as exc:
            raise invalid("malformed UTF-8 JSON frame") from exc
        if not isinstance(frame, dict):
            raise invalid("frame must be an object")
        kind = frame.get("kind")
        payload = (
            {
                "content": "content",
                "diagnostic": "diagnostic_base64",
                "final": "response",
            }.get(kind)
            if isinstance(kind, str)
            else None
        )
        if payload is None:
            raise invalid("unknown frame kind")
        closed(
            frame,
            {"step_protocol_version", "invocation_token", "sequence", "kind", payload},
        )
        identity(frame, self.token)
        if type(frame["sequence"]) is not int or frame["sequence"] != self.sequence:
            raise invalid("nonmonotone frame sequence")
        if self._final is not None:
            raise invalid("frame after final")
        self.sequence += 1
        if kind == "final":
            self._retain(frame["response"])
            self._final = validate_response(frame["response"], self.token)
        elif kind == "content":
            json_value(frame["content"])
            self._retain(frame["content"], separator=int(bool(self.chunks)))
            self.chunks.append(clone(frame["content"]))
        else:
            try:
                raw = base64.b64decode(frame["diagnostic_base64"], validate=True)
            except (ValueError, TypeError, binascii.Error) as exc:
                raise invalid("malformed diagnostic bytes") from exc
            self.diagnostic_bytes_seen += len(raw)
            self.diagnostics.extend(raw[: max(0, 1024 * 1024 - len(self.diagnostics))])

    def finish(self):
        if self._ended:
            raise invalid("duplicate EOF")
        self._ended = True
        if self.error is None and self._buffer:
            try:
                line = bytes(self._buffer)
                self._buffer.clear()
                self._frame(line)
            except RecordError as exc:
                self.error = detached_error(exc)
        if self.error is not None:
            raise detached_error(self.error)
        if self._final is None:
            raise invalid("EOF without final", "step_response_incomplete")
        return clone(self._final)


# AGENT developer SHALL IMPLEMENT FUNCTION accept_model_response.
def accept_model_response(raw, token, transport):
    from .model_admission import scan_model_output

    if transport == "frames":
        stream = StepStream(token)
        stream.feed(raw)
        response = stream.finish()
        for chunk in stream.chunks:
            scan_model_output(chunk)
    elif transport == "final":
        response = decode_response(raw, token)
    else:
        raise RecordError("step_response_invalid", citations=[SPEC])
    scan_model_output(response["result"])
    if "state_patch" in response:
        scan_model_output(response["state_patch"])
    return response
