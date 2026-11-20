# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Closed v1 record metadata. Programme values belong in byte content."""

from __future__ import annotations

import base64
import re
from datetime import datetime
from uuid import UUID

from trugs_tools import digest as sdk

FORMAT = "executable-trug.run-record"
VERSION = 1
PROFILE = "trugs-tools/2.2.0:tci1:byte-envelope-v1"
CODECS = ("json-utf8-v1", "raw-bytes-v1", "evidence-manifest-v1")
MAX_INTEGER = 2**53 - 1
COMMON = {
    "format",
    "record_version",
    "identity_profile",
    "run_id",
    "seq",
    "previous",
    "kind",
    "operation_id",
    "at",
    "data",
    "extensions",
    "digest",
}
FIELDS = {
    "start": "program step_protocol_version input_ref position parent",
    "failed_start": "attempted_operation candidate parent reason_code detail_ref",
    "step_intent": "node capability capability_bytes_sha256 attempt request_ref position",
    "observation": "intent_digest node capability outcome response_ref evidence_manifest_ref diagnostics_ref position",
    "transition": "from to outcome selected observation_digest position",
    "refusal": "attempted_operation node reason_code detail_ref snapshot_check intent_digest position",
    "halt": "reason_code node detail_ref intent_digest position",
    "erasure_requested": "erasure_id scope through_seq through_digest position",
    "erased": "erasure_id request_digest scope through_seq through_digest deletion_status position",
    "terminal": "cause_digest node status detail_ref",
}
POSITION = {
    "cursor",
    "phase",
    "steps",
    "returns",
    "invocations",
    "pending_intent",
    "pending_observation",
    "state_ref",
    "halt_reason",
    "halt_node",
}
REF = {"object_id", "codec", "byte_length", "media_type"}
ADDRESS = re.compile(r"tci1-sha256-[0-9a-f]{64}\Z")
SHA256 = re.compile(r"sha256:[0-9a-f]{64}\Z")


# AGENT developer SHALL DEFINE RECORD record_error.
class RecordError(ValueError):
    """Structured refusal, including the verified prefix when a reader has one."""

    def __init__(self, reason, **evidence):
        self.reason = reason
        self.evidence = evidence
        super().__init__(reason)


# AGENT developer SHALL IMPLEMENT FUNCTION require.
def require(condition, field):
    if not condition:
        raise RecordError("invalid_record_schema", field=field)


# AGENT developer SHALL IMPLEMENT FUNCTION closed.
def closed(value, fields, field):
    require(isinstance(value, dict) and set(value) == set(fields), field)


# AGENT developer SHALL IMPLEMENT FUNCTION safe_integer.
def safe_integer(value):
    return type(value) is int and 0 <= value <= MAX_INTEGER


# AGENT developer SHALL IMPLEMENT FUNCTION identifier.
def identifier(value):
    return isinstance(value, str) and bool(value) and "\x00" not in value


# AGENT developer SHALL IMPLEMENT FUNCTION uuid_value.
def uuid_value(value):
    try:
        return isinstance(value, str) and str(UUID(value)) == value
    except (ValueError, AttributeError):
        return False


# AGENT developer SHALL IMPLEMENT FUNCTION address.
def address(value):
    return isinstance(value, str) and ADDRESS.fullmatch(value) is not None


# AGENT developer SHALL IMPLEMENT FUNCTION relative_path.
def relative_path(value):
    return (
        identifier(value)
        and not value.startswith("/")
        and all(part not in {"", ".", ".."} for part in value.split("/"))
    )


# AGENT developer SHALL IMPLEMENT FUNCTION validate_reference.
def validate_reference(ref):
    closed(ref, REF, "reference")
    if ref["codec"] not in CODECS:
        raise RecordError(
            "unsupported_record_format",
            encountered={"codec": ref["codec"]},
            supported={"codec": list(CODECS)},
        )
    require(address(ref["object_id"]), "reference.object_id")
    require(safe_integer(ref["byte_length"]), "reference.byte_length")
    require(identifier(ref["media_type"]), "reference.media_type")


# AGENT developer SHALL IMPLEMENT FUNCTION canonical_bytes.
def canonical_bytes(value):
    try:
        return sdk.canonical_encoding(value)
    except (ValueError, TypeError, RecursionError, OverflowError) as exc:
        raise RecordError("record_encoding_failed", detail=str(exc)) from exc


# AGENT developer SHALL IMPLEMENT FUNCTION byte_id.
def byte_id(domain, source):
    try:
        return sdk.content_address(
            {"domain": domain, "body_base64": base64.b64encode(source).decode("ascii")}
        )
    except (ValueError, TypeError, RecursionError, OverflowError) as exc:
        raise RecordError("record_encoding_failed", detail=str(exc)) from exc


# AGENT developer SHALL IMPLEMENT FUNCTION entry_digest.
def entry_digest(entry):
    return byte_id(
        "executable-trug.run-entry.v1",
        canonical_bytes(
            {key: value for key, value in entry.items() if key != "digest"}
        ),
    )


# AGENT developer SHALL IMPLEMENT FUNCTION references.
def references(value, layout="entries"):
    """Enumerate and validate only the positions in the engine schema table."""
    from .reference_positions import reference_positions

    for ref, _child in reference_positions(value, layout):
        yield ref


# AGENT developer SHALL IMPLEMENT FUNCTION validate_position.
def validate_position(position):
    closed(position, POSITION, "position")
    require(identifier(position["cursor"]), "position.cursor")
    require(
        isinstance(position["phase"], str)
        and position["phase"] in {"running", "halted", "terminal"},
        "position.phase",
    )
    require(safe_integer(position["steps"]), "position.steps")
    for key in ("returns", "invocations"):
        counts = position[key]
        require(isinstance(counts, dict), "position." + key)
        require(
            all(identifier(k) and safe_integer(v) for k, v in counts.items()),
            "position." + key,
        )
    for key in ("pending_intent", "pending_observation"):
        require(
            position[key] is None or position[key] == "self" or address(position[key]),
            "position." + key,
        )
    for key in ("halt_reason", "halt_node"):
        require(position[key] is None or identifier(position[key]), "position." + key)
    validate_reference(position["state_ref"])


# AGENT developer SHALL IMPLEMENT FUNCTION validate_entry.
def validate_entry(entry):
    require(isinstance(entry, dict), "entry")
    constants = {
        "format": FORMAT,
        "record_version": VERSION,
        "identity_profile": PROFILE,
    }
    encountered = {key: entry.get(key) for key in constants}
    if any(key in entry and (entry[key] != value) for key, value in constants.items()):
        raise RecordError(
            "unsupported_record_format",
            encountered=encountered,
            supported=constants | {"codec": list(CODECS)},
        )
    closed(entry, COMMON, "entry")
    require(type(entry["record_version"]) is int, "record_version")
    require(uuid_value(entry["run_id"]), "run_id")
    require(uuid_value(entry["operation_id"]), "operation_id")
    require(safe_integer(entry["seq"]), "seq")
    require(entry["previous"] is None or address(entry["previous"]), "previous")
    require(address(entry["digest"]), "digest")
    at = entry["at"]
    require(
        isinstance(at, str)
        and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z", at) is not None,
        "at",
    )
    try:
        datetime.fromisoformat(at)
    except ValueError as exc:
        raise RecordError("invalid_record_schema", field="at") from exc
    kind = entry["kind"]
    require(isinstance(kind, str) and kind in FIELDS, "kind")
    data = entry["data"]
    closed(data, FIELDS[kind].split(), "data." + kind)
    extensions = entry["extensions"]
    require(isinstance(extensions, dict), "extensions")
    require(
        all(
            isinstance(k, str)
            and re.fullmatch(r"[a-zA-Z0-9_-]+(?:\.[a-zA-Z0-9_-]+)+", k)
            and isinstance(v, dict)
            for k, v in extensions.items()
        ),
        "extensions.namespace",
    )
    # Refuse unsafe metadata integers even inside opaque namespaces. Canonical
    # encoding handles finite JSON numbers and the remaining SDK restrictions.
    pending = [entry]
    while pending:
        item = pending.pop()
        if type(item) is int:
            require(abs(item) <= MAX_INTEGER, "metadata.integer")
        elif isinstance(item, dict):
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
    if "position" in data and data["position"] is not None:
        validate_position(data["position"])
    for key in (
        "input_ref",
        "request_ref",
        "response_ref",
        "detail_ref",
        "evidence_manifest_ref",
        "diagnostics_ref",
    ):
        if key in data:
            if key in {"input_ref", "request_ref", "response_ref"}:
                require(data[key] is not None, key)
            if data[key] is not None:
                validate_reference(data[key])
    from .actions_record import validate_member

    validate_member(entry)
    list(references(extensions, "extensions"))
    for key in (
        "node",
        "capability",
        "outcome",
        "from",
        "to",
        "attempted_operation",
        "reason_code",
        "status",
    ):
        if key in data:
            require(
                (
                    key == "node"
                    and data[key] is None
                    and kind in {"refusal", "halt", "terminal"}
                )
                or identifier(data[key]),
                key,
            )
    for key in (
        "intent_digest",
        "observation_digest",
        "cause_digest",
        "request_digest",
        "through_digest",
    ):
        if key in data:
            require(
                (key in {"intent_digest", "observation_digest"} and data[key] is None)
                or address(data[key]),
                key,
            )
    if "selected" in data:
        require(type(data["selected"]) is bool, "selected")
    if "parent" in data and data["parent"] is not None:
        parent = data["parent"]
        closed(parent, {"run_id", "head_digest", "declaration_id"}, "parent")
        require(
            uuid_value(parent["run_id"])
            and address(parent["head_digest"])
            and identifier(parent["declaration_id"]),
            "parent",
        )
    if kind == "start":
        program = data["program"]
        fields = {
            "snapshot_id",
            "snapshot_store",
            "rail_path",
            "rail_id",
            "rail_l1",
            "rail_bytes_sha256",
        }
        require(
            isinstance(program, dict) and set(program) in (fields, fields | {"name"}),
            "program",
        )
        for key in ("snapshot_id", "rail_id", "rail_l1"):
            require(address(program[key]), "program." + key)
        require(
            isinstance(program["rail_bytes_sha256"], str)
            and SHA256.fullmatch(program["rail_bytes_sha256"]) is not None,
            "program.rail_bytes_sha256",
        )
        require(
            identifier(program["snapshot_store"])
            and program["snapshot_store"].startswith("/")
            and all(p not in {".", ".."} for p in program["snapshot_store"].split("/")),
            "program.snapshot_store",
        )
        require(relative_path(program["rail_path"]), "program.rail_path")
        require("name" not in program or identifier(program["name"]), "program.name")
        require(
            safe_integer(data["step_protocol_version"])
            and data["step_protocol_version"] > 0,
            "step_protocol_version",
        )
    elif kind == "failed_start":
        candidate = data["candidate"]
        closed(candidate, {"snapshot_id", "rail_id", "rail_path"}, "candidate")
        for key in ("snapshot_id", "rail_id"):
            require(
                candidate[key] is None or address(candidate[key]), "candidate." + key
            )
        require(
            candidate["rail_path"] is None or relative_path(candidate["rail_path"]),
            "candidate.rail_path",
        )
    elif kind == "step_intent":
        require(safe_integer(data["attempt"]) and data["attempt"] > 0, "attempt")
        require(
            isinstance(data["capability_bytes_sha256"], str)
            and SHA256.fullmatch(data["capability_bytes_sha256"]) is not None,
            "capability_bytes_sha256",
        )
    elif kind == "refusal" and data["snapshot_check"] is not None:
        check = data["snapshot_check"]
        closed(
            check,
            [
                "snapshot_id",
                "rail_id",
                "check",
                "relative_path",
                "json_location",
                "expected",
                "observed",
                "missing_or_unreadable",
            ],
            "snapshot_check",
        )
        for key in ("snapshot_id", "rail_id"):
            require(check[key] is None or address(check[key]), "snapshot_check." + key)
        # R §3 permits digest, size and mode metadata here. Structured values
        # and diagnostic text must be stored in the refusal's detail_ref.
        for key in ("expected", "observed"):
            value = check[key]
            require(
                value is None
                or address(value)
                or (isinstance(value, str) and SHA256.fullmatch(value) is not None)
                or safe_integer(value),
                "snapshot_check." + key,
            )
        require(
            check["check"] is None or identifier(check["check"]), "snapshot_check.check"
        )
        require(
            check["relative_path"] is None or relative_path(check["relative_path"]),
            "snapshot_check.relative_path",
        )
        require(
            check["json_location"] is None or identifier(check["json_location"]),
            "snapshot_check.json_location",
        )
        require(
            check["missing_or_unreadable"] is None
            or type(check["missing_or_unreadable"]) is bool
            or identifier(check["missing_or_unreadable"]),
            "snapshot_check.missing_or_unreadable",
        )
    if kind in {"erasure_requested", "erased"}:
        require(uuid_value(data["erasure_id"]), "erasure_id")
        closed(data["scope"], {"run_id", "content"}, "scope")
        require(
            data["scope"] == {"run_id": entry["run_id"], "content": "entire-run-store"},
            "scope",
        )
        require(safe_integer(data["through_seq"]), "through_seq")
        if kind == "erased":
            require(data["deletion_status"] == "completed", "deletion_status")
    canonical_bytes(entry)
