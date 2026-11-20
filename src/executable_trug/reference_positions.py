# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Storage links are positions in engine schemas, never a JSON shape.

The single position table below names paths, the referenced object's schema and
its specification basis. '*' enumerates one declared map/list, not a recursive
search. Empty layouts are opaque content, including all submitted JSON.
Engine-authored person media labels identify their stored schemas. Generic
application/json objects use the schema supplied by their recorded parent
position, including old records; no payload field chooses a schema. Scan identities include the schema:
the same bytes can occur as ordinary content and as an engine envelope.
"""

from .model_call_record import CALL_REFERENCES, REFERENCE_LAYOUTS

MEDIA_LAYOUTS = {
    "application/vnd.executable-trug.person-response.v1+json": "response-v2",
}

R = "SPEC/SPEC-261003-run-record.md"
A = "SPEC/SPEC-261005-actions-gates-and-step-protocol.md"
J = "SPEC/SPEC-261003-state-children-journal.md"
E = "SPEC/SPEC-261006-recorder-extension.md"

# Each row is (path, child layout, specification section).
TRANSPORT = (
    ("response_ref", "content"),
    ("diagnostics_ref", "content"),
    ("evidence_manifest_ref", "manifest"),
    ("chunks_ref", "content"),
    ("stream_diagnostics_ref", "content"),
    ("stream_capture_ref", "content"),
    ("final_response_ref", "response-v2"),
    ("protocol_detail_ref", "content"),
)
ACTION_REFS = (
    ("input_ref", "content"),
    ("pre_state_ref", "content"),
    ("post_state_ref", "content"),
    ("output_ref", "content"),
    ("model_calls_ref", "model-calls"),
    ("environment_ref", "content"),
    ("runner_evidence_ref", "runner-evidence"),
)
POSITION_TABLE = {
    "content": (),  # R §3; J §2; A §9: programme JSON has no storage links.
    "manifest": ((("*", "object_ref"), "content", R + " §7"),),
    "response-v2": ((("evidence_refs", "*"), "content", A + " §§3,9"),),
    "detail": tuple(
        ((name,), layout, R + " §6; " + A + " §§9,12") for name, layout in TRANSPORT
    )
    + ((("model_calls_ref",), "model-calls", A + " §§7,12"),),
    "runner-evidence": tuple(
        (("transport", name), layout, A + " §§2–3,9,12") for name, layout in TRANSPORT
    ),
    **REFERENCE_LAYOUTS,
    "model-calls": CALL_REFERENCES
    + (
        (("calls", "*", "request_ref"), "content", A + " §§7,12"),
        (("calls", "*", "raw_response_ref"), "content", A + " §§7,12"),
        (("calls", "*", "final_response_ref"), "response-v2", A + " §§7,9,12"),
        (("calls", "*", "adapter", "source_ref"), "content", A + " §§7,12"),
        (("calls", "*", "adapter", "script_ref"), "content", A + " §§7,12"),
    )
    + tuple(
        (("checks", name), "content", A + " §§4,12")
        for name in ("input_ref", "pre_state_ref", "post_state_ref", "output_ref")
    ),
    "extensions": tuple(
        (("org.trugs.actions-gates-v2", name), layout, A + " §12")
        for name, layout in ACTION_REFS
    )
    + (
        (("org.trugs.secure-runner", "content_refs", "*"), "engine", E + " §2"),
        (
            ("org.trugs.secure-runner", "head_evidence", "*", "proof_ref"),
            "content",
            E + " §4",
        ),
    ),
    "entry": (
        (("data", "input_ref"), "content", R + " §3"),
        (("data", "position", "state_ref"), "content", R + " §3; " + J + " §2"),
        (("data", "request_ref"), "content", R + " §3; " + A + " §9"),
        (("data", "response_ref"), "response", R + " §3; " + A + " §9"),
        (("data", "detail_ref"), "detail", R + " §§3,6"),
        (("data", "evidence_manifest_ref"), "manifest", R + " §§3,7"),
        (("data", "diagnostics_ref"), "content", R + " §§3,6"),
    )
    + tuple(
        (("extensions",) + path, layout, spec)
        for path, layout, spec in (
            tuple(
                (("org.trugs.actions-gates-v2", name), layout, A + " §12")
                for name, layout in ACTION_REFS
            )
            + (
                (("org.trugs.secure-runner", "content_refs", "*"), "engine", E + " §2"),
                (
                    ("org.trugs.secure-runner", "head_evidence", "*", "proof_ref"),
                    "content",
                    E + " §4",
                ),
            )
        )
    ),
}


# AGENT developer SHALL IMPLEMENT FUNCTION at_path.
def at_path(value, path):
    pending = [(value, 0)]
    while pending:
        item, index = pending.pop()
        if index == len(path):
            yield item
        elif path[index] == "*":
            children = (
                item.values()
                if isinstance(item, dict)
                else item
                if isinstance(item, list)
                else ()
            )
            pending.extend((child, index + 1) for child in children)
        elif isinstance(item, dict) and path[index] in item:
            pending.append((item[path[index]], index + 1))


# AGENT developer SHALL IMPLEMENT FUNCTION reference_positions.
def reference_positions(value, layout="entries", *, media_type=None, codec=None):
    from .record_schema import validate_reference

    if layout == "entries":
        for entry in value:
            yield from reference_positions(entry, "entry")
        return
    if layout == "engine":
        layout = "content"
    # This label comes from a validated reference at a defined position,
    # never from a media_type field inside submitted JSON.
    layout = MEDIA_LAYOUTS.get(media_type, layout)
    if codec == "evidence-manifest-v1":
        layout = "manifest"
    for path, child, _spec in POSITION_TABLE[layout]:
        if "org.trugs.secure-runner" in path:
            extensions = value["extensions"] if layout == "entry" else value
            member = extensions.get("org.trugs.secure-runner", {})
            if type(member.get("version")) is not int or member["version"] != 1:
                continue
        for ref in at_path(value, path):
            if ref is None and path[-1] not in {"*", "object_ref", "proof_ref"}:
                continue
            validate_reference(ref)
            if child == "response":
                # Appends may verify only the new entry, without its genesis.
                child = (
                    "response-v2"
                    if "org.trugs.actions-gates-v2" in value["extensions"]
                    else "content"
                )
            yield ref, child


# AGENT developer SHALL IMPLEMENT FUNCTION verified_content_references.
def verified_content_references(entries, values):
    """Inspection uses the same closure and contexts as byte verification."""
    from .content import reference_key

    pending = list(reference_positions(entries))
    seen = set()
    result = []
    while pending:
        ref, layout = pending.pop()
        key = reference_key(ref)
        identity = (key, layout)
        if identity in seen:
            continue
        seen.add(identity)
        if ref["codec"] != "raw-bytes-v1":
            children = list(
                reference_positions(
                    values[key],
                    layout,
                    media_type=ref["media_type"],
                    codec=ref["codec"],
                )
            )
            result.extend(child for child, _ in children)
            pending.extend(children)
    return result
