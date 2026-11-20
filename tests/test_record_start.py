# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Candidate genesis, known identities and double-failure evidence."""

import errno
import os

import pytest
from test_actions_v2 import action_fixture

from executable_trug import runner, snapshot
from executable_trug.content import json_bytes
from executable_trug.json_codec import dumps, loads
from executable_trug.record import OperationWriter, read_record
from executable_trug.record_schema import RecordError


# AGENT developer SHALL IMPLEMENT FUNCTION author_rules.
def author_rules(path):
    document = loads(path.read_text())
    props = next(n["properties"] for n in document["nodes"] if n["parent_id"] is None)
    props["state_rules"] = {
        key: {
            "schema": {"type": "integer" if type(value) is int else ["null", "string"]},
            "merge": "replace",
        }
        for key, value in props["state"].items()
    }
    path.write_text(dumps(document))


# AGENT developer SHALL IMPLEMENT FUNCTION value.
def value(view, ref):
    return view.values[
        (ref["object_id"], ref["codec"], ref["byte_length"], ref["media_type"])
    ]


@pytest.mark.parametrize("flush_fault", [None, "file_fsync", "destination_fsync"])
# AGENT SHALL VALIDATE RECORD test_start_binding_durable_before_effect.
def test_start_binding_durable_before_effect(pinned_graph, monkeypatch, flush_fault):
    path, root = pinned_graph
    author_rules(path)
    run = root / "run"
    flushes = []
    original = runner.OperationWriter.append

    def append(writer, kind, data, *args):
        assert kind == "start"
        assert data["position"]["pending_intent"] is None
        assert not (run / "record/entries/00000000000000000000.json").exists()
        # All referenced bytes already exist, and snapshot checks run before genesis.
        assert (
            run / "content/objects" / (data["input_ref"]["object_id"] + ".blob")
        ).read_bytes() == json_bytes("é")
        assert (
            runner.readmit_binding(data["program"], actions_v2=True).state_rules
            is not None
        )
        return original(writer, kind, data, *args)

    original_fsync = __import__("os").fsync

    def fsync(fd):
        flushes.append(fd)
        return original_fsync(fd)

    monkeypatch.setattr(runner.OperationWriter, "append", append)
    monkeypatch.setattr(__import__("os"), "fsync", fsync)
    result = runner.start(path, root, "é", run, snapshot_store=root / "store")
    view = read_record(run, result["head"])
    assert flushes
    assert len(view.entries) == 1
    assert view.input == "é"
    assert (
        view.state
        == snapshot.readmit_snapshot(
            root / "store", view.entries[0]["data"]["program"]["snapshot_id"]
        )
        .programs[path.name]
        .initial_state
    )
    assert result["head"] == view.head
    assert result["sequence_interval"] == [0, 0]
    assert view.position["pending_intent"] is None
    assert not (run / "run.json").exists()
    assert not list((run / "content/evidence").iterdir())
    # Fail the actual genesis durability boundary, not a pre-genesis object write.
    if flush_fault is not None:
        monkeypatch.setattr(runner.OperationWriter, "append", original)
        faulty_run = root / "flush-failure"
        hits = []

        def fail_flush(fd):
            target = os.readlink(f"/proc/self/fd/{fd}")
            selected = (
                str(faulty_run / "record/staging") + "/" in target
                if flush_fault == "file_fsync"
                else target == str(faulty_run / "record/entries")
                and (faulty_run / "record/entries/00000000000000000000.json").exists()
            )
            if selected:
                hits.append(target)
                raise OSError(errno.EIO, "genesis flush failed")
            return original_fsync(fd)

        monkeypatch.setattr(os, "fsync", fail_flush)
        with pytest.raises(RecordError) as caught:
            runner.start(path, root, "x", faulty_run, snapshot_store=root / "store")
        assert hits
        assert caught.value.reason == (
            "record_write_failed"
            if flush_fault == "file_fsync"
            else "durability_unknown"
        )
        assert caught.value.evidence["head"] is None
        assert caught.value.evidence["stage"] == flush_fault
        monkeypatch.setattr(os, "fsync", fsync)
    # Inject entry publication failure: the caller must not acknowledge start.
    from executable_trug import storage

    def fail(*args, **kwargs):
        raise OSError(errno.EIO, "genesis write failed")

    original_publish = storage.publish_file

    def fail_entry(staging, destination, name, source):
        if name.endswith(".json"):
            fail()
        return original_publish(staging, destination, name, source)

    monkeypatch.setattr(runner.OperationWriter, "append", original)
    monkeypatch.setattr(storage, "publish_file", fail_entry)
    with pytest.raises(RecordError) as caught:
        runner.start(
            path, root, "x", root / "unpublished", snapshot_store=root / "store"
        )
    assert caught.value.evidence["head"] is None
    assert caught.value.evidence["recorded"] is False


@pytest.mark.parametrize(
    "fault", ["missing_entry", "invalid_entry", "missing_dependency", "publication"]
)
# AGENT SHALL VALIDATE RECORD test_failed_capture_records_known_candidate_only.
def test_failed_capture_records_known_candidate_only(pinned_graph, monkeypatch, fault):
    path, root = pinned_graph
    author_rules(path)
    expected_id = None
    if fault == "missing_entry":
        path.unlink()
    elif fault == "invalid_entry":
        path.write_bytes(b"{invalid")
    else:
        from executable_trug.identity import bytes_sha256, rail_identity

        expected_id = rail_identity(
            loads(path.read_text()), bytes_sha256(path.read_bytes())
        ).rail_id
        if fault == "missing_dependency":
            (
                root
                / next(
                    n["properties"]["path"]
                    for n in loads(path.read_text())["nodes"]
                    if n["id"] == "endpoint"
                )
            ).unlink()
        else:

            def fail(candidate, **kwargs):
                candidate.cleanup()
                raise snapshot.SnapshotError(
                    "publication failed",
                    check="store_fsync",
                    relative_path=".",
                    missing_or_unreadable="I/O error",
                )

            monkeypatch.setattr(snapshot, "publish_snapshot", fail)
    run = root / "run"
    with pytest.raises(RecordError) as caught:
        runner.start(path, root, "word", run, snapshot_store=root / "store")
    view = read_record(run, caught.value.evidence["head"])
    data = view.entries[0]["data"]
    assert data["candidate"]["rail_path"] == path.name
    assert data["candidate"]["rail_id"] == expected_id
    assert (data["candidate"]["snapshot_id"] is not None) == (fault == "publication")
    assert view.status == "failed_start" and view.position is None
    assert view.input is None and view.state is None
    assert value(view, data["detail_ref"])["message"]
    assert "program" not in data
    assert caught.value.evidence["recorded"] is True
    assert list((run / "content/evidence").iterdir()) == []


@pytest.mark.parametrize("fault", ["allocation", "object", "entry"])
# AGENT SHALL VALIDATE RECORD test_failed_start_record_failure_reports_both_causes.
def test_failed_start_record_failure_reports_both_causes(
    pinned_graph, monkeypatch, fault
):
    path, root = pinned_graph
    path.unlink()
    run = root / "run"

    def fail(*args, **kwargs):
        raise RecordError(
            "record_write_failed",
            stage=fault,
            os_code=errno.ENOSPC,
            recorded=False,
            head=None,
            run_locator=str(run),
        )

    if fault == "allocation":
        monkeypatch.setattr("executable_trug.record.allocate_run", fail)
    else:
        monkeypatch.setattr(
            OperationWriter, fault if fault == "object" else "append", fail
        )
    with pytest.raises(RecordError) as caught:
        runner.start(path, root, "word", run, snapshot_store=root / "store")
    error = caught.value
    assert error.reason == "record_write_failed"
    assert error.evidence["head"] is None and error.evidence["recorded"] is False
    assert error.evidence["os_code"] == errno.ENOSPC
    assert error.evidence["stage"] == fault
    cause = error.evidence["start_failure"]
    assert cause["reason_code"] == "snapshot_start_refused"
    assert cause["candidate"]["rail_path"] == path.name
    assert cause["detail"]["check"] and cause["detail"]["missing_or_unreadable"]


# AGENT SHALL VALIDATE RECORD test_invalid_input_encoding_is_a_recorded_failed_start.
def test_invalid_input_encoding_is_a_recorded_failed_start(pinned_graph):
    path, root = pinned_graph
    with pytest.raises(RecordError) as caught:
        runner.start(path, root, "\ud800", root / "run", snapshot_store=root / "store")
    assert caught.value.reason == "invalid_content_encoding"
    view = read_record(root / "run", caught.value.evidence["head"])
    assert view.position is None and view.status == "failed_start"
    assert view.entries[0]["data"]["candidate"] == {
        "snapshot_id": None,
        "rail_id": None,
        "rail_path": None,
    }


# AGENT SHALL VALIDATE RECORD test_start_requires_authored_state_rules.
def test_start_requires_authored_state_rules(pinned_graph):
    path, root = pinned_graph
    document = loads(path.read_text())
    document["nodes"][0]["properties"].pop("state_rules")
    path.write_text(dumps(document))
    with pytest.raises(RecordError) as caught:
        runner.start(path, root, "word", root / "run", snapshot_store=root / "store")
    view = read_record(root / "run", caught.value.evidence["head"])
    assert view.status == "failed_start"
    assert (
        value(view, view.entries[0]["data"]["detail_ref"])["check"]
        == "state_rules_invalid"
    )


@pytest.fixture
# AGENT developer SHALL IMPLEMENT FUNCTION pinned_graph.
def pinned_graph(tmp_path):
    entry, root, _ = action_fixture(tmp_path / "install")
    return entry, root
