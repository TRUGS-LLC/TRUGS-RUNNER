# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Test-only, versioned comparison views. Originals are verified before mapping.

The view is not an executable record. Only identified transport fields are
mapped; arbitrary programme strings and binary diagnostics remain evidence.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import shlex
import sys
from pathlib import Path

from executable_trug.content import (
    content_reference,
    json_bytes,
    object_id,
    read_object,
)
from executable_trug.record import read_record
from executable_trug.record_schema import RecordError, entry_digest
from executable_trug.runner import readmit_binding
from executable_trug.snapshot import SnapshotError

VERSION = 2


# Reviewed transport sources: record_schema core entries/positions; runner v1
# requests/surfaces; letter receipt/dispatch_agent; development workflow adapter.
# User result, input, detail and evidence subtrees have no general policy.
TRANSPORT_FIELDS = {}
CONTENT_ROLES = {
    "start": {"input_ref": "input"},
    "step_intent": {"request_ref": "request"},
    "observation": {
        "response_ref": "response",
        "diagnostics_ref": "diagnostics",
        "evidence_manifest_ref": "manifest",
    },
    "refusal": {
        "detail_ref": "opaque",
        "diagnostics_ref": "diagnostics",
        "response_ref": "response",
        "evidence_manifest_ref": "manifest",
    },
    "halt": {"detail_ref": "opaque"},
    "failed_start": {"detail_ref": "opaque"},
    "terminal": {"detail_ref": "opaque"},
}
for kind in (
    "start",
    "step_intent",
    "observation",
    "transition",
    "refusal",
    "halt",
    "failed_start",
    "terminal",
    "erasure_requested",
    "erased",
):
    role = "entry:" + kind
    for field in CONTENT_ROLES.get(kind, {}):
        TRANSPORT_FIELDS[role, (field,)] = {"@reference": True}
    TRANSPORT_FIELDS[role, ("position", "state_ref")] = {"@reference": True}
    TRANSPORT_FIELDS[role, ("position",)] = {
        "pending_intent": "digest",
        "pending_observation": "digest",
    }
    TRANSPORT_FIELDS[role, ("program",)] = {"snapshot_store": "locator"}
TRANSPORT_FIELDS["manifest", ("*", "object_ref")] = {"@reference": True}
TRANSPORT_FIELDS["completion_detail", ()] = {}
for field, kind in (
    ("response_ref", "response"),
    ("diagnostics_ref", "diagnostics"),
    ("evidence_manifest_ref", "manifest"),
):
    TRANSPORT_FIELDS["completion_detail", (field,)] = {"@reference": True}
TRANSPORT_FIELDS["head", ()] = {"run_id": "run", "entry_digest": "digest"}
TRANSPORT_FIELDS["request", ()] = {"run_id": "run", "evidence_dir": "locator"}
TRANSPORT_FIELDS["request", ("_compatibility",)] = {
    k: "locator" for k in ("run_dir", "evidence_dir", "tickets_dir")
}
TRANSPORT_FIELDS["receipt", ()] = {"run_id": "run"}
TRANSPORT_FIELDS["diagnostics", ()] = {"intent_digest": "digest"}
TRANSPORT_FIELDS["unresolved_detail", ()] = {"intent_digest": "digest"}
TRANSPORT_FIELDS["worker_response", ("evidence",)] = {
    "command": "command",
    "transcript": "locator",
}
for role, prefix in (
    ("state", ()),
    ("request", ("state",)),
    ("adapter_response", ("state",)),
    ("cli", ()),
    ("cli", ("state",)),
    ("cli", ("programme_state",)),
):
    TRANSPORT_FIELDS[role, prefix + ("workflow", "trace", "*", "child_head")] = {
        "run_id": "run",
        "entry_digest": "digest",
    }
TRANSPORT_FIELDS["adapter_response", ("evidence", "child_head")] = {
    "run_id": "run",
    "entry_digest": "digest",
}
for prefix in (("head",), ("evidence", "head"), ("evidence", "last_verified_head")):
    TRANSPORT_FIELDS["cli", prefix] = {"run_id": "run", "entry_digest": "digest"}
TRANSPORT_FIELDS["cli", ("evidence",)] = {
    k: "locator" for k in ("run_locator", "legacy_path", "path")
}
TRANSPORT_FIELDS["cli", ("evidence", "detail")] = {"intent_digest": "digest"}
for prefix in (("position",), ("evidence", "position")):
    TRANSPORT_FIELDS["cli", prefix] = {
        "pending_intent": "digest",
        "pending_observation": "digest",
    }
    TRANSPORT_FIELDS["cli", prefix + ("state_ref",)] = {"@reference": True}
for field in ("response_ref", "diagnostics_ref", "evidence_manifest_ref"):
    TRANSPORT_FIELDS["cli", ("evidence", "detail", field)] = {"@reference": True}
TRANSPORT_FIELDS["cli", ("events", "*")] = {"observation_digest": "digest"}
TRANSPORT_FIELDS["cli", ("events", "*", "position")] = {
    "pending_intent": "digest",
    "pending_observation": "digest",
}
TRANSPORT_FIELDS["cli", ("events", "*", "position", "state_ref")] = {"@reference": True}


# AGENT developer SHALL IMPLEMENT FUNCTION verified_fixture.
def verified_fixture(directory):
    directory = Path(directory)
    manifest = json.loads((directory / "manifest.json").read_text())
    result = {}
    assert set(manifest["files"]) == {
        str(p.relative_to(directory))
        for p in directory.rglob("*")
        if p.is_file() and p.name != "manifest.json"
    }
    for name, expected in manifest["files"].items():
        path = Path(name)
        assert not path.is_absolute() and ".." not in path.parts
        data = (directory / path).read_bytes()
        assert hashlib.sha256(data).hexdigest() == expected, name
        result[name] = data
    return result


# AGENT developer SHALL IMPLEMENT FUNCTION transport_bytes.
def transport_bytes(raw, original, normalized):
    """Replace only changed JSON scalar tokens; preserve raw transport whitespace."""
    pending = [(original, normalized)]
    scalars = []
    while pending:
        old, new = pending.pop()
        if isinstance(old, dict):
            for key in reversed(list(old)):
                pending.append((old[key], new[key]))
                pending.append((key, key))
        elif isinstance(old, list):
            pending.extend(reversed(list(zip(old, new, strict=True))))
        else:
            scalars.append((old, new))
    pattern = rb'"(?:[^"\\]|\\.)*"|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|true|false|null'
    matches = list(re.finditer(pattern, raw))
    assert len(matches) == len(scalars)
    output, offset = [], 0
    for match, (old, new) in zip(matches, scalars, strict=True):
        assert json.loads(match[0]) == old
        output.append(raw[offset : match.start()])
        output.append(match[0] if old == new else json_bytes(new))
        offset = match.end()
    output.append(raw[offset:])
    return b"".join(output)


# AGENT developer SHALL DEFINE RECORD comparison_view.
class ComparisonView:
    def __init__(self, case):
        self.case = Path(case)
        self.digests = {}
        self.ids = {}
        self.operations = {}
        self.objects = {}
        self.evidence_paths = {}
        self.programme_objects = set()
        self.object_kinds = {}
        self.receipts = {}
        self.receipt_digests = {}

    def locator(self, value):
        path = Path(value)
        try:
            return "<CASE>/" + str(path.relative_to(self.case))
        except ValueError:
            return value

    def command(self, value):
        return shlex.join(
            [
                "<PYTHON>" if v == sys.executable else self.locator(v)
                for v in shlex.split(value)
            ]
        )

    def transport(self, value, *, kind="cli", protected=False, path=()):
        """Only the named producer's allow-listed paths carry transport meaning.

        Unknown kinds/paths, including arbitrary detail and user evidence, are
        opaque. Wildcards below match list indices only, never dictionary keys.
        """
        if isinstance(value, list):
            return [
                self.transport(v, kind=kind, path=path + (i,))
                for i, v in enumerate(value)
            ]
        if not isinstance(value, dict):
            return value
        policy_path = tuple("*" if isinstance(p, int) else p for p in path)
        rules = TRANSPORT_FIELDS.get((kind, policy_path), {})
        if rules.get("@reference"):
            return self.reference(value)
        result = {
            k: self.transport(v, kind=kind, path=path + (k,)) for k, v in value.items()
        }
        for key, action in rules.items():
            if key not in value:
                continue
            if action == "locator":
                result[key] = self.locator(value[key])
            elif action == "command":
                result[key] = self.command(value[key])
            elif action == "run":
                result[key] = self.ids.get(value[key], value[key])
            elif action == "digest":
                result[key] = self.digests.get(value[key], value[key])
        if kind == "receipt" and path == ():
            body = {k: v for k, v in value.items() if k != "digest"}
            valid = receipt_digest(body) == value["digest"]
            result["digest"] = (
                receipt_digest({k: v for k, v in result.items() if k != "digest"})
                if valid
                else self.receipt_digests.get(value["digest"], value["digest"])
            )
            if valid:
                self.receipt_digests[value["digest"]] = result["digest"]
            self.receipts[receipt_digest(result)] = valid
        return result

    def object_kind(self, object_id):
        return self.object_kinds.get(object_id, "opaque")

    def reference(self, ref):
        key = tuple(ref[k] for k in ("object_id", "codec", "byte_length", "media_type"))
        raw = self.sources[key]
        if ref["codec"] != "raw-bytes-v1":
            raw = json_bytes(
                self.transport(
                    self.values[key],
                    kind=self.object_kind(ref["object_id"]),
                )
            )
        else:
            evidence_path = self.evidence_paths.get(ref["object_id"], "")
            if (
                evidence_path.startswith("worker")
                and evidence_path.endswith(".log")
                and raw.startswith(b"$ ")
            ):
                header, separator, remainder = raw.partition(b"\n")
                raw = (
                    b"$ "
                    + self.command(header[2:].decode()).encode()
                    + separator
                    + remainder
                )
            # Receipt evidence carries typed run identity; binary/text evidence
            # and diagnostics do not undergo path or substring replacement.
            try:
                decoded = json.loads(raw)
            except (ValueError, UnicodeError):
                decoded = None
            if self.object_kind(ref["object_id"]) in {
                "receipt",
                "request",
            } and isinstance(decoded, dict):
                raw = json_bytes(
                    self.transport(decoded, kind=self.object_kind(ref["object_id"]))
                )
        normalized = content_reference(raw, ref["codec"], ref["media_type"])
        self.objects[normalized["object_id"]] = {
            "bytes_base64": base64.b64encode(raw).decode(),
            "byte_length": len(raw),
        }
        return normalized

    def run(self, run, *, snapshot_failure=None):
        view = read_record(run)
        if not view.chain_integrity or view.content_status != "available":
            raise RecordError(
                "comparison_original_unavailable", content_status=view.content_status
            )
        binding = view.entries[0]["data"].get("program")
        if binding is not None:
            try:
                readmit_binding(binding)
            except SnapshotError as exc:
                if snapshot_failure is None:
                    raise
                assert exc.check == snapshot_failure
                failure = {
                    "check": exc.check,
                    "relative_path": exc.relative_path,
                    "expected": exc.expected,
                    "observed": exc.observed,
                    "missing_or_unreadable": exc.missing_or_unreadable,
                }
            else:
                assert snapshot_failure is None, (
                    "expected snapshot corruption disappeared"
                )
                failure = None
        else:
            assert snapshot_failure is None
            failure = None
        label = str(Path(run).relative_to(self.case))
        self.ids[view.head["run_id"]] = "<RUN:" + label + ">"
        self.sources, self.values = view.sources, view.values
        for entry in view.entries:
            if "input_ref" in entry["data"]:
                self.programme_objects.add(entry["data"]["input_ref"]["object_id"])
            position = entry["data"].get("position")
            if position is not None:
                self.programme_objects.add(position["state_ref"]["object_id"])
        for key, decoded in view.values.items():
            if key[1] == "evidence-manifest-v1":
                for item in decoded:
                    self.evidence_paths[item["object_ref"]["object_id"]] = item["path"]
        # Provenance comes from verified entry references and captured manifests,
        # never from keys in an arbitrary JSON object.
        for entry in view.entries:
            data = entry["data"]
            for field, kind in CONTENT_ROLES.get(entry["kind"], {}).items():
                ref = data.get(field)
                if ref is not None:
                    self.object_kinds[ref["object_id"]] = kind
            if data.get("position") is not None:
                self.object_kinds[data["position"]["state_ref"]["object_id"]] = "state"
            if (
                data.get("detail_ref")
                and data.get("reason_code") == "invocation_unresolved"
            ):
                self.object_kinds[data["detail_ref"]["object_id"]] = "unresolved_detail"
            if data.get("detail_ref") and data.get("reason_code") in {
                "state_result_invalid",
                "capability_result_refused",
            }:
                self.object_kinds[data["detail_ref"]["object_id"]] = "completion_detail"
        for entry in view.entries:
            data = entry["data"]
            if (
                self.object_kind(data.get("detail_ref", {}).get("object_id"))
                == "completion_detail"
            ):
                ref = data["detail_ref"]
                key = tuple(
                    ref[k] for k in ("object_id", "codec", "byte_length", "media_type")
                )
                for field, kind in (
                    ("response_ref", "response"),
                    ("diagnostics_ref", "diagnostics"),
                    ("evidence_manifest_ref", "manifest"),
                ):
                    nested = self.values[key].get(field)
                    if nested:
                        self.object_kinds[nested["object_id"]] = kind
            if entry["kind"] == "observation":
                intent = resolve_entry_reference(
                    {"entries": view.entries}, data["intent_digest"], "step_intent"
                )
                response_kind = {
                    "dispatch_agent": "worker_response",
                    "orchestration_runtime": "adapter_response",
                }.get(intent["data"]["capability"], "response")
                self.object_kinds[data["response_ref"]["object_id"]] = response_kind
        for oid, evidence_path in self.evidence_paths.items():
            if re.fullmatch(r"receipt-[0-9]{6}\.json", evidence_path):
                self.object_kinds[oid] = "receipt"
            elif evidence_path == "tickets/current.json":
                self.object_kinds[oid] = "request"
        # The collector also publishes raw stdout. Its parsed value must match
        # a verified response object before it inherits that response's policy.
        response_values = [
            (self.values[k], self.object_kind(k[0]))
            for k in self.values
            if self.object_kind(k[0])
            in {"response", "worker_response", "adapter_response"}
        ]
        for path in (Path(run) / "content/objects").iterdir():
            if path.stem in self.object_kinds:
                continue
            try:
                decoded = json.loads(path.read_bytes())
            except (ValueError, UnicodeError):
                continue
            for response, kind in response_values:
                if decoded == response:
                    self.object_kinds[path.stem] = kind
                    break
        entries = []
        for original in view.entries:
            entry = dict(original)
            entry["run_id"] = self.ids[original["run_id"]]
            operation = original["operation_id"]
            self.operations.setdefault(operation, f"<OP:{label}:{original['seq']}>")
            entry["operation_id"] = self.operations[operation]
            entry["at"] = "<TIME>"
            entry["previous"] = self.digests.get(original["previous"])
            data = self.transport(original["data"], kind="entry:" + original["kind"])
            for key in (
                "intent_digest",
                "observation_digest",
                "cause_digest",
                "through_digest",
                "request_digest",
            ):
                if original["data"].get(key) in self.digests:
                    data[key] = self.digests[original["data"][key]]
            position = data.get("position")
            if position is not None:
                for key in ("pending_intent", "pending_observation"):
                    if position[key] in self.digests:
                        position[key] = self.digests[position[key]]
            entry["data"] = data
            entry["digest"] = entry_digest(entry)
            self.digests[original["digest"]] = entry["digest"]
            entries.append(entry)
        # Published raw stdout can be intentionally unreferenced after accepted
        # JSON is recorded. Retain it too, with exact framing and whitespace.
        all_objects = []
        for path in sorted((Path(run) / "content/objects").iterdir()):
            if not path.name.endswith(".blob"):
                raise RecordError("comparison_object_inventory", path=str(path))
            raw = read_object(
                run,
                {
                    "object_id": path.stem,
                    "codec": "raw-bytes-v1",
                    "byte_length": path.stat().st_size,
                    "media_type": "application/octet-stream",
                },
            )
            assert object_id(raw) == path.stem
            try:
                decoded = json.loads(raw)
            except (ValueError, UnicodeError):
                decoded = None
            if isinstance(decoded, (dict, list)):
                normalized = self.transport(decoded, kind=self.object_kind(path.stem))
                # Receipt validity annotation belongs to the decoded comparison
                # envelope, not to the original raw scalar token inventory.
                if isinstance(normalized, dict):
                    normalized.pop("receipt_checksum_valid", None)
                raw = transport_bytes(raw, decoded, normalized)
            elif path.stem in self.evidence_paths:
                evidence_path = self.evidence_paths[path.stem]
                if (
                    evidence_path.startswith("worker")
                    and evidence_path.endswith(".log")
                    and raw.startswith(b"$ ")
                ):
                    header, sep, tail = raw.partition(b"\n")
                    raw = (
                        b"$ " + self.command(header[2:].decode()).encode() + sep + tail
                    )
            normalized_id = object_id(raw)
            self.objects[normalized_id] = {
                "bytes_base64": base64.b64encode(raw).decode(),
                "byte_length": len(raw),
            }
            all_objects.append(normalized_id)
        return {
            "entries": entries,
            "head": self.transport(view.head, kind="head"),
            "content_status": view.content_status,
            "snapshot_failure": failure,
            "published_objects": sorted(all_objects),
        }


# AGENT developer SHALL IMPLEMENT FUNCTION receipt_digest.
def receipt_digest(value):
    return (
        "sha256:"
        + hashlib.sha256(
            json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
    )


# AGENT developer SHALL IMPLEMENT FUNCTION checkpoint.
def checkpoint(case, *, snapshot_failure=None, allow_absent=False):
    normalizer = ComparisonView(case)
    runs = {}
    # Independent adapter subruns are normalized before the parent links them.
    roots = sorted(
        (p.parent.parent for p in (Path(case) / "run").rglob("record/entries")),
        key=lambda p: (-len(p.parts), str(p)),
    )
    if not roots and not allow_absent:
        raise RecordError("comparison_trace_missing")
    for run in roots:
        runs[str(run.relative_to(case))] = normalizer.run(
            run,
            snapshot_failure=snapshot_failure if run == Path(case) / "run" else None,
        )
    return {
        "representation_version": VERSION,
        "runs": runs,
        "objects": normalizer.objects,
        "receipt_checks": normalizer.receipts,
    }, normalizer


# AGENT developer SHALL IMPLEMENT FUNCTION compare.
def compare(left, right):
    assert left["representation_version"] == right["representation_version"] == VERSION
    return left == right


# Reviewed v1 -> v2 format mappings for the retained PR14 classes. These literal
# tables are independent of baseline loading. Unknown old classes fail closed.
# J section 2 splits capability_result_refused into state_result_invalid; the
# exact message/key/value is retained. S admission moves stderr into failed_start.
REFUSAL_CLASSES = {
    "a SHALL_NOT edge forbids 'orchestrator' to invoke 'read_character'": (
        "permission_refused",
        {"actor": "orchestrator", "capability": "read_character", "forbidden": True},
    ),
    "capability 'ask_worker' proposed 'not_in_the_faq' for 'answer', which names no node in 'faq' carrying 'answer' of type 'RECORD'": (
        "state_result_invalid",
        {
            "diagnostics": ["gate faq rejects proposed id"],
            "failing_value": "not_in_the_faq",
            "key": "answer",
            "message": "gate faq rejects proposed id",
            "schema_location": ["state_rules", "answer", "schema"],
        },
    ),
    "capability 'ask_worker' proposed 'reset_password' for 'answer', which names no node in 'faq' carrying 'answer' of type 'RECORD'": (
        "state_result_invalid",
        {
            "diagnostics": ["gate faq rejects proposed id"],
            "failing_value": "reset_password",
            "key": "answer",
            "message": "gate faq rejects proposed id",
            "schema_location": ["state_rules", "answer", "schema"],
        },
    ),
    "capability 'ask_worker' proposed ['reset_password'] for 'answer', which names no node in 'faq' carrying 'answer' of type 'RECORD'": (
        "state_result_invalid",
        {
            "diagnostics": ["value fails type"],
            "failing_value": ["reset_password"],
            "key": "answer",
            "message": "value fails type",
            "schema_location": ["state_rules", "answer", "schema", "type"],
        },
    ),
    "capability 'oracle' tried to set ['answer'], which only a node gated on it may set": (
        "state_result_invalid",
        {
            "diagnostics": ["writer has no gate for this key"],
            "failing_value": "reset_password",
            "key": "answer",
            "message": "writer has no gate for this key",
            "schema_location": ["state_rules", "answer", "schema"],
        },
    ),
    "capability 'read_character' returned outcome 'wat', which 'receive_character' cannot produce; it declares ['character_received', 'input_exhausted']": (
        "capability_result_refused",
        {"message": "response outcome is not authored at this node"},
    ),
    "capability 'read_character' tried to set ['cursor'], which the programme does not declare": (
        "state_result_invalid",
        {
            "diagnostics": ["undeclared state key"],
            "failing_value": "passed",
            "key": "cursor",
            "message": "undeclared state key",
            "schema_location": ["state_rules", "cursor", "schema"],
        },
    ),
    "no SHALL or MAY edge permits 'orchestrator' to invoke 'read_character'": (
        "permission_refused",
        {"actor": "orchestrator", "capability": "read_character", "forbidden": False},
    ),
    "node 'choose_answer': capability 'ask_worker' was invoked (attempt 1) and no observation was committed; it is not invoked again, and the run is halted for a person to resolve": (
        "invocation_unresolved",
        {"intent": {"attempt": 1, "capability": "ask_worker", "node": "choose_answer"}},
    ),
    "node 'receive_character': capability 'read_character' was invoked (attempt 1) and no observation was committed; it is not invoked again, and the run is halted for a person to resolve": (
        "invocation_unresolved",
        {
            "intent": {
                "attempt": 1,
                "capability": "read_character",
                "node": "receive_character",
            }
        },
    ),
}
ADMISSION_CLASSES = {
    "graph is inadmissible:\n  edge 'check_answer'->'faq' (DEPENDS_ON) ends at DATA but is not a gate; the rail would ignore it": (
        "snapshot_start_refused",
        {
            "check": "rail_admission",
            "expected": None,
            "message": "snapshot capture refused: snapshot admission refused: check='rail_admission', relative_path='tree/faq-answer.trug.json', missing_or_unreadable=\"graph is inadmissible:\\n  edge 'check_answer'->'faq' (DEPENDS_ON) ends at DATA but is not a gate; the rail would ignore it\"",
            "missing_or_unreadable": "graph is inadmissible:\n  edge 'check_answer'->'faq' (DEPENDS_ON) ends at DATA but is not a gate; the rail would ignore it",
            "observed": None,
            "relative_path": "tree/faq-answer.trug.json",
        },
    ),
    "graph is inadmissible:\n  gate 'choose_answer'->'faq' carries ['types'], which a gate does not read; a gate carries only ['key', 'requires', 'type']": (
        "snapshot_start_refused",
        {
            "check": "rail_admission",
            "expected": None,
            "message": "snapshot capture refused: snapshot admission refused: check='rail_admission', relative_path='tree/faq-answer.trug.json', missing_or_unreadable=\"graph is inadmissible:\\n  gate 'choose_answer'->'faq' carries ['types'], which a gate does not read; a gate carries only ['key', 'requires', 'type']\"",
            "missing_or_unreadable": "graph is inadmissible:\n  gate 'choose_answer'->'faq' carries ['types'], which a gate does not read; a gate carries only ['key', 'requires', 'type']",
            "observed": None,
            "relative_path": "tree/faq-answer.trug.json",
        },
    ),
    "graph is inadmissible:\n  gate 'choose_answer'->'faq' carries no properties": (
        "snapshot_start_refused",
        {
            "check": "rail_admission",
            "expected": None,
            "message": "snapshot capture refused: snapshot admission refused: check='rail_admission', relative_path='tree/faq-answer.trug.json', missing_or_unreadable=\"graph is inadmissible:\\n  gate 'choose_answer'->'faq' carries no properties\"",
            "missing_or_unreadable": "graph is inadmissible:\n  gate 'choose_answer'->'faq' carries no properties",
            "observed": None,
            "relative_path": "tree/faq-answer.trug.json",
        },
    ),
    "graph is inadmissible:\n  gate 'choose_answer'->'faq' declares an empty properties.type\n  data 'faq' holds no node the gate from 'choose_answer' admits": (
        "snapshot_start_refused",
        {
            "check": "gate_data_choices",
            "expected": "at least one admissible node",
            "message": "snapshot capture refused: snapshot admission refused: check='gate_data_choices', relative_path='tree/faq.trug.json', expected='at least one admissible node', observed=[]",
            "missing_or_unreadable": None,
            "observed": [],
            "relative_path": "tree/faq.trug.json",
        },
    ),
    "graph is inadmissible:\n  gate 'choose_answer'->'faq' declares no required property in properties.requires": (
        "snapshot_start_refused",
        {
            "check": "rail_admission",
            "expected": None,
            "message": "snapshot capture refused: snapshot admission refused: check='rail_admission', relative_path='tree/faq-answer.trug.json', missing_or_unreadable=\"graph is inadmissible:\\n  gate 'choose_answer'->'faq' declares no required property in properties.requires\"",
            "missing_or_unreadable": "graph is inadmissible:\n  gate 'choose_answer'->'faq' declares no required property in properties.requires",
            "observed": None,
            "relative_path": "tree/faq-answer.trug.json",
        },
    ),
    "graph is inadmissible:\n  gate 'choose_answer'->'faq' gates 'answer' a second time from 'choose_answer'": (
        "snapshot_start_refused",
        {
            "check": "rail_admission",
            "expected": None,
            "message": "snapshot capture refused: snapshot admission refused: check='rail_admission', relative_path='tree/faq-answer.trug.json', missing_or_unreadable=\"graph is inadmissible:\\n  gate 'choose_answer'->'faq' gates 'answer' a second time from 'choose_answer'\"",
            "missing_or_unreadable": "graph is inadmissible:\n  gate 'choose_answer'->'faq' gates 'answer' a second time from 'choose_answer'",
            "observed": None,
            "relative_path": "tree/faq-answer.trug.json",
        },
    ),
    "graph is inadmissible:\n  gate 'choose_answer'->'faq' gates 'reply', which the root does not declare": (
        "snapshot_start_refused",
        {
            "check": "rail_admission",
            "expected": None,
            "message": "snapshot capture refused: snapshot admission refused: check='rail_admission', relative_path='tree/faq-answer.trug.json', missing_or_unreadable=\"graph is inadmissible:\\n  gate 'choose_answer'->'faq' gates 'reply', which the root does not declare\"",
            "missing_or_unreadable": "graph is inadmissible:\n  gate 'choose_answer'->'faq' gates 'reply', which the root does not declare",
            "observed": None,
            "relative_path": "tree/faq-answer.trug.json",
        },
    ),
    "graph is inadmissible:\n  gate 'choose_answer'->'faq' names no state key in properties.key": (
        "snapshot_start_refused",
        {
            "check": "rail_admission",
            "expected": None,
            "message": "snapshot capture refused: snapshot admission refused: check='rail_admission', relative_path='tree/faq-answer.trug.json', missing_or_unreadable=\"graph is inadmissible:\\n  gate 'choose_answer'->'faq' names no state key in properties.key\"",
            "missing_or_unreadable": "graph is inadmissible:\n  gate 'choose_answer'->'faq' names no state key in properties.key",
            "observed": None,
            "relative_path": "tree/faq-answer.trug.json",
        },
    ),
    "graph is inadmissible:\n  gate 'choose_answer'->'oracle' gates 'answer' a second time from 'choose_answer'\n  gate 'choose_answer'->'oracle' does not end at pinned DATA\n  data 'oracle' cannot gate a choice: data is not UTF-8 JSON: Expecting value: line 1 column 1 (char 0)": (
        "snapshot_start_refused",
        {
            "check": "gate_data_parse",
            "expected": None,
            "message": "snapshot capture refused: snapshot admission refused: check='gate_data_parse', relative_path='tree/audit/oracle.py', missing_or_unreadable='data is not UTF-8 JSON: Expecting value: line 1 column 1 (char 0)'",
            "missing_or_unreadable": "data is not UTF-8 JSON: Expecting value: line 1 column 1 (char 0)",
            "observed": None,
            "relative_path": "tree/audit/oracle.py",
        },
    ),
    "graph is inadmissible:\n  the root starts 'answer' at 'not_in_the_faq', which the gate from 'choose_answer' does not admit": (
        "snapshot_start_refused",
        {
            "check": "gate_initial_choice",
            "expected": [
                "contact_support",
                "opening_hours",
                "refund_policy",
                "reset_password",
            ],
            "message": "snapshot capture refused: snapshot admission refused: check='gate_initial_choice', relative_path='tree/faq.trug.json', expected=['contact_support', 'opening_hours', 'refund_policy', 'reset_password'], observed='not_in_the_faq'",
            "missing_or_unreadable": None,
            "observed": "not_in_the_faq",
            "relative_path": "tree/faq.trug.json",
        },
    ),
}
CLI_CLASSES = {
    "no run at <CASE>/run": (
        "record_corrupt",
        {
            "corruption_reason": "storage_or_layout",
            "run_locator": "<CASE>/run",
            "sequence": None,
            "last_verified_head": None,
            "os_code": 2,
            "detail": "[Errno 2] storage_object_invalid",
        },
    ),
    "the run is halted": ("run_not_running", {}),
    "the run is terminal": ("run_not_running", {}),
    "the step budget of 1 is exhausted": (
        "step_budget_exceeded",
        {"max_steps": 1, "steps": 1},
    ),
    "the step budget of 2 is exhausted": (
        "step_budget_exceeded",
        {"max_steps": 2, "steps": 2},
    ),
}


# AGENT developer SHALL IMPLEMENT FUNCTION resolve_entry_reference.
def resolve_entry_reference(run, reference, kind, *, owner=None, field=None):
    """Resolve R section 3 digest links and its two position self markers.

    Null pending links are handled by the caller. Self is permitted only in
    the committing entry's corresponding pending position field.
    """
    if reference == "self":
        if (
            owner is not None
            and owner["kind"] == kind
            and (kind, field)
            in {
                ("step_intent", "pending_intent"),
                ("observation", "pending_observation"),
            }
        ):
            return owner
    else:
        for entry in run["entries"]:
            if entry["digest"] == reference and entry["kind"] == kind:
                return entry
    raise RecordError(
        "comparison_reference_unresolvable",
        reference=reference,
        expected_kind=kind,
        field=field,
    )


# AGENT developer SHALL IMPLEMENT FUNCTION semantic_detail.
def semantic_detail(checkpoint, run, entry):
    ref = entry["data"].get("detail_ref")
    detail = decode_reference(checkpoint, ref) if ref else {}
    for field in ("response_ref", "diagnostics_ref", "evidence_manifest_ref"):
        detail.pop(field, None)
    if "intent_digest" in detail:
        digest = detail.pop("intent_digest")
        intent = resolve_entry_reference(run, digest, "step_intent")
        detail["intent"] = {
            k: intent["data"][k] for k in ("node", "capability", "attempt")
        }
    return detail


# AGENT developer SHALL IMPLEMENT FUNCTION decode_reference.
def decode_reference(checkpoint, ref):
    return json.loads(
        base64.b64decode(
            checkpoint["files"]["objects"][ref["object_id"]]["bytes_base64"]
        )
    )


# AGENT developer SHALL IMPLEMENT FUNCTION semantic_cli.
def semantic_cli(checkpoint, *, legacy):
    output = checkpoint["stdout"]
    if legacy and checkpoint["stderr"]:
        message = checkpoint["stderr"].strip()
        for table in (REFUSAL_CLASSES, ADMISSION_CLASSES, CLI_CLASSES):
            if message in table:
                code, detail = table[message]
                return {"error": code, "detail": detail}
        raise AssertionError("unmapped historical CLI error: " + message)
    if isinstance(output, dict) and isinstance(output.get("error"), str):
        if output["error"] == "record_corrupt":
            return {"error": output["error"], "detail": output["evidence"]}
        detail = dict(output.get("evidence", {}).get("detail", {}))
        for field in ("response_ref", "diagnostics_ref", "evidence_manifest_ref"):
            detail.pop(field, None)
        if "intent_digest" in detail:
            run = checkpoint["files"]["runs"]["run"]
            digest = detail.pop("intent_digest")
            entry = resolve_entry_reference(run, digest, "step_intent")
            detail["intent"] = {
                k: entry["data"][k] for k in ("node", "capability", "attempt")
            }
        return {"error": output["error"], "detail": detail}
    # cli.py's development-run envelope exposes verified transition data and
    # additive PR13 heads. Map only that exact protocol's transport paths.
    if (
        isinstance(output, dict)
        and output.get("protocol") == "executable-trug.development-run.v1"
    ):
        result = dict(output)
        result["events"] = [
            {k: e[k] for k in ("from", "to", "outcome", "selected")}
            for e in output["events"]
        ]
        if not legacy:
            runs = checkpoint["files"]["runs"]
            assert result.pop("head") == runs["run"]["head"], "CLI head differs"
            workflow = dict(result["workflow"])
            trace = []
            for original in workflow.get("trace", []):
                item = dict(original)
                if "child_head" in item:
                    assert (
                        item.pop("child_head")
                        == runs["run/" + item["child_run"]]["head"]
                    ), "CLI adapter head differs"
                trace.append(item)
            workflow["trace"] = trace
            result["workflow"] = workflow
        return result
    # Other application typed errors and results retain their domain meaning.
    if isinstance(output, dict) and "protocol" in output:
        return output
    if (
        isinstance(output, dict)
        and "cursor" in output
        or isinstance(output, dict)
        and "position" in output
    ):
        position = output.get("position") or output
        if legacy:
            run = checkpoint["files"].get("run.json", {})
        else:
            run = {}
        return {
            "cursor": position["cursor"],
            "phase": position.get("phase", run.get("phase")),
            "observed_outcome": output.get("observed_outcome"),
            **{
                k: output[k]
                for k in ("result", "status", "error", "child_failure")
                if k in output and k != "status"
            },
        }
    return output


# AGENT developer SHALL IMPLEMENT FUNCTION legacy_semantics.
def legacy_semantics(checkpoints):
    """Validate normalized historical chains; project only the enumerated v1 fields.

    Old run.json never archived intermediate state. This reference can establish
    its saved checkpoints and routes only; new goldens cover all new entries.
    """
    result = []
    for checkpoint in checkpoints:
        runs = {}
        for name, value in checkpoint["files"].items():
            if not name.endswith("run.json"):
                continue
            for chain in ("events", "refusals"):
                previous = None
                for entry in value[chain]:
                    assert entry["previous"] == previous, (
                        "invalid original legacy chain"
                    )
                    assert (
                        receipt_digest(
                            {k: v for k, v in entry.items() if k != "digest"}
                        )
                        == entry["digest"]
                    ), "invalid original legacy digest"
                    previous = entry["digest"]
            label = "run" + (
                "/" + name.removesuffix("/run.json") if name != "run.json" else ""
            )
            runs[label] = {
                k: value[k]
                for k in ("cursor", "phase", "steps", "returns", "invocations", "state")
            }
            mapped = []
            for refusal in value["refusals"]:
                code, detail = REFUSAL_CLASSES[refusal["reason"]]
                # The old structured rejected value must agree with its class.
                if "proposed" in refusal:
                    assert detail["failing_value"] == refusal["proposed"]
                    assert detail["key"] == refusal["key"]
                mapped.append(
                    {"node": refusal["node"], "reason": code, "detail": detail}
                )
            runs[label]["stops"] = mapped
            runs[label]["input"] = value["word"]
            runs[label]["halt_node"] = value.get("halt_node")
            runs[label]["halt_reason"] = (
                mapped[-1]["reason"]
                if mapped and value.get("halt_reason")
                else value.get("halt_reason")
            )
            observation = value["observation"]
            if observation is not None:
                observation = {
                    k: observation[k]
                    for k in ("node", "outcome", "capability", "exit_code", "evidence")
                }
                if observation["capability"] == "dispatch_agent":
                    evidence = dict(observation["evidence"])
                    evidence["command"] = shlex.join(shlex.split(evidence["command"]))
                    evidence["transcript"] = evidence["transcript"].replace(
                        "<CASE>/run/evidence/", "<CASE>/run/content/evidence/", 1
                    )
                    observation["evidence"] = evidence
            runs[label]["observation"] = observation
            runs[label]["routes"] = [
                {k: e[k] for k in ("from", "to", "outcome", "selected")}
                for e in value["events"]
            ]
        result.append(
            {
                "exit_code": checkpoint["exit_code"],
                "runs": runs,
                "oracle_probe": checkpoint.get("oracle_probe"),
                "cli": semantic_cli(checkpoint, legacy=True),
                "admission": (
                    [ADMISSION_CLASSES[checkpoint["stderr"].strip()]]
                    if checkpoint["stderr"].strip() in ADMISSION_CLASSES
                    else []
                ),
            }
        )
    return result


# AGENT developer SHALL IMPLEMENT FUNCTION candidate_semantics.
def candidate_semantics(document):
    result = []
    for checkpoint in document["checkpoints"]:
        runs = {}
        for name, run in checkpoint["files"]["runs"].items():
            position_entries = [
                e for e in run["entries"] if e["data"].get("position") is not None
            ]
            if not position_entries:
                # Failed-start is extra evidence, not a formerly admitted run.
                assert run["entries"][0]["kind"] == "failed_start"
                continue
            owner = position_entries[-1]
            position = owner["data"]["position"]
            if position["pending_intent"] is not None:
                resolve_entry_reference(
                    run,
                    position["pending_intent"],
                    "step_intent",
                    owner=owner,
                    field="pending_intent",
                )
            ref = position["state_ref"]
            state = json.loads(
                base64.b64decode(
                    checkpoint["files"]["objects"][ref["object_id"]]["bytes_base64"]
                )
            )
            workflow = state.get("workflow")
            if isinstance(workflow, dict):
                for item in workflow.get("trace", []):
                    if "child_head" in item:
                        child = checkpoint["files"]["runs"][
                            name + "/" + item["child_run"]
                        ]
                        assert item["child_head"] == child["head"], (
                            "adapter head link differs"
                        )
                        # Explicit PR13 additive field; its meaning is checked
                        # above and retained in full goldens, not discarded there.
                        del item["child_head"]
            runs[name] = {
                k: position[k]
                for k in ("cursor", "phase", "steps", "returns", "invocations")
            }
            runs[name]["state"] = state
            runs[name]["input"] = decode_reference(
                checkpoint, run["entries"][0]["data"]["input_ref"]
            )
            runs[name]["halt_node"] = position["halt_node"]
            runs[name]["halt_reason"] = position["halt_reason"]
            runs[name]["stops"] = [
                {
                    "node": e["data"]["node"],
                    "reason": e["data"]["reason_code"],
                    "detail": semantic_detail(checkpoint, run, e),
                }
                for e in run["entries"]
                if e["kind"] == "refusal"
                or (
                    e["kind"] == "halt"
                    and e["data"]["reason_code"] == "invocation_unresolved"
                )
            ]
            observation = None
            if position["pending_observation"]:
                entry = resolve_entry_reference(
                    run,
                    position["pending_observation"],
                    "observation",
                    owner=owner,
                    field="pending_observation",
                )
                intent = resolve_entry_reference(
                    run, entry["data"]["intent_digest"], "step_intent"
                )
                response = decode_reference(checkpoint, entry["data"]["response_ref"])
                diagnostics = decode_reference(
                    checkpoint, entry["data"]["diagnostics_ref"]
                )
                observation = {
                    "node": intent["data"]["node"],
                    "capability": intent["data"]["capability"],
                    "outcome": response["outcome"],
                    "evidence": response.get("evidence", {}),
                    "exit_code": diagnostics["exit_code"],
                }
            runs[name]["observation"] = observation
            runs[name]["routes"] = [
                {k: e["data"][k] for k in ("from", "to", "outcome", "selected")}
                for e in run["entries"]
                if e["kind"] == "transition"
            ]
        result.append(
            {
                "exit_code": checkpoint["exit_code"],
                "runs": runs,
                "oracle_probe": checkpoint.get("oracle_probe"),
                "cli": semantic_cli(checkpoint, legacy=False),
                "admission": [
                    (e["data"]["reason_code"], semantic_detail(checkpoint, r, e))
                    for r in checkpoint["files"]["runs"].values()
                    for e in r["entries"]
                    if e["kind"] == "failed_start"
                ],
            }
        )
    return result


# Stage 2 is comparison representation 3, record version 1, step protocol 2.
# These numbers name independent contracts. Stage 1 above continues to use 2.
V2_VERSION = 3

# Authored from PLAN-261008 §6's inventory, before any candidate is loaded.
# A case selects precisely one row; unknown cases and stop classes are errors.
V1_STEP_V2_CLASSES = {
    "letter": {
        "names": (
            "correct-",
            "correct-R",
            "correct-rrr",
            "correct-Strawberry",
            "correct-Blueberry",
            "wrong",
            "unconfigured",
            "missing-receipt",
            "tampered-receipt",
            "preempted-receipt",
            "resume-cursor",
            "resume-observed",
            "resume-terminal",
            "resume-absent",
            "budget",
            "forbidden",
            "no-permission",
            "bad-outcome",
            "undeclared-state",
            "unresolved",
            "oracle-unavailable",
            "installed-edit",
            "captured-edit",
            "append-merge",
            "legacy-refusal",
        ),
        "result": "outcome -> accepted response.result.status -> gate route",
        "input": "word,index from word,state.index; receipt/oracle retain bound task",
        "person": "selected retry/give_up -> exact person value -> selected gate edge",
    },
    "faq": {
        "names": (
            "correct-reset_password",
            "correct-opening_hours",
            "correct-refund_policy",
            "correct-contact_support",
            "wrong",
            "off-faq",
            "unknown",
            "non-string",
            "missing-property",
            "wrong-type",
            "ungated-patch",
            "budget",
            "unresolved",
            "oracle-unavailable",
            "binary-diagnostics",
        )
        + tuple(
            "malformed-" + n
            for n in (
                "keyless",
                "empty-key",
                "no-requires",
                "undeclared-key",
                "misspelt-property",
                "no-properties",
                "properties-not-an-object",
                "empty-type",
                "second-gate-on-the-key",
                "other-edge-to-data",
                "gate-not-to-data",
                "initial-value-not-admitted",
            )
        ),
        "result": "outcome -> accepted response.result.status -> gate route",
        "input": "question <- word; choices <- captured ids/questions; answer <- state.answer",
        "person": "unresolved operator retry/abandon retains exact submission",
    },
    "development": {
        "names": tuple(
            prefix + role
            for prefix in (
                "wrong-role-",
                "invalid-response-",
                "role-",
                "unicode-",
            )
            for role in (
                "discussion",
                "recommend",
                "propose",
                "feasibility",
                "spec",
                "code",
                "audit",
            )
        )
        + tuple(
            "buildability-" + n
            for n in (
                "contradictory-specifications",
                "impossible-frozen-environment",
                "unavailable-authority",
                "unavailable-capability",
                "unmeasurable-specification",
            )
        )
        + (
            "pause-resume",
            "accept",
            "repair",
            "stop",
            "illegal-owner",
            "skip-exploration",
            "replan",
            "child-failure",
            "invalid-project",
            "invalid-request",
            "invalid-payload",
            "audit-refused",
            "audit-wrong",
        ),
        "result": "role response/status/error and inert candidate data remain domain values",
        "input": "document <- word; role/request/response/workflow from declared BINDS only",
        "person": "accept/repair/stop/replan selected transition -> captured exact value and gate",
    },
}
V1_STEP_V2_RESULTS = {
    "letter": (
        "advanced",
        "audit_failed",
        "audit_passed",
        "audit_unavailable",
        "character_received",
        "dispatch_failed",
        "input_exhausted",
        "program_missing",
        "program_ran",
        "worker_returned",
    ),
    "faq": (
        "answer_proposed",
        "audit_failed",
        "audit_passed",
        "audit_unavailable",
        "dispatch_failed",
    ),
    "development": (
        "accept",
        "accept_ready",
        "buildable",
        "completed",
        "contradictory_specifications",
        "exploration_requested",
        "failed",
        "impossible_under_frozen_inputs_or_environment",
        "invalid_request",
        "proposal_ready",
        "refused",
        "repair_required",
        "replan_ready",
        "request_loaded",
        "response_invalid",
        "response_returned",
        "role_failed",
        "unavailable_authority_or_capability",
        "unmeasurable_specification",
    ),
}
for _family, _row in V1_STEP_V2_CLASSES.items():
    _row["statuses"] = {
        status: {
            "core_outcome": "accepted",
            "result_status": status,
            "gate_route": status,
        }
        for status in V1_STEP_V2_RESULTS[_family]
    }
    _row["work"] = (
        "v1 invocation intents plus selected person transitions -> v2 counted intents; gate evaluation has no separate charge"
    )
    _row["commands"] = (
        "run -> start then continue; execute plus transition -> continue; resume -> continue with explicit head; failed application admission creates no run"
    )
    _row["refusals"] = (
        "V1_STEP_V2_STOPS; complete detail remains in the full comparison"
    )

V1_STEP_V2_PERSON = {
    "accept": "accept",
    "request_repair": "repair",
    "request_replan": "replan",
    "stop": "stop",
    "retry": "retry",
    "give_up": "give_up",
}
V2_MECHANISM_CLASSES = {
    "v2-tool": "tests/test_actions_v2.py",
    "v2-program": "tests/test_step_protocol_v2.py",
    "v2-model": "tests/test_model_v2.py",
    "v2-person": "tests/test_person_v2.py",
    "v2-gate-operands": "tests/test_route_gates.py",
    "v2-stream": "tests/test_step_protocol_v2.py",
    "v2-model-admission": "tests/test_model_admission.py",
    "v2-bounds": "tests/test_action_cycles.py",
    "v2-discussion": "tests/test_discussion_v2.py",
}

V1_STEP_V2_STOPS = {
    None: None,
    "permission_refused": "permission_refused",
    "step_budget_exceeded": "step_budget_exceeded",
    "state_result_invalid": "state_result_invalid",
    "capability_result_refused": "step_response_invalid",
    "invocation_unresolved": "invocation_unresolved",
    "snapshot_start_refused": "snapshot_start_refused",
    "snapshot_readmission_refused": "snapshot_readmission_refused",
    "step_response_invalid": "step_response_invalid",
    "step_response_incomplete": "step_response_incomplete",
    "person_input_invalid": "person_input_invalid",
    "run_not_running": "run_not_running",
}


# Only these reviewed diagnostic citations change with the command envelope.
V1_STEP_V2_DETAIL_CITATIONS = {
    "permission_refused": ["SPEC/SPEC-261005-actions-gates-and-step-protocol.md §2"],
    "step_budget_exceeded": [
        "SPEC/SPEC-261003-state-children-journal.md §4",
        "SPEC/SPEC-261005-actions-gates-and-step-protocol.md §§8,12",
    ],
    "invocation_unresolved": ["SPEC/SPEC-261003-state-children-journal.md §§6–7"],
    "state_result_invalid": [
        "SPEC/SPEC-261005-actions-gates-and-step-protocol.md §§2–3,8–9,11–12"
    ],
    "step_response_invalid": [
        "SPEC/SPEC-261005-actions-gates-and-step-protocol.md §§2–3,8–9,11–12"
    ],
}


# AGENT developer SHALL IMPLEMENT FUNCTION v2_class.
def v2_class(case):
    if case in V2_MECHANISM_CLASSES:
        return {
            "representation": "identity after complete v2 verification",
            "owner": V2_MECHANISM_CLASSES[case],
        }
    family, separator, name = case.partition("-")
    row = V1_STEP_V2_CLASSES.get(family)
    if not separator or row is None or name not in row["names"]:
        raise RecordError("comparison_unknown_class", case=case)
    return row


# AGENT developer SHALL DEFINE RECORD comparison_original.
class ComparisonOriginal:
    """A runnable original and the exact head supplied by its producer.

    locator_map relocates reader inputs only. Stored entries and content keep
    their original bytes. This also permits manifest-retained v1 snapshots to be
    checked in an isolated directory.
    """

    # AGENT developer SHALL IMPLEMENT FUNCTION __init__.
    def __init__(self, case, run, head, *, locator_map=None):
        self.case, self.run, self.head = Path(case), Path(run), head
        self.locator_map = locator_map or {}

    # AGENT developer SHALL IMPLEMENT FUNCTION relocate.
    def relocate(self, value):
        for old, new in sorted(self.locator_map.items(), key=lambda x: -len(x[0])):
            if value == old or value.startswith(old + "/"):
                return new + value[len(old) :]
        return value


# AGENT developer SHALL IMPLEMENT FUNCTION verify_original.
def verify_original(original):
    from executable_trug.actions_record import validate_payloads
    from executable_trug.json_codec import clone
    from executable_trug.record import same_head

    # First canonical bytes, core schema, chain/replay and complete content closure.
    view = read_record(original.run, original.head, validate_actions=False)
    if not same_head(view.head, original.head):
        raise RecordError(
            "comparison_head_differs", expected=original.head, observed=view.head
        )
    if not view.chain_integrity or view.content_status != "available":
        raise RecordError(
            "comparison_original_unavailable", content_status=view.content_status
        )
    entries = clone(view.entries)
    binding = entries[0]["data"].get("program")
    if binding:
        binding["snapshot_store"] = original.relocate(binding["snapshot_store"])
        # Snapshot identity, captured bytes, descriptors and admission are verified.
        readmit_binding(
            binding, actions_v2=entries[0]["data"]["step_protocol_version"] == 2
        )
    # Known v2 schema, endpoints, descriptors, tokens, operands and every v2 link.
    # Only the reader's snapshot locator differs from the verified source entries.
    validate_payloads(entries, view.values)
    # Published raw stdout and orphan evidence are part of the original inventory.
    # Capture verified bytes here; mapping later reads only this returned object.
    from dataclasses import replace

    sources, values = dict(view.sources), dict(view.values)
    for path in sorted((original.run / "content/objects").iterdir()):
        if not path.name.endswith(".blob"):
            raise RecordError("comparison_object_inventory", name=path.name)
        ref = {
            "object_id": path.stem,
            "codec": "raw-bytes-v1",
            "byte_length": path.stat().st_size,
            "media_type": "application/octet-stream",
        }
        raw = read_object(original.run, ref)
        key = tuple(ref[k] for k in ("object_id", "codec", "byte_length", "media_type"))
        sources[key], values[key] = raw, raw
    return replace(view, sources=sources, values=values)


# AGENT developer SHALL DEFINE RECORD v2_comparison_view.
class V2ComparisonView:
    """Map verified values in dependency order; user content stays opaque.

    POSITION_TABLE enumerates storage links by their schema positions. Additional
    transport positions below are producer-specific, never recursive key matches.
    """

    # AGENT developer SHALL IMPLEMENT FUNCTION __init__.
    def __init__(self, originals, views):
        self.originals = originals
        self.views = views
        self.ids = {
            v.head["run_id"]: "<RUN:" + str(o.run.relative_to(o.case)) + ">"
            for o, v in zip(originals, views, strict=True)
        }
        self.digests, self.tokens, self.objects, self.cache = {}, {}, {}, {}
        self.operations = {}
        self.receipt_digests = {}

    # AGENT developer SHALL IMPLEMENT FUNCTION locator.
    def locator(self, value):
        if not isinstance(value, str):
            return value
        if value == sys.executable:
            return "<PYTHON>"
        source = str(Path(__file__).resolve().parents[1] / "src")
        if value == source:
            return "<SRC>"
        moved = self.original.relocate(value)
        root = str(self.original.case)
        if moved == root or moved.startswith(root + "/"):
            return "<CASE>" + moved[len(root) :]
        return value

    # AGENT developer SHALL IMPLEMENT FUNCTION command.
    def command(self, value):
        return shlex.join([self.locator(p) for p in shlex.split(value)])

    # AGENT developer SHALL IMPLEMENT FUNCTION reference.
    def reference(self, ref, layout):
        if ref is None:
            return None
        layout = "response" if layout == "response-v2" else layout
        key = tuple(ref[k] for k in ("object_id", "codec", "byte_length", "media_type"))
        cache_key = key, layout
        if cache_key in self.cache:
            return self.cache[cache_key]
        raw = self.view.sources[key]
        if layout == "worker-log" and raw.startswith(b"$ "):
            header, sep, tail = raw.partition(b"\n")
            raw = b"$ " + self.command(header[2:].decode()).encode() + sep + tail
        elif layout in {"receipt", "task-request"}:
            decoded = transport_json(raw)
            mapped = dict(decoded)
            if "run_id" in mapped:
                mapped["run_id"] = self.ids.get(mapped["run_id"], mapped["run_id"])
            for field in ("evidence_dir", "tickets_dir"):
                if field in mapped:
                    mapped[field] = self.locator(mapped[field])
            if layout == "receipt":
                body = {k: v for k, v in decoded.items() if k != "digest"}
                if receipt_digest(body) == decoded["digest"]:
                    mapped["digest"] = receipt_digest(
                        {k: v for k, v in mapped.items() if k != "digest"}
                    )
                    self.receipt_digests[decoded["digest"]] = mapped["digest"]
                else:
                    mapped["digest"] = self.receipt_digests.get(
                        decoded["digest"], decoded["digest"]
                    )
            raw = json_bytes(mapped)
        elif ref["codec"] != "raw-bytes-v1":
            raw = json_bytes(self.map_value(self.view.values[key], layout))
        elif layout == "model-raw":
            try:
                decoded = transport_json(raw)
            except (ValueError, UnicodeError):
                # Stream form has one named protocol frame per line.
                lines = []
                for line in raw.splitlines(keepends=True):
                    try:
                        decoded = transport_json(line)
                    except (ValueError, UnicodeError):
                        lines.append(line)
                    else:
                        lines.append(
                            transport_bytes(
                                line, decoded, self.map_value(decoded, "frame")
                            )
                        )
                raw = b"".join(lines)
            else:
                raw = transport_bytes(raw, decoded, self.map_value(decoded, "response"))
        elif layout == "wire-stream":
            # Only engine-captured protocol frames carry token transport meaning.
            # Keep every other raw scalar and the exact framing/whitespace.
            lines = []
            for line in raw.splitlines(keepends=True):
                try:
                    frame = transport_json(line)
                except (ValueError, UnicodeError):
                    lines.append(line)
                else:
                    mapped = self.map_value(frame, "frame")
                    lines.append(transport_bytes(line, frame, mapped))
            raw = b"".join(lines)
        normalized = content_reference(raw, ref["codec"], ref["media_type"])
        self.objects[normalized["object_id"]] = {
            "bytes_base64": base64.b64encode(raw).decode(),
            "byte_length": len(raw),
        }
        self.cache[cache_key] = normalized
        return normalized

    # AGENT developer SHALL IMPLEMENT FUNCTION map_value.
    def map_value(self, value, layout):
        from executable_trug.json_codec import clone
        from executable_trug.reference_positions import POSITION_TABLE

        result = clone(value)
        # Map only the content links that the engine schema declares.
        schema = {
            "request": "content",
            "response": "response-v2",
            "diagnostics": "content",
            "environment": "content",
            "frame": "content",
            "state": "content",
            "input": "content",
            "output": "content",
            "unresolved-detail": "detail",
        }.get(layout, layout)
        for path, child, _ in POSITION_TABLE.get(schema, ()):
            if layout == "manifest":
                continue
            if layout == "model-calls":
                child = {
                    "raw_response_ref": "model-raw",
                    "final_response_ref": "response",
                }.get(path[-1], child)
            if layout in {"runner-evidence", "detail"}:
                child = {
                    "response_ref": "wire-stream",
                    "diagnostics_ref": "diagnostics",
                    "final_response_ref": "response",
                }.get(path[-1], child)
            self.map_path(result, path, lambda ref, c=child: self.reference(ref, c))
        if layout == "manifest":
            for item in result:
                name = item["path"]
                child = (
                    "receipt"
                    if re.fullmatch(r"receipt-[0-9]{6}\.json", name)
                    else "task-request"
                    if name == "tickets/current.json"
                    else "worker-log"
                    if name.startswith("worker") and name.endswith(".log")
                    else "content"
                )
                item["object_ref"] = self.reference(item["object_ref"], child)
        if layout in {"response", "output"} and isinstance(result, dict):
            # Letter dispatch result has this exact application schema.
            value_result = result.get("result", result)
            if (
                self.current_node == "dispatch_worker"
                and self.view.entries[0]["data"]["program"]["rail_path"]
                == "letter-classification.trug.json"
                and isinstance(value_result, dict)
                and value_result.get("status", value_result.get("outcome"))
                in {
                    "worker_returned",
                    "dispatch_failed",
                }
            ):
                evidence = value_result.get("evidence", {})
                if "command" in evidence:
                    evidence["command"] = self.command(evidence["command"])
                if "transcript" in evidence:
                    evidence["transcript"] = self.locator(evidence["transcript"])
        if layout in {"request", "response", "frame"} and isinstance(result, dict):
            if "invocation_token" in result:
                token = result["invocation_token"]
                result["invocation_token"] = self.tokens.get(token, token)
            if layout == "frame" and "response" in result:
                result["response"] = self.map_value(value["response"], "response")
        if layout == "request" and isinstance(result, dict):
            if self.view.entries[0]["data"].get("step_protocol_version") == 1:
                if "run_id" in result:
                    result["run_id"] = self.ids.get(result["run_id"], result["run_id"])
                if "evidence_dir" in result:
                    result["evidence_dir"] = self.locator(result["evidence_dir"])
                for field in ("run_dir", "evidence_dir", "tickets_dir"):
                    if field in result.get("_compatibility", {}):
                        result["_compatibility"][field] = self.locator(
                            result["_compatibility"][field]
                        )
            for field in ("invocation_request",):
                if field in result:
                    result[field] = self.map_value(value[field], "request")
            workspace = result.get("evidence_workspace_ref")
            if workspace:
                workspace["run_id"] = self.ids.get(
                    workspace["run_id"], workspace["run_id"]
                )
                for field in ("evidence_dir", "tickets_dir"):
                    if field in workspace:
                        workspace[field] = self.locator(workspace[field])
            if "retry_of_intent_digest" in result:
                result["retry_of_intent_digest"] = self.digests.get(
                    result["retry_of_intent_digest"], result["retry_of_intent_digest"]
                )
        if (
            layout in {"diagnostics", "unresolved-detail"}
            and isinstance(result, dict)
            and "intent_digest" in result
        ):
            result["intent_digest"] = self.digests.get(
                result["intent_digest"], result["intent_digest"]
            )
        if layout == "environment" and isinstance(result, dict):
            if "argv" in result:
                result["argv"] = [self.locator(p) for p in result["argv"]]
            environment = result.get("environment", {})
            if "PYTHONPATH" in environment:
                environment["PYTHONPATH"] = ":".join(
                    self.locator(p) for p in environment["PYTHONPATH"].split(":")
                )
            if "EXECUTABLE_TRUG_AGENT" in environment:
                environment["EXECUTABLE_TRUG_AGENT"] = self.command(
                    environment["EXECUTABLE_TRUG_AGENT"]
                )
            definitions = result.get("resources", {}).get("definitions", {})
            for group in ("files", "skills", "instruction_files", "tools", "harness"):
                if group in definitions:
                    definitions[group] = {
                        k: self.locator(v) for k, v in definitions[group].items()
                    }
        if layout == "model-calls":
            self.map_path(
                result,
                ("calls", "*", "intent_digest"),
                lambda d: self.digests.get(d, d),
            )
        # Application-local subrun heads have a declared producer and position.
        # Role result/context JSON is opaque, even if it spells these field names.
        binding = self.view.entries[0]["data"].get("program", {})
        if binding.get("rail_path") == "development-orchestration.trug.json":
            prefixes = {
                "input": [()],
                "state": [()],
                "request": [("input",), ("pre_state",)],
                "response": [("state_patch",)],
                "output": [()],
            }.get(layout, [])

            def map_head(head):
                return dict(
                    head,
                    run_id=self.ids.get(head["run_id"], head["run_id"]),
                    entry_digest=self.digests.get(
                        head["entry_digest"], head["entry_digest"]
                    ),
                )

            for prefix in prefixes:
                self.map_path(result, prefix + ("application_root",), self.locator)
                self.map_path(
                    result, prefix + ("workflow", "trace", "*", "child_head"), map_head
                )
            if layout in {"response", "output"}:
                prefix = ("result",) if layout == "response" else ()
                self.map_path(result, prefix + ("evidence", "child_head"), map_head)
        if layout == "runner-evidence":
            self.map_path(
                result, ("discussion", "loop_id"), lambda d: self.digests.get(d, d)
            )
        return result

    @staticmethod
    # AGENT developer SHALL IMPLEMENT FUNCTION map_path.
    def map_path(value, path, transform):
        if not path:
            return
        key, *tail = path
        keys = (
            list(value)
            if key == "*" and isinstance(value, dict)
            else range(len(value))
            if key == "*" and isinstance(value, list)
            else [key]
            if isinstance(value, dict) and key in value
            else []
        )
        for k in keys:
            if tail:
                V2ComparisonView.map_path(value[k], tail, transform)
            elif value[k] is not None:
                value[k] = transform(value[k])

    # AGENT developer SHALL IMPLEMENT FUNCTION run.
    def run(self, original, view):
        from executable_trug.actions_record import NAMESPACE
        from executable_trug.json_codec import clone
        from executable_trug.record import head_of

        self.original, self.view, self.cache = original, view, {}
        label = str(original.run.relative_to(original.case))
        # All tokens are assigned by their verified producing intent.
        for e in view.entries:
            if e["kind"] == "step_intent":
                ref = e["data"]["request_ref"]
                key = tuple(
                    ref[k] for k in ("object_id", "codec", "byte_length", "media_type")
                )
                request = view.values[key]
                request = request.get("invocation_request", request)
                if "invocation_token" in request:
                    self.tokens[request["invocation_token"]] = (
                        f"<TOKEN:{label}:{e['seq']}>"
                    )
        entries = []
        for source in view.entries:
            self.current_node = source["data"].get("node", source["data"].get("from"))
            entry = clone(source)
            entry["run_id"] = self.ids[source["run_id"]]
            op = source["operation_id"]
            self.operations.setdefault(op, f"<OP:{label}:{source['seq']}>")
            entry["operation_id"], entry["at"] = self.operations[op], "<TIME>"
            entry["previous"] = self.digests.get(source["previous"])
            data = entry["data"]
            for field, layout in CONTENT_ROLES.get(source["kind"], {}).items():
                if data.get(field):
                    role = {
                        "input_ref": "input",
                        "request_ref": "request",
                        "response_ref": "response",
                        "detail_ref": "detail",
                    }.get(field, layout)
                    if (
                        field == "detail_ref"
                        and data.get("reason_code") == "invocation_unresolved"
                    ):
                        role = "unresolved-detail"
                    data[field] = self.reference(data[field], role)
            if data.get("program"):
                data["program"]["snapshot_store"] = self.locator(
                    data["program"]["snapshot_store"]
                )
            if data.get("position"):
                position = data["position"]
                position["state_ref"] = self.reference(position["state_ref"], "state")
                for field in ("pending_intent", "pending_observation"):
                    position[field] = self.digests.get(position[field], position[field])
            for field in (
                "intent_digest",
                "observation_digest",
                "cause_digest",
                "through_digest",
                "request_digest",
            ):
                if field in data:
                    data[field] = self.digests.get(data[field], data[field])
            member = entry["extensions"].get(NAMESPACE)
            if member:
                for field, layout in (
                    ("input_ref", "input"),
                    ("pre_state_ref", "state"),
                    ("post_state_ref", "state"),
                    ("output_ref", "output"),
                    ("environment_ref", "environment"),
                    ("model_calls_ref", "model-calls"),
                    ("runner_evidence_ref", "runner-evidence"),
                ):
                    member[field] = self.reference(member[field], layout)
            entry["digest"] = entry_digest(entry)
            self.digests[source["digest"]] = entry["digest"]
            entries.append(entry)
        published = {ref["object_id"] for ref in self.cache.values()}
        covered = {key[0] for key, _layout in self.cache}
        for key, raw in view.sources.items():
            if key[0] not in covered:
                self.objects[key[0]] = {
                    "bytes_base64": base64.b64encode(raw).decode(),
                    "byte_length": len(raw),
                }
                published.add(key[0])
        return {
            "entries": entries,
            "head": head_of(entries[-1]),
            "content_status": view.content_status,
            "published_objects": sorted(published),
        }

    # AGENT developer SHALL IMPLEMENT FUNCTION document.
    def document(self):
        runs = {}
        for original, view in zip(self.originals, self.views, strict=True):
            runs[str(original.run.relative_to(original.case))] = self.run(
                original, view
            )
        return {
            "representation_version": V2_VERSION,
            "runs": runs,
            "objects": self.objects,
        }


# AGENT developer SHALL IMPLEMENT FUNCTION v2_compare_originals.
def v2_compare_originals(case, left, right, *, cross_protocol=False):
    """Verify BOTH complete originals before producing either comparison view."""
    v2_class(case)
    verified, failures = [], []
    for side, originals in (("left", left), ("right", right)):
        views = []
        for original in originals:
            try:
                views.append(verify_original(original))
            except (RecordError, SnapshotError) as exc:
                failures.append(
                    {
                        "side": side,
                        "reason": getattr(
                            exc, "reason", getattr(exc, "check", type(exc).__name__)
                        ),
                        "evidence": getattr(exc, "evidence", {}),
                    }
                )
        if len(views) == len(originals):
            try:
                verify_application_links(originals, views)
            except RecordError as exc:
                failures.append(
                    {"side": side, "reason": exc.reason, "evidence": exc.evidence}
                )
        verified.append(views)
    if failures:
        return {"verification": failures, "comparison": None}
    domain_left = stage2_domain(case, left, verified[0]) if cross_protocol else None
    domain_right = stage2_domain(case, right, verified[1]) if cross_protocol else None
    a = V2ComparisonView(left, verified[0]).document()
    b = V2ComparisonView(right, verified[1]).document()
    return {
        "verification": [],
        "comparison": {
            "left": a,
            "right": b,
            "domain_left": domain_left,
            "domain_right": domain_right,
            "differences": comparison_differences(domain_left, domain_right)
            if cross_protocol
            else comparison_differences(a, b),
        },
    }


# AGENT developer SHALL IMPLEMENT FUNCTION comparison_differences.
def comparison_differences(left, right, path=()):
    """Report all material paths, retaining unknown extensions and protocol fields."""
    pending = [(left, right, path)]
    differences = []
    while pending:
        old, new, location = pending.pop()
        if type(old) is not type(new):
            differences.append({"path": list(location), "left": old, "right": new})
        elif isinstance(old, dict):
            for key in sorted(old.keys() | new.keys(), reverse=True):
                if key not in old or key not in new:
                    differences.append(
                        {
                            "path": list(location + (key,)),
                            "left": old.get(key),
                            "right": new.get(key),
                        }
                    )
                else:
                    pending.append((old[key], new[key], location + (key,)))
        elif isinstance(old, list):
            for i in reversed(range(max(len(old), len(new)))):
                if i >= len(old) or i >= len(new):
                    differences.append(
                        {
                            "path": list(location + (i,)),
                            "left": old[i] if i < len(old) else None,
                            "right": new[i] if i < len(new) else None,
                        }
                    )
                else:
                    pending.append((old[i], new[i], location + (i,)))
        elif old != new:
            differences.append({"path": list(location), "left": old, "right": new})
    return differences


# AGENT developer SHALL IMPLEMENT FUNCTION stage2_document.
def stage2_document(case_name, case_root, produced):
    """A baseline is authored from verified originals and explicit operation results."""
    v2_class(case_name)
    originals = [
        ComparisonOriginal(case_root, run, head) for run, head in produced["originals"]
    ]
    views, failures = [], []
    for original in originals:
        try:
            views.append(verify_original(original))
        except (RecordError, SnapshotError) as exc:
            failures.append(
                {
                    "reason": getattr(
                        exc, "reason", getattr(exc, "check", type(exc).__name__)
                    ),
                    "field": getattr(exc, "evidence", {}).get("field"),
                }
            )
    if failures:
        return {
            "representation_version": V2_VERSION,
            "verification": failures,
            "comparison": None,
            "operations": produced["operations"],
        }
    verify_application_links(originals, views)
    mapper = V2ComparisonView(originals, views)
    result = (
        mapper.document()
        if originals
        else {"representation_version": V2_VERSION, "runs": {}, "objects": {}}
    )
    result["operations"] = produced["operations"]
    result["returned_heads"] = [
        dict(
            head,
            run_id=mapper.ids[head["run_id"]],
            entry_digest=mapper.digests[head["entry_digest"]],
        )
        for head in produced.get("returned_heads", [])
    ]
    if "raw_legacy" in produced:
        result["raw_legacy"] = produced["raw_legacy"]
    return result


# V1 whole-state requests are mapped field by field to v2 BINDS selections.
V1_STEP_V2_INPUTS = {
    "receive_character": {"word": ("word",), "index": ("state", "index")},
    "dispatch_worker": {"word": ("word",), "index": ("state", "index")},
    "check_execution": {"index": ("state", "index")},
    "advance_character": {"index": ("state", "index")},
    "run_oracle": {"word": ("word",)},
    "load_request": {
        "document": ("word",),
        "expected_role": ("state", "expected_role"),
    },
    "execute_role": {
        "request": ("state", "request"),
        "expected_role": ("state", "expected_role"),
    },
    "validate_response": {
        "request": ("state", "request"),
        "response": ("state", "response"),
    },
    "route_input": {"document": ("word",)},
    **{
        role: {"workflow": ("state", "workflow")}
        for role in (
            "discussion",
            "recommend",
            "propose",
            "feasibility",
            "spec",
            "code",
            "audit",
            "prepare_review",
        )
    },
}


# AGENT developer SHALL IMPLEMENT FUNCTION stage2_extensions.
def stage2_extensions(entries, protocol):
    """Keep uninterpreted evidence at its producing kind/node/occurrence.

    Only the enumerated v2 gate member fields use the reviewed protocol mapping.
    Other namespaces and additional members retain their exact values, including
    evidence on entries without a corresponding v1 action observation.
    """
    from executable_trug.actions_record import NAMESPACE
    from executable_trug.json_codec import clone

    mapped_fields = {
        "gate_id",
        "rail_id",
        "snapshot_id",
        "predicate_version",
        "input_ref",
        "pre_state_ref",
        "post_state_ref",
        "output_ref",
        "available_routes",
        "matched_case",
        "route_outcome",
        "selected_edge",
        "model_calls_ref",
        "environment_ref",
        "runner_evidence_ref",
    }
    result, counts = {}, {}
    for entry in entries:
        kind, data = entry["kind"], entry["data"]
        node = data.get("node", data.get("from", ""))
        slot = (kind, node)
        occurrence = counts.get(slot, 0)
        counts[slot] = occurrence + 1
        remaining = clone(entry["extensions"])
        if protocol == 2 and kind in {
            "step_intent",
            "observation",
            "transition",
            "refusal",
            "halt",
        }:
            member = remaining.get(NAMESPACE)
            if isinstance(member, dict):
                extra = {k: v for k, v in member.items() if k not in mapped_fields}
                if extra:
                    remaining[NAMESPACE] = extra
                else:
                    del remaining[NAMESPACE]
        if remaining:
            result.setdefault(kind, {}).setdefault(node, {})[str(occurrence)] = (
                remaining
            )
    return result


# AGENT developer SHALL IMPLEMENT FUNCTION stage2_domain.
def stage2_domain(case_name, originals, views):
    """Cross-protocol domain trace, distinct from the complete comparison graph.

    The complete graph retains protocol fields, raw transport, unknown namespaces
    and all links. This projection maps the enumerated v1 contract to v2 task
    meaning and compares remaining extension evidence at semantic positions;
    it is never used to bless a candidate baseline.
    """
    from executable_trug.actions_record import NAMESPACE
    from executable_trug.json_codec import clone

    v2_class(case_name)
    result = {}
    # Only application-produced child requests undergo the authored context
    # selection: recommend consumes discussion, the other roles consume none.
    # Standalone raw task documents and arbitrary nested request ids stay literal.
    from executable_trug.json_codec import dumps

    # AGENT developer SHALL IMPLEMENT FUNCTION role_digest.
    def role_digest(value):
        return (
            "sha256:"
            + hashlib.sha256(
                dumps(value, sort_keys=True, ensure_ascii=False).encode()
            ).hexdigest()
        )

    child_requests, identities = {}, {}
    for o, v in zip(originals, views, strict=True):
        child_label = str(o.run.relative_to(o.case))
        if not child_label.startswith("run/roles/"):
            continue
        ref = v.entries[0]["data"]["input_ref"]
        task = v.values[
            tuple(ref[k] for k in ("object_id", "codec", "byte_length", "media_type"))
        ]
        request = json.loads(task)
        mapped = clone(request)
        if v.entries[0]["data"]["step_protocol_version"] == 1:
            mapped["context"] = (
                [c for c in mapped["context"] if c.get("id") == "role:discussion"]
                if mapped["role"] == "recommend"
                else []
            )
            mapped["request_id"] = role_digest(
                {k: x for k, x in mapped.items() if k != "request_id"}
            )
        child_requests[child_label] = mapped
        identities[request["request_id"]] = mapped["request_id"]
        identities[role_digest(request)] = role_digest(mapped)
        for e in v.entries:
            state_ref = e["data"].get("position", {}).get("state_ref")
            if not state_ref:
                continue
            state = v.values[
                tuple(
                    state_ref[k]
                    for k in ("object_id", "codec", "byte_length", "media_type")
                )
            ]
            response = state.get("response")
            if isinstance(response, dict) and "request_id" in response:
                changed = dict(
                    response,
                    request_id=identities.get(
                        response["request_id"], response["request_id"]
                    ),
                )
                identities[role_digest(response)] = role_digest(changed)
    # Rebuild the parent review's declared response identities after the child
    # request and response identities, in that dependency order.
    for v in views:
        if (
            v.entries[0]["data"].get("program", {}).get("rail_path")
            != "development-orchestration.trug.json"
        ):
            continue
        for e in v.entries:
            state_ref = e["data"].get("position", {}).get("state_ref")
            if not state_ref:
                continue
            state = v.values[
                tuple(
                    state_ref[k]
                    for k in ("object_id", "codec", "byte_length", "media_type")
                )
            ]
            review = state.get("review")
            if isinstance(review, dict) and "responses" in review:
                mapped_review = clone(review)
                for row in mapped_review["responses"]:
                    row["sha256"] = identities.get(row["sha256"], row["sha256"])
                identities[role_digest(review)] = role_digest(mapped_review)
    for original, view in zip(originals, views, strict=True):
        label = str(original.run.relative_to(original.case))
        extensions = stage2_extensions(
            view.entries, view.entries[0]["data"].get("step_protocol_version")
        )
        if view.entries[0]["kind"] == "failed_start":
            result[label] = {"admission": view.entries[0]["data"]["reason_code"]}
            if extensions:
                result[label]["extensions"] = extensions
            continue
        protocol = view.entries[0]["data"]["step_protocol_version"]

        def value(ref, view=view):
            item = view.values[
                tuple(
                    ref[k] for k in ("object_id", "codec", "byte_length", "media_type")
                )
            ]
            return item if isinstance(item, bytes) else clone(item)

        def domain_state(state, view=view, label=label):
            state = clone(state)
            # Exact application-generated workflow projection, not nested role JSON.
            workflow = state.get("workflow") if isinstance(state, dict) else None
            if (
                isinstance(workflow, dict)
                and view.entries[0]["data"]["program"]["rail_path"]
                == "development-orchestration.trug.json"
            ):
                for row in workflow.get("trace", []):
                    if "child_head" in row:
                        child_label = label + "/" + row["child_run"]
                        child = next(
                            v
                            for o, v in zip(originals, views, strict=True)
                            if str(o.run.relative_to(o.case)) == child_label
                        )
                        if row["child_head"] != child.head:
                            raise RecordError(
                                "comparison_application_head_differs", child=child_label
                            )
                        row["child_head"] = "<VERIFIED:" + child_label + ">"
            if (
                isinstance(workflow, dict)
                and view.entries[0]["data"]["program"]["rail_path"]
                == "development-orchestration.trug.json"
            ):
                for response in workflow.get("responses", {}).values():
                    if isinstance(response, dict) and "request_id" in response:
                        response["request_id"] = identities.get(
                            response["request_id"], response["request_id"]
                        )
                for row in workflow.get("trace", []):
                    for field in ("request_sha256", "response_sha256"):
                        if field in row:
                            row[field] = identities.get(row[field], row[field])
            review = state.get("review") if isinstance(state, dict) else None
            if (
                isinstance(review, dict)
                and "responses" in review
                and view.entries[0]["data"]["program"]["rail_path"]
                == "development-orchestration.trug.json"
            ):
                for row in review["responses"]:
                    row["sha256"] = identities.get(row["sha256"], row["sha256"])
            if label in child_requests:
                if "request" in state:
                    state["request"] = clone(child_requests[label])
                if (
                    isinstance(state.get("response"), dict)
                    and "request_id" in state["response"]
                ):
                    state["response"]["request_id"] = identities.get(
                        state["response"]["request_id"], state["response"]["request_id"]
                    )
            return state

        def selected(
            request, node, protocol=protocol, view=view, original=original, label=label
        ):
            if protocol == 2:
                request = request.get("invocation_request", request)
                selected_input = clone(request["input"])
                if (
                    view.entries[0]["data"]["program"]["rail_path"]
                    == "development-orchestration.trug.json"
                ):
                    selected_input.pop(
                        "application_root", None
                    )  # separate declared adapter locator
                if node == "load_request" and label in child_requests:
                    selected_input["document"] = dumps(
                        child_requests[label], sort_keys=True, ensure_ascii=False
                    )
                return domain_state(selected_input)
            if node in {"choose_answer", "check_answer"}:
                binding = view.entries[0]["data"]["program"]
                store = original.relocate(binding["snapshot_store"])
                dataset = json.loads(
                    (
                        Path(store) / binding["snapshot_id"] / "tree/faq.trug.json"
                    ).read_bytes()
                )
                fields = {
                    "question": request["word"],
                    "entries": [
                        {"id": n["id"], "question": n["properties"]["question"]}
                        for n in dataset["nodes"]
                    ],
                }
                if node == "check_answer":
                    fields.update(
                        answer=request["state"]["answer"],
                        dataset_nodes=dataset["nodes"],
                    )
                return fields
            if node not in V1_STEP_V2_INPUTS:
                raise RecordError("comparison_unknown_input_class", node=node)
            fields = {}
            for name, path in V1_STEP_V2_INPUTS[node].items():
                item = request
                for key in path:
                    item = item[key]
                fields[name] = item
            if node == "load_request" and label in child_requests:
                fields["document"] = dumps(
                    child_requests[label], sort_keys=True, ensure_ascii=False
                )
            return domain_state(fields)

        # AGENT developer SHALL IMPLEMENT FUNCTION result_evidence.
        def result_evidence(node, evidence, label=label):
            evidence = clone(evidence)
            if node == "dispatch_worker":
                for field in ("command", "transcript"):
                    # Explicit launch configuration: it stays in complete views.
                    if field in evidence:
                        evidence[field] = (
                            "<WORKER_COMMAND>"
                            if field == "command"
                            else "<WORKER_TRANSCRIPT>"
                        )
            if (
                node
                in (
                    "discussion",
                    "recommend",
                    "propose",
                    "feasibility",
                    "spec",
                    "code",
                    "audit",
                )
                and "child_head" in evidence
            ):
                evidence["child_head"] = (
                    "<VERIFIED:" + label + "/" + evidence["child_run"] + ">"
                )
            for field in ("request_sha256", "response_sha256", "review_sha256"):
                if field in evidence:
                    evidence[field] = identities.get(evidence[field], evidence[field])
            return evidence

        # Every attempt is represented even when it has no accepted observation.
        intents = []
        intent_numbers = {
            e["digest"]: i
            for i, e in enumerate(e for e in view.entries if e["kind"] == "step_intent")
        }

        # AGENT developer SHALL IMPLEMENT FUNCTION diagnostic.
        def diagnostic(ref, intent_numbers=intent_numbers):
            diag = value(ref)
            if "intent_digest" in diag:
                diag["intent_digest"] = intent_numbers[diag["intent_digest"]]
            return diag

        # AGENT developer SHALL IMPLEMENT FUNCTION failed_response.
        def failed_response(raw, token, protocol=protocol):
            # Reviewed v1 response fields versus the v2 single-final envelope.
            # Unrecognized streams remain exact bytes, including whitespace.
            try:
                response = json.loads(raw)
            except (ValueError, UnicodeError):
                return {"raw_base64": base64.b64encode(raw).decode()}
            if protocol == 2:
                if (
                    not isinstance(response, dict)
                    or set(response)
                    != {
                        "step_protocol_version",
                        "invocation_token",
                        "sequence",
                        "kind",
                        "response",
                    }
                    or response["kind"] != "final"
                    or response["sequence"] != 0
                    or response["step_protocol_version"] != 2
                    or response["invocation_token"] != token
                    or not isinstance(response["response"], dict)
                    or response["response"].get("step_protocol_version") != 2
                    or response["response"].get("invocation_token") != token
                ):
                    return {"raw_base64": base64.b64encode(raw).decode()}
                response = clone(response["response"])
                response.pop("step_protocol_version", None)
                response.pop("invocation_token", None)
                if response.get("evidence_refs") == {}:
                    response.pop("evidence_refs")
                if response.get("result") == {} and "outcome" in response:
                    response.pop("result")  # reviewed invalid-envelope class
            elif isinstance(response, dict):
                response = clone(response)
                if "outcome" in response:
                    response["result"] = {"status": response.pop("outcome")}
                    if "evidence" in response:
                        response["result"]["evidence"] = response.pop("evidence")
                if "state" in response:
                    response["state_patch"] = response.pop("state")
            if (
                case_name == "letter-bad-outcome"
                and protocol == 2
                and "outcome" in response
            ):
                response["result"] = {"status": response.pop("outcome")}
            return response

        # AGENT developer SHALL IMPLEMENT FUNCTION failure_detail.
        def failure_detail(
            data, protocol=protocol, intent_numbers=intent_numbers, view=view
        ):
            detail = value(data["detail_ref"])
            # Documentation citations describe the command envelope, not task data.
            code = data["reason_code"]
            if detail.get("citations") == V1_STEP_V2_DETAIL_CITATIONS.get(code):
                detail.pop("citations", None)
            if "intent_digest" in detail:
                detail["intent_digest"] = intent_numbers[detail["intent_digest"]]
            if code == "step_budget_exceeded" and protocol == 1:
                detail["work_used"] = detail.pop("steps")
            if code == "invocation_unresolved" and protocol == 1:
                detail["accepted_resolutions"] = ["retry", "abandon"]
            if case_name == "letter-bad-outcome":
                if (
                    protocol == 1
                    and detail.get("message")
                    == "response outcome is not authored at this node"
                ):
                    detail["message"] = "step_response_invalid"
                if (
                    protocol == 2
                    and detail.get("protocol_detail_ref")
                    and value(detail["protocol_detail_ref"])
                    == {
                        "reason": "step_response_invalid",
                        "spec": "SPEC-261005-actions-gates-and-step-protocol §9",
                        "detail": "missing or unknown envelope fields",
                    }
                ):
                    detail["protocol_detail_ref"] = None
            for field in list(detail):
                ref = detail[field]
                if not field.endswith("_ref"):
                    continue
                if ref is None:
                    detail.pop(field)
                elif field == "response_ref":
                    intent = resolve_entry_reference(
                        {"entries": view.entries}, data["intent_digest"], "step_intent"
                    )
                    request = value(intent["data"]["request_ref"])
                    token = request.get("invocation_request", request).get(
                        "invocation_token"
                    )
                    detail[field] = failed_response(value(ref), token)
                elif field == "diagnostics_ref":
                    detail[field] = diagnostic(ref)
                elif field == "final_response_ref":
                    # The same response is already mapped from the captured frame.
                    # Retain a differing final response as additional evidence.
                    final = value(ref)
                    final.pop("step_protocol_version", None)
                    final.pop("invocation_token", None)
                    if final.get("evidence_refs") == {}:
                        final.pop("evidence_refs")
                    if final == detail.get("response_ref"):
                        detail.pop(field)
                    else:
                        detail[field] = final
                elif field == "evidence_manifest_ref":
                    manifest = value(ref)
                    for row in manifest:
                        raw = value(row["object_ref"])
                        if (
                            row["path"].startswith("worker")
                            and row["path"].endswith(".log")
                            and raw.startswith(b"$ ")
                        ):
                            # The v1/v2 worker adapters have different launch
                            # commands; the transcript body remains exact bytes.
                            _, sep, tail = raw.partition(b"\n")
                            raw = b"$ <WORKER_COMMAND>" + sep + tail
                        row["object_ref"] = {
                            "raw_base64": base64.b64encode(raw).decode()
                        }
                    detail[field] = manifest
                elif field == "chunks_ref" and value(ref) == []:
                    detail.pop(field)
                elif field == "stream_diagnostics_ref":
                    raw = value(ref)
                    if raw == b"":
                        detail.pop(field)
                    else:
                        detail[field] = {"raw_base64": base64.b64encode(raw).decode()}
                elif field == "stream_capture_ref" and value(ref) == {
                    "diagnostic_bytes_seen": 0,
                    "diagnostic_bytes_kept": 0,
                    "diagnostic_truncated": False,
                    "frames_seen": 1,
                    "provisional": True,
                }:
                    detail.pop(field)
                else:
                    detail[field] = value(ref)
            return detail

        observations, routes, stops = [], [], []
        for e in view.entries:
            data = e["data"]
            if e["kind"] in {"refusal", "halt"}:
                code = data["reason_code"]
                if code not in V1_STEP_V2_STOPS:
                    raise RecordError("comparison_unknown_stop_class", code=code)
                stops.append(
                    {"class": V1_STEP_V2_STOPS[code], "detail": failure_detail(data)}
                )
            if e["kind"] == "step_intent":
                request = value(data["request_ref"])
                if (
                    protocol == 1
                    and case_name in {"letter-unresolved", "faq-unresolved"}
                    and request == {"interrupted": True}
                ):
                    # Retained v1 interruption fixture captured this marker before
                    # launch. Its task/pre-state supply the enumerated selections.
                    request = {
                        "word": value(view.entries[0]["data"]["input_ref"]),
                        "state": value(data["position"]["state_ref"]),
                    }
                wire = request.get("invocation_request", request)
                intents.append(
                    {
                        "node": data["node"],
                        "input": selected(request, data["node"]),
                        "model_view": clone(wire.get("surface", {}).get("model")),
                    }
                )
            if e["kind"] == "observation":
                response = value(data["response_ref"])
                intent = resolve_entry_reference(
                    {"entries": view.entries}, data["intent_digest"], "step_intent"
                )
                request = value(intent["data"]["request_ref"])
                node = data["node"]
                if (
                    protocol == 2
                    and request.get("invocation_request", request)["action_kind"]
                    == "person"
                ):
                    continue
                response_result = (
                    response["result"]
                    if protocol == 2
                    else {
                        "status": response["outcome"],
                        "evidence": response.get("evidence", {}),
                    }
                )
                if (
                    response_result["status"]
                    not in V1_STEP_V2_CLASSES[case_name.split("-", 1)[0]]["statuses"]
                ):
                    raise RecordError(
                        "comparison_unknown_result_class",
                        status=response_result["status"],
                    )
                evidence = result_evidence(node, response_result.get("evidence", {}))
                diag = value(data["diagnostics_ref"])
                observations.append(
                    {
                        "node": node,
                        "result": response_result["status"],
                        "evidence": evidence,
                        "state": domain_state(value(data["position"]["state_ref"])),
                        "input": selected(request, node),
                        "exit_code": diag["exit_code"],
                        "stderr_base64": diag["stderr_base64"],
                    }
                )
            if e["kind"] == "transition":
                route = {k: data[k] for k in ("from", "to", "outcome", "selected")}
                if data["selected"]:
                    if protocol == 1:
                        intents.append(
                            {
                                "node": data["from"],
                                "input": {
                                    "review": domain_state(
                                        value(data["position"]["state_ref"])
                                    )["review"]
                                }
                                if data["from"]
                                in {
                                    "owner_after_accept",
                                    "owner_after_repair",
                                    "owner_after_stop",
                                    "owner_after_replan",
                                }
                                else {},
                                "model_view": None,
                            }
                        )
                    if protocol == 2:
                        from executable_trug.person import retained_person_value

                        route["person_value"] = retained_person_value(
                            view.values, e["extensions"][NAMESPACE]["output_ref"]
                        )
                    else:
                        if data["outcome"] not in V1_STEP_V2_PERSON:
                            raise RecordError(
                                "comparison_unknown_person_class",
                                outcome=data["outcome"],
                            )
                        route["person_value"] = V1_STEP_V2_PERSON[data["outcome"]]
                if not data["selected"]:
                    # v1 gate operands are its retained accepted response; v2
                    # captures that result separately at the transition.
                    if protocol == 2:
                        operand = value(e["extensions"][NAMESPACE]["output_ref"])
                        operand["evidence"] = result_evidence(
                            data["from"], operand.get("evidence", {})
                        )
                    else:
                        operand = {
                            "status": observations[-1]["result"],
                            "evidence": clone(observations[-1]["evidence"]),
                        }
                    route["check_operand"] = operand
                routes.append(route)
        final_cursor = view.position["cursor"]
        if protocol == 1 and case_name == "letter-installed-edit":
            # One v1 execute ends at its observation; one v2 continue also applies
            # this authored gate. This is the explicitly mapped command envelope.
            assert observations[-1]["node"] == "receive_character"
            assert observations[-1]["result"] == "character_received"
            routes.append(
                {
                    "from": "receive_character",
                    "to": "dispatch_worker",
                    "outcome": "character_received",
                    "selected": False,
                    "check_operand": {
                        "status": observations[-1]["result"],
                        "evidence": clone(observations[-1]["evidence"]),
                    },
                }
            )
            final_cursor = "dispatch_worker"
        result[label] = {
            "task": (
                dumps(child_requests[label], sort_keys=True, ensure_ascii=False)
                if label in child_requests
                else value(view.entries[0]["data"]["input_ref"])["document"]
                if protocol == 2
                and view.entries[0]["data"]["program"]["rail_path"]
                == "development-orchestration.trug.json"
                else value(view.entries[0]["data"]["input_ref"])
            ),
            "intents": intents,
            "state": domain_state(view.state),
            "cursor": final_cursor,
            "phase": view.position["phase"],
            "observations": observations,
            "routes": routes,
            "stops": stops,
            "counted_intents": sum(e["kind"] == "step_intent" for e in view.entries)
            + (
                sum(
                    e["kind"] == "transition" and e["data"]["selected"]
                    for e in view.entries
                )
                if protocol == 1
                else 0
            ),
        }
        if extensions:
            result[label]["extensions"] = extensions
    return result


# AGENT developer SHALL IMPLEMENT FUNCTION comparison_domain.
def comparison_domain(case_name, document):
    """Read a comparison's domain values; this never verifies a runnable original."""
    from types import SimpleNamespace

    originals, views = [], []
    for label, run in document.get("runs", {}).items():
        values = {}
        from executable_trug.reference_positions import reference_positions

        pending = list(reference_positions(run["entries"]))
        seen = set()
        while pending:
            ref, layout = pending.pop()
            key = tuple(
                ref[k] for k in ("object_id", "codec", "byte_length", "media_type")
            )
            if (key, layout) in seen:
                continue
            seen.add((key, layout))
            raw = base64.b64decode(
                document["objects"][ref["object_id"]]["bytes_base64"]
            )
            decoded = raw if ref["codec"] == "raw-bytes-v1" else json.loads(raw)
            values[key] = decoded
            if ref["codec"] != "raw-bytes-v1":
                pending.extend(
                    reference_positions(
                        decoded,
                        layout,
                        media_type=ref["media_type"],
                        codec=ref["codec"],
                    )
                )
        entries = run["entries"]
        position = next(
            (
                e["data"]["position"]
                for e in reversed(entries)
                if e["data"].get("position")
            ),
            None,
        )
        state = (
            values[
                tuple(
                    position["state_ref"][k]
                    for k in ("object_id", "codec", "byte_length", "media_type")
                )
            ]
            if position
            else None
        )
        originals.append(
            ComparisonOriginal(
                Path("/comparison"), Path("/comparison") / label, run["head"]
            )
        )
        views.append(
            SimpleNamespace(
                entries=entries,
                head=run["head"],
                values=values,
                position=position,
                state=state,
            )
        )
    return stage2_domain(case_name, originals, views)


# AGENT developer SHALL IMPLEMENT FUNCTION compare_v2.
def compare_v2(case_name, expected, candidate, *, cross_protocol=False):
    v2_class(case_name)
    if (
        expected.get("representation_version") != V2_VERSION
        or candidate.get("representation_version") != V2_VERSION
    ):
        raise RecordError("comparison_representation_version", expected=V2_VERSION)
    if cross_protocol:
        return comparison_differences(
            comparison_domain(case_name, expected),
            comparison_domain(case_name, candidate),
        )
    return comparison_differences(expected, candidate)


# AGENT developer SHALL IMPLEMENT FUNCTION verify_application_links.
def verify_application_links(originals, views):
    """Check application child-head links on raw verified states before mapping."""
    from executable_trug.record import same_head

    heads = {
        str(o.run.relative_to(o.case)): v.head
        for o, v in zip(originals, views, strict=True)
    }
    for original, view in zip(originals, views, strict=True):
        if (
            view.entries[0]["data"].get("program", {}).get("rail_path")
            != "development-orchestration.trug.json"
        ):
            continue
        label = str(original.run.relative_to(original.case))
        for entry in view.entries:
            position = entry["data"].get("position")
            if position is None:
                continue
            ref = position["state_ref"]
            state = view.values[
                tuple(
                    ref[k] for k in ("object_id", "codec", "byte_length", "media_type")
                )
            ]
            workflow = state.get("workflow")
            if not isinstance(workflow, dict):
                continue
            for row in workflow.get("trace", []):
                if "child_head" in row:
                    child_label = label + "/" + row["child_run"]
                    if not same_head(row["child_head"], heads.get(child_label)):
                        raise RecordError(
                            "comparison_application_head_differs", child=child_label
                        )


# AGENT developer SHALL IMPLEMENT FUNCTION read_v2_class_table.
def read_v2_class_table(path=None):
    """Read the class/assertion table itself, with no candidate baseline input."""
    table = json.loads(
        (
            Path(path)
            if path
            else Path(__file__).with_name("baseline") / "v2-classes.json"
        ).read_bytes()
    )
    if table["representation_version"] != V2_VERSION:
        raise RecordError("comparison_representation_version", expected=V2_VERSION)
    return table


# AGENT developer SHALL IMPLEMENT FUNCTION transport_json.
def transport_json(raw):
    """Decode transport without truncating deep values or ambiguous scalar tokens."""
    import math

    from executable_trug.json_codec import loads

    value = loads(raw.decode("utf-8"), reject_duplicates=True)
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
        elif isinstance(item, float) and not math.isfinite(item):
            raise ValueError("non-finite transport scalar")
    return value
