# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

import os

import pytest
from record_builder import RecordBuilder

from executable_trug.json_codec import clone
from executable_trug.record import read_record
from executable_trug.record_schema import RecordError, canonical_bytes, entry_digest


# AGENT SHALL VALIDATE RECORD record SUBJECT_TO INTERFACE contiguous_canonical_chain.
@pytest.mark.parametrize(
    "fault", ["gap", "noncanonical", "duplicate", "previous", "digest", "run_id", "seq"]
)
def test_gap_noncanonical_duplicate_and_broken_previous(tmp_path, fault):
    builder = RecordBuilder(tmp_path / "run")
    builder.start()
    prefix = builder.head
    builder.intent()
    path = builder.run / "record/entries/00000000000000000001.json"
    if fault == "gap":
        path.rename(path.with_name("00000000000000000002.json"))
    elif fault == "noncanonical":
        path.write_bytes(path.read_bytes() + b"\n")
    elif fault == "duplicate":
        path.write_bytes(b'{"seq":1,' + path.read_bytes()[1:])
    else:
        entry = clone(builder.entries[-1])
        if fault == "previous":
            entry["previous"] = entry["digest"]
        elif fault == "digest":
            entry["at"] = "2026-10-08T00:00:00Z"
        elif fault == "run_id":
            entry["run_id"] = builder.operation_id
        else:
            entry["seq"] = 0
        if fault != "digest":
            entry["digest"] = entry_digest(entry)
        path.write_bytes(canonical_bytes(entry))
    with pytest.raises(RecordError) as caught:
        read_record(builder.run)
    assert caught.value.reason == "record_corrupt"
    assert caught.value.evidence["sequence"] == 1
    assert caught.value.evidence["last_verified_head"] == prefix
    assert (
        caught.value.evidence["corruption_reason"]
        == {
            "gap": "sequence_gap",
            "noncanonical": "noncanonical_entry",
            "duplicate": "invalid_json",
            "previous": "broken_previous",
            "digest": "entry_digest_mismatch",
            "run_id": "run_id_mismatch",
            "seq": "filename_sequence_mismatch",
        }[fault]
    )


# AGENT SHALL VALIDATE RECORD record SUBJECT_TO INTERFACE external_head.
@pytest.mark.parametrize(
    "field",
    [
        "run_id",
        "record_version",
        "sequence",
        "entry_digest",
        "extra",
        "sequence_bool",
        "version_bool",
    ],
)
def test_external_prefix_head_and_truncated_suffix(tmp_path, field):
    builder = RecordBuilder(tmp_path / "run")
    builder.start()
    prefix = builder.head
    builder.transition()
    latest = builder.head
    assert read_record(builder.run, prefix).head == latest
    bad = dict(prefix)
    if field in {"sequence_bool", "version_bool"}:
        bad["sequence" if field == "sequence_bool" else "record_version"] = (
            field != "sequence_bool"
        )
    else:
        bad[field] = latest["entry_digest"] if field == "entry_digest" else "different"
    with pytest.raises(RecordError, match="covering_digest_mismatch") as error:
        read_record(builder.run, bad)
    assert error.value.evidence["expected"] == bad
    assert error.value.evidence["observed"] == latest
    (builder.run / "record/entries/00000000000000000001.json").unlink()
    assert read_record(builder.run).head == prefix
    with pytest.raises(RecordError, match="covering_digest_mismatch"):
        read_record(builder.run, latest)


# AGENT SHALL VALIDATE RECORD record SUBJECT_TO INTERFACE position_effects.
@pytest.mark.parametrize(
    "kind",
    [
        "step_intent",
        "observation",
        "transition",
        "refusal",
        "halt",
        "erased",
        "terminal",
    ],
)
def test_position_effects_and_self_links(tmp_path, kind):
    builder = RecordBuilder(tmp_path / "run")
    builder.start(state={"before": 1})
    builder.intent()
    assert (
        read_record(builder.run).position["pending_intent"]
        == builder.entries[-1]["digest"]
    )
    if kind != "step_intent":
        builder.observation()
        result = read_record(builder.run)
        assert result.position["pending_intent"] is None
        assert result.position["pending_observation"] == builder.entries[-1]["digest"]
        assert result.state == {"value": 2}
        if kind == "refusal":
            prior = builder.position
            builder.refusal()
            assert read_record(builder.run).position == prior
            check = read_record(builder.run).entries[-1]["data"]["snapshot_check"]
            assert set(check) == {
                "snapshot_id",
                "rail_id",
                "check",
                "relative_path",
                "json_location",
                "expected",
                "observed",
                "missing_or_unreadable",
            }
        elif kind == "halt":
            builder.halt()
        elif kind in {"transition", "erased", "terminal"}:
            builder.transition(terminal=kind == "terminal")
            if kind == "erased":
                builder.erase()
            elif kind == "terminal":
                builder.terminal()
    before = builder.head
    assert read_record(builder.run).head == before
    bad = clone(builder.entries[-1])
    if kind == "terminal":
        bad["data"]["cause_digest"] = builder.entries[0]["digest"]
    else:
        bad["data"]["position"]["cursor"] = "tampered"
    bad["digest"] = entry_digest(bad)
    builder.write(bad)
    with pytest.raises(RecordError, match="invalid_record_schema"):
        read_record(builder.run)


# AGENT SHALL VALIDATE RECORD record SUBJECT_TO INTERFACE legacy_layout.
@pytest.mark.parametrize("ambiguous", [False, True])
def test_legacy_and_ambiguous_layout_leave_bytes_untouched(tmp_path, ambiguous):
    run = tmp_path / "run"
    run.mkdir()
    legacy = b'{"protocol_version":1,"state":{"private":"value"}}'
    (run / "run.json").write_bytes(legacy)
    if ambiguous:
        (run / "record").mkdir()
    before = sorted(str(p.relative_to(run)) for p in run.rglob("*"))
    with pytest.raises(RecordError) as caught:
        read_record(run)
    assert caught.value.reason == (
        "ambiguous_record_layout"
        if ambiguous
        else "legacy_record_requires_original_runner"
    )
    assert caught.value.evidence["legacy_path"] == str(run / "run.json")
    if not ambiguous:
        assert caught.value.evidence["found_version"] == 1
        assert caught.value.evidence["authenticated_snapshot_binding"] is False
    assert (run / "run.json").read_bytes() == legacy
    assert sorted(str(p.relative_to(run)) for p in run.rglob("*")) == before


# AGENT SHALL VALIDATE RECORD record SUBJECT_TO INTERFACE managed_file_kinds.
@pytest.mark.parametrize(
    "fault",
    ["symlink", "hardlink", "fifo", "directory", "unexpected", "directory_link"],
)
def test_links_and_unexpected_entry_names_refused(tmp_path, fault):
    builder = RecordBuilder(tmp_path / "run")
    builder.start()
    original = builder.run / "record/entries/00000000000000000000.json"
    saved = tmp_path / "outside"
    saved.write_bytes(original.read_bytes())
    if fault in {"symlink", "hardlink", "fifo", "directory"}:
        original.unlink()
        if fault == "symlink":
            original.symlink_to(saved)
        elif fault == "hardlink":
            os.link(saved, original)
        elif fault == "fifo":
            os.mkfifo(original)
        else:
            original.mkdir()
    elif fault == "unexpected":
        (original.parent / "temporary.json").write_bytes(b"ignored?")
    else:
        original.unlink()
        original.parent.rmdir()
        original.parent.symlink_to(tmp_path)
    with pytest.raises(RecordError) as error:
        read_record(builder.run)
    assert error.value.evidence["last_verified_head"] == (
        builder.head if fault == "unexpected" else None
    )
    assert saved.read_bytes() == canonical_bytes(builder.entries[0])


# AGENT SHALL VALIDATE RECORD record SUBJECT_TO INTERFACE content_availability.
@pytest.mark.parametrize("erasure", ["none", "pending", "complete", "inconsistent"])
def test_content_availability_separate_from_chain(tmp_path, erasure):
    builder = RecordBuilder(tmp_path / "run")
    builder.start()
    if erasure == "none":
        ref = builder.entries[0]["data"]["input_ref"]
        (builder.run / "content/objects" / (ref["object_id"] + ".blob")).unlink()
    else:
        builder.erase(complete=erasure != "pending")
        if erasure == "inconsistent":
            (builder.run / "content/objects/orphan.blob").write_bytes(b"orphan")
    result = read_record(builder.run)
    assert result.chain_integrity and result.head == builder.head
    assert (
        result.content_status
        == {
            "none": "content_lost",
            "pending": "erasure_pending",
            "complete": "content_erased",
            "inconsistent": "erasure_inconsistent",
        }[erasure]
    )
    assert result.input is None and result.state is None and not result.sources
    if erasure == "none":
        assert result.content_evidence["object_id"] == ref["object_id"]


# AGENT SHALL VALIDATE RECORD record SUBJECT_TO INTERFACE unpublished_tail.
def test_unpublished_tail_is_inspection_only(tmp_path):
    builder = RecordBuilder(tmp_path / "run")
    builder.start()
    tail = builder.run / "record/staging/partial"
    tail.write_bytes(b'{"short":')
    result = read_record(builder.run)
    assert result.head == builder.head and result.unpublished_tail == ("partial",)
    assert tail.read_bytes() == b'{"short":'


# AGENT SHALL VALIDATE RECORD record SUBJECT_TO INTERFACE refusal_cursor_evidence.
@pytest.mark.parametrize(
    "pending,linked",
    [("none", False), ("intent", False), ("observation", False), ("intent", True)],
)
@pytest.mark.parametrize("snapshot", [False, True])
@pytest.mark.parametrize("node", [None, "wrong-cursor"])
def test_refusal_cursor_validated_independently_of_intent(
    tmp_path, pending, linked, snapshot, node
):
    builder = RecordBuilder(tmp_path / "run")
    builder.start()
    if pending != "none":
        builder.intent()
        if pending == "observation":
            builder.observation()
    prior, prefix = builder.position, builder.head
    entry = builder.refusal()
    if not snapshot:
        entry["data"]["snapshot_check"] = None
    if linked:
        entry["data"]["intent_digest"] = prior["pending_intent"]
        if not snapshot:
            entry["data"]["position"].update(
                phase="halted",
                halt_reason=entry["data"]["reason_code"],
                halt_node=prior["cursor"],
                pending_intent=None,
            )
    entry["digest"] = entry_digest(entry)
    builder.write(entry)
    assert read_record(builder.run).head == builder.head
    entry["data"]["node"] = node
    entry["digest"] = entry_digest(entry)
    builder.write(entry)
    with pytest.raises(RecordError) as caught:
        read_record(builder.run)
    assert caught.value.evidence["field"] == "refusal.node"
    assert caught.value.evidence["last_verified_head"] == prefix


# AGENT SHALL VALIDATE RECORD record SUBJECT_TO INTERFACE halt_cursor_evidence.
@pytest.mark.parametrize("linked", [False, True])
@pytest.mark.parametrize("node", [None, "wrong-cursor"])
def test_halt_cursor_evidence_matches_prior_position(tmp_path, linked, node):
    builder = RecordBuilder(tmp_path / "run")
    builder.start()
    if linked:
        builder.intent()
    prefix = builder.head
    entry = builder.halt()
    assert read_record(builder.run).head == builder.head
    entry["data"].update(node=node)
    entry["data"]["position"]["halt_node"] = node
    entry["digest"] = entry_digest(entry)
    builder.write(entry)
    with pytest.raises(RecordError) as caught:
        read_record(builder.run)
    assert caught.value.evidence["field"] == "halt.node"
    assert caught.value.evidence["last_verified_head"] == prefix


# AGENT SHALL VALIDATE RECORD test_v2_chain_only_preserves_unknown_namespaces_and_metadata.
def test_v2_chain_only_preserves_unknown_namespaces_and_metadata(tmp_path):
    from test_actions_record import rewrite_last, v2_record

    from executable_trug.actions_record import NAMESPACE

    builder, _ = v2_record(tmp_path, through="intent")
    entry = clone(builder.entries[-1])
    entry["extensions"]["other.vendor.future"] = {"unknown": ["opaque", {"value": 12}]}
    rewrite_last(builder, entry)
    view = read_record(builder.run, verify_payloads=False)
    assert view.content_status == "not_checked" and not view.values
    assert view.input is None and view.state is None
    assert (
        view.entries[-1]["extensions"]["other.vendor.future"]
        == entry["extensions"]["other.vendor.future"]
    )
    assert read_record(builder.run).head == view.head
    entry["extensions"][NAMESPACE]["post_state_ref"] = builder.object({})
    rewrite_last(builder, entry)
    with pytest.raises(RecordError, match="invalid_record_schema"):
        read_record(builder.run, verify_payloads=False)


# AGENT SHALL VALIDATE RECORD test_v2_requires_member_before_payload_recovery.
def test_v2_requires_member_before_payload_recovery(tmp_path):
    builder = RecordBuilder(tmp_path / "run")
    start = builder.start()
    start["data"]["step_protocol_version"] = 2
    start["digest"] = entry_digest(start)
    builder.write(start)
    builder.intent()
    with pytest.raises(RecordError, match="invalid_record_schema") as caught:
        read_record(builder.run, verify_payloads=False)
    assert caught.value.evidence["field"] == "actions_v2.required_member"
    from executable_trug.record import head_of

    assert caught.value.evidence["last_verified_head"] == head_of(start)
