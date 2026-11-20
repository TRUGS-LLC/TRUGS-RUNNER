# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Private byte objects and verified reads; no global deduplication or payload projection."""

from __future__ import annotations

import os
import stat

from .json_codec import dumps, loads
from .record_schema import RecordError, byte_id, validate_reference
from .storage import StorageError, open_directory_at, open_file_at, open_root_directory


# AGENT developer SHALL IMPLEMENT FUNCTION object_id.
def object_id(source):
    return byte_id("executable-trug.run-content.v1", source)


# AGENT developer SHALL IMPLEMENT FUNCTION json_bytes.
def json_bytes(value):
    try:
        return dumps(value, ensure_ascii=False).encode("utf-8")
    except UnicodeError as exc:
        raise RecordError("invalid_content_encoding", detail=str(exc)) from exc


# AGENT developer SHALL IMPLEMENT FUNCTION content_reference.
def content_reference(
    source, codec="raw-bytes-v1", media_type="application/octet-stream"
):
    ref = {
        "object_id": object_id(source),
        "codec": codec,
        "byte_length": len(source),
        "media_type": media_type,
    }
    validate_reference(ref)
    return ref


# AGENT developer SHALL IMPLEMENT FUNCTION read_regular.
def read_regular(parent_fd, name):
    """No links, shared hard links, pipes or path traversal; read one stable inode."""
    fd = open_file_at(parent_fd, name)
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
            raise RecordError(
                "invalid_storage_object", name=name, links=before.st_nlink
            )
        chunks = []
        while chunk := os.read(fd, 1024 * 1024):
            chunks.append(chunk)
        after = os.fstat(fd)
        current = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
        signature = lambda s: (
            s.st_dev,
            s.st_ino,
            s.st_mode,
            s.st_size,
            s.st_mtime_ns,
            s.st_ctime_ns,
            s.st_nlink,
        )
        if signature(before) != signature(after) or signature(after) != signature(
            current
        ):
            raise RecordError("storage_changed_during_read", name=name)
        return b"".join(chunks)
    finally:
        os.close(fd)


# AGENT developer SHALL IMPLEMENT FUNCTION _verify_directory.
def _verify_directory(path, fd):
    """Reopen the full no-follow path; an old descriptor is not path identity."""
    current_fd = open_root_directory(str(path))
    try:
        expected, observed = os.fstat(fd), os.fstat(current_fd)
        identity = lambda value: (
            value.st_dev,
            value.st_ino,
            stat.S_IFMT(value.st_mode),
        )
        if identity(expected) != identity(observed):
            raise RecordError(
                "storage_changed_during_read",
                path=str(path),
                expected=identity(expected),
                observed=identity(observed),
            )
    finally:
        os.close(current_fd)


# AGENT developer SHALL IMPLEMENT FUNCTION read_object.
def read_object(run, ref):
    validate_reference(ref)
    opened = []
    try:
        opened.append(open_root_directory(os.path.abspath(run)))
        opened.append(open_directory_at(opened[-1], "content"))
        opened.append(open_directory_at(opened[-1], "objects"))
        source = read_regular(opened[-1], ref["object_id"] + ".blob")
        _verify_directory(os.path.abspath(run) + "/content/objects", opened[-1])
    except (StorageError, OSError) as exc:
        raise RecordError(
            "content_lost",
            object_id=ref["object_id"],
            os_code=exc.errno,
            detail=str(exc),
        ) from exc
    finally:
        for fd in reversed(opened):
            os.close(fd)
    observed = content_reference(source, ref["codec"], ref["media_type"])
    if observed != ref:
        raise RecordError("covering_digest_mismatch", expected=ref, observed=observed)
    return source


# AGENT developer SHALL IMPLEMENT FUNCTION decode_content.
def decode_content(source, codec):
    if codec == "raw-bytes-v1":
        return source
    try:
        return loads(source.decode("utf-8"), reject_duplicates=True)
    except (ValueError, UnicodeError) as exc:
        raise RecordError(
            "invalid_content_encoding", codec=codec, detail=str(exc)
        ) from exc


# AGENT developer SHALL IMPLEMENT FUNCTION reference_key.
def reference_key(ref):
    """Keep every reference component in the verification identity, even optional links."""
    validate_reference(ref)
    return (ref["object_id"], ref["codec"], ref["byte_length"], ref["media_type"])


# AGENT developer SHALL IMPLEMENT FUNCTION verify_content.
def verify_content(run, entries):
    """Verify transitive references without exposing partly checked programme data."""
    from .reference_positions import reference_positions

    pending = list(reference_positions(entries))
    sources, values, scanned = {}, {}, set()
    while pending:
        ref, layout = pending.pop()
        key = reference_key(ref)
        if key not in sources:
            source = read_object(run, ref)
            sources[key] = source
            values[key] = decode_content(source, ref["codec"])
        identity = (key, layout)
        if identity in scanned:
            continue
        scanned.add(identity)
        if ref["codec"] != "raw-bytes-v1":
            pending.extend(
                reference_positions(
                    values[key],
                    layout,
                    media_type=ref["media_type"],
                    codec=ref["codec"],
                )
            )
    return sources, values


# AGENT developer SHALL IMPLEMENT FUNCTION publish_object.
def publish_object(
    run, source, codec="raw-bytes-v1", media_type="application/octet-stream"
):
    """Internal writer primitive: caller holds the run's exclusive operation lock."""
    from .storage import fsync_directory, publish_file

    ref = content_reference(source, codec, media_type)
    decode_content(source, codec)
    opened = []
    try:
        opened.append(open_root_directory(os.path.abspath(run)))
        opened.append(open_directory_at(opened[-1], "content"))
        content_fd = opened[-1]
        opened.append(open_directory_at(content_fd, "staging"))
        staging_fd = opened[-1]
        opened.append(open_directory_at(content_fd, "objects"))
        objects_fd = opened[-1]
        name = ref["object_id"] + ".blob"
        # A pre-existing id is not trusted by its name. Only exact bytes can be
        # reused, including after an interrupted publication.
        if name in os.listdir(objects_fd):
            original = os.stat(name, dir_fd=objects_fd, follow_symlinks=False)
            observed = read_regular(objects_fd, name)
            if observed != source:
                raise RecordError(
                    "covering_digest_mismatch",
                    expected=ref,
                    observed=content_reference(observed, codec, media_type),
                )
            fd = open_file_at(objects_fd, name)
            try:
                expected = os.fstat(fd)
                if (original.st_dev, original.st_ino, original.st_mode) != (
                    expected.st_dev,
                    expected.st_ino,
                    expected.st_mode,
                ):
                    raise RecordError("storage_changed_during_read", name=name)
                os.fsync(fd)
                expected = os.fstat(fd)
                observed = os.stat(name, dir_fd=objects_fd, follow_symlinks=False)
                if (expected.st_dev, expected.st_ino, expected.st_mode) != (
                    observed.st_dev,
                    observed.st_ino,
                    observed.st_mode,
                ) or read_regular(objects_fd, name) != source:
                    raise RecordError("storage_changed_during_read", name=name)
            finally:
                os.close(fd)
            fsync_directory(staging_fd)
            fsync_directory(objects_fd)
        else:
            publish_file(staging_fd, objects_fd, name, source)
        _verify_directory(os.path.abspath(run) + "/content/objects", objects_fd)
        _verify_directory(os.path.abspath(run) + "/content/staging", staging_fd)
        return ref
    finally:
        for fd in reversed(opened):
            os.close(fd)


# AGENT developer SHALL IMPLEMENT FUNCTION evidence_workspace.
def evidence_workspace(run):
    """Return explicit evidence and ticket locations without inferring a run path.

    The operation writer has already allocated content/evidence. Ticket creation
    is descriptor-relative and durable, and never follows an existing link.
    """
    from pathlib import Path

    from .storage import mkdir_durable

    opened = []
    try:
        opened.append(open_root_directory(os.path.abspath(run)))
        opened.append(open_directory_at(opened[-1], "content"))
        opened.append(open_directory_at(opened[-1], "evidence"))
        if "tickets" not in os.listdir(opened[-1]):
            mkdir_durable(opened[-1], "tickets")
        opened.append(open_directory_at(opened[-1], "tickets"))
        _verify_directory(
            os.path.abspath(run) + "/content/evidence/tickets", opened[-1]
        )
    finally:
        for fd in reversed(opened):
            os.close(fd)
    evidence = Path(os.path.abspath(run)) / "content" / "evidence"
    return {"evidence_dir": str(evidence), "tickets_dir": str(evidence / "tickets")}


# AGENT developer SHALL IMPLEMENT FUNCTION _evidence_scan.
def _evidence_scan(directory_fd, prefix=""):
    """Read a closed tree through no-follow descriptors, including empty dirs."""
    files, inventory = {}, {}
    for name in sorted(os.listdir(directory_fd)):
        path = prefix + name
        try:
            path.encode("utf-8")
        except UnicodeError as exc:
            # The spec defines UTF-8 JSON, but no raw-filename escape codec.
            raise RecordError(
                "evidence_capture_failed",
                path=os.fsencode(path).decode("utf-8", errors="backslashreplace"),
                detail="evidence name is not UTF-8 encodable",
            ) from exc
        observed = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
        signature = (
            observed.st_dev,
            observed.st_ino,
            observed.st_mode,
            observed.st_nlink,
            observed.st_size,
            observed.st_mtime_ns,
            observed.st_ctime_ns,
        )
        inventory[path] = signature
        if stat.S_ISDIR(observed.st_mode):
            fd = open_directory_at(directory_fd, name)
            try:
                current = os.fstat(fd)
                if (current.st_dev, current.st_ino, current.st_mode) != (
                    observed.st_dev,
                    observed.st_ino,
                    observed.st_mode,
                ):
                    raise RecordError("evidence_capture_failed", path=path)
                nested_files, nested_inventory = _evidence_scan(fd, path + "/")
                current = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
                if (current.st_dev, current.st_ino, current.st_mode) != (
                    observed.st_dev,
                    observed.st_ino,
                    observed.st_mode,
                ):
                    raise RecordError("evidence_capture_failed", path=path)
                files.update(nested_files)
                inventory.update(nested_inventory)
            finally:
                os.close(fd)
        elif stat.S_ISREG(observed.st_mode) and observed.st_nlink == 1:
            files[path] = (
                read_regular(directory_fd, name),
                bool(observed.st_mode & 0o111),
            )
        else:
            raise RecordError(
                "evidence_capture_failed",
                path=path,
                mode=observed.st_mode,
                links=observed.st_nlink,
            )
    return files, inventory


# AGENT developer SHALL IMPLEMENT FUNCTION _verify_evidence_root.
def _verify_evidence_root(writer, path, fd):
    try:
        _verify_directory(path, fd)
    except (RecordError, OSError, UnicodeError) as exc:
        raise RecordError(
            "evidence_capture_failed",
            run_locator=str(writer.run),
            detail=str(exc),
            cause=getattr(exc, "evidence", {}),
            os_code=getattr(exc, "errno", None),
        ) from exc


# AGENT developer SHALL IMPLEMENT FUNCTION capture_evidence.
def capture_evidence(writer):
    """Publish an immutable sorted manifest after a second size/content check.

    Caller holds the operation lock. This returns content, never appends a log
    entry; completion must link the manifest in the same observation or detail
    object as the other invocation references. External background writers are
    not continuously monitored after capture.
    """
    opened = []
    try:
        try:
            opened.append(open_root_directory(os.path.abspath(writer.run)))
            opened.append(open_directory_at(opened[-1], "content"))
            opened.append(open_directory_at(opened[-1], "evidence"))
            root_fd = opened[-1]
            root_path = os.path.abspath(writer.run) + "/content/evidence"
            _verify_directory(root_path, root_fd)
            first = _evidence_scan(root_fd)
            _verify_directory(root_path, root_fd)
            second = _evidence_scan(root_fd)
            _verify_directory(root_path, root_fd)
            if first != second:
                raise RecordError("evidence_capture_failed", detail="workspace changed")
        except (RecordError, OSError, UnicodeError) as exc:
            raise RecordError(
                "evidence_capture_failed",
                run_locator=str(writer.run),
                detail=str(exc),
                cause=getattr(exc, "evidence", {}),
                os_code=getattr(exc, "errno", None),
            ) from exc
        manifest = []
        for path, (source, executable) in sorted(first[0].items()):
            manifest.append(
                {
                    "path": path,
                    "object_ref": writer.object(source),
                    "executable": executable,
                }
            )
        _verify_evidence_root(writer, root_path, root_fd)
        result = writer.object(
            json_bytes(manifest), "evidence-manifest-v1", "application/json"
        )
        _verify_evidence_root(writer, root_path, root_fd)
        return result
    finally:
        for fd in reversed(opened):
            os.close(fd)


# AGENT developer SHALL IMPLEMENT FUNCTION remaining_content.
def remaining_content(root_fd):
    """Check occupancy without reading payloads or following encountered links."""
    if "content" not in os.listdir(root_fd):
        return {}
    info = os.stat("content", dir_fd=root_fd, follow_symlinks=False)
    if not stat.S_ISDIR(info.st_mode):
        return {"remaining": ["content"]}
    fd = open_directory_at(root_fd, "content")
    try:
        remaining = []
        for name in sorted(os.listdir(fd)):
            info = os.stat(name, dir_fd=fd, follow_symlinks=False)
            if name in {"objects", "staging", "evidence"} and stat.S_ISDIR(
                info.st_mode
            ):
                child = open_directory_at(fd, name)
                try:
                    if os.listdir(child):
                        remaining.append("content/" + name)
                finally:
                    os.close(child)
            else:
                remaining.append("content/" + name)
        return {"remaining": remaining} if remaining else {}
    finally:
        os.close(fd)


# AGENT developer SHALL IMPLEMENT FUNCTION delete_content.
def delete_content(run):
    """Unlink the entire private store, never targets of links, and flush parents.

    Caller holds the operation lock and has recorded a covering request. Recheck
    each opened directory's path identity before using it across a time gap.
    Record files and all siblings outside content are untouched.
    """
    from pathlib import Path

    from .storage import fsync_directory

    root_path = Path(run).absolute()
    root = open_root_directory(str(root_path))

    def clear(parent, name, path, keep=False):
        _verify_directory(path.parent, parent)
        info = os.stat(name, dir_fd=parent, follow_symlinks=False)
        if not stat.S_ISDIR(info.st_mode):
            os.unlink(name, dir_fd=parent)
            fsync_directory(parent)
            return
        fd = open_directory_at(parent, name)
        try:
            _verify_directory(path, fd)
            for child in sorted(os.listdir(fd)):
                clear(fd, child, path / child)
            _verify_directory(path, fd)
            fsync_directory(fd)
            _verify_directory(path.parent, parent)
            _verify_directory(path, fd)
            if not keep:
                os.rmdir(name, dir_fd=parent)
            fsync_directory(parent)
        finally:
            os.close(fd)

    try:
        _verify_directory(root_path, root)
        if "content" in os.listdir(root):
            clear(root, "content", root_path / "content", keep=True)
        _verify_directory(root_path, root)
        fsync_directory(root)
    finally:
        os.close(root)


# AGENT developer SHALL IMPLEMENT FUNCTION publish_step_content.
def publish_step_content(writer, capture):
    """Retain provisional chunks and raw diagnostic bytes even on refusal.

    Refusal operands/spec citations live in a detail object. Object publication
    does not constitute an observation or make provisional content accepted.
    """
    refs = {}
    try:
        refs["chunks_ref"] = writer.object(
            json_bytes(capture.stream.chunks), "json-utf8-v1", "application/json"
        )
        refs["stream_diagnostics_ref"] = writer.object(
            bytes(capture.stream.diagnostics)
        )
        refs["stream_capture_ref"] = writer.object(
            json_bytes(
                {
                    "diagnostic_bytes_seen": capture.stream.diagnostic_bytes_seen,
                    "diagnostic_bytes_kept": len(capture.stream.diagnostics),
                    "diagnostic_truncated": capture.stream.diagnostic_bytes_seen
                    > len(capture.stream.diagnostics),
                    "frames_seen": capture.stream.sequence,
                    "provisional": True,
                }
            ),
            "json-utf8-v1",
            "application/json",
        )
        refs["final_response_ref"] = None
        if capture.response is not None:
            refs["final_response_ref"] = writer.object(
                json_bytes(capture.response), "json-utf8-v1", "application/json"
            )
        refs["protocol_detail_ref"] = None
        if capture.error is not None:
            refs["protocol_detail_ref"] = writer.object(
                json_bytes({"reason": capture.error.reason, **capture.error.evidence}),
                "json-utf8-v1",
                "application/json",
            )
        return refs
    except RecordError as exc:
        exc.evidence.update(refs)
        raise
