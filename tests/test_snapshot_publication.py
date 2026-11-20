# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Durable publication, collisions and process-crash boundaries."""

import json
import multiprocessing
import os
import stat
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from test_snapshot_capture import _data, _write
from trugs_tools import digest as sdk

from executable_trug import snapshot
from executable_trug.identity import bytes_sha256


@pytest.fixture(autouse=True)
def _restore_test_directory_modes(tmp_path):
    yield
    # These are this test's trees; release readonly modes for pytest's cleanup.
    for directory, _, _ in os.walk(tmp_path, followlinks=False):
        os.chmod(directory, 0o700)


def _capture(pinned_graph):
    entry, root = pinned_graph
    return snapshot.capture_snapshot(entry, root, root / "store")


def _inventory(path):
    return {
        item.relative_to(path).as_posix(): (
            stat.S_IMODE(item.stat().st_mode),
            item.read_bytes() if item.is_file() else None,
        )
        for item in path.rglob("*")
    }


# AGENT SHALL VALIDATE RECORD snapshot SUBJECT_TO INTERFACE concurrent_publication.
def test_two_publishers_reuse_only_verified_winner(pinned_graph, monkeypatch):
    first, second = _capture(pinned_graph), _capture(pinned_graph)
    barrier = Barrier(2)
    rename = snapshot.rename_noreplace
    outcomes = []

    def race(*args):
        barrier.wait(timeout=10)
        try:
            result = rename(*args)
        except snapshot.StorageError as exc:
            outcomes.append(exc.reason)
            raise
        outcomes.append("published")
        return result

    monkeypatch.setattr(snapshot, "rename_noreplace", race)
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(snapshot.publish_snapshot, [first, second]))
    assert sorted(outcomes) == ["destination_occupied", "published"]
    assert results[0].snapshot_id == results[1].snapshot_id
    published = results[0]
    assert list(published.snapshot_store.iterdir()) == [published.path]
    assert (published.path / "manifest.json").read_bytes() == sdk.canonical_encoding(
        first.manifest
    )
    assert published.snapshot_id == sdk.content_address(first.manifest)
    assert all(
        program.source_path.is_relative_to(published.tree)
        for program in published.programs.values()
    )
    monkeypatch.setattr(snapshot, "rename_noreplace", rename)
    corrupt = published.tree / first.manifest["files"][0]["path"]
    corrupt.chmod(0o644)
    corrupt.write_bytes(b"damaged winner")
    corrupt.chmod(0o444)
    before = _inventory(published.path)
    with pytest.raises(snapshot.SnapshotError, match="bytes/size"):
        snapshot.publish_snapshot(_capture(pinned_graph))
    assert _inventory(published.path) == before
    assert list(published.snapshot_store.iterdir()) == [published.path]


# AGENT SHALL VALIDATE RECORD snapshot SUBJECT_TO INTERFACE occupied_destination.
def test_empty_destination_is_not_replaced(pinned_graph):
    candidate = _capture(pinned_graph)
    occupied = candidate.snapshot_store / sdk.content_address(candidate.manifest)
    occupied.mkdir(mode=0o555)
    inode = occupied.stat().st_ino
    with pytest.raises(snapshot.SnapshotError):
        snapshot.publish_snapshot(candidate)
    assert occupied.stat().st_ino == inode
    assert list(occupied.iterdir()) == []
    assert list(candidate.snapshot_store.iterdir()) == [occupied]


# AGENT SHALL VALIDATE RECORD snapshot SUBJECT_TO INTERFACE reuse_durability.
def test_snapshot_reuse_fsyncs_visible_winner(pinned_graph, monkeypatch):
    candidate = _capture(pinned_graph)
    published = snapshot.publish_snapshot(candidate)
    candidate = _capture(pinned_graph)
    calls = []
    fsync = snapshot.fsync_directory
    verify = snapshot._verify_path

    def check(path, *args):
        result = verify(path, *args)
        if path == published.path:
            calls.append("verified winner")
        return result

    def flush(fd):
        if os.fstat(fd).st_ino == published.snapshot_store.stat().st_ino:
            calls.append("store flush")
        fsync(fd)

    monkeypatch.setattr(snapshot, "_verify_path", check)
    monkeypatch.setattr(snapshot, "fsync_directory", flush)
    snapshot.publish_snapshot(candidate)
    assert calls == ["verified winner", "store flush"]


# AGENT SHALL VALIDATE RECORD snapshot SUBJECT_TO INTERFACE crash_boundaries.
@pytest.mark.parametrize("after", [False, True])
def test_crash_before_and_after_snapshot_publication(pinned_graph, after):
    candidate = _capture(pinned_graph)
    snapshot_id = sdk.content_address(candidate.manifest)
    rename = snapshot.rename_noreplace

    def crash():
        def interrupted(*args):
            if after:
                rename(*args)
            os._exit(73)

        snapshot.rename_noreplace = interrupted
        snapshot.publish_snapshot(candidate)

    process = multiprocessing.get_context("fork").Process(target=crash)
    process.start()
    process.join(15)
    assert not process.is_alive()
    assert process.exitcode == 73
    if after:
        assert not candidate.path.exists()
        published = snapshot._readmit_retained_snapshot(
            candidate.snapshot_store, snapshot_id
        )
        assert published.programs
        # A later start verifies and acknowledges the visible complete snapshot.
        assert (
            snapshot.publish_snapshot(_capture(pinned_graph)).snapshot_id == snapshot_id
        )
    else:
        assert candidate.path.exists()
        assert not (candidate.snapshot_store / snapshot_id).exists()
        with pytest.raises(snapshot.SnapshotError):
            snapshot._readmit_retained_snapshot(candidate.snapshot_store, snapshot_id)
        candidate.cleanup()  # Writer exit was established, not inferred from age.


# AGENT SHALL VALIDATE RECORD snapshot SUBJECT_TO INTERFACE failed_durability.
def test_failed_store_flush_is_failed_start(pinned_graph, monkeypatch):
    candidate = _capture(pinned_graph)
    snapshot_id = sdk.content_address(candidate.manifest)
    fsync = snapshot.fsync_directory

    def fail(fd):
        if os.fstat(fd).st_ino == candidate.snapshot_store.stat().st_ino:
            raise OSError("injected store flush failure")
        fsync(fd)

    monkeypatch.setattr(snapshot, "fsync_directory", fail)
    with pytest.raises(snapshot.SnapshotError, match="store flush failure"):
        snapshot.publish_snapshot(candidate)
    assert not candidate.path.exists()
    assert snapshot._readmit_retained_snapshot(
        candidate.snapshot_store, snapshot_id
    ).programs
    with pytest.raises(snapshot.SnapshotError, match="store flush failure"):
        snapshot.publish_snapshot(_capture(pinned_graph))
    monkeypatch.setattr(snapshot, "fsync_directory", fsync)
    assert snapshot.publish_snapshot(_capture(pinned_graph)).snapshot_id == snapshot_id


# AGENT SHALL VALIDATE RECORD snapshot SUBJECT_TO INTERFACE metadata_durability.
def test_snapshot_modes_and_flush_order(pinned_graph, monkeypatch):
    entry, root = pinned_graph
    executable = next(root.glob("capabilities/*.py"))
    executable.chmod(0o755)
    candidate = _capture(pinned_graph)
    sync = os.fsync
    flushed = []

    def flush(fd):
        info = os.fstat(fd)
        flushed.append((info.st_ino, stat.S_IMODE(info.st_mode)))
        sync(fd)

    monkeypatch.setattr(os, "fsync", flush)
    published = snapshot.publish_snapshot(candidate)
    for item in [published.path, *published.path.rglob("*")]:
        mode = (
            0o555
            if item.is_dir() or item == published.tree / executable.relative_to(root)
            else 0o444
        )
        assert stat.S_IMODE(item.stat().st_mode) == mode
        assert (item.stat().st_ino, mode) in flushed
    assert flushed[-1][0] == published.snapshot_store.stat().st_ino
    assert published.programs[entry.name].source_path == published.tree / entry.name


# AGENT SHALL VALIDATE RECORD snapshot SUBJECT_TO INTERFACE candidate_recheck.
def test_candidate_rechecked_before_rename(pinned_graph, monkeypatch):
    candidate = _capture(pinned_graph)
    prepare = snapshot._prepare
    renamed = []

    def corrupt(*args):
        prepare(*args)
        file = candidate.tree / candidate.manifest["files"][0]["path"]
        file.chmod(0o644)
        file.write_bytes(b"changed after preparation")
        file.chmod(0o444)

    monkeypatch.setattr(snapshot, "_prepare", corrupt)
    monkeypatch.setattr(
        snapshot, "rename_noreplace", lambda *args: renamed.append(args)
    )
    with pytest.raises(snapshot.SnapshotError, match="bytes/size"):
        snapshot.publish_snapshot(candidate)
    assert not renamed
    assert list(candidate.snapshot_store.iterdir()) == []


# AGENT SHALL VALIDATE RECORD snapshot SUBJECT_TO INTERFACE filename_collisions.
def test_publication_classifies_full_relative_file_paths(pinned_graph):
    relative = "tree"
    entry, root = pinned_graph
    data = b"declared collision name"
    target = root / relative
    target.parent.mkdir(exist_ok=True)
    target.write_bytes(data)
    document = json.loads(entry.read_text())
    _data(document, "collision_name", relative, bytes_sha256(data))
    _write(entry, document)
    published = snapshot.publish_snapshot(_capture(pinned_graph))
    assert (published.tree / relative).read_bytes() == data
    assert (
        snapshot.publish_snapshot(_capture(pinned_graph)).snapshot_id
        == published.snapshot_id
    )


# AGENT SHALL VALIDATE RECORD snapshot SUBJECT_TO INTERFACE preparation_evidence.
@pytest.mark.parametrize(
    "fault,relative,check",
    [
        ("flush", "manifest.json", "manifest_write"),
        ("flush", "tree/capabilities", "directory_prepare"),
        ("flush", "tree", "directory_prepare"),
        ("flush", ".", "directory_prepare"),
        ("flush", "tree/pinned.trug.json", "file_prepare"),
        ("enumeration", "tree/capabilities", "directory_read"),
    ],
)
def test_publication_preparation_preserves_io_refusal_evidence(
    pinned_graph, monkeypatch, fault, relative, check
):
    import errno

    candidate = _capture(pinned_graph)
    target = candidate.path / relative
    fsync = os.fsync
    scandir = os.scandir
    hits = []

    def fail():
        hits.append(relative)
        raise OSError(errno.EIO, "injected preparation I/O failure", str(target))

    def flush(fd):
        if os.fstat(fd).st_ino == target.stat().st_ino:
            fail()
        return fsync(fd)

    def enumerate_directory(path):
        if path == str(target):
            fail()
        return scandir(path)

    with monkeypatch.context() as patch:
        if fault == "flush":
            patch.setattr(os, "fsync", flush)
        else:
            patch.setattr(os, "scandir", enumerate_directory)
        with pytest.raises(snapshot.SnapshotError) as refused:
            snapshot.publish_snapshot(candidate)
    assert hits
    error = refused.value
    assert error.check == check
    assert error.relative_path == relative
    assert error.expected is None
    assert error.observed is None
    assert "injected preparation I/O failure" in error.missing_or_unreadable
    assert check in str(error)
    assert relative in str(error)
    assert not (
        candidate.snapshot_store / sdk.content_address(candidate.manifest)
    ).exists()
