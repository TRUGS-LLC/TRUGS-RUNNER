# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Descriptor-relative local storage and atomic no-replace publication.

Original developer: Arek Starr LLC.
Adaptation: retain no-replace rename, no-follow descriptor opens, type checks
and directory fsync for both record files and snapshot directories; replace
source custody constants with engine StorageError reasons and OS codes.
"""

from __future__ import annotations

import ctypes
import errno
import os
import platform
import stat


# AGENT developer SHALL DEFINE RECORD storage_error.
class StorageError(OSError):
    """A local storage operation failed; its OS code is retained when available."""

    def __init__(
        self, reason: str, observable: bool = True, *, code: int | None = None
    ):
        super().__init__(code, reason)
        self.reason = reason
        self.observable = observable


# AGENT developer SHALL IMPLEMENT FUNCTION classify.
def classify(exc: OSError):
    observed = exc.errno in {
        errno.ENOENT,
        errno.ELOOP,
        errno.ENOTDIR,
        errno.EISDIR,
        errno.EACCES,
        errno.EPERM,
        errno.ENAMETOOLONG,
    }
    return ("storage_object_invalid" if observed else "storage_unobservable", observed)


# AGENT developer SHALL IMPLEMENT FUNCTION _classify_component.
def _classify_component(exc: OSError, name: str, parent_fd: int):
    reason, observable = classify(exc)
    if exc.errno == errno.ENOTDIR:
        try:
            observed = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
        except OSError:
            return reason, observable
        if stat.S_ISLNK(observed.st_mode):
            return "storage_symbolic_link", True
    return reason, observable


RENAME_NOREPLACE = 1 << 0

# Used only when the C library does not expose the wrapper. The syscall number
# is architecture-specific, so an architecture that is not named here is treated
# as "the primitive is unavailable" rather than guessed at.
_RENAMEAT2_SYSCALL = {
    "x86_64": 316,
    "aarch64": 276,
    "i686": 353,
    "i386": 353,
    "armv7l": 382,
    "ppc64le": 357,
    "s390x": 347,
    "riscv64": 276,
}

# Conditions that mean the platform cannot perform the primitive at all, as
# distinct from conditions that are an answer about the store.
_PRIMITIVE_UNAVAILABLE = frozenset(
    {
        errno.ENOSYS,
        errno.EINVAL,
        errno.ENOTSUP,
        getattr(errno, "EOPNOTSUPP", errno.ENOTSUP),
    }
)


# AGENT developer SHALL DEFINE RECORD publication_primitive_unavailable.
class PublicationPrimitiveUnavailable(StorageError):
    """The declared platform cannot publish without replacement.

    Raised rather than falling back to a replacing rename. A replacing rename
    would destroy an occupied destination, which is precisely what the
    no-replacement rule exists to prevent, so there is no safe fallback: the
    only correct behaviour is to publish nothing and say so.
    """

    def __init__(self, reason: str):
        super().__init__(reason, False)


class _Renamer:
    """Binds renameat2 once, through the C library or the raw system call."""

    def __init__(self):
        self.callable = None
        self.mode = "unavailable"
        if platform.system() != "Linux":
            return
        try:
            libc = ctypes.CDLL(None, use_errno=True)
        except OSError:
            return
        if hasattr(libc, "renameat2"):
            fn = libc.renameat2
            fn.argtypes = [
                ctypes.c_int,
                ctypes.c_char_p,
                ctypes.c_int,
                ctypes.c_char_p,
                ctypes.c_uint,
            ]
            fn.restype = ctypes.c_int
            self.callable = fn
            self.mode = "c_library_wrapper"
            return
        number = _RENAMEAT2_SYSCALL.get(platform.machine())
        if number is None or not hasattr(libc, "syscall"):
            return
        raw = libc.syscall
        raw.argtypes = [
            ctypes.c_long,
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_uint,
        ]
        raw.restype = ctypes.c_long

        def call(old_dir_fd, old_name, new_dir_fd, new_name, flags):
            return raw(number, old_dir_fd, old_name, new_dir_fd, new_name, flags)

        self.callable = call
        self.mode = "raw_system_call"


_RENAMER = _Renamer()


# AGENT developer SHALL IMPLEMENT FUNCTION publication_primitive.
def publication_primitive():
    """How the no-replacement primitive is reached, for the record."""
    return _RENAMER.mode


# AGENT developer SHALL IMPLEMENT FUNCTION rename_noreplace.
def rename_noreplace(old_name, old_dir_fd, new_name, new_dir_fd):
    """Publish a staged directory under a name that must not already exist.

    This is the linearization point. It never replaces: if the destination name
    exists at all -- empty directory, populated directory, file, link, anything
    -- the operation fails and both objects are left exactly as they were.

    Raises PublicationPrimitiveUnavailable if the platform cannot do this, and
    StorageError for a condition about the store. There is no replacing
    fallback.
    """
    _member_name(old_name)
    _member_name(new_name)
    if _RENAMER.callable is None:
        raise PublicationPrimitiveUnavailable("unsupported_storage")
    ctypes.set_errno(0)
    outcome = _RENAMER.callable(
        old_dir_fd,
        os.fsencode(old_name),
        new_dir_fd,
        os.fsencode(new_name),
        RENAME_NOREPLACE,
    )
    if outcome == 0:
        return
    code = ctypes.get_errno()
    if code in _PRIMITIVE_UNAVAILABLE:
        raise PublicationPrimitiveUnavailable("unsupported_storage")
    if code == errno.EEXIST:
        raise StorageError("destination_occupied", True, code=code)
    raise StorageError(*classify(OSError(code, os.strerror(code))), code=code)


# AGENT developer SHALL IMPLEMENT FUNCTION open_root_directory.
def open_root_directory(path: str) -> int:
    """Walk an absolute path one component at a time, refusing to traverse a
    symbolic link, and return a descriptor for the directory it names.

    The caller owns the returned descriptor.
    """
    if not isinstance(path, str) or not path.startswith("/"):
        raise StorageError("path_not_absolute")
    components = [c for c in path.split("/") if c]
    for component in components:
        if component in (".", ".."):
            raise StorageError("path_traversal")
    try:
        current = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    except OSError as exc:
        raise StorageError(*classify(exc), code=exc.errno) from exc
    try:
        for component in components:
            try:
                nxt = os.open(
                    component,
                    os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                    dir_fd=current,
                )
            except OSError as exc:
                raise StorageError(
                    *_classify_component(exc, component, current), code=exc.errno
                ) from exc
            os.close(current)
            current = nxt
    except BaseException:
        os.close(current)
        raise
    return current


# AGENT developer SHALL IMPLEMENT FUNCTION open_directory_at.
def open_directory_at(parent_fd: int, name: str) -> int:
    """Open a directory member of ``parent_fd`` without following a link."""
    _member_name(name)
    try:
        return os.open(
            name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd
        )
    except OSError as exc:
        raise StorageError(
            *_classify_component(exc, name, parent_fd), code=exc.errno
        ) from exc


# AGENT developer SHALL IMPLEMENT FUNCTION open_file_at.
def open_file_at(parent_fd: int, name: str) -> int:
    """Open a member of ``parent_fd`` for reading, following no link and waiting
    for nothing.

    O_NONBLOCK here is not an optimisation. The caller observes the object with
    lstat and refuses anything but a regular file, then opens it by name. If a
    named pipe takes that name in between, a blocking open waits in the kernel
    for a writer that never arrives, and the invocation never terminates: no
    result, no declared exit status, not even the incomplete status that exists
    for "could not be observed". O_NONBLOCK is a no-op for a regular file and
    makes a named pipe open at once, so the caller's own object-type check can
    refuse it.
    """
    _member_name(name)
    try:
        fd = os.open(
            name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent_fd
        )
    except OSError as exc:
        raise StorageError(*classify(exc), code=exc.errno) from exc
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise StorageError("storage_not_regular")
    except BaseException:
        os.close(fd)
        raise
    return fd


# AGENT developer SHALL IMPLEMENT FUNCTION member_name.
def _member_name(name: str) -> None:
    """Descriptor-relative primitives accept one member, never a traversal."""
    if (
        not isinstance(name, str)
        or name in {"", ".", ".."}
        or "/" in name
        or "\x00" in name
    ):
        raise StorageError("invalid_member_name")


# AGENT developer SHALL IMPLEMENT FUNCTION fsync_directory.
def fsync_directory(dir_fd: int) -> None:
    """Flush directory entries, preserving the OS failure."""
    os.fsync(dir_fd)


# AGENT developer SHALL DEFINE RECORD file_publication_error.
class FilePublicationError(OSError):
    """Failure at a named boundary; publication may already be visible."""

    def __init__(self, stage, published, cause):
        super().__init__(cause.errno, str(cause))
        self.stage = stage
        self.published = published
        self.unsupported = isinstance(cause, PublicationPrimitiveUnavailable)


# AGENT developer SHALL IMPLEMENT FUNCTION publish_file.
def publish_file(staging_fd, destination_fd, name, source):
    """Write one independent inode and move it without replacing any winner.

    Residue is intentionally retained after failure. Callers must reread rather
    than retrying this publication or clearing evidence.
    """
    from uuid import uuid4

    temporary = str(uuid4()) + ".stage"
    stage, published, fd = "staging_open", False, None
    try:
        fd = os.open(
            temporary,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
            0o600,
            dir_fd=staging_fd,
        )
        stage = "file_write"
        offset = 0
        while offset < len(source):
            written = os.write(fd, source[offset:])
            if written <= 0:
                raise OSError(errno.EIO, "short write made no progress")
            offset += written
        stage = "file_fsync"
        os.fsync(fd)
        os.close(fd)
        fd = None
        stage = "staging_fsync_before_publish"
        fsync_directory(staging_fd)
        stage = "rename"
        rename_noreplace(temporary, staging_fd, name, destination_fd)
        published = True
        stage = "staging_fsync_after_publish"
        fsync_directory(staging_fd)
        stage = "destination_fsync"
        fsync_directory(destination_fd)
    except OSError as exc:
        raise FilePublicationError(stage, published, exc) from exc
    finally:
        if fd is not None:
            os.close(fd)


# AGENT developer SHALL IMPLEMENT FUNCTION mkdir_durable.
def mkdir_durable(parent_fd, name):
    """Allocate one new directory exclusively and flush its parent."""
    _member_name(name)
    os.mkdir(name, mode=0o700, dir_fd=parent_fd)
    fsync_directory(parent_fd)
