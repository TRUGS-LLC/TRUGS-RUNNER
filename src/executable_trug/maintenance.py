# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Internal chain inspection and whole-run erasure, without authored execution."""

from uuid import uuid4

from .content import delete_content
from .json_codec import clone
from .record import OperationWriter, read_record, run_lock, storage_refusal
from .record_schema import RecordError, references
from .reference_positions import verified_content_references


# AGENT developer SHALL IMPLEMENT FUNCTION inspect_record.
def inspect_record(run, retained_head=None):
    """Report verified metadata and availability; never expose programme payloads."""
    with run_lock(run, exclusive=False):
        chain = read_record(run, retained_head, verify_payloads=False)
        content_references = []
        try:
            view = read_record(run, retained_head)
            status, evidence = view.content_status, view.content_evidence
            if status == "available":
                content_references = verified_content_references(
                    view.entries, view.values
                )
        except RecordError as exc:
            if exc.reason not in {
                "content_lost",
                "covering_digest_mismatch",
                "invalid_storage_object",
                "storage_changed_during_read",
                "invalid_content_encoding",
            }:
                raise
            status, evidence = exc.reason, exc.evidence
        return {
            "head": clone(chain.head),
            "chain_integrity": True,
            "content_status": status,
            "content_evidence": clone(evidence),
            "position": clone(chain.position),
            "status": chain.status,
            "references": list(references(chain.entries)),
            "content_references": content_references,
            "unpublished_tail": list(chain.unpublished_tail),
        }


# AGENT developer SHALL IMPLEMENT FUNCTION erase.
def erase(
    run, expected_head, *, processes_stopped=False, external_writers_stopped=False
):
    """Request before deletion, complete after flush; retry the same pending id."""
    with OperationWriter(run, expected_head, maintenance=True) as writer:
        entries = writer.view.entries
        request = next((e for e in entries if e["kind"] == "erasure_requested"), None)
        completed = any(e["kind"] == "erased" for e in entries)
        evidence = {
            "run_locator": str(writer.run),
            "head": clone(writer.head),
            "last_verified_head": clone(writer.head),
            "recorded": False,
            "erasure_id": None if request is None else request["data"]["erasure_id"],
            "request_digest": None if request is None else request["digest"],
            "scope": {"run_id": writer.head["run_id"], "content": "entire-run-store"},
        }
        if completed:
            if writer.view.content_status == "erasure_inconsistent":
                raise RecordError(
                    "erasure_inconsistent", **(writer.view.content_evidence | evidence)
                )
            return writer.result | {
                "content_status": "content_erased",
                "erasure_id": evidence["erasure_id"],
            }
        # Neither an observation nor a halt establishes descendant exit: a
        # descendant can close inherited pipes and outlive the collected process.
        # Without lifetime tracking, every recorded invocation needs explicit
        # confirmation, including on pending retry. Failed starts have no intents.
        uncertain = any(e["kind"] == "step_intent" for e in entries)
        if uncertain and processes_stopped is not True:
            raise RecordError("process_quiescence_unknown", **evidence)
        if external_writers_stopped is not True:
            raise RecordError("external_writer_quiescence_unknown", **evidence)
        if request is None:
            position = clone(writer.view.position)
            if position is not None and position["phase"] != "terminal":
                position.update(
                    phase="halted",
                    halt_reason="content_erasure",
                    halt_node=position["cursor"],
                )
            data = {
                "erasure_id": str(uuid4()),
                "scope": {
                    "run_id": writer.head["run_id"],
                    "content": "entire-run-store",
                },
                "through_seq": writer.head["sequence"],
                "through_digest": writer.head["entry_digest"],
                "position": position,
            }
            try:
                writer.append("erasure_requested", data)
            except RecordError as exc:
                exc.evidence.update(erasure_id=data["erasure_id"], scope=data["scope"])
                raise
            request = writer.view.entries[-1]
        try:
            delete_content(writer.run)
        except (OSError, RecordError) as exc:
            if isinstance(exc, OSError):
                error = storage_refusal(
                    writer.run, exc, "content_deletion", writer.head
                )
            else:
                error = exc
            error.evidence.setdefault("recorded", False)
            error.evidence.setdefault("stage", "content_deletion")
            error.evidence.setdefault("os_code", getattr(exc, "errno", None))
            error.evidence.update(
                run_locator=str(writer.run),
                head=clone(writer.head),
                last_verified_head=clone(writer.head),
                sequence_interval=writer.result["sequence_interval"],
                erasure_id=request["data"]["erasure_id"],
                request_digest=request["digest"],
                content_status="erasure_pending",
                scope=request["data"]["scope"],
                request_recorded=True,
            )
            raise error from exc
        data = clone(request["data"])
        data.update(request_digest=request["digest"], deletion_status="completed")
        try:
            writer.append("erased", data)
        except RecordError as exc:
            exc.evidence.update(
                erasure_id=data["erasure_id"],
                request_digest=request["digest"],
                scope=data["scope"],
                content_status="erasure_pending",
                request_recorded=True,
            )
            raise
        return writer.result | {
            "content_status": "content_erased",
            "erasure_id": data["erasure_id"],
        }
