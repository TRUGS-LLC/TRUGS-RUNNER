# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Whole-store erasure, interruption, process lifetime and custody boundaries."""

import errno
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

import pytest
from record_builder import RecordBuilder

from executable_trug import cli, maintenance, runner
from executable_trug.json_codec import clone, dumps
from executable_trug.record import OperationWriter, read_record
from executable_trug.record_schema import RecordError


# AGENT developer SHALL IMPLEMENT FUNCTION erase_confirmed.
def erase_confirmed(run, head, **kwargs):
    return maintenance.erase(run, head, external_writers_stopped=True, **kwargs)


# AGENT developer SHALL IMPLEMENT FUNCTION store_bytes.
def store_bytes(path):
    return {
        str(p.relative_to(path)): p.read_bytes() for p in path.rglob("*") if p.is_file()
    }


# AGENT SHALL VALIDATE RECORD test_erasure_terminal_unfinished_and_failed_start_positions.
@pytest.mark.parametrize("phase", ["terminal", "running", "halted", "failed_start"])
def test_erasure_terminal_unfinished_and_failed_start_positions(tmp_path, phase):
    builder = RecordBuilder(tmp_path / "run")
    builder.start(failed=phase == "failed_start")
    if phase == "terminal":
        builder.transition(terminal=True)
        builder.terminal()
    if phase == "halted":
        builder.halt()
    before = read_record(builder.run)
    records = store_bytes(builder.run / "record")
    result = erase_confirmed(builder.run, before.head)
    view = read_record(builder.run, before.head)
    assert result["head"] == view.head
    assert result["sequence_interval"] == [
        before.head["sequence"] + 1,
        before.head["sequence"] + 2,
    ]
    assert view.content_status == "content_erased"
    assert not store_bytes(builder.run / "content")
    for path, source in records.items():
        assert (builder.run / "record" / path).read_bytes() == source
    expected = clone(before.position)
    if expected is not None and phase != "terminal":
        expected.update(
            phase="halted", halt_reason="content_erasure", halt_node=expected["cursor"]
        )
    assert view.position == expected
    assert view.status == (
        "failed_start" if phase == "failed_start" else expected["phase"]
    )
    request, complete = view.entries[-2:]
    assert [request["kind"], complete["kind"]] == ["erasure_requested", "erased"]
    assert request["data"]["through_seq"] == before.head["sequence"]
    assert request["data"]["through_digest"] == before.head["entry_digest"]
    assert request["data"]["scope"] == {
        "run_id": before.head["run_id"],
        "content": "entire-run-store",
    }
    assert complete["data"]["request_digest"] == request["digest"]
    assert complete["data"]["position"] == request["data"]["position"] == expected
    assert complete["data"]["deletion_status"] == "completed"
    assert (
        complete["data"]["erasure_id"]
        == request["data"]["erasure_id"]
        == result["erasure_id"]
    )
    with pytest.raises(RecordError), OperationWriter(builder.run, view.head):
        pytest.fail("erased run became writable")
    with pytest.raises(RecordError) as stale:
        erase_confirmed(builder.run, before.head)
    assert stale.value.reason == "stale_head"
    assert stale.value.evidence["expected"] == before.head
    assert stale.value.evidence["observed"] == view.head
    again = erase_confirmed(builder.run, view.head)
    assert again["head"] == view.head and again["recorded"] is False
    assert read_record(builder.run).head == view.head


# AGENT SHALL VALIDATE RECORD test_erasure_crash_retry_same_request.
@pytest.mark.parametrize("failed", [False, True])
@pytest.mark.parametrize(
    "fault", ["before_delete", "during_delete", "after_delete", "flush"]
)
def test_erasure_crash_retry_same_request(tmp_path, monkeypatch, failed, fault):
    builder = RecordBuilder(tmp_path / "run")
    builder.start(failed=failed)
    evidence = builder.run / "content/evidence"
    (evidence / "nested").mkdir()
    (evidence / "nested/orphan").write_bytes(b"orphan")
    (builder.run / "content/staging/orphan").write_bytes(b"staged")
    original_delete = maintenance.delete_content
    original_unlink, original_sync = os.unlink, os.fsync
    hits = []

    def delete(run):
        assert read_record(run).content_status == "erasure_pending"
        if fault == "before_delete":
            hits.append(fault)
            raise OSError(errno.EIO, fault)
        original_delete(run)
        if fault == "after_delete":
            hits.append(fault)
            raise OSError(errno.EIO, fault)

    def unlink(name, **kwargs):
        original_unlink(name, **kwargs)
        if fault == "during_delete":
            hits.append(fault)
            raise OSError(errno.EIO, fault)

    def sync(fd):
        if fault == "flush" and os.readlink(f"/proc/self/fd/{fd}") == str(
            evidence / "nested"
        ):
            hits.append(fault)
            raise OSError(errno.EIO, fault)
        return original_sync(fd)

    with monkeypatch.context() as patch:
        patch.setattr(maintenance, "delete_content", delete)
        patch.setattr(os, "unlink", unlink)
        patch.setattr(os, "fsync", sync)
        with pytest.raises(RecordError) as caught:
            erase_confirmed(builder.run, builder.head)
    assert hits
    pending = read_record(builder.run)
    assert pending.content_status == "erasure_pending"
    assert caught.value.evidence["head"] == pending.head
    assert caught.value.evidence["content_status"] == "erasure_pending"
    assert caught.value.evidence["stage"] == "content_deletion"
    assert caught.value.evidence["os_code"] == errno.EIO
    request = pending.entries[-1]
    assert caught.value.evidence["erasure_id"] == request["data"]["erasure_id"]
    assert caught.value.evidence["request_digest"] == request["digest"]
    assert caught.value.evidence["request_recorded"] is True
    if failed:
        assert pending.position is None and pending.status == "failed_start"
    else:
        assert pending.position["halt_reason"] == "content_erasure"
    with pytest.raises(RecordError) as unknown:
        maintenance.erase(builder.run, pending.head)
    assert unknown.value.reason == "external_writer_quiescence_unknown"
    assert read_record(builder.run).head == pending.head
    result = erase_confirmed(builder.run, pending.head)
    view = read_record(builder.run)
    assert view.content_status == "content_erased"
    assert not store_bytes(builder.run / "content")
    assert result["sequence_interval"] == [pending.head["sequence"] + 1] * 2
    assert view.entries[-1]["data"]["request_digest"] == request["digest"]
    assert result["erasure_id"] == request["data"]["erasure_id"]
    assert sum(e["kind"] == "erasure_requested" for e in view.entries) == 1


# AGENT SHALL VALIDATE RECORD test_failed_start_erasure_needs_no_managed_step_confirmation.
def test_failed_start_erasure_needs_no_managed_step_confirmation(tmp_path):
    parent = RecordBuilder(tmp_path / "parent")
    parent.start()
    builder = RecordBuilder(tmp_path / "attempt")
    builder.start(failed=True)
    genesis = builder.entries[0]
    genesis["data"]["parent"] = {
        "run_id": parent.run_id,
        "head_digest": parent.head["entry_digest"],
        "declaration_id": "child",
    }
    # Builder writes a new canonical genesis containing nested/extension content.
    from executable_trug.record_schema import entry_digest

    # R §7 and Recorder §2 define the transitive and extension positions.
    inner = builder.object(b"\xffprivate", raw=True)
    nested = builder.object(
        [{"path": "diagnostic", "object_ref": inner, "executable": False}]
    )
    nested["codec"] = "evidence-manifest-v1"
    genesis["extensions"] = {
        "org.trugs.secure-runner": {
            "version": 1,
            "metadata": {},
            "content_refs": {"diagnostic": nested},
            "head_evidence": [],
        }
    }
    genesis["digest"] = entry_digest(genesis)
    builder.write(genesis)
    builder.terminal()
    terminal = builder.entries[-1]
    terminal["data"]["detail_ref"] = builder.object({"diagnostics_ref": nested})
    terminal["digest"] = entry_digest(terminal)
    builder.write(terminal)
    before_parent = store_bytes(parent.run)
    before = read_record(builder.run)
    with pytest.raises(RecordError) as caught:
        maintenance.erase(builder.run, before.head)
    assert caught.value.reason == "external_writer_quiescence_unknown"
    assert read_record(builder.run).head == before.head
    result = erase_confirmed(builder.run, before.head)
    view = read_record(builder.run)
    assert result["content_status"] == "content_erased"
    assert view.status == "failed_start" and view.position is None
    assert all(e["data"]["position"] is None for e in view.entries[-2:])
    assert not store_bytes(builder.run / "content")
    assert store_bytes(parent.run) == before_parent


# AGENT SHALL VALIDATE RECORD test_erasure_unlinks_links_without_touching_external_target.
def test_erasure_unlinks_links_without_touching_external_target(tmp_path):
    builder = RecordBuilder(tmp_path / "run")
    builder.start()
    external = tmp_path / "external"
    external.mkdir()
    target = external / "private"
    target.write_bytes(b"keep")
    evidence = builder.run / "content/evidence"
    (evidence / "link").symlink_to(external, target_is_directory=True)
    os.link(target, evidence / "hardlink")
    os.mkfifo(evidence / "fifo")
    (evidence / "nested").mkdir()
    (evidence / "nested/link").symlink_to(target)
    (builder.run / "content/staging").rmdir()
    (builder.run / "content/staging").symlink_to(external, target_is_directory=True)
    erase_confirmed(builder.run, builder.head)
    assert target.read_bytes() == b"keep"
    assert sorted(p.name for p in external.iterdir()) == ["private"]
    assert target.stat().st_nlink == 1
    assert list((builder.run / "content").iterdir()) == []
    assert read_record(builder.run).content_status == "content_erased"


# AGENT SHALL VALIDATE RECORD test_erasure_publication_failure_evidence.
@pytest.mark.parametrize("kind", ["erasure_requested", "erased"])
@pytest.mark.parametrize("fault", ["file_fsync", "directory_fsync"])
def test_erasure_publication_failure_evidence(tmp_path, monkeypatch, kind, fault):
    builder = RecordBuilder(tmp_path / "run")
    builder.start()
    before = store_bytes(builder.run / "content")
    original_sync = os.fsync
    original_append = OperationWriter.append
    active = []
    hits = []

    def append(writer, entry_kind, data, *args):
        active[:] = [entry_kind]
        return original_append(writer, entry_kind, data, *args)

    def sync(fd):
        target = os.readlink(f"/proc/self/fd/{fd}")
        selected = (
            str(builder.run / "record/staging") + "/" in target
            if fault == "file_fsync"
            else target == str(builder.run / "record/entries")
        )
        if active == [kind] and selected:
            hits.append(target)
            raise OSError(errno.ENOSPC, "full")
        return original_sync(fd)

    with monkeypatch.context() as patch:
        patch.setattr(OperationWriter, "append", append)
        patch.setattr(os, "fsync", sync)
        with pytest.raises(RecordError) as caught:
            erase_confirmed(builder.run, builder.head)
    assert hits
    error = caught.value
    assert error.reason == (
        "record_write_failed" if fault == "file_fsync" else "durability_unknown"
    )
    assert error.evidence["os_code"] == errno.ENOSPC
    assert error.evidence["candidate"]["sequence"] == (
        1 if kind == "erasure_requested" else 2
    )
    assert error.evidence["erasure_id"]
    assert error.evidence["recorded"] == (
        False if fault == "file_fsync" else "durability_unknown"
    )
    if kind == "erasure_requested":
        assert store_bytes(builder.run / "content") == before
    else:
        assert not store_bytes(builder.run / "content")
        assert error.evidence["request_recorded"] is True
        assert (
            error.evidence["request_digest"]
            == read_record(builder.run).entries[1]["digest"]
        )
    actual = read_record(builder.run)
    result = erase_confirmed(builder.run, actual.head)
    assert result["content_status"] == "content_erased"
    assert read_record(builder.run).content_status == "content_erased"


# AGENT SHALL VALIDATE RECORD test_erasure_directory_identity_rechecked_before_unlink.
def test_erasure_directory_identity_rechecked_before_unlink(tmp_path, monkeypatch):
    builder = RecordBuilder(tmp_path / "run")
    builder.start()
    evidence = builder.run / "content/evidence"
    (evidence / "private").write_bytes(b"private")
    external = tmp_path / "external"
    external.mkdir()
    (external / "private").write_bytes(b"keep")
    original_list = os.listdir
    swapped = []

    def listing(fd):
        result = original_list(fd)
        if (
            isinstance(fd, int)
            and os.readlink(f"/proc/self/fd/{fd}") == str(evidence)
            and not swapped
        ):
            evidence.rename(evidence.with_name("moved"))
            evidence.symlink_to(external, target_is_directory=True)
            swapped.append(True)
        return result

    with monkeypatch.context() as patch:
        patch.setattr(os, "listdir", listing)
        with pytest.raises(RecordError) as caught:
            erase_confirmed(builder.run, builder.head)
    assert swapped
    assert caught.value.evidence["content_status"] == "erasure_pending"
    assert caught.value.evidence["recorded"] is False
    assert caught.value.evidence["stage"] == "content_deletion"
    assert caught.value.evidence["head"] == read_record(builder.run).head
    assert (external / "private").read_bytes() == b"keep"
    # Even the detached old descriptor is not used to unlink after the swap.
    assert (evidence.with_name("moved") / "private").read_bytes() == b"private"
    pending = read_record(builder.run)
    erase_confirmed(builder.run, pending.head)
    assert read_record(builder.run).content_status == "content_erased"
    assert (external / "private").read_bytes() == b"keep"


# AGENT SHALL VALIDATE RECORD test_maintenance_writer_cannot_publish_or_reopen_execution.
def test_maintenance_writer_cannot_publish_or_reopen_execution(tmp_path):
    builder = RecordBuilder(tmp_path / "run")
    builder.start()
    before = store_bytes(builder.run)
    with OperationWriter(builder.run, builder.head, maintenance=True) as writer:
        for field, call in (
            ("maintenance.no_content_write", lambda: writer.object(b"new payload")),
            ("maintenance.entry_kind", lambda: writer.append("transition", {})),
            (
                "maintenance.no_new_extensions",
                lambda: writer.append(
                    "erasure_requested", {}, {"org.example": {"version": 1}}
                ),
            ),
        ):
            with pytest.raises(RecordError) as caught:
                call()
            assert caught.value.reason == "invalid_record_schema"
            assert caught.value.evidence["field"] == field
    assert store_bytes(builder.run) == before


# AGENT SHALL VALIDATE RECORD test_v2_erasure_inspection_never_reopens_execution.
@pytest.mark.parametrize("complete", [False, True])
def test_v2_erasure_inspection_never_reopens_execution(tmp_path, complete):
    from test_actions_record import v2_record

    from executable_trug.actions_record import NAMESPACE

    builder, published = v2_record(tmp_path, "person", "observation")
    original = read_record(builder.run)
    member = clone(original.entries[-1]["extensions"][NAMESPACE])
    builder.erase(complete=complete)
    # Removed snapshot proves inspection cannot require re-admission or operands.
    import shutil

    for directory, _, _ in os.walk(published.path):
        Path(directory).chmod(0o700)
    shutil.rmtree(published.path)
    view = read_record(builder.run, original.head)
    assert view.content_status == ("content_erased" if complete else "erasure_pending")
    assert view.chain_integrity and view.head == builder.head
    assert view.entries[-(3 if complete else 2)]["extensions"][NAMESPACE] == member
    assert view.input is None and view.state is None and not view.values
    assert not view.sources
    with pytest.raises(RecordError) as caught, OperationWriter(builder.run, view.head):
        pytest.fail("erased v2 evidence reopened execution")
    assert caught.value.reason == view.content_status
    from executable_trug.record import read_runnable

    with pytest.raises(RecordError) as caught:
        read_runnable(builder.run, view.head)
    assert caught.value.reason == view.content_status
    assert read_record(builder.run, verify_payloads=False).head == view.head


# AGENT developer SHALL IMPLEMENT FUNCTION v2_erasure_run.
def _v2_erasure_run(tmp_path, body=None):
    from test_continue_v2 import continue_fixture

    if body is not None:
        body = body.replace("request = json.load(sys.stdin)\n", "")
        body = body.replace(
            "request['evidence_dir']",
            "request['evidence_workspace_ref']['evidence_dir']",
        )
        body = body.replace(
            "print(json.dumps({'outcome': 'character_received', 'state': {'index': 1}}))",
            "",
        )
    run, head, _ = continue_fixture(tmp_path, response=body)
    return run, head


# AGENT SHALL VALIDATE RECORD test_erasure_leaves_snapshot_and_separate_run_unchanged.
def test_erasure_leaves_snapshot_and_separate_run_unchanged(tmp_path):
    run, head = _v2_erasure_run(tmp_path)
    other = RecordBuilder(run.parent / "roles/subrun")
    other.start(value={"separate": "private"})
    before_other = store_bytes(other.run)
    binding = read_record(run).entries[0]["data"]["program"]
    tree = Path(binding["snapshot_store"]) / binding["snapshot_id"]
    before_snapshot = store_bytes(tree)
    snapshot_modes = {str(p): p.stat().st_mode for p in tree.rglob("*")}
    result = erase_confirmed(run, head)
    assert result["content_status"] == "content_erased"
    assert not store_bytes(run / "content")
    assert store_bytes(other.run) == before_other
    assert store_bytes(tree) == before_snapshot
    assert {str(p): p.stat().st_mode for p in tree.rglob("*")} == snapshot_modes
    assert read_record(run).entries[0]["data"]["program"] == binding


# AGENT SHALL VALIDATE RECORD test_observed_invocation_requires_descendant_confirmation.
@pytest.mark.parametrize("pending", [False, True])
@pytest.mark.parametrize("api", ["maintenance", "cli"])
def test_observed_invocation_requires_descendant_confirmation(
    tmp_path, monkeypatch, pending, api
):
    body = """import json, pathlib, subprocess, sys
request = json.load(sys.stdin)
child = subprocess.Popen(
    [sys.executable, '-B', '-c', 'import time; time.sleep(120)'],
    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
)
pathlib.Path(request['evidence_dir'], 'descendant').write_text(str(child.pid))
print(json.dumps({'outcome': 'character_received', 'state': {'index': 1}}))
"""
    run, head = _v2_erasure_run(tmp_path, body)
    child_fd = None
    try:
        from test_gate_replay import leave_observed

        result = {"head": leave_observed(run, head, monkeypatch)}
        pid = int((run / "content/evidence/descendant").read_text())
        # Hold the identity of the descendant this test started through its
        # capability; cleanup must never signal a reused PID or another process.
        child_fd = os.pidfd_open(pid)
        status = Path(f"/proc/{pid}/status")
        assert "State:\tS" in status.read_text()
        observed = read_record(run)
        assert observed.head == result["head"]
        assert observed.entries[-1]["kind"] == "observation"
        assert observed.position["pending_intent"] is None
        if pending:
            # Seed a historical pending request without deleting any content.
            # Retrying it must check lifetime independently of record completion.
            with OperationWriter(run, observed.head, maintenance=True) as writer:
                position = clone(observed.position)
                position.update(
                    phase="halted",
                    halt_reason="content_erasure",
                    halt_node=position["cursor"],
                )
                writer.append(
                    "erasure_requested",
                    {
                        "erasure_id": str(uuid4()),
                        "scope": {
                            "run_id": writer.head["run_id"],
                            "content": "entire-run-store",
                        },
                        "through_seq": writer.head["sequence"],
                        "through_digest": writer.head["entry_digest"],
                        "position": position,
                    },
                )
        before = read_record(run)
        original = store_bytes(run)
        inspection = cli.inspect(run)
        assert inspection["head"] == before.head
        assert inspection["content_status"] == (
            "erasure_pending" if pending else "available"
        )
        assert store_bytes(run) == original
        for confirmation in (False, None, 1):
            with pytest.raises(RecordError) as caught:
                if api == "cli":
                    cli.erase_content(
                        run,
                        before.head,
                        processes_stopped=confirmation,
                        external_writers_stopped=True,
                    )
                else:
                    erase_confirmed(run, before.head, processes_stopped=confirmation)
            assert caught.value.reason == "process_quiescence_unknown"
            assert caught.value.evidence["head"] == before.head
            assert caught.value.evidence["recorded"] is False
            assert read_record(run).head == before.head
            assert store_bytes(run) == original
            assert "State:\tS" in status.read_text()
        signal.pidfd_send_signal(child_fd, signal.SIGKILL)
        deadline = time.monotonic() + 10
        while status.exists() and "State:\tZ" not in status.read_text():
            assert time.monotonic() < deadline, "test descendant did not stop"
            time.sleep(0.02)
        if api == "cli":
            erased = cli.erase_content(
                run, before.head, processes_stopped=True, external_writers_stopped=True
            )
        else:
            erased = erase_confirmed(run, before.head, processes_stopped=True)
        assert erased["content_status"] == "content_erased"
        assert not store_bytes(run / "content")
        entries = read_record(run).entries
        requests = [e for e in entries if e["kind"] == "erasure_requested"]
        assert len(requests) == 1
        if pending:
            assert requests[0] == before.entries[-1]
        assert entries[-1]["data"]["request_digest"] == requests[0]["digest"]
    finally:
        if child_fd is None:
            marker = run / "content/evidence/descendant"
            if marker.exists():
                try:
                    child_fd = os.pidfd_open(int(marker.read_text()))
                except ProcessLookupError:
                    pass
        if child_fd is not None:
            try:
                signal.pidfd_send_signal(child_fd, signal.SIGKILL)
            except ProcessLookupError:
                pass
            finally:
                os.close(child_fd)


# AGENT SHALL VALIDATE RECORD test_quiescence_required_after_interrupted_process_with_descendants.
def test_quiescence_required_after_interrupted_process_with_descendants(tmp_path):
    body = """import json, pathlib, subprocess, sys, time, os
request = json.load(sys.stdin)
child = subprocess.Popen([sys.executable, '-B', '-c', 'import time; time.sleep(120)'])
pathlib.Path(request['evidence_dir'], 'pids').write_text(str(os.getpid()) + ' ' + str(child.pid))
time.sleep(120)
"""
    run, head = _v2_erasure_run(tmp_path, body)
    script = "from executable_trug.runner import continue_run; from executable_trug.json_codec import loads; import sys; continue_run(sys.argv[1], loads(sys.argv[2]))"
    process = subprocess.Popen(
        [sys.executable, "-B", "-c", script, str(run), dumps(head)],
        env={
            **os.environ,
            "PYTHONPATH": str(Path(runner.__file__).resolve().parents[1]),
        },
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    pids = []
    try:
        marker = run / "content/evidence/pids"
        deadline = time.monotonic() + 15
        while (
            not marker.exists()
            and process.poll() is None
            and time.monotonic() < deadline
        ):
            time.sleep(0.02)
        assert marker.exists()
        pids = [int(p) for p in marker.read_text().split()]
        process.kill()
        process.communicate(timeout=10)
        for pid in pids:
            os.kill(pid, 0)
        before = read_record(run)
        content = store_bytes(run / "content")
        with pytest.raises(RecordError) as caught:
            erase_confirmed(run, before.head)
        assert caught.value.reason == "process_quiescence_unknown"
        assert caught.value.evidence["head"] == before.head
        assert caught.value.evidence["recorded"] is False
        assert read_record(run).head == before.head
        assert store_bytes(run / "content") == content
        # A record halt also does not prove that these live processes stopped.
        with OperationWriter(run, before.head, processes_stopped=True) as writer:
            position = clone(before.position)
            position.update(
                phase="halted",
                halt_reason="invocation_unresolved",
                halt_node=position["cursor"],
            )
            writer.append(
                "halt",
                {
                    "node": position["cursor"],
                    "reason_code": "invocation_unresolved",
                    "detail_ref": None,
                    "intent_digest": position["pending_intent"],
                    "position": position,
                },
            )
            halted = writer.head
        with pytest.raises(RecordError, match="process_quiescence_unknown"):
            erase_confirmed(run, halted)
        os.killpg(pids[0], signal.SIGKILL)
        # A deletion interruption cannot erase the earlier process uncertainty.
        original_delete = maintenance.delete_content

        def fail_delete(path):
            raise OSError(errno.EIO, "interrupted deletion")

        maintenance.delete_content = fail_delete
        try:
            with pytest.raises(RecordError):
                erase_confirmed(run, halted, processes_stopped=True)
        finally:
            maintenance.delete_content = original_delete
        pending = read_record(run)
        content = store_bytes(run / "content")
        with pytest.raises(RecordError, match="process_quiescence_unknown"):
            erase_confirmed(run, pending.head)
        assert read_record(run).head == pending.head
        assert store_bytes(run / "content") == content
        result = erase_confirmed(run, pending.head, processes_stopped=True)
        assert result["content_status"] == "content_erased"
        assert not store_bytes(run / "content")
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate(timeout=10)
        if pids:
            try:
                os.killpg(pids[0], signal.SIGKILL)
            except ProcessLookupError:
                pass
