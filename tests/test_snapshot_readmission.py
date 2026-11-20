# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Fresh snapshot inventory/identity/admission checks without installation fallback."""

import json
import os
import re

import pytest
from test_snapshot_capture import _data, _write
from trugs_tools import digest as sdk

from executable_trug import snapshot
from executable_trug.identity import bytes_sha256, rail_identity


@pytest.fixture(autouse=True)
def _restore_test_directory_modes(tmp_path):
    yield
    # These are this test's trees; release readonly modes for pytest's cleanup.
    for directory, _, _ in os.walk(tmp_path, followlinks=False):
        os.chmod(directory, 0o700)


def _publish(pinned_graph):
    entry, root = pinned_graph
    document = json.loads(entry.read_text())
    child = root / "child.json"
    child.write_bytes(entry.read_bytes())
    _data(document, "child", child.name, bytes_sha256(child.read_bytes()), child=True)
    data = root / "data.bin"
    data.write_bytes(b"opaque\x00\xff")
    _data(document, "opaque", data.name, bytes_sha256(data.read_bytes()))
    _write(entry, document)
    return snapshot.publish_snapshot(
        snapshot.capture_snapshot(entry, root, root / "store")
    )


def _edit(path, data):
    path.chmod(0o644)
    path.write_bytes(data)
    path.chmod(0o444)


FAULTS = [
    "rail_whitespace",
    "program_bytes",
    "data_bytes",
    "child_bytes",
    "missing_file",
    "extra_file",
    "extra_directory",
    "missing_directory",
    "file_symlink",
    "hard_link",
    "directory_symlink",
    "manifest_bytes",
    "manifest_noncanonical",
    "manifest_duplicate",
    "manifest_mode",
    "file_mode",
    "directory_mode",
    "root_mode",
    "fifo",
    "missing_snapshot",
]


# AGENT SHALL VALIDATE RECORD snapshot SUBJECT_TO INTERFACE fault_matrix.
@pytest.mark.parametrize("fault", FAULTS)
def test_snapshot_fault_matrix(pinned_graph, fault):
    published = _publish(pinned_graph)
    assert snapshot._readmit_retained_snapshot(
        published.snapshot_store, published.snapshot_id
    ).programs
    root = published.path
    tree = published.tree
    entry, install = pinned_graph
    program = next(
        item for item in published.manifest["files"] if item["path"].endswith(".py")
    )
    target = tree / program["path"]
    manifest = root / "manifest.json"
    if fault == "rail_whitespace":
        _edit(tree / entry.name, (tree / entry.name).read_bytes() + b"\n")
    elif fault == "program_bytes":
        _edit(target, b"changed program")
    elif fault == "data_bytes":
        _edit(tree / "data.bin", b"different data")
    elif fault == "child_bytes":
        _edit(tree / "child.json", b"different child")
    elif fault in {"missing_file", "file_symlink", "hard_link", "fifo"}:
        target.parent.chmod(0o755)
        target.unlink()
        if fault == "file_symlink":
            target.symlink_to(install / program["path"])
        elif fault == "hard_link":
            # Match bytes and mode so only the link-count guard detects it.
            original = install / program["path"]
            original.chmod(0o444)
            os.link(original, target)
        elif fault == "fifo":
            os.mkfifo(target, mode=0o444)
        target.parent.chmod(0o555)
    elif fault in {"extra_file", "extra_directory"}:
        tree.chmod(0o755)
        if fault == "extra_file":
            (tree / "extra").write_bytes(b"unexpected")
            (tree / "extra").chmod(0o444)
        else:
            (tree / "__pycache__").mkdir(mode=0o555)
        tree.chmod(0o555)
    elif fault in {"missing_directory", "directory_symlink"}:
        directory = target.parent
        tree.chmod(0o755)
        moved = install / "removed-directory"
        directory.chmod(0o755)
        directory.rename(moved)
        moved.chmod(0o555)
        if fault == "directory_symlink":
            directory.symlink_to(moved, target_is_directory=True)
        tree.chmod(0o555)
    elif fault.startswith("manifest_"):
        if fault == "manifest_mode":
            manifest.chmod(0o644)
        elif fault == "manifest_noncanonical":
            _edit(manifest, manifest.read_bytes() + b"\n")
        elif fault == "manifest_duplicate":
            _edit(manifest, b'{"format":"duplicate",' + manifest.read_bytes()[1:])
        else:
            _edit(manifest, b"{}")
    elif fault == "file_mode":
        target.chmod(0o644)
    elif fault == "directory_mode":
        target.parent.chmod(0o755)
    elif fault == "root_mode":
        root.chmod(0o755)
    elif fault == "missing_snapshot":
        root.chmod(0o755)
        root.rename(install / "removed-snapshot")
        (install / "removed-snapshot").chmod(0o555)
    with pytest.raises(snapshot.SnapshotError) as refused:
        snapshot._readmit_retained_snapshot(
            published.snapshot_store, published.snapshot_id
        )
    assert refused.value.check is not None
    assert refused.value.relative_path is not None
    assert refused.value.check in str(refused.value)
    assert refused.value.relative_path in str(refused.value)
    # All installed bytes are still available; they must not repair the fault.
    assert entry.exists()


# AGENT SHALL VALIDATE RECORD snapshot SUBJECT_TO INTERFACE retained_read_only.
def test_retained_snapshot_continue_needs_no_new_snapshot_write(
    pinned_graph, monkeypatch
):
    published = _publish(pinned_graph)
    entry, root = pinned_graph
    entry.unlink()
    monkeypatch.setenv("XDG_DATA_HOME", str(root / "changed-default"))
    published.snapshot_store.chmod(0o500)
    before = {
        path: (path.stat().st_mtime_ns, path.stat().st_mode)
        for path in published.path.rglob("*")
    }

    def forbidden(*args, **kwargs):
        raise AssertionError("retained admission attempted a snapshot write")

    monkeypatch.setattr(snapshot, "capture_snapshot", forbidden)
    monkeypatch.setattr(snapshot, "publish_snapshot", forbidden)
    monkeypatch.setattr(snapshot, "_ensure_store", forbidden)
    monkeypatch.setattr(snapshot, "fsync_directory", forbidden)
    monkeypatch.setattr(os, "mkdir", forbidden)
    monkeypatch.setattr(os, "chmod", forbidden)
    monkeypatch.setattr(os, "fchmod", forbidden)
    admitted = snapshot._readmit_retained_snapshot(
        published.snapshot_store, published.snapshot_id
    )
    assert admitted.programs[entry.name].source_path == published.tree / entry.name
    assert admitted.programs[entry.name].rail_bytes_sha256 == bytes_sha256(
        (published.tree / entry.name).read_bytes()
    )
    assert {
        path: (path.stat().st_mtime_ns, path.stat().st_mode)
        for path in published.path.rglob("*")
    } == before
    # Recheck every time; a prior successful admission is never a cache.
    target = published.tree / "data.bin"
    monkeypatch.undo()
    _edit(target, b"later corruption")
    with pytest.raises(snapshot.SnapshotError, match="bytes/size"):
        snapshot._readmit_retained_snapshot(
            published.snapshot_store, published.snapshot_id
        )


@pytest.mark.parametrize(
    "fault",
    [
        "extra_key",
        "bool_size",
        "int_executable",
        "reverse",
        "duplicate",
        "bad_path",
        "bad_profile",
        "extra_file",
        "extra_rail",
        "wrong_rail_id",
        "wrong_l1",
        "omitted_child",
    ],
)
# AGENT SHALL VALIDATE RECORD snapshot SUBJECT_TO INTERFACE manifest_schema.
def test_addressed_manifest_still_requires_schema_and_declarations(pinned_graph, fault):
    published = _publish(pinned_graph)
    manifest = published.manifest
    if fault == "extra_key":
        manifest["extra"] = None
    elif fault == "bool_size":
        manifest["files"][0]["size"] = True
    elif fault == "int_executable":
        manifest["files"][0]["executable"] = 0
    elif fault == "reverse":
        manifest["files"].reverse()
    elif fault == "duplicate":
        manifest["files"].append(manifest["files"][-1])
    elif fault == "bad_path":
        manifest["files"][0]["path"] = "../outside"
    elif fault == "bad_profile":
        manifest["identity_profile"] = "unsupported"
    elif fault == "omitted_child":
        manifest["rails"] = [
            item for item in manifest["rails"] if item["path"] != "child.json"
        ]
    elif fault in {"wrong_rail_id", "wrong_l1"}:
        key = "rail_id" if fault == "wrong_rail_id" else "rail_l1"
        manifest["rails"][0][key] = "incorrect identity"
    else:
        if fault == "extra_file":
            path = "unreferenced.bin"
            data = b"undeclared"
        else:
            path = "unreferenced.json"
            data = (published.tree / "child.json").read_bytes()
            identity = rail_identity(json.loads(data), bytes_sha256(data))
            manifest["rails"].append(
                {"path": path, "rail_id": identity.rail_id, "rail_l1": identity.rail_l1}
            )
        published.tree.chmod(0o755)
        (published.tree / path).write_bytes(data)
        (published.tree / path).chmod(0o444)
        published.tree.chmod(0o555)
        manifest["files"].append(
            {
                "path": path,
                "sha256": bytes_sha256(data),
                "size": len(data),
                "executable": False,
            }
        )
        manifest["files"].sort(key=lambda item: item["path"])
        manifest["rails"].sort(key=lambda item: item["path"])
    _edit(published.path / "manifest.json", sdk.canonical_encoding(manifest))
    snapshot_id = sdk.content_address(manifest)
    published.path.rename(published.snapshot_store / snapshot_id)
    with pytest.raises(snapshot.SnapshotError):
        snapshot._readmit_retained_snapshot(published.snapshot_store, snapshot_id)


# AGENT SHALL VALIDATE RECORD snapshot SUBJECT_TO INTERFACE rail_readmission.
def test_every_rail_is_freshly_admitted(pinned_graph, monkeypatch):
    published = _publish(pinned_graph)
    original = snapshot.load_program_bytes
    paths = []

    def admit(source, path, tree):
        paths.append(path.relative_to(tree).as_posix())
        if path.name == "child.json":
            raise snapshot.ProgramError("child admission sentinel")
        return original(source, path, tree)

    monkeypatch.setattr(snapshot, "load_program_bytes", admit)
    with pytest.raises(snapshot.SnapshotError, match="child admission sentinel"):
        snapshot._readmit_retained_snapshot(
            published.snapshot_store, published.snapshot_id
        )
    assert "child.json" in paths


# AGENT SHALL VALIDATE RECORD snapshot SUBJECT_TO INTERFACE sdk_verification.
def test_recorded_l1_verify_must_match(pinned_graph, monkeypatch):
    published = _publish(pinned_graph)
    monkeypatch.setattr(sdk, "verify", lambda *args, **kwargs: {"match": False})
    with pytest.raises(snapshot.SnapshotError, match="L1 verification"):
        snapshot._readmit_retained_snapshot(
            published.snapshot_store, published.snapshot_id
        )


# AGENT SHALL VALIDATE RECORD snapshot SUBJECT_TO INTERFACE filename_collisions.
def test_readmission_classifies_full_relative_file_paths(pinned_graph):
    relative = "tree"
    entry, root = pinned_graph
    data = b"declared collision name"
    target = root / relative
    target.parent.mkdir(exist_ok=True)
    target.write_bytes(data)
    document = json.loads(entry.read_text())
    _data(document, "collision_name", relative, bytes_sha256(data))
    _write(entry, document)
    candidate = snapshot.capture_snapshot(entry, root, root / "store")
    snapshot_id = sdk.content_address(candidate.manifest)
    # Install a complete prepared tree to exercise re-admission independently
    # of the publication verifier under test.
    snapshot._prepare(candidate, sdk.canonical_encoding(candidate.manifest))
    candidate.path.rename(candidate.snapshot_store / snapshot_id)
    admitted = snapshot._readmit_retained_snapshot(
        candidate.snapshot_store, snapshot_id
    )
    assert (admitted.tree / relative).read_bytes() == data
    assert admitted.programs[entry.name].source_path == admitted.tree / entry.name


# AGENT SHALL VALIDATE RECORD snapshot SUBJECT_TO INTERFACE refusal_evidence.
@pytest.mark.parametrize("wrapper", ["publication", "readmission"])
@pytest.mark.parametrize(
    "fault", ["bytes", "size", "file_symlink", "directory_symlink"]
)
def test_public_wrappers_preserve_snapshot_check_evidence(pinned_graph, wrapper, fault):
    published = _publish(pinned_graph)
    entry, install = pinned_graph
    relative = "data.bin"
    item = next(
        item for item in published.manifest["files"] if item["path"] == relative
    )
    target = published.tree / relative
    if fault in {"bytes", "size"}:
        data = b"changed!" if fault == "bytes" else b"changed size"
        assert (len(data) == item["size"]) == (fault == "bytes")
        _edit(target, data)
        check = "file_sha256" if fault == "bytes" else "file_size"
        expected = item["sha256"] if fault == "bytes" else item["size"]
        observed = bytes_sha256(data) if fault == "bytes" else len(data)
        reason = None
    else:
        if fault == "directory_symlink":
            relative = "capabilities"
            target = published.tree / relative
            published.tree.chmod(0o755)
            target.chmod(0o755)
            target.rename(install / "moved-capabilities")
            (install / "moved-capabilities").chmod(0o555)
            target.symlink_to(install / "moved-capabilities", target_is_directory=True)
            published.tree.chmod(0o555)
            expected = "directory"
        else:
            target.parent.chmod(0o755)
            target.unlink()
            target.symlink_to(install / relative)
            target.parent.chmod(0o555)
            expected = "regular_file"
        check, observed, reason = "entry_type", None, "storage_symbolic_link"
    with pytest.raises(snapshot.SnapshotError) as refused:
        if wrapper == "publication":
            snapshot.publish_snapshot(
                snapshot.capture_snapshot(entry, install, published.snapshot_store)
            )
        else:
            snapshot._readmit_retained_snapshot(
                published.snapshot_store, published.snapshot_id
            )
    error = refused.value
    assert error.check == check
    assert error.relative_path == "tree/" + relative
    assert error.expected == expected
    assert error.observed == observed
    assert error.missing_or_unreadable == reason
    assert check in str(error)
    assert "tree/" + relative in str(error)
    if reason is None:
        assert str(expected) in str(error)
        assert str(observed) in str(error)
    else:
        assert reason in str(error)


# AGENT SHALL VALIDATE RECORD snapshot SUBJECT_TO INTERFACE unreadable_evidence.
@pytest.mark.parametrize("wrapper", ["publication", "readmission"])
@pytest.mark.parametrize(
    "fault,relative,check",
    [
        ("enumeration", "tree/capabilities", "directory_read"),
        ("read", "tree/data.bin", "file_read"),
        ("read", "manifest.json", "file_read"),
        ("close", "tree/data.bin", "descriptor_close"),
        ("close", "manifest.json", "descriptor_close"),
        ("close", "tree/capabilities", "descriptor_close"),
    ],
)
def test_public_wrappers_preserve_io_refusal_evidence(
    pinned_graph, monkeypatch, wrapper, fault, relative, check
):
    import errno
    from contextlib import contextmanager

    published = _publish(pinned_graph)
    entry, install = pinned_graph
    candidate = (
        snapshot.capture_snapshot(entry, install, published.snapshot_store)
        if wrapper == "publication"
        else None
    )
    target = published.path / relative
    target_inode = target.stat().st_ino
    fstat = os.fstat
    listdir = os.listdir
    fdopen = os.fdopen
    close = os.close
    hits = []

    def matches(fd):
        return fstat(fd).st_ino == target_inode

    def fail():
        hits.append(relative)
        raise OSError(errno.EIO, "injected snapshot I/O failure")

    def enumerate_directory(fd):
        if isinstance(fd, int) and matches(fd):
            fail()
        return listdir(fd)

    @contextmanager
    def open_stream(fd, *args, **kwargs):
        selected = matches(fd)
        with fdopen(fd, *args, **kwargs) as source:

            class Unreadable:
                def read(self, *args):
                    fail()

            yield Unreadable() if selected else source

    def close_descriptor(fd):
        selected = matches(fd)
        close(fd)
        if selected and not hits:
            fail()

    with monkeypatch.context() as patch:
        if fault == "close":
            patch.setattr(os, "close", close_descriptor)
        elif fault == "enumeration":
            patch.setattr(os, "listdir", enumerate_directory)
        else:
            patch.setattr(os, "fdopen", open_stream)
        with pytest.raises(snapshot.SnapshotError) as refused:
            if candidate is not None:
                snapshot.publish_snapshot(candidate)
            else:
                snapshot._readmit_retained_snapshot(
                    published.snapshot_store, published.snapshot_id
                )
    assert hits
    error = refused.value
    assert error.check == check
    assert error.relative_path == relative
    assert error.expected is None
    assert error.observed is None
    assert error.missing_or_unreadable == str(
        OSError(errno.EIO, "injected snapshot I/O failure")
    )
    assert check in str(error)
    assert relative in str(error)
    assert "injected snapshot I/O failure" in str(error)


# AGENT SHALL VALIDATE RECORD snapshot SUBJECT_TO INTERFACE secondary_read_evidence.
@pytest.mark.parametrize("wrapper", ["publication", "readmission"])
@pytest.mark.parametrize(
    "site",
    [
        "dependency_path",
        "dependency_type",
        "dependency_read",
        "dependency_pin",
        "gate_data_path",
        "gate_data_read",
        "gate_data_parse",
        "gate_data_choices",
        "gate_initial_choice",
        "gated_data_path",
        "gated_data_core_read",
        "gated_data_core",
        "rail_identity",
        "rail_size",
        "rail_parse",
        "rail_core_import",
        "rail_core",
        "rail_composition",
        "rail_compile",
    ],
)
def test_public_wrappers_preserve_secondary_admission_evidence(
    pinned_graph, monkeypatch, wrapper, site
):
    import errno
    from pathlib import Path
    from types import SimpleNamespace

    from trugs_tools import validate as core

    from executable_trug import admission, program

    entry, install = pinned_graph
    document = json.loads(entry.read_text())
    choices = json.loads(entry.read_text())
    choices["nodes"][0]["properties"]["choice"] = True
    data_path = install / "choices.json"
    data_path.write_text(json.dumps(choices))
    _data(document, "choices", data_path.name, bytes_sha256(data_path.read_bytes()))
    document["nodes"][0]["properties"]["state"]["choice"] = None
    document["nodes"][0]["properties"]["state_rules"]["choice"] = {
        "schema": {"type": ["null", "string"]},
        "merge": "replace",
    }
    document["edges"].append(
        {
            "from_id": "receive_character",
            "to_id": "choices",
            "relation": "SUBJECT_TO",
            "properties": {"key": "choice", "requires": "choice"},
        }
    )
    _write(entry, document)
    published = snapshot.publish_snapshot(
        snapshot.capture_snapshot(entry, install, install / "store")
    )
    candidate = (
        snapshot.capture_snapshot(entry, install, published.snapshot_store)
        if wrapper == "publication"
        else None
    )
    gate = site.startswith("gate")
    member = "choices.json" if gate else "capabilities/advance_index.py"
    if site.startswith("rail_"):
        member = entry.name
    hits = []
    reason = str(OSError(errno.EIO, "injected secondary admission I/O failure"))

    def fail():
        hits.append(site)
        raise OSError(errno.EIO, "injected secondary admission I/O failure")

    def on_member(path):
        return Path(path).as_posix().endswith("/tree/" + member)

    with monkeypatch.context() as patch:
        if site == "rail_identity":

            def verify(*args, **kwargs):
                hits.append(site)
                raise KeyError("injected rail identity failure")

            patch.setattr(snapshot.sdk, "verify", verify)
        elif site == "rail_size":
            hits.append(site)
            patch.setattr(program, "MAX_GRAPH_BYTES", 1)
        elif site == "rail_parse":

            def parse(*args):
                hits.append(site)
                raise program.IdentityError("injected rail parse failure")

            patch.setattr(program, "parse_rail", parse)
        elif site == "rail_core_import":
            import builtins

            original_import = builtins.__import__

            def import_module(name, *args, **kwargs):
                if name == "trugs_tools.validate":
                    hits.append(site)
                    raise ImportError("injected validator import failure")
                return original_import(name, *args, **kwargs)

            patch.setattr(builtins, "__import__", import_module)
        elif site == "dependency_path":
            original = admission.resolve_within

            def resolve(root, path):
                if on_member(root / path):
                    fail()
                return original(root, path)

            patch.setattr(admission, "resolve_within", resolve)
        elif site == "dependency_type":
            original = Path.stat

            def stat(path, *args, **kwargs):
                if on_member(path):
                    fail()
                return original(path, *args, **kwargs)

            patch.setattr(Path, "stat", stat)
        elif site in {"dependency_read", "dependency_pin", "gate_data_read"}:
            original = Path.read_bytes
            calls = 0

            def read_bytes(path):
                nonlocal calls
                if on_member(path):
                    calls += 1
                    if site != "gate_data_read" or calls == 2:
                        if site == "dependency_pin":
                            hits.append(site)
                            return b"different dependency bytes"
                        fail()
                return original(path)

            patch.setattr(Path, "read_bytes", read_bytes)
        elif site in {"gate_data_path", "gated_data_path"}:
            module = admission if site == "gate_data_path" else program
            original = module.resolve_within
            calls = 0

            def resolve(root, path):
                nonlocal calls
                if on_member(root / path):
                    calls += 1
                    if module is program or calls == 2:
                        fail()
                return original(root, path)

            patch.setattr(module, "resolve_within", resolve)
        elif site in {"gate_data_parse", "gate_data_choices", "gate_initial_choice"}:
            original = admission.data_node_ids

            def node_ids(*args, **kwargs):
                hits.append(site)
                if site == "gate_data_parse":
                    raise admission.AdmissionError(reason)
                if site == "gate_data_choices":
                    return frozenset()
                # Inject a non-admitted initial value without changing retained bytes.
                return original(*args, **kwargs)

            patch.setattr(admission, "data_node_ids", node_ids)
            if site == "gate_initial_choice":
                original_state = admission.root_state

                def state(nodes):
                    return {**original_state(nodes), "choice": "unadmitted"}

                patch.setattr(admission, "root_state", state)
        elif site == "gated_data_core_read":
            original = Path.read_text

            def read_text(path, *args, **kwargs):
                if on_member(path):
                    fail()
                return original(path, *args, **kwargs)

            patch.setattr(Path, "read_text", read_text)
        elif site in {"gated_data_core", "rail_core"}:
            original = core.validate

            def validate(graph):
                is_data = graph["nodes"][0]["properties"].get("choice") is True
                if is_data == (site == "gated_data_core"):
                    hits.append(site)
                    return SimpleNamespace(
                        valid=False, errors=["injected CORE refusal"]
                    )
                return original(graph)

            patch.setattr(core, "validate", validate)
        else:
            original = getattr(
                program,
                "check_composition"
                if site == "rail_composition"
                else "compile_program",
            )

            def refuse(*args, **kwargs):
                hits.append(site)
                if site == "rail_composition":
                    return ("injected composition refusal",)
                raise program.ProgramError("injected compilation refusal")

            patch.setattr(
                program,
                "check_composition"
                if site == "rail_composition"
                else "compile_program",
                refuse,
            )
        with pytest.raises(snapshot.SnapshotError) as refused:
            if candidate is not None:
                snapshot.publish_snapshot(candidate)
            else:
                snapshot._readmit_retained_snapshot(
                    published.snapshot_store, published.snapshot_id
                )
    assert hits
    error = refused.value
    assert error.check == site
    assert error.relative_path == "tree/" + member
    assert site in str(error)
    assert error.relative_path in str(error)
    if site in {
        "dependency_path",
        "dependency_type",
        "dependency_read",
        "gate_data_path",
        "gate_data_read",
        "gate_data_parse",
        "gated_data_path",
        "gated_data_core_read",
    }:
        assert error.missing_or_unreadable == reason
    if site == "dependency_pin":
        expected = next(
            item["sha256"]
            for item in published.manifest["files"]
            if item["path"] == member
        )
        assert error.expected == expected
        assert error.observed == bytes_sha256(b"different dependency bytes")


# AGENT SHALL VALIDATE RECORD snapshot SUBJECT_TO INTERFACE allocation_evidence.
@pytest.mark.parametrize(
    "site",
    ["source_locator", "candidate_allocate", "candidate_tree_allocate", "store_close"],
)
def test_capture_preserves_locator_and_allocation_evidence(
    pinned_graph, monkeypatch, site
):
    import errno
    from pathlib import Path

    entry, root = pinned_graph
    store = root / "store"
    # Allocate the store first so the injection selects capture's own operations.
    fd = snapshot._ensure_store(store)
    os.close(fd)
    hits = []

    def fail():
        hits.append(site)
        raise OSError(errno.EIO, "injected capture I/O failure")

    with monkeypatch.context() as patch:
        if site == "source_locator":
            original = Path.resolve

            def resolve(path, *args, **kwargs):
                if path == root:
                    fail()
                return original(path, *args, **kwargs)

            patch.setattr(Path, "resolve", resolve)
        elif site == "candidate_allocate":
            original = os.mkdir

            def mkdir(path, *args, **kwargs):
                # Select the UUID-named capture candidate.
                if re.fullmatch(r"\.tmp-[0-9a-f]{32}", str(path)):
                    fail()
                return original(path, *args, **kwargs)

            patch.setattr(os, "mkdir", mkdir)
        elif site == "candidate_tree_allocate":
            original = Path.mkdir

            def mkdir(path, *args, **kwargs):
                if path.name == "tree" and path.parent.name.startswith(".tmp-"):
                    fail()
                return original(path, *args, **kwargs)

            patch.setattr(Path, "mkdir", mkdir)
        else:
            original = os.close
            target_inode = store.stat().st_ino

            def close(fd):
                selected = os.fstat(fd).st_ino == target_inode
                original(fd)
                if selected and not hits:
                    fail()

            patch.setattr(os, "close", close)
        with pytest.raises(snapshot.SnapshotError) as refused:
            snapshot.capture_snapshot(entry, root, store)
    assert hits
    assert refused.value.check == site
    assert refused.value.relative_path == (
        "tree" if site == "candidate_tree_allocate" else "."
    )
    assert "injected capture I/O failure" in refused.value.missing_or_unreadable


# AGENT SHALL VALIDATE RECORD snapshot SUBJECT_TO INTERFACE locator_evidence.
def test_readmission_type_error_retains_locator_check(tmp_path):
    with pytest.raises(snapshot.SnapshotError) as refused:
        snapshot._readmit_retained_snapshot(tmp_path, None)
    assert refused.value.check == "snapshot_locator"
    assert refused.value.relative_path == "."
    assert refused.value.missing_or_unreadable


# AGENT SHALL VALIDATE RECORD snapshot SUBJECT_TO INTERFACE store_close_evidence.
def test_publication_store_close_retains_check(pinned_graph, monkeypatch):
    import errno

    entry, root = pinned_graph
    candidate = snapshot.capture_snapshot(entry, root, root / "store")
    original = os.close
    original_open = snapshot.open_root_directory
    selected_fds = set()
    hits = []

    def open_store(path):
        fd = original_open(path)
        if str(path) == str(candidate.snapshot_store):
            selected_fds.add(fd)
        return fd

    def close(fd):
        selected = fd in selected_fds
        selected_fds.discard(fd)
        original(fd)
        if selected:
            hits.append(fd)
            raise OSError(errno.EIO, "injected publication store close failure")

    with monkeypatch.context() as patch:
        patch.setattr(snapshot, "open_root_directory", open_store)
        patch.setattr(os, "close", close)
        with pytest.raises(snapshot.SnapshotError) as refused:
            snapshot.publish_snapshot(candidate)
    assert hits
    assert refused.value.check == "store_close"
    assert refused.value.relative_path == "."
    assert (
        "injected publication store close failure"
        in refused.value.missing_or_unreadable
    )
