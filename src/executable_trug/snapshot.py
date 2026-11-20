# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Capture, publish and freshly re-admit immutable definition snapshots.

Every ordinary execution uses this store. Capture follows explicit declarations,
never imports or registry contents.

Original developer: Arek Starr LLC.
Adaptation: only the conflict/reuse logic (read and fully verify the winner
before identical reuse); the manifest/tree implementation is new and no
exchange protocol is carried.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import uuid
from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Self

from trugs_tools import digest as sdk

from .admission import (
    DIGEST_RE,
    READ_LIMIT,
    V2_CITATIONS,
    AdmissionError,
    canonical_relative_path,
    is_pinned,
    resolve_within,
)
from .identity import IdentityError, bytes_sha256, parse_rail, rail_identity
from .json_codec import loads
from .program import MAX_GRAPH_BYTES, Program, ProgramError, load_program_bytes
from .storage import (
    StorageError,
    fsync_directory,
    open_directory_at,
    open_file_at,
    open_root_directory,
    rename_noreplace,
)


# AGENT developer SHALL DEFINE RECORD snapshot_error.
class SnapshotError(ValueError):
    """Capture, publication acknowledgement or fresh re-admission was refused."""

    def __init__(
        self,
        message: str,
        *,
        check: str | None = None,
        relative_path: str | None = None,
        expected: Any = None,
        observed: Any = None,
        missing_or_unreadable: str | None = None,
        candidate: dict | None = None,
        citations: tuple[str, ...] = (),
    ):
        self.citations = citations
        self.candidate = candidate
        self.message = message
        self.check = check
        self.relative_path = relative_path
        self.expected = expected
        self.observed = observed
        self.missing_or_unreadable = missing_or_unreadable
        evidence = {
            "check": check,
            "relative_path": relative_path,
            "expected": expected,
            "observed": observed,
            "missing_or_unreadable": missing_or_unreadable,
        }
        detail = ", ".join(
            f"{key}={value!r}" for key, value in evidence.items() if value is not None
        )
        super().__init__(f"{message}: {detail}" if detail else message)

    # AGENT developer SHALL IMPLEMENT FUNCTION with_context.
    def with_context(self, context: str) -> SnapshotError:
        """Add public-operation context without discarding check evidence."""
        return SnapshotError(
            f"{context}: {self.message}",
            check=self.check,
            relative_path=self.relative_path,
            expected=self.expected,
            observed=self.observed,
            missing_or_unreadable=self.missing_or_unreadable,
            candidate=self.candidate,
            citations=self.citations,
        )


# AGENT developer SHALL IMPLEMENT FUNCTION snapshot_refusal.
def _snapshot_refusal(exc, context, check, *, actions_v2=False, candidate=None):
    evidence = getattr(exc, "evidence", None) if actions_v2 else None
    citations = evidence.citations if evidence is not None else ()
    if actions_v2:
        citations = tuple(dict.fromkeys(citations + V2_CITATIONS))
    return SnapshotError(
        f"{context}: {exc}",
        check=evidence.check if evidence is not None else check,
        relative_path=evidence.relative_path if evidence is not None else ".",
        expected=evidence.expected if evidence is not None else None,
        observed=evidence.observed if evidence is not None else None,
        missing_or_unreadable=evidence.missing_or_unreadable
        if evidence is not None
        else getattr(exc, "reason", str(exc)),
        citations=citations,
        candidate=candidate,
    )


# AGENT developer SHALL IMPLEMENT FUNCTION snapshot_check.
@contextmanager
def _snapshot_check(check: str, relative_path: str):
    """Keep the failing operation and member on refusals before adding context."""
    try:
        yield
    except SnapshotError as exc:
        if exc.check is not None and exc.relative_path is not None:
            raise
        raise SnapshotError(
            exc.message,
            check=exc.check or check,
            relative_path=exc.relative_path or relative_path,
            expected=exc.expected,
            observed=exc.observed,
            missing_or_unreadable=exc.missing_or_unreadable or exc.message,
            citations=exc.citations,
        ) from exc
    except (AdmissionError, IdentityError) as exc:
        evidence = getattr(exc, "evidence", None)
        raise SnapshotError(
            "snapshot admission refused",
            check=evidence.check if evidence is not None else check,
            relative_path="tree/" + evidence.relative_path
            if evidence is not None
            else relative_path,
            citations=evidence.citations if evidence is not None else (),
            expected=evidence.expected if evidence is not None else None,
            observed=evidence.observed if evidence is not None else None,
            missing_or_unreadable=evidence.missing_or_unreadable
            if evidence is not None
            else str(exc),
        ) from exc
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        RecursionError,
        OverflowError,
    ) as exc:
        raise SnapshotError(
            "snapshot check refused",
            check=check,
            relative_path=relative_path,
            missing_or_unreadable=getattr(exc, "reason", str(exc)),
        ) from exc


# AGENT developer SHALL IMPLEMENT FUNCTION read_snapshot_file.
def _read_file(fd: int, path: str) -> bytes:
    with _snapshot_check("file_read", path), os.fdopen(os.dup(fd), "rb") as source:
        return source.read(READ_LIMIT + 1)


# AGENT developer SHALL IMPLEMENT FUNCTION close_snapshot_member.
def _close_member(fd: int, path: str) -> None:
    with _snapshot_check("descriptor_close", path):
        os.close(fd)


# AGENT developer SHALL IMPLEMENT FUNCTION open_snapshot_member.
def _open_member(parent_fd: int, name: str, path: str, *, is_file: bool) -> int:
    """Attach snapshot-relative location to no-follow storage refusals."""
    try:
        return (open_file_at if is_file else open_directory_at)(parent_fd, name)
    except OSError as exc:
        reason = getattr(exc, "reason", str(exc))
        try:
            info = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
        except OSError:
            pass
        else:
            if stat.S_ISLNK(info.st_mode):
                reason = "storage_symbolic_link"
        raise SnapshotError(
            "snapshot entry open refused",
            check="entry_type",
            relative_path=path,
            expected="regular_file" if is_file else "directory",
            missing_or_unreadable=reason,
        ) from exc


# AGENT developer SHALL IMPLEMENT FUNCTION resolve_snapshot_store.
def resolve_snapshot_store(
    snapshot_store: str | Path | None = None,
    *,
    environ: Mapping[str, str] | None = None,
) -> Path:
    """Select and retain an absolute store, ignoring relative XDG values."""

    with _snapshot_check("store_locator", "."):
        env = os.environ if environ is None else environ
        if snapshot_store is not None:
            selected = Path(snapshot_store)
            if not selected.is_absolute():
                raise SnapshotError("snapshot_store override must be absolute")
        else:
            xdg = env.get("XDG_DATA_HOME", "")
            if xdg and Path(xdg).is_absolute():
                selected = Path(xdg) / "executable-trug/snapshots"
            else:
                home = env.get("HOME", "")
                if not home or not Path(home).is_absolute():
                    raise SnapshotError("snapshot store requires an absolute HOME")
                selected = Path(home) / ".local/share/executable-trug/snapshots"
        return selected.resolve()


# AGENT developer SHALL IMPLEMENT FUNCTION ensure_store.
def _ensure_store(path: Path) -> int:
    """Create missing directories through pinned descriptors and flush parents."""

    with _snapshot_check("store_admission", "."):
        current = open_root_directory("/")
        try:
            for component in path.parts[1:]:
                try:
                    os.mkdir(component, mode=0o700, dir_fd=current)
                except FileExistsError:
                    pass
                else:
                    fsync_directory(current)
                following = open_directory_at(current, component)
                os.close(current)
                current = following
            observed = os.fstat(current)
            if observed.st_uid != os.getuid() or stat.S_IMODE(observed.st_mode) & 0o077:
                raise SnapshotError("snapshot store must be private to its owner")
            return current
        except BaseException:
            os.close(current)
            raise


# AGENT developer SHALL DEFINE RECORD snapshot_candidate.
@dataclass(frozen=True)
class SnapshotCandidate:
    """Writer-owned temporary capture; the caller must clean it after use."""

    snapshot_store: Path
    path: Path
    manifest: dict[str, Any]
    programs: Mapping[str, Program]
    actions_v2: bool = False

    @property
    # AGENT developer SHALL IMPLEMENT FUNCTION tree.
    def tree(self) -> Path:
        return self.path / "tree"

    # AGENT developer SHALL IMPLEMENT FUNCTION cleanup.
    def cleanup(self) -> None:
        """Remove only this unpublished writer's tree."""

        _remove_candidate(self.path)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args: object) -> None:
        self.cleanup()


# AGENT developer SHALL IMPLEMENT FUNCTION read_source.
def _read_source(root: Path, relative: str) -> tuple[bytes, bool]:
    """Resolve contained source links, then read one no-follow regular descriptor."""

    with _snapshot_check("file_read", "tree/" + relative):
        resolved = resolve_within(root, relative)
        parent = open_root_directory(str(resolved.parent))
        try:
            descriptor = open_file_at(parent, resolved.name)
        finally:
            os.close(parent)
        with os.fdopen(descriptor, "rb") as source:
            executable = bool(os.fstat(source.fileno()).st_mode & 0o111)
            data = source.read(READ_LIMIT + 1)
            if len(data) > READ_LIMIT:
                raise SnapshotError(f"source {relative} exceeds {READ_LIMIT} bytes")
            return data, executable


# AGENT developer SHALL IMPLEMENT FUNCTION capture_snapshot.
def capture_snapshot(
    entry_rail: Path,
    install_root: Path,
    snapshot_store: str | Path | None = None,
    *,
    actions_v2: bool = False,
) -> SnapshotCandidate:
    """Capture the exact declared closure and admit all rails against its copies.

    The entry buffer is selected once before allocation. Every child is parsed
    from its captured bytes; repeated paths share a single copy and all pins must
    agree. Failure removes only this invocation's temporary directory.
    """

    candidate: Path | None = None
    known = {"snapshot_id": None, "rail_id": None, "rail_path": None}
    try:
        with _snapshot_check("source_locator", "."):
            root = Path(install_root).resolve(strict=True)
            entry = Path(entry_rail)
            # Preserve a contained source symlink's declared location in the tree.
            if not entry.is_absolute():
                entry = Path.cwd() / entry
            relative = canonical_relative_path(entry.relative_to(root).as_posix())
        known["rail_path"] = relative
        selected, executable = _read_source(root, relative)
        store = resolve_snapshot_store(snapshot_store)
        store_fd = _ensure_store(store)
        try:
            name = ".tmp-" + uuid.uuid4().hex
            with _snapshot_check("candidate_allocate", "."):
                os.mkdir(name, mode=0o700, dir_fd=store_fd)
        finally:
            with _snapshot_check("store_close", "."):
                os.close(store_fd)
        candidate = store / name
        tree = candidate / "tree"
        with _snapshot_check("candidate_tree_allocate", "tree"):
            tree.mkdir(mode=0o700)
        files: dict[str, dict[str, Any]] = {}
        buffers: dict[str, bytes] = {}
        pins: dict[str, str] = {}
        rails: dict[str, dict[str, Any]] = {}
        documents: dict[str, bytes] = {}
        copied_inodes: set[tuple[int, int]] = set()
        directory_paths: dict[tuple[int, int], str] = {}

        def copy(path: str, source: bytes | None = None, mode: bool = False) -> bytes:
            with _snapshot_check("capture_file", "tree/" + path):
                path = canonical_relative_path(path)
                if path in buffers:
                    return buffers[path]
                if any(
                    path.startswith(other + "/") or other.startswith(path + "/")
                    for other in files
                ):
                    raise SnapshotError(f"file/directory collision at {path}")
                if source is None:
                    source, mode = _read_source(root, path)
                destination = tree / path
                destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                for directory in destination.parents:
                    if directory == tree:
                        break
                    observed = directory.stat()
                    inode = (observed.st_dev, observed.st_ino)
                    spelling = directory.relative_to(tree).as_posix()
                    if inode in directory_paths and directory_paths[inode] != spelling:
                        raise SnapshotError(f"filesystem directory alias at {spelling}")
                    directory_paths[inode] = spelling
                # Exclusive creation detects aliases on the destination filesystem.
                with destination.open("xb") as output:
                    output.write(source)
                    observed = os.fstat(output.fileno())
                    inode = (observed.st_dev, observed.st_ino)
                    if observed.st_nlink != 1 or inode in copied_inodes:
                        raise SnapshotError(f"filesystem alias at {path}")
                    copied_inodes.add(inode)
                with _snapshot_check("file_read", "tree/" + path):
                    copied = destination.read_bytes()
                if copied != source:
                    raise SnapshotError(f"copied bytes differ for {path}")
                files[path] = {
                    "path": path,
                    "sha256": bytes_sha256(copied),
                    "size": len(copied),
                    "executable": mode,
                }
                buffers[path] = copied
                return copied

        copy(relative, selected, executable)
        # Explicit DFS frames avoid limiting declared rail depth to Python's stack.
        active: list[str] = []
        pending: list[tuple[str, bool]] = [(relative, False)]
        while pending:
            path, leaving = pending.pop()
            if leaving:
                active.pop()
                continue
            with _snapshot_check("rail_capture", "tree/" + path):
                if path in active:
                    raise SnapshotError(
                        "child rail cycle: " + " -> ".join(active + [path])
                    )
                if path in rails:
                    continue
                source = buffers[path]
                if len(source) > MAX_GRAPH_BYTES:
                    raise SnapshotError(f"rail {path} exceeds {MAX_GRAPH_BYTES} bytes")
                document = parse_rail(source)
                identity = rail_identity(document, files[path]["sha256"])
                if path == relative:
                    known["rail_id"] = identity.rail_id
                rails[path] = {
                    "path": path,
                    "rail_id": identity.rail_id,
                    "rail_l1": identity.rail_l1,
                }
                documents[path] = source
                children = []
                if not isinstance(document.get("nodes"), list) or any(
                    not isinstance(node, dict) for node in document["nodes"]
                ):
                    raise SnapshotError(
                        f"rail {path} nodes must be an array of objects"
                    )
                for node in document.get("nodes", []):
                    properties = node.get("properties") or {}
                    if not isinstance(properties, dict):
                        raise SnapshotError(
                            f"rail {path} node properties must be an object"
                        )
                    child = (
                        node.get("type") == "DATA"
                        and properties.get("usage") == "child_rail"
                    )
                    if not is_pinned(node):
                        if child:
                            raise SnapshotError(
                                f"child rail {node.get('id')} has no path"
                            )
                        continue
                    declared = canonical_relative_path(properties.get("path"))
                    if child and declared in active + [path]:
                        raise SnapshotError(
                            "child rail cycle: "
                            + " -> ".join(active + [path, declared])
                        )
                    pin = properties.get("digest")
                    if not isinstance(pin, str) or not DIGEST_RE.fullmatch(pin):
                        raise SnapshotError(f"invalid pin for {declared}")
                    if declared in pins and pins[declared] != pin:
                        raise SnapshotError(f"conflicting pins for {declared}")
                    pins[declared] = pin
                    copy(declared)
                    if files[declared]["sha256"] != pin:
                        raise SnapshotError(f"pin mismatch for {declared}")
                    if child:
                        children.append(declared)
                active.append(path)
                pending.append((path, True))
                pending.extend((child, False) for child in reversed(children))

        # Admission must judge selected executable metadata, not temporary modes.
        for path, metadata in files.items():
            (tree / path).chmod(0o700 if metadata["executable"] else 0o600)
        programs = {}
        for path in sorted(rails):
            with _snapshot_check("rail_admission", "tree/" + path):
                programs[path] = load_program_bytes(
                    documents[path],
                    tree / path,
                    tree,
                    **({"actions_v2": True} if actions_v2 else {}),
                )
        manifest = {
            "format": "executable-trug.snapshot.v1",
            "identity_profile": "trugs-tools/2.2.0:tci1:content_address+L1",
            "entry_rail": relative,
            "files": [files[path] for path in sorted(files)],
            "rails": [rails[path] for path in sorted(rails)],
        }
        return SnapshotCandidate(store, candidate, manifest, programs, actions_v2)
    except SnapshotError as exc:
        if actions_v2 and not exc.citations:
            exc.citations = (
                "SPEC/SPEC-261003-snapshot-identity-pinning.md §§2–5",
                "SPEC/SPEC-261005-actions-gates-and-step-protocol.md §§2,5",
            )
        if actions_v2:
            exc.citations = tuple(dict.fromkeys(exc.citations + V2_CITATIONS))
        exc.candidate = known
        if candidate is not None:
            try:
                shutil.rmtree(candidate)
            except OSError:
                pass
        raise exc.with_context("snapshot capture refused") from exc
    except (
        OSError,
        ValueError,
        AdmissionError,
        IdentityError,
        ProgramError,
        StorageError,
    ) as exc:
        if candidate is not None:
            try:
                shutil.rmtree(candidate)
            except OSError:
                pass  # Preserve the refusal even if private staging cleanup fails.
        raise _snapshot_refusal(
            exc,
            "snapshot capture refused",
            "snapshot_capture",
            actions_v2=actions_v2,
            candidate=known,
        ) from exc


# AGENT developer SHALL IMPLEMENT FUNCTION remove_candidate.
def _remove_candidate(path: Path) -> None:
    """Restore permissions only on this writer's unpublished tree."""
    if not path.exists():
        return
    for directory, _, _ in os.walk(path, followlinks=False):
        os.chmod(directory, 0o700)
    shutil.rmtree(path)


# AGENT developer SHALL DEFINE RECORD published_snapshot.
@dataclass(frozen=True)
class PublishedSnapshot:
    snapshot_store: Path
    snapshot_id: str
    manifest: dict[str, Any]
    programs: Mapping[str, Program]

    @property
    # AGENT developer SHALL IMPLEMENT FUNCTION path.
    def path(self) -> Path:
        return self.snapshot_store / self.snapshot_id

    @property
    # AGENT developer SHALL IMPLEMENT FUNCTION tree.
    def tree(self) -> Path:
        return self.path / "tree"


# AGENT developer SHALL IMPLEMENT FUNCTION check_manifest.
def _check_manifest(manifest: Any) -> tuple[dict, dict]:
    with _snapshot_check("manifest_schema", "manifest.json"):
        if not isinstance(manifest, dict) or set(manifest) != {
            "format",
            "identity_profile",
            "entry_rail",
            "files",
            "rails",
        }:
            raise SnapshotError("manifest closed schema mismatch")
        if (
            manifest["format"] != "executable-trug.snapshot.v1"
            or manifest["identity_profile"]
            != "trugs-tools/2.2.0:tci1:content_address+L1"
        ):
            raise SnapshotError("unsupported manifest format or identity profile")
        canonical_relative_path(manifest["entry_rail"])
        maps = []
        for field, keys in (
            ("files", {"path", "sha256", "size", "executable"}),
            ("rails", {"path", "rail_id", "rail_l1"}),
        ):
            entries = manifest[field]
            if not isinstance(entries, list) or not entries:
                raise SnapshotError(f"manifest {field} must be a nonempty array")
            paths = []
            for item in entries:
                if not isinstance(item, dict) or set(item) != keys:
                    raise SnapshotError(f"manifest {field} closed schema mismatch")
                paths.append(canonical_relative_path(item["path"]))
                if field == "files":
                    if (
                        type(item["size"]) is not int
                        or not 0 <= item["size"] <= READ_LIMIT
                        or type(item["executable"]) is not bool
                        or not isinstance(item["sha256"], str)
                        or not DIGEST_RE.fullmatch(item["sha256"])
                    ):
                        raise SnapshotError(f"invalid file metadata at {item['path']}")
                elif any(not isinstance(item[k], str) for k in ("rail_id", "rail_l1")):
                    raise SnapshotError(f"invalid rail identity at {item['path']}")
            if paths != sorted(set(paths)):
                raise SnapshotError(f"manifest {field} paths must be unique and sorted")
            maps.append(dict(zip(paths, entries)))
        files, rails = maps
        if manifest["entry_rail"] not in rails or not rails.keys() <= files.keys():
            raise SnapshotError("manifest rail/file membership mismatch")
        return files, rails


# AGENT developer SHALL IMPLEMENT FUNCTION read_snapshot_tree.
def _read_tree(root_fd: int, files: dict) -> dict[str, bytes]:
    """Inventory and read through no-follow descriptors, including implied dirs."""
    expected = {"manifest.json", "tree"}
    modes = {"manifest.json": 0o444, "tree": 0o555}
    directories = {"tree"}
    file_paths = {"manifest.json", *("tree/" + path for path in files)}
    for path, item in files.items():
        member = "tree/" + path
        expected.add(member)
        modes[member] = 0o555 if item["executable"] else 0o444
        for parent in Path(member).parents:
            if str(parent) != ".":
                expected.add(parent.as_posix())
                directories.add(parent.as_posix())
                modes[parent.as_posix()] = 0o555
    if any("tree/" + path in directories for path in files):
        raise SnapshotError(
            "manifest file/directory collision",
            check="inventory",
            relative_path="manifest.json",
            expected="distinct file/directory paths",
            observed=sorted(
                "tree/" + path for path in files if "tree/" + path in directories
            ),
        )
    observed = set()
    buffers = {}
    with _snapshot_check("directory_read", "."):
        pending = [(os.dup(root_fd), "")]
    try:
        while pending:
            parent_fd, prefix = pending.pop()
            try:
                with _snapshot_check("directory_read", prefix.rstrip("/") or "."):
                    names = os.listdir(parent_fd)
                for name in names:
                    path = prefix + name
                    observed.add(path)
                    if path not in expected:
                        raise SnapshotError(
                            f"extra snapshot entry at {path}",
                            check="inventory",
                            relative_path=path,
                            expected="absent",
                            observed="present",
                        )
                    is_file = path in file_paths
                    fd = _open_member(parent_fd, name, path, is_file=is_file)
                    try:
                        with _snapshot_check("entry_metadata", path):
                            info = os.fstat(fd)
                        if stat.S_IMODE(info.st_mode) != modes[path]:
                            raise SnapshotError(
                                f"snapshot mode mismatch at {path}",
                                check="entry_mode",
                                relative_path=path,
                                expected=modes[path],
                                observed=stat.S_IMODE(info.st_mode),
                            )
                        if is_file:
                            if info.st_nlink != 1:
                                raise SnapshotError(
                                    f"snapshot link count mismatch at {path}",
                                    check="file_link_count",
                                    relative_path=path,
                                    expected=1,
                                    observed=info.st_nlink,
                                )
                            data = _read_file(fd, path)
                            if path != "manifest.json":
                                item = files[path[5:]]
                                for check, expected_value, observed_value in (
                                    ("file_size", item["size"], len(data)),
                                    ("file_sha256", item["sha256"], bytes_sha256(data)),
                                ):
                                    if observed_value != expected_value:
                                        raise SnapshotError(
                                            f"snapshot bytes/size mismatch at {path}",
                                            check=check,
                                            relative_path=path,
                                            expected=expected_value,
                                            observed=observed_value,
                                        )
                                buffers[path[5:]] = data
                        else:
                            with _snapshot_check("directory_read", path):
                                pending.append((os.dup(fd), path + "/"))
                    finally:
                        _close_member(fd, path)
            finally:
                _close_member(parent_fd, prefix.rstrip("/") or ".")
        if observed != expected:
            raise SnapshotError(
                f"missing snapshot entries: {sorted(expected - observed)}",
                check="inventory",
                relative_path=min(expected - observed),
                expected=sorted(expected),
                observed=sorted(observed),
                missing_or_unreadable="missing",
            )
        return buffers
    finally:
        for fd, prefix in pending:
            _close_member(fd, prefix.rstrip("/") or ".")


# AGENT developer SHALL IMPLEMENT FUNCTION admit_snapshot_rails.
def _admit_rails(
    manifest: dict,
    files: dict,
    rails: dict,
    buffers: dict,
    tree: Path,
    *,
    actions_v2: bool = False,
) -> dict:
    pending = [(manifest["entry_rail"], False)]
    active = []
    seen = set()
    declared = {manifest["entry_rail"]}
    programs = {}
    while pending:
        path, leaving = pending.pop()
        if leaving:
            active.pop()
            continue
        if path in active:
            raise SnapshotError(
                f"child rail cycle at {path}",
                check="child_cycle",
                relative_path="tree/" + path,
                expected="acyclic",
                observed=active + [path],
            )
        if path in seen:
            continue
        if path not in rails:
            raise SnapshotError(
                f"undeclared manifest rail at {path}",
                check="rail_membership",
                relative_path="tree/" + path,
                expected="declared rail",
                observed="missing",
            )
        with _snapshot_check("rail_identity", "tree/" + path):
            document = parse_rail(buffers[path])
            identity = rail_identity(document, files[path]["sha256"])
            item = rails[path]
            verification = sdk.verify(document, item["rail_l1"], layer="L1")
        for check, expected_value, observed_value in (
            ("rail_id", item["rail_id"], identity.rail_id),
            ("rail_l1", item["rail_l1"], identity.rail_l1),
            (
                "rail_l1_verify",
                True,
                verification.get("match")
                if isinstance(verification, dict)
                else verification,
            ),
        ):
            if observed_value != expected_value or (
                check == "rail_l1_verify" and observed_value is not True
            ):
                raise SnapshotError(
                    f"snapshot rail identity mismatch at {path}",
                    check=check,
                    relative_path="tree/" + path,
                    expected=expected_value,
                    observed=observed_value,
                )
        with _snapshot_check("rail_admission", "tree/" + path):
            programs[path] = load_program_bytes(
                buffers[path],
                tree / path,
                tree,
                **({"actions_v2": True} if actions_v2 else {}),
            )
        children = []
        for node in document["nodes"]:
            properties = node.get("properties") or {}
            child = node["type"] == "DATA" and properties.get("usage") == "child_rail"
            if not is_pinned(node):
                if child:
                    raise SnapshotError(
                        f"child rail {node['id']} has no path at {path}",
                        check="child_path",
                        relative_path="tree/" + path,
                        expected="pinned path",
                        observed="missing",
                    )
                continue
            with _snapshot_check("declaration_path", "tree/" + path):
                dependency = canonical_relative_path(properties["path"])
            if (
                dependency not in files
                or properties.get("digest") != files[dependency]["sha256"]
            ):
                raise SnapshotError(
                    f"declaration/pin mismatch at {path}: {dependency}",
                    check="declaration_pin",
                    relative_path="tree/" + dependency,
                    expected=properties.get("digest"),
                    observed=files.get(dependency, {}).get("sha256"),
                    missing_or_unreadable="missing"
                    if dependency not in files
                    else None,
                )
            declared.add(dependency)
            if child:
                children.append(dependency)
        seen.add(path)
        active.append(path)
        pending.append((path, True))
        pending.extend((child, False) for child in reversed(children))
    if declared != files.keys() or seen != rails.keys():
        raise SnapshotError(
            "snapshot declaration/manifest inventory mismatch",
            check="declaration_inventory",
            relative_path="manifest.json",
            expected={"files": sorted(declared), "rails": sorted(seen)},
            observed={"files": sorted(files), "rails": sorted(rails)},
        )
    return programs


# AGENT developer SHALL IMPLEMENT FUNCTION verify_snapshot_path.
def _verify_path(
    path: Path,
    snapshot_id: str,
    expected: bytes | None = None,
    *,
    actions_v2: bool = False,
) -> tuple[dict, dict]:
    try:
        root_fd = open_root_directory(str(path))
    except OSError as exc:
        raise SnapshotError(
            "snapshot root open refused",
            check="entry_type",
            relative_path=".",
            expected="directory",
            missing_or_unreadable=getattr(exc, "reason", str(exc)),
        ) from exc
    try:
        with _snapshot_check("entry_metadata", "."):
            mode = stat.S_IMODE(os.fstat(root_fd).st_mode)
        if mode != 0o555:
            raise SnapshotError(
                "snapshot root mode mismatch",
                check="entry_mode",
                relative_path=".",
                expected=0o555,
                observed=mode,
            )
        fd = _open_member(root_fd, "manifest.json", "manifest.json", is_file=True)
        try:
            data = _read_file(fd, "manifest.json")
        finally:
            _close_member(fd, "manifest.json")
        try:
            manifest = loads(data.decode("utf-8"), reject_duplicates=True)
            files, rails = _check_manifest(manifest)
            canonical = sdk.canonical_encoding(manifest)
            address = sdk.content_address(manifest)
        except (ValueError, TypeError, KeyError, RecursionError, OverflowError) as exc:
            raise SnapshotError(
                "snapshot manifest refused",
                check="manifest_schema",
                relative_path="manifest.json",
                missing_or_unreadable=str(exc),
            ) from exc
        if canonical != data:
            raise SnapshotError(
                "canonical manifest/address mismatch",
                check="manifest_encoding",
                relative_path="manifest.json",
                expected=bytes_sha256(canonical),
                observed=bytes_sha256(data),
            )
        if address != snapshot_id:
            raise SnapshotError(
                "canonical manifest/address mismatch",
                check="snapshot_id",
                relative_path="manifest.json",
                expected=snapshot_id,
                observed=address,
            )
        if expected is not None and data != expected:
            raise SnapshotError(
                "published manifest differs from candidate",
                check="candidate_manifest",
                relative_path="manifest.json",
                expected=bytes_sha256(expected),
                observed=bytes_sha256(data),
            )
        buffers = _read_tree(root_fd, files)
        return manifest, _admit_rails(
            manifest,
            files,
            rails,
            buffers,
            path / "tree",
            actions_v2=actions_v2,
        )
    finally:
        _close_member(root_fd, ".")


# AGENT developer SHALL IMPLEMENT FUNCTION readmit_snapshot.
def readmit_snapshot(
    snapshot_store: Path | str, snapshot_id: str, *, actions_v2: bool = True
) -> PublishedSnapshot:
    """Verify retained v2 definitions; the compatibility keyword selects nothing."""
    if actions_v2 is not True:
        raise SnapshotError(
            "actions_v2 accepts only True",
            check="invalid_actions_v2",
            relative_path=".",
            expected=True,
            observed=actions_v2,
        )
    return _readmit_retained_snapshot(snapshot_store, snapshot_id, actions_v2=True)


# AGENT developer SHALL IMPLEMENT FUNCTION readmit_retained_snapshot.
def _readmit_retained_snapshot(
    snapshot_store: Path | str, snapshot_id: str, *, actions_v2: bool = False
) -> PublishedSnapshot:
    """Fresh, read-only check of a retained locator; never consult defaults/install."""
    try:
        with _snapshot_check("snapshot_locator", "."):
            store = Path(snapshot_store)
            if not store.is_absolute() or not re.fullmatch(
                r"tci1-sha256-[0-9a-f]{64}", snapshot_id
            ):
                raise SnapshotError(
                    "invalid retained snapshot locator",
                    check="snapshot_locator",
                    relative_path=".",
                    expected="absolute store and tci1 snapshot id",
                    observed={"snapshot_store": str(store), "snapshot_id": snapshot_id},
                )
        manifest, programs = _verify_path(
            store / snapshot_id,
            snapshot_id,
            actions_v2=actions_v2,
        )
        return PublishedSnapshot(store, snapshot_id, manifest, programs)
    except SnapshotError as exc:
        if actions_v2:
            exc.citations = tuple(dict.fromkeys(exc.citations + V2_CITATIONS))
        raise exc.with_context(
            f"snapshot re-admission refused for {snapshot_id}"
        ) from exc
    except (
        AdmissionError,
        IdentityError,
        ProgramError,
        OSError,
        ValueError,
        TypeError,
        KeyError,
        RecursionError,
        OverflowError,
    ) as exc:
        raise _snapshot_refusal(
            exc,
            f"snapshot re-admission refused for {snapshot_id}",
            "snapshot_readmission",
            actions_v2=actions_v2,
        ) from exc


# AGENT developer SHALL IMPLEMENT FUNCTION prepare_snapshot.
def _prepare(candidate: SnapshotCandidate, manifest_bytes: bytes) -> None:
    with (
        _snapshot_check("manifest_write", "manifest.json"),
        (candidate.path / "manifest.json").open("xb") as output,
    ):
        output.write(manifest_bytes)
        output.flush()
        os.fchmod(output.fileno(), 0o444)
        os.fsync(output.fileno())
    for item in candidate.manifest["files"]:
        with _snapshot_check("file_prepare", "tree/" + item["path"]):
            fd = os.open(candidate.tree / item["path"], os.O_RDONLY | os.O_NOFOLLOW)
            try:
                os.fchmod(fd, 0o555 if item["executable"] else 0o444)
                os.fsync(fd)
            finally:
                os.close(fd)

    def unreadable_directory(exc: OSError) -> None:
        relative = Path(exc.filename).relative_to(candidate.path).as_posix()
        with _snapshot_check("directory_read", relative):
            raise exc

    for directory, _, _ in os.walk(
        candidate.path, topdown=False, onerror=unreadable_directory
    ):
        relative = Path(directory).relative_to(candidate.path).as_posix()
        with _snapshot_check("directory_prepare", relative):
            fd = open_root_directory(directory)
            try:
                os.fchmod(fd, 0o555)
                fsync_directory(fd)
            finally:
                os.close(fd)


# AGENT developer SHALL IMPLEMENT FUNCTION publish_snapshot.
def publish_snapshot(candidate: SnapshotCandidate) -> PublishedSnapshot:
    """Publish or verify an identical winner, flushing the store before success.

    A flush failure is a start refusal even after visibility. Never repair an
    occupied id, nor remove any tree other than this writer's private candidate.
    """
    snapshot_id = None
    try:
        with _snapshot_check("manifest_schema", "manifest.json"):
            _check_manifest(candidate.manifest)
            encoded = sdk.canonical_encoding(candidate.manifest)
            snapshot_id = sdk.content_address(candidate.manifest)
        _prepare(candidate, encoded)
        _verify_path(
            candidate.path,
            snapshot_id,
            encoded,
            **({"actions_v2": True} if candidate.actions_v2 else {}),
        )
        with _snapshot_check("store_open", "."):
            store_fd = open_root_directory(str(candidate.snapshot_store))
        try:
            with _snapshot_check("snapshot_rename", "."):
                try:
                    rename_noreplace(
                        candidate.path.name, store_fd, snapshot_id, store_fd
                    )
                except StorageError as exc:
                    if exc.reason != "destination_occupied":
                        raise
            # Read the visible winner even when this writer won. No cache/admission
            # result compiled at a temporary pathname is returned to the caller.
            manifest, programs = _verify_path(
                candidate.snapshot_store / snapshot_id,
                snapshot_id,
                encoded,
                **({"actions_v2": True} if candidate.actions_v2 else {}),
            )
            with _snapshot_check("store_fsync", "."):
                fsync_directory(store_fd)
        finally:
            with _snapshot_check("store_close", "."):
                os.close(store_fd)
        return PublishedSnapshot(
            candidate.snapshot_store, snapshot_id, manifest, programs
        )
    except SnapshotError as exc:
        if candidate.actions_v2:
            exc.citations = tuple(dict.fromkeys(exc.citations + V2_CITATIONS))
        raise exc.with_context(
            f"snapshot publication refused for {snapshot_id or candidate.path}"
        ) from exc
    except (
        AdmissionError,
        IdentityError,
        ProgramError,
        OSError,
        ValueError,
        TypeError,
        KeyError,
        RecursionError,
        OverflowError,
    ) as exc:
        raise _snapshot_refusal(
            exc,
            f"snapshot publication refused for {snapshot_id or candidate.path}",
            "snapshot_publication",
            actions_v2=candidate.actions_v2,
        ) from exc
    finally:
        try:
            candidate.cleanup()
        except OSError:
            pass  # Private staging cleanup is best effort; never repair the winner.


# AGENT developer SHALL IMPLEMENT FUNCTION compare_snapshot_files.
def compare_snapshot_files(binding):
    """Compare captured names and bytes once before invoking a step."""
    root = Path(binding["snapshot_store"]) / binding["snapshot_id"]
    relative = "manifest.json"
    try:
        manifest = loads((root / relative).read_text(encoding="utf-8"))
        expected = {f["path"]: f["sha256"] for f in manifest["files"]}
        tree = root / "tree"
        actual = set()
        for directory, _, names in os.walk(tree):
            actual.update(
                (Path(directory) / name).relative_to(tree).as_posix() for name in names
            )
        for relative in sorted(expected.keys() - actual):
            raise SnapshotError(
                "captured file missing",
                check="file_missing",
                relative_path="tree/" + relative,
                expected=expected[relative],
                missing_or_unreadable="missing",
            )
        for relative in sorted(actual - expected.keys()):
            raise SnapshotError(
                "captured file added",
                check="file_added",
                relative_path="tree/" + relative,
                observed="added",
            )
        for relative, digest in expected.items():
            observed = bytes_sha256((tree / relative).read_bytes())
            if observed != digest:
                raise SnapshotError(
                    "captured file changed",
                    check="file_digest",
                    relative_path="tree/" + relative,
                    expected=digest,
                    observed=observed,
                )
    except SnapshotError:
        raise
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise SnapshotError(
            "captured file could not be read",
            check="file_read",
            relative_path=relative,
            missing_or_unreadable=str(exc),
        ) from exc
