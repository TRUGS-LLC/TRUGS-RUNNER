# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

import pytest
from record_builder import RecordBuilder

from executable_trug.json_codec import clone
from executable_trug.record import read_record
from executable_trug.record_schema import RecordError, canonical_bytes, entry_digest


# AGENT SHALL VALIDATE RECORD record SUBJECT_TO INTERFACE core_kinds.
def test_all_core_entry_kinds_roundtrip(tmp_path):
    builder = RecordBuilder(tmp_path / "run")
    builder.start()
    builder.intent()
    builder.observation()
    builder.refusal()
    builder.transition(terminal=True)
    builder.terminal()
    builder.erase()
    read = read_record(builder.run)
    assert read.entries == builder.entries
    assert read.position == builder.position
    assert read.status == "terminal" and read.content_status == "content_erased"
    other = RecordBuilder(tmp_path / "halt")
    other.start()
    other.intent()
    other.halt()
    assert read_record(other.run).position == other.position
    failed = RecordBuilder(tmp_path / "failed")
    failed.start(failed=True)
    failed.terminal()
    failed.erase()
    assert read_record(failed.run).status == "failed_start"
    assert {
        entry["kind"] for source in (builder, other, failed) for entry in source.entries
    } == {
        "start",
        "failed_start",
        "step_intent",
        "observation",
        "transition",
        "refusal",
        "halt",
        "erasure_requested",
        "erased",
        "terminal",
    }
    for source_builder in (builder, other, failed):
        for entry in source_builder.entries:
            bad = clone(entry)
            bad["data"]["extra"] = None
            bad["digest"] = entry_digest(bad)
            source_builder.write(bad)
            with pytest.raises(RecordError, match="invalid_record_schema"):
                read_record(source_builder.run)
            source_builder.write(entry)


# AGENT SHALL VALIDATE RECORD record SUBJECT_TO INTERFACE failed_start.
@pytest.mark.parametrize("completion", [False, True])
def test_failed_start_never_materializes_execution_position(tmp_path, completion):
    builder = RecordBuilder(tmp_path / "run")
    builder.start(failed=True)
    assert read_record(builder.run).position is None
    builder.terminal()
    # A well-shaped forbidden successor must fail on the failed-start rule,
    # before any erasure closure could independently reject it.
    builder.append(
        "refusal",
        {
            "attempted_operation": "continue",
            "node": None,
            "reason_code": "denied",
            "detail_ref": None,
            "snapshot_check": None,
            "intent_digest": None,
            "position": None,
        },
    )
    with pytest.raises(RecordError) as forbidden:
        read_record(builder.run)
    assert forbidden.value.evidence["field"] == "failed_start.successor"
    invalid = builder.entries.pop()
    (builder.run / "record/entries" / f"{invalid['seq']:020d}.json").unlink()
    builder.erase(complete=completion)
    result = read_record(builder.run)
    assert (
        result.position is None
        and result.state is None
        and result.status == "failed_start"
    )
    assert result.content_status == (
        "content_erased" if completion else "erasure_pending"
    )
    bad = clone(builder.entries[-1])
    valid = RecordBuilder(tmp_path / "valid")
    valid.start()
    bad["data"]["position"] = valid.position
    bad["digest"] = entry_digest(bad)
    builder.write(bad)
    with pytest.raises(RecordError) as fabricated:
        read_record(builder.run)
    assert fabricated.value.evidence["field"] == "failed_start.position"
    builder.write(builder.entries[-1])
    builder.append(
        "refusal",
        {
            "attempted_operation": "continue",
            "node": None,
            "reason_code": "denied",
            "detail_ref": None,
            "snapshot_check": None,
            "intent_digest": None,
            "position": None,
        },
    )
    with pytest.raises(RecordError) as error:
        read_record(builder.run)
    assert error.value.evidence["field"] == "failed_start.successor"


SCHEMA_FAULTS = [
    ("format", "future"),
    ("record_version", 2),
    ("identity_profile", "future"),
    ("codec", "future"),
    ("extra", None),
    ("missing", None),
    ("counter", True),
    ("unsafe", 2**53),
    ("parent", {}),
    ("timestamp", "not-a-time"),
    ("reference", {}),
]


# AGENT SHALL VALIDATE RECORD record SUBJECT_TO INTERFACE format_and_schema.
@pytest.mark.parametrize("field,value", SCHEMA_FAULTS)
def test_unknown_format_profile_codec_and_known_bad_schema(tmp_path, field, value):
    builder = RecordBuilder(tmp_path / "run")
    entry = clone(builder.start())
    if field == "codec":
        entry["data"]["input_ref"]["codec"] = value
    elif field == "missing":
        del entry["data"]["parent"]
    elif field == "counter":
        entry["data"]["position"]["steps"] = value
    elif field == "unsafe":
        entry["extensions"] = {"org.example": {"counter": value}}
    elif field == "parent":
        entry["data"]["parent"] = value
    elif field == "timestamp":
        entry["at"] = value
    elif field == "reference":
        entry["data"]["input_ref"] = value
    else:
        entry[field] = value
    # Unsafe integers cannot be SDK encoded: mutate canonical bytes directly.
    if field == "unsafe":
        source = canonical_bytes(builder.entries[0]).replace(
            b'"extensions":{}',
            b'"extensions":{"org.example":{"counter":9007199254740992}}',
        )
        (builder.run / "record/entries/00000000000000000000.json").write_bytes(source)
    else:
        entry["digest"] = entry_digest(entry)
        builder.write(entry)
    with pytest.raises(RecordError) as caught:
        read_record(builder.run)
    error = caught.value
    assert error.reason == (
        "unsupported_record_format"
        if field in {"format", "record_version", "identity_profile", "codec"}
        else "invalid_record_schema"
    )
    assert error.evidence["run_locator"] == str(builder.run)
    assert (
        error.evidence["last_verified_head"] is None and error.evidence["sequence"] == 0
    )
    if error.reason == "unsupported_record_format":
        assert error.evidence["encountered"] and error.evidence["supported"]


# AGENT SHALL VALIDATE RECORD record SUBJECT_TO INTERFACE snapshot_metadata.
@pytest.mark.parametrize("field", ["expected", "observed"])
@pytest.mark.parametrize(
    "value",
    [{"private": "payload"}, ["private"], "OS error text", True, -1, 1.5, "sha256:bad"],
)
def test_snapshot_check_rejects_inline_arbitrary_values(tmp_path, field, value):
    builder = RecordBuilder(tmp_path / "run")
    builder.start()
    prefix = builder.head
    entry = builder.refusal()
    entry["data"]["snapshot_check"][field] = value
    entry["digest"] = entry_digest(entry)
    builder.write(entry)
    with pytest.raises(RecordError) as caught:
        read_record(builder.run)
    assert caught.value.reason == "invalid_record_schema"
    assert caught.value.evidence["field"] == "snapshot_check." + field
    assert caught.value.evidence["last_verified_head"] == prefix


# AGENT SHALL VALIDATE RECORD record SUBJECT_TO INTERFACE snapshot_detail_reference.
@pytest.mark.parametrize(
    "value", [None, 0, 123, 0o444, "sha256:" + "a" * 64, "tci1-sha256-" + "b" * 64]
)
def test_snapshot_check_metadata_and_referenced_arbitrary_detail(tmp_path, value):
    builder = RecordBuilder(tmp_path / "run")
    builder.start()
    entry = builder.refusal()
    detail = {"expected": {"private": [True, -1, 1.5]}, "observed": "OS error text"}
    entry["data"]["detail_ref"] = builder.object(detail)
    entry["data"]["snapshot_check"].update(expected=value, observed=value)
    entry["digest"] = entry_digest(entry)
    builder.write(entry)
    result = read_record(builder.run)
    assert result.head == builder.head
    assert detail in result.values.values()
