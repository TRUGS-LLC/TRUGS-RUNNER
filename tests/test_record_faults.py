# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Publication order, fault boundaries, interrupted allocation and recovery."""

import errno
import os
from pathlib import Path

import pytest
from test_record_append import append_intent, append_observation, seed_writer

from executable_trug import storage
from executable_trug.content import content_reference
from executable_trug.json_codec import clone
from executable_trug.record import OperationWriter, read_record
from executable_trug.record_schema import RecordError


# AGENT developer SHALL IMPLEMENT FUNCTION descriptor_path.
def descriptor_path(fd):
    return Path(os.readlink(f"/proc/self/fd/{fd}"))


# AGENT SHALL VALIDATE RECORD append SUBJECT_TO INTERFACE content_before_reference.
def test_content_is_durable_before_reference(tmp_path, monkeypatch):
    run = tmp_path / "run"
    head = seed_writer(run, tmp_path / "template")
    events = []
    real_sync, real_rename = os.fsync, storage.rename_noreplace

    def sync(fd):
        real_sync(fd)
        events.append(("sync", str(descriptor_path(fd))))

    def rename(old, old_fd, new, new_fd):
        events.append(("rename", str(descriptor_path(new_fd) / new)))
        assert ("sync", str(descriptor_path(old_fd) / old)) in events
        assert ("sync", str(descriptor_path(old_fd))) in events
        if new.endswith(".json"):
            # The request's actual independent inode and object directory must
            # have been flushed before publication of its first reference.
            ref = content_reference(
                b'{"request":1}', "json-utf8-v1", "application/json"
            )
            name = str(run / "content/objects" / (ref["object_id"] + ".blob"))
            assert ("sync", name) in events
            assert ("sync", str(run / "content/objects")) in events
            assert ("sync", str(run / "content/staging")) in events
        real_rename(old, old_fd, new, new_fd)

    monkeypatch.setattr(os, "fsync", sync)
    monkeypatch.setattr(storage, "rename_noreplace", rename)
    with OperationWriter(run, head) as writer:
        events.clear()  # Exclude the reopen flush of pre-existing content.
        append_intent(writer)
        # Reuse is a separate durability boundary, even when a previous
        # publication has already flushed this directory in the same operation.
        published_events = list(events)
        events.clear()
        writer.object(b'{"request":1}', "json-utf8-v1", "application/json")
        ref = content_reference(b'{"request":1}', "json-utf8-v1", "application/json")
        assert (
            "sync",
            str(run / "content/objects" / (ref["object_id"] + ".blob")),
        ) in events
        assert ("sync", str(run / "content/objects")) in events
        assert ("sync", str(run / "content/staging")) in events
        events[:] = published_events
    intent_publish = next(
        i for i, e in enumerate(events) if e[0] == "rename" and e[1].endswith(".json")
    )
    assert ("sync", str(run / "record/staging")) in events[intent_publish + 1 :]
    assert ("sync", str(run / "record/entries")) in events[intent_publish + 1 :]


FAULTS = [
    "staging_open",
    "file_write",
    "file_fsync",
    "staging_fsync_before_publish",
    "rename",
    "staging_fsync_after_publish",
    "destination_fsync",
]


@pytest.mark.parametrize("area", ["content", "record"])
@pytest.mark.parametrize("fault", FAULTS)
# AGENT SHALL VALIDATE RECORD append SUBJECT_TO INTERFACE publication_faults.
def test_append_fault_at_each_write_rename_and_flush(
    tmp_path, monkeypatch, area, fault
):
    run = tmp_path / "run"
    head = seed_writer(run, tmp_path / "template")
    published = fault in {"staging_fsync_after_publish", "destination_fsync"}
    real_open, real_write, real_sync, real_rename = (
        os.open,
        os.write,
        os.fsync,
        storage.rename_noreplace,
    )
    moved, fired = False, False

    def fail():
        nonlocal fired
        fired = True
        raise OSError(errno.ENOSPC, "injected full disk")

    def relevant(path):
        return str(run / area) + "/" in str(path)

    def opening(name, flags, *args, **kwargs):
        parent = kwargs.get("dir_fd")
        if (
            fault == "staging_open"
            and parent is not None
            and str(name).endswith(".stage")
            and relevant(descriptor_path(parent))
        ):
            fail()
        return real_open(name, flags, *args, **kwargs)

    def write(fd, source):
        if (
            fault == "file_write"
            and relevant(descriptor_path(fd))
            and str(descriptor_path(fd)).endswith(".stage")
        ):
            # Leave actual short bytes for the inspection assertion.
            real_write(fd, source[:3])
            fail()
        return real_write(fd, source)

    def sync(fd):
        path = descriptor_path(fd)
        if relevant(path):
            if fault == "file_fsync" and str(path).endswith(".stage"):
                fail()
            if path == run / area / "staging" and fault == (
                "staging_fsync_after_publish"
                if moved
                else "staging_fsync_before_publish"
            ):
                fail()
            if (
                moved
                and fault == "destination_fsync"
                and path == run / area / ("entries" if area == "record" else "objects")
            ):
                fail()
        return real_sync(fd)

    def rename(old, old_fd, new, new_fd):
        nonlocal moved
        if relevant(descriptor_path(new_fd)):
            if fault == "rename":
                fail()
            real_rename(old, old_fd, new, new_fd)
            moved = True
        else:
            real_rename(old, old_fd, new, new_fd)

    with OperationWriter(run, head) as writer:
        with monkeypatch.context() as patch:
            patch.setattr(os, "open", opening)
            patch.setattr(os, "write", write)
            patch.setattr(os, "fsync", sync)
            patch.setattr(storage, "rename_noreplace", rename)
            with pytest.raises(RecordError) as caught:
                append_intent(writer)
        error = caught.value
        assert fired
        assert error.reason == (
            "durability_unknown" if published else "record_write_failed"
        )
        assert error.evidence["stage"] == fault
        assert error.evidence["os_code"] == errno.ENOSPC
        assert error.evidence["run_locator"] == str(run)
        assert error.evidence["last_verified_head"] == head
        assert error.evidence["recorded"] == (
            "durability_unknown" if published else False
        )
        candidate = error.evidence["candidate"]
        if area == "record":
            assert candidate["sequence"] == 1
            assert candidate["entry_digest"]
        else:
            assert candidate is None  # No candidate entry exists yet.
        with pytest.raises(RecordError, match="invalid_record_schema"):
            writer.object(b"retry forbidden")
    view = read_record(run)
    assert len(view.entries) == (2 if area == "record" and published else 1)
    if area == "record" and published:
        assert (
            view.head == candidate
            and view.position["pending_intent"] == candidate["entry_digest"]
        )
    else:
        assert view.head == head
    if not published and fault != "staging_open":
        staging = run / area / "staging"
        assert list(staging.iterdir())
        if area == "record":
            assert view.unpublished_tail


# AGENT SHALL VALIDATE RECORD recovery SUBJECT_TO INTERFACE visible_unacknowledged_entry.
def test_reopen_visible_unacknowledged_entry_without_reinvocation(
    tmp_path, monkeypatch
):
    run = tmp_path / "run"
    head = seed_writer(run, tmp_path / "template")
    effects, original_sync = [], os.fsync
    with OperationWriter(run, head) as writer:
        append_intent(writer)
        effects.append("effect")
        intent_head = clone(writer.head)

        def fail_entries(fd):
            if descriptor_path(fd) == run / "record/entries":
                raise OSError(errno.EIO, "injected flush failure")
            return original_sync(fd)

        with monkeypatch.context() as patch:
            patch.setattr(os, "fsync", fail_entries)
            with pytest.raises(RecordError) as caught:
                append_observation(writer)
        candidate = caught.value.evidence["candidate"]
        assert caught.value.reason == "durability_unknown"
        assert caught.value.evidence["last_verified_head"] == intent_head
        assert candidate["sequence"] == 2
    visible = read_record(run)
    assert visible.head == candidate
    before = {p.name: p.read_bytes() for p in (run / "record/entries").iterdir()}
    flushes = []

    def track(fd):
        flushes.append(descriptor_path(fd))
        original_sync(fd)

    monkeypatch.setattr(os, "fsync", track)
    with OperationWriter(run, visible.head, recovery_candidate=candidate) as recovered:
        assert recovered.result == {
            "head": candidate,
            "sequence_interval": None,
            "recorded": False,
            "candidate_found": True,
        }
        assert recovered.view.position["pending_intent"] is None
        assert (
            recovered.view.position["pending_observation"] == candidate["entry_digest"]
        )
    assert run / "record/entries" in flushes
    assert run / "record/staging" in flushes
    assert run / "record/entries/00000000000000000002.json" in flushes
    assert before == {
        p.name: p.read_bytes() for p in (run / "record/entries").iterdir()
    }
    assert effects == ["effect"]
    missing = clone(candidate)
    missing["entry_digest"] = "not-visible"
    with OperationWriter(run, visible.head, recovery_candidate=missing) as recovered:
        assert recovered.result["candidate_found"] is False


# AGENT SHALL VALIDATE RECORD allocation SUBJECT_TO INTERFACE exclusive_allocation.
def test_incomplete_allocation_is_not_reused(tmp_path, monkeypatch):
    run = tmp_path / "run"
    real_sync = storage.fsync_directory

    def fail_parent(fd):
        if descriptor_path(fd) == tmp_path:
            raise OSError(errno.EIO, "allocation parent flush failed")
        real_sync(fd)

    with monkeypatch.context() as patch:
        patch.setattr(storage, "fsync_directory", fail_parent)
        with (
            pytest.raises(RecordError) as caught,
            OperationWriter(run, None, create=True),
        ):
            pytest.fail("incomplete allocation entered")
    assert run.is_dir()
    assert caught.value.reason == "record_write_failed"
    assert caught.value.evidence["stage"] == "allocation"
    assert caught.value.evidence["os_code"] == errno.EIO
    assert caught.value.evidence["recorded"] is False
    before = list(run.rglob("*"))
    with (
        pytest.raises(RecordError, match="incomplete_record"),
        OperationWriter(run, None, create=True),
    ):
        pytest.fail("allocation reused")
    assert before == list(run.rglob("*"))
    # A fully allocated directory interrupted before genesis is also incomplete.
    another = tmp_path / "another"
    with OperationWriter(another, None, create=True):
        pass
    with (
        pytest.raises(RecordError, match="incomplete_record"),
        OperationWriter(another, None, create=True),
    ):
        pytest.fail("empty allocation reused")
    assert not list((another / "record/entries").iterdir())


# AGENT SHALL VALIDATE RECORD append SUBJECT_TO INTERFACE tail_preservation.
def test_unpublished_tail_ignored_but_corrupt_numbered_tail_blocks(tmp_path):
    run = tmp_path / "run"
    head = seed_writer(run, tmp_path / "template")
    residue = run / "record/staging/interrupted.stage"
    residue.write_bytes(b'{"partial":')
    with OperationWriter(run, head) as writer:
        assert writer.view.unpublished_tail == (residue.name,)
        append_intent(writer)
    prefix = read_record(run).head
    numbered = run / "record/entries/00000000000000000002.json"
    numbered.write_bytes(b'{"partial":')
    effects = []
    with pytest.raises(RecordError) as caught, OperationWriter(run, prefix):
        effects.append("invoked")
    assert caught.value.reason == "record_corrupt"
    assert caught.value.evidence["sequence"] == 2
    assert caught.value.evidence["corruption_reason"] == "invalid_json"
    assert caught.value.evidence["last_verified_head"] == prefix
    assert caught.value.evidence["run_locator"] == str(run)
    assert effects == []
    assert residue.read_bytes() == numbered.read_bytes() == b'{"partial":'


# AGENT SHALL VALIDATE RECORD append SUBJECT_TO INTERFACE occupied_entry_slot.
def test_occupied_slot_is_never_overwritten(tmp_path):
    run = tmp_path / "run"
    head = seed_writer(run, tmp_path / "template")
    slot = run / "record/entries/00000000000000000001.json"
    with OperationWriter(run, head) as writer:
        # Simulate a non-cooperating writer after the locked read.
        slot.write_bytes(b"occupied winner")
        with pytest.raises(RecordError) as caught:
            append_intent(writer)
        assert caught.value.reason == "record_write_failed"
        assert caught.value.evidence["stage"] == "rename"
        assert caught.value.evidence["os_code"] == errno.EEXIST
        assert caught.value.evidence["recorded"] is False
        assert caught.value.evidence["candidate"]["sequence"] == 1
    assert slot.read_bytes() == b"occupied winner"
    assert list((run / "record/staging").iterdir())


# AGENT SHALL VALIDATE RECORD append SUBJECT_TO INTERFACE unsupported_publication.
def test_unsupported_primitive_refuses_before_intent_or_effect(tmp_path, monkeypatch):
    run = tmp_path / "run"
    head = seed_writer(run, tmp_path / "template")
    effects = []
    with OperationWriter(run, head) as writer:
        monkeypatch.setattr(storage._RENAMER, "callable", None)
        with pytest.raises(RecordError) as caught:
            append_intent(writer)
            effects.append("invoked")
        assert caught.value.reason == "unsupported_record_storage"
        assert caught.value.evidence["stage"] == "rename"
        assert caught.value.evidence["recorded"] is False
        assert caught.value.evidence["object_reference"]["object_id"]
    assert effects == []
    assert read_record(run).head == head


# AGENT SHALL VALIDATE RECORD append SUBJECT_TO INTERFACE interrupted_process_quiescence.
def test_pending_intent_does_not_prove_process_quiescence(tmp_path):
    run = tmp_path / "run"
    head = seed_writer(run, tmp_path / "template")
    with OperationWriter(run, head) as writer:
        append_intent(writer)
        pending = clone(writer.head)
    with OperationWriter(run, pending) as writer:
        with pytest.raises(RecordError) as caught:
            writer.object(b"do not reuse")
        assert caught.value.reason == "process_quiescence_unknown"
        assert caught.value.evidence == {
            "run_locator": str(run),
            "head": pending,
            "recorded": False,
        }
    assert read_record(run).head == pending
    with OperationWriter(run, pending, processes_stopped=True) as writer:
        writer.object(b"confirmed quiescent")
        append_observation(writer)
    assert read_record(run).position["pending_intent"] is None


# AGENT SHALL VALIDATE RECORD append SUBJECT_TO INTERFACE short_write_completion.
def test_short_writes_are_completed_and_zero_progress_refused(tmp_path, monkeypatch):
    run = tmp_path / "run"
    head = seed_writer(run, tmp_path / "template")
    real_write = os.write
    with OperationWriter(run, head) as writer, monkeypatch.context() as patch:
        patch.setattr(os, "write", lambda fd, source: real_write(fd, source[:7]))
        append_intent(writer)
    assert read_record(run).head["sequence"] == 1
    with OperationWriter(run, read_record(run).head, processes_stopped=True) as writer:
        monkeypatch.setattr(os, "write", lambda fd, source: 0)
        with pytest.raises(RecordError) as caught:
            writer.object(b"never written")
        assert caught.value.reason == "record_write_failed"
        assert caught.value.evidence["os_code"] == errno.EIO
        assert caught.value.evidence["stage"] == "file_write"


# AGENT SHALL VALIDATE RECORD append SUBJECT_TO INTERFACE transitive_content_verification.
def test_reused_and_transitive_objects_are_verified_before_entry(tmp_path):
    run = tmp_path / "run"
    head = seed_writer(run, tmp_path / "template")
    with OperationWriter(run, head) as writer:
        source = b"immutable"
        ref = writer.object(source)
        assert writer.object(source) == ref
        blob = run / "content/objects" / (ref["object_id"] + ".blob")
        blob.write_bytes(b"tampered")
        with pytest.raises(RecordError, match="covering_digest_mismatch"):
            writer.object(source)
        before = list((run / "record/entries").iterdir())
        from executable_trug.content import json_bytes

        outer = writer.object(
            json_bytes({"diagnostics_ref": ref}), "json-utf8-v1", "application/json"
        )
        data = {
            "reason_code": "stop",
            "node": "node",
            "detail_ref": outer,
            "intent_digest": None,
            "position": clone(writer.view.position),
        }
        data["position"].update(phase="halted", halt_reason="stop", halt_node="node")
        with pytest.raises(RecordError, match="covering_digest_mismatch"):
            writer.append("halt", data)
        assert list((run / "record/entries").iterdir()) == before


# AGENT SHALL VALIDATE RECORD recovery SUBJECT_TO INTERFACE failed_recovery_flush.
def test_reopen_flush_failure_does_not_adopt_visible_head(tmp_path, monkeypatch):
    run = tmp_path / "run"
    head = seed_writer(run, tmp_path / "template")
    real_sync = os.fsync

    def fail(fd):
        if descriptor_path(fd) == run / "record/entries":
            raise OSError(errno.EIO, "recovery flush failure")
        real_sync(fd)

    monkeypatch.setattr(os, "fsync", fail)
    effects = []
    with (
        pytest.raises(RecordError) as caught,
        OperationWriter(run, head, recovery_candidate=head),
    ):
        effects.append("invoked")
    assert caught.value.reason == "durability_unknown"
    assert caught.value.evidence["stage"] == "reopen_flush"
    assert caught.value.evidence["candidate"] == head
    assert caught.value.evidence["os_code"] == errno.EIO
    assert caught.value.evidence["recorded"] == "durability_unknown"
    assert effects == []
