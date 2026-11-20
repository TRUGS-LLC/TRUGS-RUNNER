# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Open runner creation, pre-step file comparison and explicit verification."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from test_continue_v2 import continue_fixture, effect_path

from executable_trug import rail, runner, snapshot
from executable_trug.record import read_record
from executable_trug.record_schema import RecordError


# AGENT SHALL VALIDATE RECORD captured_files_before_step.
@pytest.mark.parametrize(
    "change", ["changed", "missing", "added", "rail-missing", "rail-changed"]
)
def test_captured_file_difference_stops_without_commits(tmp_path, monkeypatch, change):
    run, head, _ = continue_fixture(tmp_path)
    binding = read_record(run).entries[0]["data"]["program"]
    tree = Path(binding["snapshot_store"]) / binding["snapshot_id"] / "tree"
    tree.chmod(0o755)
    target = tree / (
        binding["rail_path"]
        if change.startswith("rail-")
        else "added.txt"
        if change == "added"
        else "endpoint.py"
    )
    if change.endswith("missing"):
        target.unlink()
    else:
        if target.exists():
            target.chmod(0o644)
        target.write_bytes(
            b"not JSON"
            if change == "rail-changed"
            else target.read_bytes() + b"\n"
            if target.exists()
            else b"added"
        )
    before = sorted(str(p.relative_to(run)) for p in run.rglob("*"))

    def no_append(*args, **kwargs):
        pytest.fail("file comparison failure must commit nothing")

    monkeypatch.setattr(runner.OperationWriter, "append", no_append)
    with pytest.raises(RecordError) as caught:
        rail.continue_run(run, head)
    assert caught.value.evidence["recorded"] is False
    if change.startswith("rail-"):
        # An unreadable rail cannot classify this call as a step or a view.
        assert caught.value.reason == "snapshot_load_failed"
        assert caught.value.evidence["detail"]["relative_path"] == target.name
    else:
        assert caught.value.reason == "snapshot_readmission_refused"
        check = caught.value.evidence["snapshot_check"]
        assert check["relative_path"] == "tree/" + target.name
        assert (
            check["check"]
            == {
                "changed": "file_digest",
                "missing": "file_missing",
                "added": "file_added",
            }[change]
        )
    assert sorted(str(p.relative_to(run)) for p in run.rglob("*")) == before
    assert not effect_path(run).exists()
    assert read_record(run, validate_actions=False).head == head


# AGENT SHALL VALIDATE RECORD creation_validation_only.
def test_creation_validates_continue_loads_once_and_compares_once(
    tmp_path, monkeypatch
):
    calls = {"admit": 0, "load": 0, "compare": 0}

    def track(obj, name, counter):
        original = getattr(obj, name)

        def counted(*args, **kwargs):
            calls[counter] += 1
            return original(*args, **kwargs)

        monkeypatch.setattr(obj, name, counted)

    track(snapshot, "_admit_rails", "admit")
    track(runner, "load_captured_program", "load")
    track(snapshot, "compare_snapshot_files", "compare")
    run, head, _ = continue_fixture(tmp_path)
    creation = calls["admit"]
    assert creation > 0 and calls["compare"] == 0
    from executable_trug import actions_record, record

    def no_full_verification(*args, **kwargs):
        pytest.fail("runtime called complete verification")

    with monkeypatch.context() as runtime:
        runtime.setattr(record, "read_record", no_full_verification)
        runtime.setattr(actions_record, "validate_payloads", no_full_verification)
        result = rail.continue_run(run, head)
        assert result["chain_integrity"] is None
        assert result["status"] == "terminal"
        assert calls == {"admit": creation, "load": 1, "compare": 1}
        rail.continue_run(run, result["head"])
        assert calls == {"admit": creation, "load": 2, "compare": 1}
    verified = read_record(run)
    assert verified.status == "terminal"
    assert verified.chain_integrity is True
    assert calls["admit"] > creation  # Explicit complete verification still admits.


# AGENT SHALL VALIDATE RECORD fresh_continue.
def test_unchanged_run_resumes_in_fresh_process(tmp_path):
    run, head, _ = continue_fixture(tmp_path)
    script = "import json,sys; from executable_trug import rail; print(json.dumps(rail.continue_run(sys.argv[1],json.loads(sys.argv[2]))))"
    result = subprocess.run(
        [sys.executable, "-c", script, str(run), json.dumps(head)],
        env=os.environ.copy(),
        text=True,
        capture_output=True,
        check=True,
    )
    assert json.loads(result.stdout)["status"] == "terminal"
    verified = read_record(run)
    assert verified.status == "terminal"
    assert verified.chain_integrity is True
    assert effect_path(run).read_text() == "effect\n"


# AGENT SHALL VALIDATE RECORD unusable_record_stops.
@pytest.mark.parametrize("part", ["head", "state", "head-null", "head-array"])
def test_unusable_record_stops_and_reports(tmp_path, part):
    run, head, _ = continue_fixture(tmp_path)
    view = read_record(run)
    target = (
        run / "record/entries/00000000000000000000.json"
        if part.startswith("head")
        else run
        / "content/objects"
        / (view.position["state_ref"]["object_id"] + ".blob")
    )
    target.write_bytes(
        {"head-null": b"null", "head-array": b"[]"}.get(part, b"not JSON")
    )
    with pytest.raises(RecordError):
        rail.continue_run(run, head)
    assert not effect_path(run).exists()
    assert len(list((run / "record/entries").iterdir())) == 1


# AGENT SHALL VALIDATE RECORD captured_literal_values.
def test_captured_gate_keeps_literal_definition_names(tmp_path):
    literal = {"definition": "ordinary-value", "path": []}

    def edit(document):
        gate = next(n for n in document["nodes"] if n["id"] == "gate")
        gate["properties"]["route_gate"]["cases"][0]["predicate"] = {
            "equals": {
                "field": {"source": "result", "path": []},
                "constant": {"value": literal},
            }
        }

    run, head, _ = continue_fixture(
        tmp_path, edit=edit, response=f"response['result'] = {literal!r}"
    )
    assert rail.continue_run(run, head)["status"] == "terminal"
    verified = read_record(run)
    assert verified.status == "terminal"
    assert verified.chain_integrity is True


# AGENT SHALL VALIDATE RECORD unusable_view_load.
def test_unusable_person_view_stops_without_comparison(tmp_path, monkeypatch):
    from test_person_v2 import person_fixture

    run, head, _ = person_fixture(tmp_path)
    binding = read_record(run).entries[0]["data"]["program"]
    path = (
        Path(binding["snapshot_store"])
        / binding["snapshot_id"]
        / "tree"
        / binding["rail_path"]
    )
    path.chmod(0o644)
    path.write_text("not JSON")
    before = {
        str(p.relative_to(run)): p.read_bytes() for p in run.rglob("*") if p.is_file()
    }

    def no_comparison(*args, **kwargs):
        pytest.fail("a view load failure must not compare fingerprints")

    monkeypatch.setattr(snapshot, "compare_snapshot_files", no_comparison)
    with pytest.raises(RecordError) as caught:
        rail.continue_run(run, head)
    assert caught.value.reason == "snapshot_load_failed"
    assert caught.value.evidence["recorded"] is False
    assert caught.value.evidence["head"] == head
    assert {
        str(p.relative_to(run)): p.read_bytes() for p in run.rglob("*") if p.is_file()
    } == before


# AGENT SHALL VALIDATE RECORD invalid_creation_refused.
@pytest.mark.parametrize("stage", ["capture", "published"])
def test_creation_refuses_invalid_rail(tmp_path, monkeypatch, stage):
    from test_actions_v2 import action_fixture, write_action

    entry, root, document = action_fixture(tmp_path / "install", "person")
    if stage == "capture":
        del document["nodes"][0]["dimension"]
        write_action(entry, document)
    else:
        publish = snapshot.publish_snapshot

        def invalid_published(*args, **kwargs):
            published = publish(*args, **kwargs)
            path = published.tree / published.manifest["entry_rail"]
            path.chmod(0o644)
            path.write_bytes(path.read_bytes() + b"\n")
            return published

        monkeypatch.setattr(snapshot, "publish_snapshot", invalid_published)
    run = tmp_path / "run"
    with pytest.raises(RecordError) as caught:
        rail.start(
            entry,
            root,
            "input",
            run,
            snapshot_store=tmp_path / "store",
            actions_v2=True,
        )
    assert caught.value.reason == "snapshot_start_refused"
    view = read_record(run, validate_actions=False)
    assert view.entries[0]["kind"] == "failed_start"
    assert not any(e["kind"] == "start" for e in view.entries)
