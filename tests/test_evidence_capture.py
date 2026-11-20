# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Immutable evidence versions and fail-closed workspace capture."""

import os

import pytest

from executable_trug import content
from executable_trug.content import (
    capture_evidence,
    decode_content,
    evidence_workspace,
    read_object,
)
from executable_trug.record import OperationWriter
from executable_trug.record_schema import RecordError


# AGENT developer SHALL IMPLEMENT FUNCTION test_evidence_versions_preserve_reused_filename.
def test_evidence_versions_preserve_reused_filename(tmp_path):
    run = tmp_path / "run"
    with OperationWriter(run, None, create=True) as writer:
        workspace = evidence_workspace(run)
        assert workspace == {
            "evidence_dir": str(run / "content/evidence"),
            "tickets_dir": str(run / "content/evidence/tickets"),
        }
        ticket = run / "content/evidence/tickets/z"
        ticket.write_bytes(b"ticket")
        path = run / "content/evidence/a"
        path.write_bytes(b"first\x00\xff")
        path.chmod(0o700)
        first_ref = capture_evidence(writer)
        first = decode_content(read_object(run, first_ref), first_ref["codec"])
        path.write_bytes(b"second")
        second_ref = capture_evidence(writer)
        second = decode_content(read_object(run, second_ref), second_ref["codec"])
        assert first_ref != second_ref
        assert [item["path"] for item in first] == ["a", "tickets/z"]
        assert first[0]["executable"] is True
        assert read_object(run, first[0]["object_ref"]) == b"first\x00\xff"
        assert read_object(run, second[0]["object_ref"]) == b"second"
        assert read_object(run, first[1]["object_ref"]) == b"ticket"
        assert not list((run / "record/entries").iterdir())


# AGENT developer SHALL IMPLEMENT FUNCTION test_evidence_mutation_link_and_special_file_refused.
@pytest.mark.parametrize(
    "fault", ["bytes", "add", "mode", "symlink", "directory_link", "hardlink", "fifo"]
)
def test_evidence_mutation_link_and_special_file_refused(tmp_path, monkeypatch, fault):
    run = tmp_path / "run"
    with OperationWriter(run, None, create=True) as writer:
        evidence_workspace(run)
        root = run / "content/evidence"
        path = root / "a"
        path.write_bytes(b"before")
        if fault == "symlink":
            (root / "bad").symlink_to(path)
        elif fault == "directory_link":
            (root / "bad").symlink_to(root / "tickets", target_is_directory=True)
        elif fault == "hardlink":
            os.link(path, root / "bad")
        elif fault == "fifo":
            os.mkfifo(root / "bad")
        else:
            original = content._evidence_scan
            calls = [0]

            def mutate(fd, prefix=""):
                result = original(fd, prefix)
                if prefix == "":
                    calls[0] += 1
                    if calls[0] == 1:
                        if fault == "bytes":
                            path.write_bytes(b"after!")  # same byte count
                        elif fault == "add":
                            (root / "new").write_bytes(b"new")
                        else:
                            path.chmod(0o700)
                return result

            monkeypatch.setattr(content, "_evidence_scan", mutate)
        with pytest.raises(RecordError) as caught:
            capture_evidence(writer)
        assert caught.value.reason == "evidence_capture_failed"
        assert caught.value.evidence["run_locator"] == str(run)
        assert caught.value.evidence["detail"]
        assert not list((run / "content/objects").iterdir())


# AGENT developer SHALL IMPLEMENT FUNCTION test_evidence_root_replacement_refused.
@pytest.mark.parametrize("replacement", ["directory", "symlink"])
@pytest.mark.parametrize(
    "boundary", ["first_scan", "second_scan", "publication", "manifest_publication"]
)
def test_evidence_root_replacement_refused(
    tmp_path, monkeypatch, replacement, boundary
):
    run = tmp_path / "run"
    with OperationWriter(run, None, create=True) as writer:
        evidence_workspace(run)
        root = run / "content/evidence"
        (root / "a").write_bytes(b"old")
        old = run / "content/old-evidence"

        def replace():
            root.rename(old)
            if replacement == "symlink":
                root.symlink_to(old, target_is_directory=True)
            else:
                root.mkdir()
                (root / "a").write_bytes(b"new")

        original_scan = content._evidence_scan
        scans = [0]

        def scan(fd, prefix=""):
            result = original_scan(fd, prefix)
            if not prefix:
                scans[0] += 1
                if boundary == ("first_scan" if scans[0] == 1 else "second_scan"):
                    replace()
            return result

        original_object = writer.object
        objects = [0]

        def publish(*args, **kwargs):
            result = original_object(*args, **kwargs)
            objects[0] += 1
            if (boundary == "publication" and objects[0] == 1) or (
                boundary == "manifest_publication" and objects[0] == 2
            ):
                replace()
            return result

        monkeypatch.setattr(content, "_evidence_scan", scan)
        monkeypatch.setattr(writer, "object", publish)
        with pytest.raises(RecordError) as caught:
            capture_evidence(writer)
        assert caught.value.reason == "evidence_capture_failed"
        assert caught.value.evidence["run_locator"] == str(run)
        assert caught.value.evidence["detail"]
        assert not list((run / "record/entries").iterdir())


# AGENT developer SHALL IMPLEMENT FUNCTION test_non_utf8_evidence_name_refused.
def test_non_utf8_evidence_name_refused(tmp_path):
    run = tmp_path / "run"
    with OperationWriter(run, None, create=True) as writer:
        evidence_workspace(run)
        with open(os.fsencode(run / "content/evidence") + b"/proof-\xff", "wb") as file:
            file.write(b"proof")
        with pytest.raises(RecordError) as caught:
            capture_evidence(writer)
        assert caught.value.reason == "evidence_capture_failed"
        assert caught.value.evidence["run_locator"] == str(run)
        assert caught.value.evidence["cause"]["path"] == "proof-\\xff"
        assert not list((run / "content/objects").iterdir())


# AGENT developer SHALL IMPLEMENT FUNCTION test_nested_directory_replacement_during_scan_refused.
def test_nested_directory_replacement_during_scan_refused(tmp_path, monkeypatch):
    run = tmp_path / "run"
    with OperationWriter(run, None, create=True) as writer:
        evidence_workspace(run)
        tickets = run / "content/evidence/tickets"
        (tickets / "a").write_bytes(b"proof")
        original = content._evidence_scan

        def scan(fd, prefix=""):
            result = original(fd, prefix)
            if prefix == "tickets/":
                tickets.rename(tickets.with_name("old-tickets"))
                tickets.mkdir()
            return result

        monkeypatch.setattr(content, "_evidence_scan", scan)
        with pytest.raises(RecordError, match="evidence_capture_failed"):
            capture_evidence(writer)


# AGENT developer SHALL IMPLEMENT FUNCTION test_object_directory_replacement_during_read_refused.
def test_object_directory_replacement_during_read_refused(tmp_path, monkeypatch):
    run = tmp_path / "run"
    with OperationWriter(run, None, create=True) as writer:
        ref = writer.object(b"proof")
        original = content.read_regular

        def read(fd, name):
            result = original(fd, name)
            objects = run / "content/objects"
            objects.rename(objects.with_name("old-objects"))
            objects.mkdir()
            return result

        monkeypatch.setattr(content, "read_regular", read)
        with pytest.raises(RecordError, match="storage_changed_during_read"):
            read_object(run, ref)


# AGENT developer SHALL IMPLEMENT FUNCTION test_reused_object_replacement_before_fsync_refused.
def test_reused_object_replacement_before_fsync_refused(tmp_path, monkeypatch):
    run = tmp_path / "run"
    with OperationWriter(run, None, create=True) as writer:
        ref = writer.object(b"proof")
        original = content.read_regular
        calls = [0]

        def read(fd, name):
            result = original(fd, name)
            calls[0] += 1
            if calls[0] == 1:
                path = run / "content/objects" / (ref["object_id"] + ".blob")
                path.rename(path.with_name("old-blob"))
                path.write_bytes(b"proof")
            return result

        monkeypatch.setattr(content, "read_regular", read)
        with pytest.raises(RecordError, match="storage_changed_during_read"):
            writer.object(b"proof")
