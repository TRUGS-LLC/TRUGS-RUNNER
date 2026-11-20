# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Declared closure, byte selection and admission of unpublished snapshots."""

import json
import os
from pathlib import Path

import pytest

from executable_trug import snapshot
from executable_trug.identity import bytes_sha256


def _data(document, node_id, path, digest, *, child=False):
    container = next(node for node in document["nodes"] if node["id"] == "programme")
    container["contains"].append(node_id)
    document["nodes"].append(
        {
            "id": node_id,
            "type": "DATA",
            "properties": {
                "path": path,
                "digest": digest,
                **({"usage": "child_rail"} if child else {}),
            },
            "parent_id": "programme",
            "contains": [],
            "metric_level": "BASE_DATA",
            "dimension": container["dimension"],
        }
    )


def _write(path, document):
    path.write_text(json.dumps(document), encoding="utf-8")
    return bytes_sha256(path.read_bytes())


def _store(root):
    return root / "store"


# AGENT SHALL VALIDATE RECORD snapshot_store SUBJECT_TO INTERFACE selection.
def test_store_override_and_xdg_selection(tmp_path):
    choose = snapshot.resolve_snapshot_store
    assert choose(tmp_path / "explicit", environ={}) == tmp_path / "explicit"
    assert (
        choose(environ={"XDG_DATA_HOME": str(tmp_path), "HOME": "/unused"})
        == tmp_path / "executable-trug/snapshots"
    )
    fallback = tmp_path / ".local/share/executable-trug/snapshots"
    assert (
        choose(environ={"XDG_DATA_HOME": "relative", "HOME": str(tmp_path)}) == fallback
    )
    assert choose(environ={"HOME": str(tmp_path)}) == fallback
    (tmp_path / "alias").symlink_to(tmp_path, target_is_directory=True)
    assert choose(tmp_path / "alias/store", environ={}) == tmp_path / "store"
    with pytest.raises(snapshot.SnapshotError, match="absolute"):
        choose("relative")
    with pytest.raises(snapshot.SnapshotError, match="HOME"):
        choose(environ={})


# AGENT SHALL VALIDATE RECORD snapshot SUBJECT_TO INTERFACE transitive_closure.
def test_capture_declared_transitive_closure(pinned_graph):
    entry, root = pinned_graph
    original = json.loads(entry.read_text())
    grandchild = json.loads(entry.read_text())
    (root / "opaque.bin").write_bytes(b"\x00\xff_definition")
    _data(
        grandchild,
        "opaque",
        "opaque.bin",
        bytes_sha256((root / "opaque.bin").read_bytes()),
    )
    grand_pin = _write(root / "grand.trug.json", grandchild)
    child = json.loads(entry.read_text())
    _data(child, "grand", "grand.trug.json", grand_pin, child=True)
    child_pin = _write(root / "child.trug.json", child)
    _data(original, "child", "child.trug.json", child_pin, child=True)
    # A repeated diamond captures and admits the descendant once.
    _data(original, "grand", "grand.trug.json", grand_pin, child=True)
    _write(entry, original)
    (root / "undeclared.txt").write_text("must not capture")
    # Preserve an execute bit in inventory, independently of the final PR3 modes.
    (root / "opaque.bin").chmod(0o700)
    with snapshot.capture_snapshot(entry, root, _store(root)) as captured:
        manifest = captured.manifest
        assert set(manifest) == {
            "format",
            "identity_profile",
            "entry_rail",
            "files",
            "rails",
        }
        assert manifest["entry_rail"] == entry.name
        assert list(captured.programs) == [
            "child.trug.json",
            "grand.trug.json",
            entry.name,
        ]
        paths = [item["path"] for item in manifest["files"]]
        expected = {entry.name, "child.trug.json", "grand.trug.json", "opaque.bin"}
        expected.update(
            node["properties"]["path"]
            for node in original["nodes"]
            if node["type"] in {"ENDPOINT", "DATA"}
        )
        assert paths == sorted(expected)
        assert [item["path"] for item in manifest["rails"]] == sorted(captured.programs)
        for item in manifest["files"]:
            assert set(item) == {"path", "sha256", "size", "executable"}
            target = captured.tree / item["path"]
            assert item["sha256"] == bytes_sha256(target.read_bytes())
            assert item["size"] == target.stat().st_size
            assert target.stat().st_nlink == 1
            assert target.stat().st_ino != (root / item["path"]).stat().st_ino
        assert (
            next(item for item in manifest["files"] if item["path"] == "opaque.bin")[
                "executable"
            ]
            is True
        )
        assert all(
            program.source_path.is_relative_to(captured.tree)
            for program in captured.programs.values()
        )
    assert list(_store(root).iterdir()) == []


# AGENT SHALL VALIDATE RECORD snapshot SUBJECT_TO INTERFACE child_refusal.
@pytest.mark.parametrize("failure", ["cycle", "pin_conflict"])
def test_child_cycle_and_pin_conflict(pinned_graph, failure):
    entry, root = pinned_graph
    document = json.loads(entry.read_text())
    if failure == "cycle":
        _data(
            document, "self", entry.name, bytes_sha256(entry.read_bytes()), child=True
        )
        reason = "child rail cycle"
    else:
        endpoint = next(
            node for node in document["nodes"] if node["type"] == "ENDPOINT"
        )
        path = endpoint["properties"]["path"]
        _data(document, "conflict", path, bytes_sha256(b"other bytes"))
        reason = "conflicting pins"
    _write(entry, document)
    with pytest.raises(snapshot.SnapshotError, match=reason):
        snapshot.capture_snapshot(entry, root, _store(root))
    assert list(_store(root).iterdir()) == []


# AGENT SHALL VALIDATE RECORD snapshot SUBJECT_TO INTERFACE canonical_paths.
@pytest.mark.parametrize(
    "path",
    [
        "/absolute",
        "../escape",
        "./file",
        "a//file",
        "a/../file",
        "a/",
        "a\\file",
        "a\x00file",
        "",
    ],
)
def test_canonical_paths_aliases_and_collisions(pinned_graph, path):
    entry, root = pinned_graph
    document = json.loads(entry.read_text())
    _data(document, "invalid", path, bytes_sha256(b"payload"))
    _write(entry, document)
    with pytest.raises(snapshot.SnapshotError, match="canonical relative POSIX"):
        snapshot.capture_snapshot(entry, root, _store(root))
    assert list(_store(root).iterdir()) == []


# AGENT SHALL VALIDATE RECORD snapshot SUBJECT_TO INTERFACE alias_refusal.
def test_captured_filesystem_alias_refuses_and_cleans_only_own_candidate(
    pinned_graph, monkeypatch
):
    entry, root = pinned_graph
    document = json.loads(entry.read_text())
    for directory in ("first", "second"):
        target = root / directory / "payload.bin"
        target.parent.mkdir()
        target.write_bytes(b"payload")
        _data(document, directory, f"{directory}/payload.bin", bytes_sha256(b"payload"))
    _write(entry, document)
    store = _store(root)
    store.mkdir(mode=0o700)
    other = store / ".tmp-other-writer"
    other.mkdir()
    marker = other / "marker"
    marker.write_bytes(b"preserve")
    other_inode = other.stat().st_ino
    marker_inode = marker.stat().st_ino
    original_stat = Path.stat
    aliased_paths = []

    def aliased_stat(path, *args, **kwargs):
        # Simulate distinct captured directory spellings sharing one inode.
        if (
            path.name == "second"
            and path.parent.name == "tree"
            and path.parent.parent.parent == store
        ):
            aliased_paths.append(path)
            return original_stat(path.parent / "first", *args, **kwargs)
        return original_stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", aliased_stat)
    with pytest.raises(snapshot.SnapshotError, match="filesystem directory alias"):
        snapshot.capture_snapshot(entry, root, store)
    assert aliased_paths
    assert list(store.iterdir()) == [other]
    assert other.stat().st_ino == other_inode
    assert list(other.iterdir()) == [marker]
    assert marker.stat().st_ino == marker_inode
    assert marker.read_bytes() == b"preserve"


# AGENT SHALL VALIDATE RECORD snapshot SUBJECT_TO INTERFACE collision_refusal.
def test_file_directory_collision_refuses_before_source_lookup(pinned_graph):
    entry, root = pinned_graph
    document = json.loads(entry.read_text())
    endpoint = next(node for node in document["nodes"] if node["type"] == "ENDPOINT")
    path = endpoint["properties"]["path"]
    _data(document, "collision", path + "/nested", bytes_sha256(b"payload"))
    _write(entry, document)
    with pytest.raises(snapshot.SnapshotError, match="file/directory collision"):
        snapshot.capture_snapshot(entry, root, _store(root))
    assert list(_store(root).iterdir()) == []


# AGENT SHALL VALIDATE RECORD snapshot SUBJECT_TO INTERFACE independent_copy.
def test_contained_source_symlink_becomes_independent_file(pinned_graph):
    entry, root = pinned_graph
    document = json.loads(entry.read_text())
    endpoint = next(node for node in document["nodes"] if node["type"] == "ENDPOINT")
    target = root / endpoint["properties"]["path"]
    data = target.read_bytes()
    real = root / "real.py"
    real.write_bytes(data)
    target.unlink()
    target.symlink_to(real)
    with snapshot.capture_snapshot(entry, root, _store(root)) as captured:
        copy = captured.tree / endpoint["properties"]["path"]
        assert not copy.is_symlink()
        assert copy.stat().st_nlink == 1
        assert copy.stat().st_ino != real.stat().st_ino
        real.write_bytes(b"edited after capture")
        assert copy.read_bytes() == data


# AGENT SHALL VALIDATE RECORD snapshot SUBJECT_TO INTERFACE missing_dependency.
def test_missing_declared_dependency_refuses_capture(pinned_graph):
    entry, root = pinned_graph
    document = json.loads(entry.read_text())
    _data(document, "absent", "absent.txt", bytes_sha256(b"absent"))
    _write(entry, document)
    with pytest.raises(snapshot.SnapshotError):
        snapshot.capture_snapshot(entry, root, _store(root))
    assert list(_store(root).iterdir()) == []


# AGENT SHALL VALIDATE RECORD snapshot SUBJECT_TO INTERFACE selected_bytes.
def test_capture_uses_selected_rail_bytes_during_source_edit(pinned_graph, monkeypatch):
    entry, root = pinned_graph
    selected = entry.read_bytes()
    read = snapshot._read_source
    reads = []

    def edit_after_read(base, relative):
        source = read(base, relative)
        reads.append(relative)
        if relative == entry.name:
            entry.write_bytes(b"invalid live rail")
        return source

    monkeypatch.setattr(snapshot, "_read_source", edit_after_read)
    with snapshot.capture_snapshot(entry, root, _store(root)) as captured:
        assert (captured.tree / entry.name).read_bytes() == selected
        assert captured.programs[entry.name].rail_bytes_sha256 == bytes_sha256(selected)
        assert reads.count(entry.name) == 1


# AGENT SHALL VALIDATE RECORD snapshot SUBJECT_TO INTERFACE copied_child_bytes.
def test_child_is_parsed_from_copy_after_source_edit(pinned_graph, monkeypatch):
    entry, root = pinned_graph
    document = json.loads(entry.read_text())
    child = root / "child.json"
    selected = entry.read_bytes()
    child.write_bytes(selected)
    _data(document, "child", child.name, bytes_sha256(selected), child=True)
    _write(entry, document)
    read = snapshot._read_source

    def edit_after_read(base, relative):
        result = read(base, relative)
        if relative == child.name:
            child.write_bytes(b"invalid live child")
        return result

    monkeypatch.setattr(snapshot, "_read_source", edit_after_read)
    with snapshot.capture_snapshot(entry, root, _store(root)) as captured:
        assert (captured.tree / child.name).read_bytes() == selected
        assert captured.programs[child.name].rail_bytes_sha256 == bytes_sha256(selected)


# AGENT SHALL VALIDATE RECORD snapshot SUBJECT_TO INTERFACE source_refusal.
@pytest.mark.parametrize("kind", ["outside_link", "fifo", "wrong_pin", "invalid_rail"])
def test_source_failures_clean_only_own_candidate(pinned_graph, tmp_path, kind):
    entry, root = pinned_graph
    endpoint = next(
        node
        for node in json.loads(entry.read_text())["nodes"]
        if node["type"] == "ENDPOINT"
    )
    target = root / endpoint["properties"]["path"]
    if kind == "outside_link":
        target.unlink()
        target.symlink_to(root.parent / "outside")
    elif kind == "fifo":
        target.unlink()
        os.mkfifo(target)
    elif kind == "wrong_pin":
        target.write_bytes(b"changed")
    else:
        entry.write_bytes(b"{}")
    store = _store(root)
    store.mkdir(mode=0o700)
    other = store / ".tmp-other-writer"
    other.mkdir()
    (other / "marker").write_bytes(b"preserve")
    with pytest.raises(snapshot.SnapshotError):
        snapshot.capture_snapshot(entry, root, store)
    assert list(store.iterdir()) == [other]
    assert (other / "marker").read_bytes() == b"preserve"


# AGENT SHALL VALIDATE RECORD snapshot SUBJECT_TO INTERFACE captured_admission.
def test_admission_never_reloads_installation(pinned_graph, monkeypatch):
    entry, root = pinned_graph
    admit = snapshot.load_program_bytes

    def remove_install_before_admission(source, path, tree):
        entry.unlink()
        for item in root.glob("**/*.py"):
            if not item.is_relative_to(tree):
                item.unlink()
        return admit(source, path, tree)

    monkeypatch.setattr(snapshot, "load_program_bytes", remove_install_before_admission)
    with snapshot.capture_snapshot(entry, root, _store(root)) as captured:
        assert captured.programs[entry.name].source_path == captured.tree / entry.name


# AGENT SHALL VALIDATE RECORD snapshot SUBJECT_TO INTERFACE child_admission.
@pytest.mark.parametrize(
    "failure", ["derived", "duplicate_key", "invalid_core", "invalid_admission"]
)
def test_captured_children_must_parse_and_admit(pinned_graph, failure):
    entry, root = pinned_graph
    parent = json.loads(entry.read_text())
    child = json.loads(entry.read_text())
    if failure == "derived":
        child["properties"] = {"nested": [{"_derived": {}}]}
    elif failure == "invalid_core":
        child["nodes"][0].pop("dimension")
    elif failure == "invalid_admission":
        programme = next(node for node in child["nodes"] if node["id"] == "programme")
        programme["properties"]["max_steps"] = 0
    source = json.dumps(child).encode()
    if failure == "duplicate_key":
        source = b'{"name":"duplicated",' + source[1:]
    child_path = root / "child.json"
    child_path.write_bytes(source)
    _data(parent, "child", child_path.name, bytes_sha256(source), child=True)
    _write(entry, parent)
    with pytest.raises(snapshot.SnapshotError):
        snapshot.capture_snapshot(entry, root, _store(root))
    assert list(_store(root).iterdir()) == []


# AGENT SHALL VALIDATE RECORD snapshot SUBJECT_TO INTERFACE gated_data_admission.
@pytest.mark.parametrize("invalid", [False, True])
def test_gated_data_is_admitted_against_captured_tree(tmp_path, monkeypatch, invalid):
    import shutil

    from executable_trug.pin import pin_graph

    root = tmp_path / "example"
    shutil.copytree(Path(__file__).resolve().parents[1] / "examples/faq-answer", root)
    entry = root / "faq-answer.trug.json"
    data_path = root / "faq.trug.json"
    if invalid:
        document = json.loads(data_path.read_text())
        document["nodes"][0].pop("dimension")
        _write(data_path, document)
    pin_graph(entry, root)
    read = snapshot._read_source
    selected = data_path.read_bytes()

    def edit_after_read(base, relative):
        result = read(base, relative)
        if relative == data_path.name:
            data_path.write_bytes(b"invalid live data")
        return result

    monkeypatch.setattr(snapshot, "_read_source", edit_after_read)
    if invalid:
        with pytest.raises(snapshot.SnapshotError, match="CORE"):
            snapshot.capture_snapshot(entry, root, _store(root), actions_v2=True)
        assert list(_store(root).iterdir()) == []
    else:
        with snapshot.capture_snapshot(
            entry, root, _store(root), actions_v2=True
        ) as captured:
            assert (captured.tree / data_path.name).read_bytes() == selected
            assert captured.programs[entry.name].gated_keys == {"answer"}


# AGENT SHALL VALIDATE RECORD snapshot SUBJECT_TO INTERFACE private_store.
def test_nonprivate_store_refuses_without_repair(pinned_graph):
    entry, root = pinned_graph
    store = _store(root)
    store.mkdir(mode=0o755)
    with pytest.raises(snapshot.SnapshotError, match="private"):
        snapshot.capture_snapshot(entry, root, store)
    assert store.stat().st_mode & 0o777 == 0o755
    assert list(store.iterdir()) == []


# AGENT SHALL VALIDATE RECORD v2_snapshot SUBJECT_TO INTERFACE captured_definitions.
@pytest.mark.parametrize(
    "member", ["endpoint.json", "file.txt", "skill.txt", "prompt.txt", "rail.json"]
)
def test_v2_captured_definition_edits_refuse_readmission(tmp_path, member):
    from test_actions_v2 import action_fixture

    entry, root, _ = action_fixture(tmp_path, "model")
    candidate = snapshot.capture_snapshot(entry, root, root / "store", actions_v2=True)
    published = snapshot.publish_snapshot(candidate)
    assert (
        snapshot.readmit_snapshot(
            published.snapshot_store, published.snapshot_id, actions_v2=True
        )
        .programs["rail.json"]
        .nodes["act"]
        .action.kind
        == "model"
    )
    target = published.tree / member
    target.chmod(0o644)
    target.write_bytes(target.read_bytes() + b" ")
    target.chmod(0o444)
    with pytest.raises(snapshot.SnapshotError) as caught:
        snapshot.readmit_snapshot(
            published.snapshot_store, published.snapshot_id, actions_v2=True
        )
    assert caught.value.check == "file_size"
    assert caught.value.relative_path == "tree/" + member
    assert caught.value.expected is not None
    assert caught.value.observed is not None


# AGENT SHALL VALIDATE RECORD v2_snapshot SUBJECT_TO INTERFACE descriptor_copy.
@pytest.mark.parametrize("kind", ["model", "person"])
def test_v2_descriptor_is_validated_from_copy_during_install_edit(
    tmp_path, monkeypatch, kind
):
    from test_actions_v2 import action_fixture

    entry, root, _ = action_fixture(tmp_path, kind)
    selected = (root / "endpoint.json").read_bytes()
    read = snapshot._read_source

    def edit_after_read(base, relative):
        value = read(base, relative)
        if relative == "endpoint.json":
            (base / relative).write_bytes(
                b'{"action_id":"wrong","action_kind":"child"}'
            )
        return value

    monkeypatch.setattr(snapshot, "_read_source", edit_after_read)
    candidate = snapshot.capture_snapshot(entry, root, root / "store", actions_v2=True)
    published = snapshot.publish_snapshot(candidate)
    assert (
        published.programs["rail.json"].nodes["act"].action.definitions["endpoint"]
        == selected
    )
    assert (published.tree / "endpoint.json").read_bytes() == selected
    assert (root / "endpoint.json").read_bytes() != selected
