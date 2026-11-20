# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Build-time pin publication, failure ordering and single-buffer start reads."""

from __future__ import annotations

import os
import stat
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event, get_ident

import pytest

from executable_trug import pin, rail
from executable_trug.identity import bytes_sha256, parse_rail


# AGENT SHALL VALIDATE RECORD pin SUBJECT_TO INTERFACE atomic_publication.
@pytest.mark.parametrize("fault", ["create", "write", "file_fsync", "replace"])
def test_pin_failure_preserves_old_rail(pinned_graph, monkeypatch, fault):
    path, root = pinned_graph
    old = path.read_bytes()

    def fail(*args, **kwargs):
        raise OSError("injected publication failure")

    if fault == "create":
        monkeypatch.setattr(pin.tempfile, "mkstemp", fail)
    elif fault == "write":
        fdopen = pin.os.fdopen

        class FailedWriter:
            def __init__(self, descriptor, mode):
                self.output = fdopen(descriptor, mode)

            def __enter__(self):
                return self

            def __exit__(self, *args):
                self.output.close()

            def write(self, source):
                self.output.write(source[:20])
                raise OSError("injected partial write")

        monkeypatch.setattr(pin.os, "fdopen", FailedWriter)
    elif fault == "file_fsync":
        monkeypatch.setattr(pin.os, "fsync", fail)
    else:
        monkeypatch.setattr(pin.os, "replace", fail)
    with pytest.raises(pin.PinError, match="old rail preserved"):
        pin.pin_graph(path, root)
    assert path.read_bytes() == old
    assert list(root.glob(f".{path.name}.*.tmp")) == []


# AGENT SHALL VALIDATE RECORD pin SUBJECT_TO INTERFACE durable_publication.
def test_pin_flushes_file_before_replace_and_directory_after(pinned_graph, monkeypatch):
    path, root = pinned_graph
    path.chmod(0o640)
    events = []
    fsync, replace = os.fsync, os.replace

    def flush(descriptor):
        events.append(
            "directory" if stat.S_ISDIR(os.fstat(descriptor).st_mode) else "file"
        )
        fsync(descriptor)

    def publish(source, destination):
        assert Path(source).parent == path.parent
        assert Path(source) != path
        parse_rail(Path(source).read_bytes())
        events.append("replace")
        replace(source, destination)

    monkeypatch.setattr(pin.os, "fsync", flush)
    monkeypatch.setattr(pin.os, "replace", publish)
    pin.pin_graph(path, root)
    assert events == ["file", "replace", "directory"]
    assert stat.S_IMODE(path.stat().st_mode) == 0o640
    assert list(root.glob(f".{path.name}.*.tmp")) == []


# AGENT SHALL VALIDATE RECORD pin SUBJECT_TO INTERFACE durability_unknown.
def test_pin_directory_flush_failure_reports_visible_replacement(
    pinned_graph, monkeypatch
):
    path, root = pinned_graph
    old = path.read_bytes()
    fsync = os.fsync

    def flush(descriptor):
        if stat.S_ISDIR(os.fstat(descriptor).st_mode):
            raise OSError("injected directory flush failure")
        fsync(descriptor)

    monkeypatch.setattr(pin.os, "fsync", flush)
    with pytest.raises(pin.PinError, match="replacement visible; durability unknown"):
        pin.pin_graph(path, root)
    assert path.read_bytes() != old
    parse_rail(path.read_bytes())
    assert list(root.glob(f".{path.name}.*.tmp")) == []


# AGENT SHALL VALIDATE RECORD start SUBJECT_TO INTERFACE atomic_pin_race.
def test_start_read_races_atomic_pin(tmp_path, monkeypatch):
    from letter_v2 import install
    from trugs_tools import digest as sdk

    from executable_trug import snapshot
    from executable_trug.json_codec import dumps_pretty
    from executable_trug.program import compile_program
    from executable_trug.record import read_record

    path, root = install(tmp_path)
    old = path.read_bytes()
    selected, replaced = Event(), Event()
    read_source = snapshot._read_source
    reads = []
    compiled = []
    main_thread = get_ident()
    capture_snapshot = snapshot.capture_snapshot

    def capture_program(*args, **kwargs):
        candidate = capture_snapshot(*args, **kwargs)
        compiled.append(candidate.programs[path.name])
        return candidate

    monkeypatch.setattr(snapshot, "capture_snapshot", capture_program)

    def select_source(source_root, relative):
        source, mode = read_source(source_root, relative)
        if source_root / relative == path and get_ident() != main_thread:
            reads.append(source)
            if not selected.is_set():
                selected.set()
                assert replaced.wait(10)
        return source, mode

    with ThreadPoolExecutor(max_workers=1) as pool, monkeypatch.context() as patch:
        patch.setattr(snapshot, "_read_source", select_source)
        starting = pool.submit(
            rail.start, path, root, "R", root / "old-run", snapshot_store=root / "store"
        )
        try:
            assert selected.wait(10)
            document = parse_rail(old)
            document["name"] = "new-race-program"
            properties = next(
                node["properties"]
                for node in document["nodes"]
                if node.get("parent_id") is None and "entry" in node["properties"]
            )
            properties["max_steps"] += 1
            properties["state"]["index"] += 1
            path.write_text(dumps_pretty(document))
            pin.pin_graph(path, root)
        finally:
            replaced.set()
        first = starting.result(timeout=10)
    new = path.read_bytes()
    assert old != new
    assert reads == [old]
    second = rail.start(
        path, root, "R", root / "new-run", snapshot_store=root / "store"
    )
    for source, program, started in zip(
        (old, new), compiled, (first, second), strict=True
    ):
        document = parse_rail(source)
        expected = compile_program(
            document,
            program.source_path,
            bytes_sha256(source),
            actions_v2=True,
            definition_root=root,
        )
        assert program.rail_id == sdk.content_address(document)
        assert program.rail_l1 == sdk.digest(document, layer="L1")
        assert program.rail_bytes_sha256 == bytes_sha256(source)
        assert program == expected
        run = root / ("old-run" if source == old else "new-run")
        view = read_record(run, started["head"])
        binding = view.entries[0]["data"]["program"]
        assert binding["name"] == expected.name
        assert binding["rail_bytes_sha256"] == expected.rail_bytes_sha256
        assert started["position"]["cursor"] == expected.entry
        assert started["programme_state"] == expected.initial_state
    assert compiled[0].name != compiled[1].name
    assert compiled[0].max_steps != compiled[1].max_steps
    assert first["programme_state"] != second["programme_state"]


# AGENT SHALL VALIDATE RECORD pin SUBJECT_TO INTERFACE strict_json.
@pytest.mark.parametrize("extra", ['"x":1,"x":2', '"extra":[{"_derived":1}]'])
def test_pin_refuses_ambiguous_rail_without_writing(pinned_graph, extra):
    path, root = pinned_graph
    source = b"{" + extra.encode() + b"," + path.read_bytes()[1:]
    path.write_bytes(source)
    with pytest.raises(pin.PinError):
        pin.pin_graph(path, root)
    assert path.read_bytes() == source


# AGENT SHALL VALIDATE RECORD parent_pin SUBJECT_TO RECORD descendant_pin.
def test_descendant_pin_precedes_parent_without_rewriting_child(pinned_graph):
    from executable_trug.json_codec import dumps_pretty

    path, root = pinned_graph
    child = root / "child.trug.json"
    child.write_bytes(path.read_bytes())
    child_document = parse_rail(child.read_bytes())
    target = root / next(
        node["properties"]["path"]
        for node in child_document["nodes"]
        if node["type"] == "ENDPOINT"
    )
    target.write_bytes(target.read_bytes() + b"# changed implementation\n")
    pin.pin_graph(child, root)
    pinned_child = child.read_bytes()
    parent = parse_rail(path.read_bytes())
    parent["nodes"].append(
        {
            "id": "child",
            "type": "DATA",
            "properties": {"path": child.name, "usage": "child_rail"},
        }
    )
    path.write_text(dumps_pretty(parent))
    pin.pin_graph(path, root)
    assert child.read_bytes() == pinned_child
    child_pin = parse_rail(path.read_bytes())["nodes"][-1]["properties"]["digest"]
    assert child_pin == bytes_sha256(pinned_child)
    assert not (root / "snapshots").exists()
