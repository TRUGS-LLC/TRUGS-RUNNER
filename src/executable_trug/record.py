# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Verify a directory log and replay complete recorded positions, without acting.

Inspection verifies without acting. Runnable reads use shared locks; operation
writers hold an exclusive lock across comparison, invocation and all appends.
These internal primitives are not yet wired to execution. No patch, capability,
installation or mutable state cache is used.

Original developer: Arek Starr LLC.
Adaptation: lock descriptor lifecycle uses stable record/lock, blocking exclusive
operations and shared runnable reads; descriptors are not inherited. The source's
nonblocking policy and per-run lock-directory layout are not carried.
"""

from __future__ import annotations

import errno
import fcntl
import os
import re
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from .content import read_regular, verify_content
from .json_codec import clone, loads
from .record_schema import (
    CODECS,
    FORMAT,
    PROFILE,
    VERSION,
    RecordError,
    canonical_bytes,
    entry_digest,
    require,
    validate_entry,
)
from .storage import StorageError, open_directory_at, open_root_directory


# AGENT developer SHALL DEFINE RECORD verified_record.
@dataclass(frozen=True)
class VerifiedRecord:
    head: dict
    entries: list
    position: dict | None
    status: str
    content_status: str
    content_evidence: dict
    input: object
    state: object
    sources: dict
    values: dict
    unpublished_tail: tuple
    chain_integrity: bool | None = True


# AGENT developer SHALL IMPLEMENT FUNCTION head_of.
def head_of(entry):
    return {
        "run_id": entry["run_id"],
        "record_version": entry["record_version"],
        "sequence": entry["seq"],
        "entry_digest": entry["digest"],
    }


# AGENT developer SHALL IMPLEMENT FUNCTION resolved_position.
def resolved_position(entry):
    position = clone(entry["data"].get("position"))
    if position is not None:
        for key in ("pending_intent", "pending_observation"):
            if position[key] == "self":
                require(
                    (key == "pending_intent" and entry["kind"] == "step_intent")
                    or (
                        key == "pending_observation" and entry["kind"] == "observation"
                    ),
                    key + ".self",
                )
                position[key] = entry["digest"]
    return position


# AGENT developer SHALL IMPLEMENT FUNCTION replay_entry.
def replay_entry(entry, prior, history, failed, erasure):
    """Validate the effects R assigns to kinds, independently of rail policy."""
    from .actions_record import NAMESPACE, validate_context

    validate_context(entry, history)
    v2 = NAMESPACE in entry["extensions"]
    kind, data = entry["kind"], entry["data"]
    position = resolved_position(entry)
    if not history:
        require(kind in {"start", "failed_start"}, "genesis.kind")
        if kind == "start":
            require(position is not None, "start.position")
            require(
                position["pending_intent"] is None
                and position["pending_observation"] is None,
                "start.pending_links",
            )
            require(
                position["phase"] == "running"
                and position["steps"] == 0
                and not position["returns"]
                and not position["invocations"]
                and position["halt_reason"] is None
                and position["halt_node"] is None,
                "start.initial_position",
            )
        return position
    require(kind not in {"start", "failed_start"}, "successor.genesis")
    if failed:
        require(
            kind in {"terminal", "erasure_requested", "erased"},
            "failed_start.successor",
        )
        require(position is None, "failed_start.position")
    elif kind != "terminal":
        require(position is not None, "position.null")
    if erasure is not None:
        require(kind in {"erased", "terminal"}, "erasure.closed")
    if kind == "terminal":
        cause = history.get(data["cause_digest"])
        require(
            cause is not None
            and (
                cause["kind"] == "failed_start"
                or (
                    cause["kind"] == "transition"
                    and cause["data"]["position"]["phase"] == "terminal"
                )
            ),
            "terminal.cause",
        )
        require(failed or prior["phase"] == "terminal", "terminal.position")
        return prior
    if kind in {"erasure_requested", "erased"}:
        previous = next(reversed(history.values()))
        if kind == "erasure_requested":
            require(
                data["through_seq"] == previous["seq"]
                and data["through_digest"] == previous["digest"],
                "erasure.through",
            )
            if not failed:
                expected = clone(prior)
                if prior["phase"] != "terminal":
                    expected.update(
                        phase="halted",
                        halt_reason="content_erasure",
                        halt_node=prior["cursor"],
                    )
                require(position == expected, "erasure_requested.position")
        else:
            require(erasure is not None, "erased.request")
            request = erasure["data"]
            require(
                data["request_digest"] == erasure["digest"]
                and all(
                    data[k] == request[k]
                    for k in ("erasure_id", "scope", "through_seq", "through_digest")
                ),
                "erased.request",
            )
            require(position == prior, "erased.position")
        return position
    require(prior["phase"] != "terminal", "terminal.closed")
    expected = clone(prior)
    if kind == "step_intent":
        require(
            (
                prior["phase"] == "running"
                or (
                    v2
                    and prior["phase"] == "halted"
                    and prior["halt_reason"]
                    in {"invocation_unresolved", "step_response_incomplete"}
                )
            )
            and (prior["pending_intent"] is None or v2)
            and prior["pending_observation"] is None,
            "step_intent.prior",
        )
        require(data["node"] == prior["cursor"], "step_intent.node")
        attempt = prior["invocations"].get(data["node"], 0) + 1
        require(data["attempt"] == attempt, "step_intent.attempt")
        expected["invocations"][data["node"]] = attempt
        expected["pending_intent"] = entry["digest"]
        if v2:
            expected.update(phase="running", halt_reason=None, halt_node=None)
    elif kind == "observation":
        require(prior["phase"] == "running", "observation.prior")
        intent = history.get(data["intent_digest"])
        require(
            intent is not None
            and intent["kind"] == "step_intent"
            and data["intent_digest"] == prior["pending_intent"],
            "observation.intent",
        )
        require(
            data["node"] == prior["cursor"]
            and data["capability"] == intent["data"]["capability"],
            "observation.node_capability",
        )
        expected.update(
            pending_intent=None,
            pending_observation=entry["digest"],
            state_ref=position["state_ref"],
        )
    elif kind == "transition":
        require(
            prior["phase"] == "running"
            and prior["pending_intent"] is None
            and data["from"] == prior["cursor"],
            "transition.prior",
        )
        require(
            data["observation_digest"] == prior["pending_observation"],
            "transition.observation",
        )
        if data["observation_digest"] is not None:
            observation = history.get(data["observation_digest"])
            require(
                observation is not None
                and observation["kind"] == "observation"
                and (
                    v2
                    or (
                        observation["data"]["outcome"] == data["outcome"]
                        and not data["selected"]
                    )
                ),
                "transition.outcome",
            )
        else:
            require(data["selected"], "transition.selected")
        expected.update(
            cursor=data["to"],
            steps=prior["steps"] + 1,
            pending_observation=None,
            phase=position["phase"],
        )
        require(position["phase"] in {"running", "terminal"}, "transition.phase")
        # Returning routes are rail semantics; R validates only monotone
        # per-source counts (unchanged or one increment) at this foundation.
        counts = clone(prior["returns"])
        if position["returns"] != counts:
            counts[data["from"]] = counts.get(data["from"], 0) + 1
        expected["returns"] = counts
    elif kind == "refusal":
        require(data["node"] == prior["cursor"], "refusal.node")
        if data["intent_digest"] is not None:
            require(data["intent_digest"] == prior["pending_intent"], "refusal.intent")
            if data["snapshot_check"] is None:
                expected.update(
                    phase="halted",
                    halt_reason=data["reason_code"],
                    halt_node=data["node"],
                    pending_intent=None,
                )
        # A snapshot or permission refusal is position-preserving even with
        # a pending intent/observation. Its evidence remains in this entry.
    elif kind == "halt":
        require(data["node"] == prior["cursor"], "halt.node")
        require(data["intent_digest"] == prior["pending_intent"], "halt.intent")
        expected.update(
            phase="halted", halt_reason=data["reason_code"], halt_node=data["node"]
        )
    require(position == expected, kind + ".position_effect")
    return position


# AGENT developer SHALL IMPLEMENT FUNCTION read_record.
def read_record(
    run, retained_head=None, *, verify_payloads=True, validate_actions=True
):
    """Read-only verification; a retained head anchors any earlier prefix.

    verify_payloads=False is only a chain view for inspection/erasure. It never
    materializes input or state and cannot be used as a runnable read.
    """
    locator = str(Path(run).absolute())
    opened, entries, history = [], [], {}
    head, sequence, position, erasure, entry = None, None, None, None, None
    try:
        opened.append(open_root_directory(locator))
        root = opened[-1]
        names = os.listdir(root)
        if "run.json" in names:
            if "record" in names:
                raise RecordError(
                    "ambiguous_record_layout", legacy_path=locator + "/run.json"
                )
            legacy = loads(
                read_regular(root, "run.json").decode("utf-8"), reject_duplicates=True
            )
            raise RecordError(
                "legacy_record_requires_original_runner",
                legacy_path=locator + "/run.json",
                found_version=legacy.get("protocol_version")
                if isinstance(legacy, dict)
                else None,
                authenticated_snapshot_binding=False,
            )
        opened.append(open_directory_at(root, "record"))
        record_fd = opened[-1]
        opened.append(open_directory_at(record_fd, "entries"))
        entries_fd = opened[-1]
        names = sorted(os.listdir(entries_fd))
        if not names:
            raise RecordError("incomplete_record")
        failed = False
        for sequence, name in enumerate(names):
            if re.fullmatch(r"[0-9]{20}\.json", name) is None:
                raise RecordError(
                    "record_corrupt",
                    corruption_reason="unexpected_entry_name",
                    name=name,
                )
            if name != f"{sequence:020d}.json":
                raise RecordError(
                    "record_corrupt", corruption_reason="sequence_gap", name=name
                )
            try:
                source = read_regular(entries_fd, name)
            except RecordError as exc:
                raise RecordError(
                    "record_corrupt", corruption_reason=exc.reason, **exc.evidence
                ) from exc
            try:
                entry = loads(source.decode("utf-8"), reject_duplicates=True)
            except (ValueError, UnicodeError) as exc:
                raise RecordError(
                    "record_corrupt", corruption_reason="invalid_json", detail=str(exc)
                ) from exc
            validate_entry(entry)
            if canonical_bytes(entry) != source:
                raise RecordError(
                    "record_corrupt", corruption_reason="noncanonical_entry"
                )
            if entry["seq"] != sequence:
                raise RecordError(
                    "record_corrupt", corruption_reason="filename_sequence_mismatch"
                )
            if head is not None and entry["run_id"] != head["run_id"]:
                raise RecordError("record_corrupt", corruption_reason="run_id_mismatch")
            if entry["previous"] != (head["entry_digest"] if head else None):
                raise RecordError("record_corrupt", corruption_reason="broken_previous")
            observed_digest = entry_digest(entry)
            if entry["digest"] != observed_digest:
                raise RecordError(
                    "record_corrupt",
                    corruption_reason="entry_digest_mismatch",
                    expected=entry["digest"],
                    observed=observed_digest,
                )
            position = replay_entry(entry, position, history, failed, erasure)
            if not entries:
                failed = entry["kind"] == "failed_start"
            if entry["kind"] == "erasure_requested":
                erasure = entry
            entries.append(entry)
            history[entry["digest"]] = entry
            head = head_of(entry)
        if retained_head is not None:
            matched = isinstance(retained_head, dict) and any(
                head_of(e) == retained_head
                and all(
                    type(retained_head[k]) is type(v) for k, v in head_of(e).items()
                )
                for e in entries
            )
            if not matched:
                raise RecordError(
                    "covering_digest_mismatch", expected=retained_head, observed=head
                )
        sources, values, content_evidence = {}, {}, {}
        content_status = "available"
        if erasure is not None:
            content_status = (
                "content_erased"
                if any(e["kind"] == "erased" for e in entries)
                else "erasure_pending"
            )
            if content_status == "content_erased":
                # Completed erasure covers the entire store, including orphans.
                from .content import remaining_content

                content_evidence = remaining_content(root)
                if content_evidence:
                    content_status = "erasure_inconsistent"
            content_evidence.update(
                run_locator=locator,
                last_verified_head=head,
                erasure_id=erasure["data"]["erasure_id"],
                request_digest=erasure["digest"],
                scope=erasure["data"]["scope"],
                through_seq=erasure["data"]["through_seq"],
                through_digest=erasure["data"]["through_digest"],
            )
        elif not verify_payloads:
            content_status = "not_checked"
        else:
            try:
                sources, values = verify_content(locator, entries)
                from .actions_record import validate_payloads

                if validate_actions:
                    validate_payloads(entries, values)
            except RecordError as exc:
                if exc.reason != "content_lost":
                    raise
                content_status, content_evidence = (
                    exc.reason,
                    exc.evidence | {"run_locator": locator, "last_verified_head": head},
                )
        opened.append(open_directory_at(record_fd, "staging"))
        tail = tuple(sorted(os.listdir(opened[-1])))

        def value_for(ref):
            if content_status != "available":
                return None
            return values[
                (ref["object_id"], ref["codec"], ref["byte_length"], ref["media_type"])
            ]

        return VerifiedRecord(
            head,
            entries,
            position,
            "failed_start" if failed else position["phase"],
            content_status,
            content_evidence,
            None if failed else value_for(entries[0]["data"]["input_ref"]),
            None if failed else value_for(position["state_ref"]),
            sources,
            values,
            tail,
        )
    except RecordError as exc:
        if exc.reason == "unsupported_record_format" and isinstance(entry, dict):
            exc.evidence["encountered"] = {
                key: entry.get(key)
                for key in ("format", "record_version", "identity_profile")
            } | exc.evidence["encountered"]
            exc.evidence["supported"] = {
                "format": FORMAT,
                "record_version": VERSION,
                "identity_profile": PROFILE,
                "codec": list(CODECS),
            }
        exc.evidence.update(
            run_locator=locator, sequence=sequence, last_verified_head=head
        )
        raise
    except (StorageError, OSError, ValueError) as exc:
        raise RecordError(
            "record_corrupt",
            corruption_reason="storage_or_layout",
            run_locator=locator,
            sequence=sequence,
            last_verified_head=head,
            os_code=getattr(exc, "errno", None),
            detail=str(exc),
        ) from exc
    finally:
        for fd in reversed(opened):
            os.close(fd)


# AGENT developer SHALL IMPLEMENT FUNCTION same_head.
def same_head(expected, observed):
    if expected is None or observed is None:
        return expected is None and observed is None
    return (
        isinstance(expected, dict)
        and isinstance(observed, dict)
        and set(expected) == set(observed)
        and all(
            type(expected[k]) is type(v) and expected[k] == v
            for k, v in observed.items()
        )
    )


# AGENT developer SHALL IMPLEMENT FUNCTION storage_refusal.
def storage_refusal(run, exc, stage, head=None, candidate=None):
    from .storage import FilePublicationError, PublicationPrimitiveUnavailable

    visible = isinstance(exc, FilePublicationError) and exc.published
    unsupported = (
        isinstance(exc, PublicationPrimitiveUnavailable)
        or (isinstance(exc, FilePublicationError) and exc.unsupported)
        or exc.errno in {errno.ENOSYS, errno.ENOTSUP, errno.EOPNOTSUPP}
    )
    return RecordError(
        "unsupported_record_storage"
        if unsupported
        else "durability_unknown"
        if visible
        else "record_write_failed",
        run_locator=str(Path(run).absolute()),
        stage=getattr(exc, "stage", stage),
        os_code=exc.errno,
        last_verified_head=clone(head),
        head=clone(head),
        candidate=clone(candidate),
        recorded="durability_unknown" if visible else False,
    )


# AGENT developer SHALL IMPLEMENT FUNCTION run_lock.
@contextmanager
def run_lock(run, exclusive):
    """Never create or replace an existing run's lock inode."""
    from .storage import open_file_at

    opened = []
    try:
        opened.append(open_root_directory(str(Path(run).absolute())))
        if "run.json" in os.listdir(opened[-1]):
            # Refuse legacy/ambiguous layouts before requiring a new-format
            # lock that legacy records never had. This read cannot return a
            # runnable view and never converts the layout.
            read_record(run)
        opened.append(open_directory_at(opened[-1], "record"))
        opened.append(open_file_at(opened[-1], "lock"))
        fd = opened[-1]
        require(os.fstat(fd).st_nlink == 1, "lock.links")
        os.set_inheritable(fd, False)
        fcntl.flock(fd, fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
    except OSError as exc:
        for descriptor in reversed(opened):
            os.close(descriptor)
        raise storage_refusal(run, exc, "lock") from exc
    except BaseException:
        for descriptor in reversed(opened):
            os.close(descriptor)
        raise
    try:
        yield fd
    finally:
        # Closing releases flock even on exceptions, without masking them with
        # a second syscall failure. No descriptor escapes the operation.
        for descriptor in reversed(opened):
            os.close(descriptor)


# AGENT developer SHALL IMPLEMENT FUNCTION read_runnable.
def read_runnable(run, retained_head=None):
    with run_lock(run, exclusive=False):
        view = read_record(run, retained_head)
        if view.content_status != "available":
            raise RecordError(
                view.content_status, **view.content_evidence, head=view.head
            )
        return view


# AGENT developer SHALL IMPLEMENT FUNCTION allocate_run.
def allocate_run(run):
    """An existing allocation, including one without genesis, is never reused."""
    from .storage import fsync_directory, mkdir_durable

    locator = Path(run).absolute()
    opened, stage = [], "allocation"
    try:
        opened.append(open_root_directory(str(locator.parent)))
        try:
            mkdir_durable(opened[-1], locator.name)
        except FileExistsError as exc:
            reason = "run_already_exists"
            if not (locator / "record/entries/00000000000000000000.json").exists():
                reason = "incomplete_record"
            raise RecordError(reason, run_locator=str(locator), recorded=False) from exc
        opened.append(open_directory_at(opened[-1], locator.name))
        root = opened[-1]
        stage = "allocation_directories"
        for parent, children in ((root, ("record", "content")),):
            for name in children:
                mkdir_durable(parent, name)
        for name, children in (
            ("record", ("entries", "staging")),
            ("content", ("objects", "staging", "evidence")),
        ):
            fd = open_directory_at(root, name)
            opened.append(fd)
            for child in children:
                mkdir_durable(fd, child)
            if name == "record":
                stage = "allocation_lock"
                lock = os.open(
                    "lock",
                    os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW | os.O_CLOEXEC,
                    0o600,
                    dir_fd=fd,
                )
                try:
                    os.fsync(lock)
                finally:
                    os.close(lock)
                fsync_directory(fd)
        fsync_directory(root)
    except OSError as exc:
        raise storage_refusal(run, exc, stage) from exc
    finally:
        for fd in reversed(opened):
            os.close(fd)


# AGENT developer SHALL IMPLEMENT FUNCTION flush_visible.
def flush_visible(run, view):
    """Validate first; flush visible files/directories before writer adoption.

    No staging cleanup, reconstruction, execution or completion is performed.
    """
    from .storage import fsync_directory, open_file_at

    opened = []
    try:
        opened.append(open_root_directory(str(Path(run).absolute())))
        root = opened[-1]
        for parent_name, directory_names in (
            ("content", ("objects", "staging")),
            ("record", ("entries", "staging")),
        ):
            if parent_name == "content" and view.content_status != "available":
                continue
            parent = open_directory_at(root, parent_name)
            opened.append(parent)
            for name in directory_names:
                directory = open_directory_at(parent, name)
                opened.append(directory)
                if name in {"entries", "objects"}:
                    names = (
                        [f"{e['seq']:020d}.json" for e in view.entries]
                        if name == "entries"
                        else sorted({key[0] + ".blob" for key in view.sources})
                    )
                    for member in names:
                        fd = open_file_at(directory, member)
                        try:
                            os.fsync(fd)
                        finally:
                            os.close(fd)
                fsync_directory(directory)
            fsync_directory(parent)
        fsync_directory(root)
        opened.append(open_root_directory(str(Path(run).absolute().parent)))
        fsync_directory(opened[-1])
    finally:
        for fd in reversed(opened):
            os.close(fd)


# AGENT developer SHALL DEFINE RECORD operation_writer.
class OperationWriter:
    """One locked operation. Caller invokes work only inside this context.

    expected_head is required even for allocation (where it must be None).
    After any publication error this writer is poisoned; a new explicit reopen
    is required. Public result metadata never asserts unflushed success.
    """

    def __init__(
        self,
        run,
        expected_head,
        *,
        create=False,
        recovery_candidate=None,
        processes_stopped=False,
        maintenance=False,
        actions_v2_operation=False,
        runtime=False,
    ):
        self.run = Path(run).absolute()
        self.expected_head = clone(expected_head)
        self.create = create
        self.recovery_candidate = clone(recovery_candidate)
        self.processes_stopped = processes_stopped
        self.maintenance = maintenance
        self.runtime = runtime
        self.actions_v2_operation = actions_v2_operation
        self.operation_id = str(uuid4())
        self.run_id = str(uuid4())
        self.view = None
        self.head = None
        self.first_sequence = None
        self.candidate_found = None
        self._lock = None
        self._active = False
        self._failed = False
        self._interrupted = False

    def __enter__(self):
        if self.create:
            if self.expected_head is not None:
                raise RecordError(
                    "stale_head",
                    expected=self.expected_head,
                    observed=None,
                    run_locator=str(self.run),
                    recorded=False,
                )
            allocate_run(self.run)
        self._lock = run_lock(self.run, exclusive=True)
        self._lock.__enter__()
        try:
            if not self.create:
                # Execution reads the supplied head and required values. Tools
                # keep the complete verifier through the default writer mode.
                if self.runtime:
                    from .record_use import read_for_use

                    self.view = read_for_use(self.run, self.expected_head)
                else:
                    self.view = read_record(
                        self.run,
                        verify_payloads=not (
                            self.maintenance or self.actions_v2_operation
                        ),
                    )
                self.head = clone(self.view.head)
            if not same_head(self.expected_head, self.head):
                raise RecordError(
                    "stale_head",
                    expected=self.expected_head,
                    observed=self.head,
                    run_locator=str(self.run),
                    recorded=False,
                )
            if self.view is not None:
                if self.actions_v2_operation:
                    if self.view.entries[0]["kind"] != "start":
                        raise RecordError(
                            "run_not_running", status=self.view.status, **self.result
                        )
                    protocol = self.view.entries[0]["data"]["step_protocol_version"]
                    if protocol != 2:
                        raise RecordError(
                            "unsupported_step_protocol",
                            step_protocol_version=protocol,
                            citations=[
                                "SPEC/SPEC-261005-actions-gates-and-step-protocol.md §9"
                            ],
                            **self.result,
                        )
                    if not self.runtime:
                        self.view = read_record(self.run, validate_actions=False)
                if not self.maintenance and self.view.content_status != "available":
                    reason = self.view.content_status
                    if (
                        self.actions_v2_operation
                        and reason == "content_lost"
                        and self.view.position["pending_observation"] is not None
                    ):
                        reason = "gate_replay_unavailable"
                    raise RecordError(
                        reason,
                        **self.view.content_evidence,
                        head=self.head,
                        **(
                            {
                                "recorded": False,
                                "position": clone(self.view.position),
                                "citations": [
                                    "SPEC/SPEC-261005-actions-gates-and-step-protocol.md §§2,11"
                                ],
                            }
                            if self.actions_v2_operation
                            else {}
                        ),
                    )
                self.run_id = self.head["run_id"]
                self._interrupted = (
                    self.view.position is not None
                    and self.view.position["pending_intent"] is not None
                )
                try:
                    if not self.runtime:
                        flush_visible(self.run, self.view)
                except OSError as exc:
                    # Already visible records remain unacknowledged when their
                    # recovery flush fails; there is no requested new append.
                    error = storage_refusal(
                        self.run,
                        exc,
                        "reopen_flush",
                        self.head,
                        self.recovery_candidate or self.head,
                    )
                    error.evidence["recorded"] = "durability_unknown"
                    raise RecordError("durability_unknown", **error.evidence) from exc
                if self.recovery_candidate is not None:
                    self.candidate_found = any(
                        same_head(head_of(e), self.recovery_candidate)
                        for e in self.view.entries
                    )
            self._active = True
            return self
        except BaseException:
            self._lock.__exit__(None, None, None)
            raise

    def __exit__(self, *exc):
        self._active = False
        result = self._lock.__exit__(*exc)
        if (
            self.runtime
            and isinstance(
                exc[1],
                (
                    KeyError,
                    TypeError,
                    ValueError,
                    AttributeError,
                    IndexError,
                    StopIteration,
                ),
            )
            and not isinstance(exc[1], RecordError)
        ):
            raise RecordError(
                "record_unusable", detail=str(exc[1]), **self.result
            ) from exc[1]
        return result

    def _ready(self):
        require(self._active and not self._failed, "writer.active")

    # AGENT developer SHALL IMPLEMENT FUNCTION result.
    @property
    def result(self):
        return {
            "head": clone(self.head),
            "sequence_interval": None
            if self.first_sequence is None
            else [self.first_sequence, self.head["sequence"]],
            "recorded": self.first_sequence is not None,
            "candidate_found": self.candidate_found,
        }

    # AGENT developer SHALL IMPLEMENT FUNCTION object.
    def object(
        self, source, codec="raw-bytes-v1", media_type="application/octet-stream"
    ):
        from .content import publish_object

        self._ready()
        require(not self.maintenance, "maintenance.no_content_write")
        if self._interrupted and self.processes_stopped is not True:
            raise RecordError(
                "process_quiescence_unknown",
                run_locator=str(self.run),
                head=clone(self.head),
                recorded=False,
            )
        try:
            return publish_object(self.run, source, codec, media_type)
        except RecordError as exc:
            for key, value in {
                "run_locator": str(self.run),
                "last_verified_head": clone(self.head),
                "head": clone(self.head),
                "sequence_interval": self.result["sequence_interval"],
                "recorded": False,
            }.items():
                exc.evidence.setdefault(key, value)
            raise
        except OSError as exc:
            self._failed = True
            error = storage_refusal(self.run, exc, "content", self.head)
            from .content import content_reference

            error.evidence["sequence_interval"] = self.result["sequence_interval"]
            error.evidence["object_reference"] = content_reference(
                source, codec, media_type
            )
            raise error from exc

    # AGENT developer SHALL IMPLEMENT FUNCTION append.
    def append(self, kind, data, extensions=None):
        from .storage import publish_file

        self._ready()
        require(
            not self.maintenance or kind in {"erasure_requested", "erased"},
            "maintenance.entry_kind",
        )
        require(not self.maintenance or not extensions, "maintenance.no_new_extensions")
        entry = {
            "format": FORMAT,
            "record_version": VERSION,
            "identity_profile": PROFILE,
            "run_id": self.run_id,
            "seq": 0 if self.head is None else self.head["sequence"] + 1,
            "previous": None if self.head is None else self.head["entry_digest"],
            "operation_id": self.operation_id,
            "at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            "kind": kind,
            "data": clone(data),
            "extensions": clone({} if extensions is None else extensions),
        }
        try:
            entry["digest"] = entry_digest(entry)
            validate_entry(entry)
            prior_entries = [] if self.view is None else self.view.entries
            if self.runtime:
                history = {}
                if prior_entries:
                    first, last = prior_entries[0], prior_entries[-1]
                    history[first["digest"]] = first
                    needed = {
                        data.get(k)
                        for k in ("intent_digest", "observation_digest", "cause_digest")
                    }
                    needed.discard(None)
                    for previous in reversed(prior_entries):
                        if not needed:
                            break
                        if previous["digest"] in needed:
                            history[previous["digest"]] = previous
                            needed.remove(previous["digest"])
                    history[last["digest"]] = last
                erasure = None
            else:
                history = {e["digest"]: e for e in prior_entries}
                erasure = next(
                    (
                        e
                        for e in reversed(prior_entries)
                        if e["kind"] == "erasure_requested"
                    ),
                    None,
                )
            replay_entry(
                entry,
                None if self.view is None else self.view.position,
                history,
                bool(prior_entries and prior_entries[0]["kind"] == "failed_start"),
                erasure,
            )
            sources, _ = (
                ({}, {}) if self.maintenance else verify_content(self.run, [entry])
            )
            # Flush every referenced object, including transitive and caller-supplied
            # references. A verified name alone does not establish durability.
            for (_, codec, _, media_type), source in sources.items():
                self.object(source, codec, media_type)
        except RecordError as exc:
            for key, value in {
                "run_locator": str(self.run),
                "last_verified_head": clone(self.head),
                "head": clone(self.head),
                "sequence_interval": self.result["sequence_interval"],
                "recorded": False,
            }.items():
                exc.evidence.setdefault(key, value)
            raise
        candidate = head_of(entry)
        opened = []
        try:
            opened.append(open_root_directory(str(self.run)))
            opened.append(open_directory_at(opened[-1], "record"))
            record_fd = opened[-1]
            opened.append(open_directory_at(record_fd, "staging"))
            staging_fd = opened[-1]
            opened.append(open_directory_at(record_fd, "entries"))
            publish_file(
                staging_fd,
                opened[-1],
                f"{entry['seq']:020d}.json",
                canonical_bytes(entry),
            )
        except OSError as exc:
            self._failed = True
            error = storage_refusal(self.run, exc, "entry", self.head, candidate)
            error.evidence["sequence_interval"] = self.result["sequence_interval"]
            raise error from exc
        finally:
            for fd in reversed(opened):
                os.close(fd)
        self.head = candidate
        if self.first_sequence is None:
            self.first_sequence = entry["seq"]
        if self.runtime:
            from .record_use import read_for_use

            if self.view is None:
                self.view = read_for_use(self.run)
            else:
                position = resolved_position(entry) or self.view.position
                entries = self.view.entries
                entries.append(entry)
                ref = position["state_ref"]
                state = self.view.values[
                    (
                        ref["object_id"],
                        ref["codec"],
                        ref["byte_length"],
                        ref["media_type"],
                    )
                ]
                self.view = replace(
                    self.view,
                    head=candidate,
                    entries=entries,
                    position=position,
                    status=position["phase"],
                    state=state,
                )
        else:
            self.view = read_record(
                self.run,
                verify_payloads=not self.maintenance,
                validate_actions=not self.actions_v2_operation,
            )
        return self.result
