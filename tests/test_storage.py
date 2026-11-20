# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""No-replace and descriptor custody checks on the test filesystem."""

import errno
import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from executable_trug import storage


# AGENT SHALL VALIDATE RECORD publication SUBJECT_TO INTERFACE no_replace.
@pytest.mark.parametrize("source_kind", ["file", "directory"])
@pytest.mark.parametrize("occupied", ["empty_directory", "directory", "file", "link"])
def test_no_replace_never_overwrites_occupied_destination(
    tmp_path, source_kind, occupied
):
    source, destination = tmp_path / "source", tmp_path / "destination"
    if source_kind == "file":
        source.write_bytes(b"candidate")
    else:
        source.mkdir()
        (source / "marker").write_bytes(b"candidate")
    if occupied in {"empty_directory", "directory"}:
        destination.mkdir()
        if occupied == "directory":
            (destination / "marker").write_bytes(b"existing")
    elif occupied == "file":
        destination.write_bytes(b"existing")
    else:
        destination.symlink_to("source")
    before = (source.lstat(), destination.lstat())
    parent = storage.open_root_directory(str(tmp_path))
    try:
        with pytest.raises(storage.StorageError) as error:
            storage.rename_noreplace("source", parent, "destination", parent)
        assert error.value.reason == "destination_occupied"
        assert error.value.errno == errno.EEXIST
    finally:
        os.close(parent)
    assert source.lstat() == before[0]
    assert destination.lstat() == before[1]
    assert (
        source if source_kind == "file" else source / "marker"
    ).read_bytes() == b"candidate"
    if occupied == "file":
        assert destination.read_bytes() == b"existing"
    elif occupied == "directory":
        assert (destination / "marker").read_bytes() == b"existing"
    elif occupied == "empty_directory":
        assert list(destination.iterdir()) == []
    else:
        assert destination.readlink().as_posix() == "source"


# AGENT SHALL VALIDATE RECORD publication SUBJECT_TO INTERFACE atomic_race.
@pytest.mark.parametrize("directory", [False, True])
def test_no_replace_race_has_one_winner(tmp_path, directory):
    for name in ("one", "two"):
        source = tmp_path / name
        if directory:
            source.mkdir()
            source = source / "marker"
        source.write_bytes(name.encode())
    barrier = Barrier(2)

    def publish(name):
        parent = storage.open_root_directory(str(tmp_path))
        try:
            barrier.wait()
            try:
                storage.rename_noreplace(name, parent, "winner", parent)
                storage.fsync_directory(parent)
                return name, True
            except storage.StorageError as exc:
                assert exc.reason == "destination_occupied"
                return name, False
        finally:
            os.close(parent)

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(publish, ("one", "two")))
    assert sum(won for _, won in results) == 1
    winner = next(name for name, won in results if won)
    loser = next(name for name, won in results if not won)
    published = tmp_path / "winner"
    retained = tmp_path / loser
    assert (
        published / "marker" if directory else published
    ).read_bytes() == winner.encode()
    assert (
        retained / "marker" if directory else retained
    ).read_bytes() == loser.encode()
    assert not (tmp_path / winner).exists()


# AGENT SHALL VALIDATE RECORD storage SUBJECT_TO INTERFACE no_follow.
def test_descriptor_opens_refuse_links_and_nonregular_files(tmp_path):
    (tmp_path / "directory").mkdir()
    (tmp_path / "link").symlink_to("directory")
    os.mkfifo(tmp_path / "fifo")
    parent = storage.open_root_directory(str(tmp_path))
    try:
        assert not os.get_inheritable(parent)
        for name in ("directory", "link", "fifo"):
            with pytest.raises(storage.StorageError):
                storage.open_file_at(parent, name)
        with pytest.raises(storage.StorageError):
            storage.open_directory_at(parent, "link")
        with pytest.raises(storage.StorageError):
            storage.open_root_directory(str(tmp_path / "link"))
        for name in ("../file", "directory/file", "", ".", ".."):
            with pytest.raises(storage.StorageError):
                storage.open_file_at(parent, name)
    finally:
        os.close(parent)


# AGENT SHALL VALIDATE RECORD publication SUBJECT_TO INTERFACE unsupported_storage.
@pytest.mark.parametrize("code", [None, errno.ENOSYS, errno.EINVAL, errno.EOPNOTSUPP])
def test_unsupported_no_replace_never_falls_back(tmp_path, monkeypatch, code):
    def unavailable(*args):
        import ctypes

        ctypes.set_errno(code)
        return -1

    monkeypatch.setattr(
        storage._RENAMER, "callable", None if code is None else unavailable
    )
    (tmp_path / "source").write_bytes(b"candidate")
    parent = storage.open_root_directory(str(tmp_path))
    try:
        with pytest.raises(storage.PublicationPrimitiveUnavailable):
            storage.rename_noreplace("source", parent, "destination", parent)
    finally:
        os.close(parent)
    assert (tmp_path / "source").read_bytes() == b"candidate"
    assert not (tmp_path / "destination").exists()
