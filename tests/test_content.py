# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

import base64
import os
import sys

import pytest
from record_builder import RecordBuilder
from trugs_tools import digest as sdk

from executable_trug.content import (
    content_reference,
    json_bytes,
    object_id,
    read_object,
)
from executable_trug.json_codec import clone
from executable_trug.record import read_record
from executable_trug.record_schema import RecordError, canonical_bytes, entry_digest


# AGENT SHALL VALIDATE RECORD record SUBJECT_TO INTERFACE byte_envelope.
@pytest.mark.parametrize("key", ["_derived", "$content_address"])
def test_byte_envelope_covers_derived_and_content_projection_keys(tmp_path, key):
    builder = RecordBuilder(tmp_path / "run")
    builder.start(value={key: "one"}, state={key: "state"})
    entry = builder.entries[0]
    entry["extensions"] = {"org.example": {key: "one"}}
    entry["digest"] = entry_digest(entry)
    builder.write(entry)
    body = canonical_bytes({k: v for k, v in entry.items() if k != "digest"})
    assert entry["digest"] == sdk.content_address(
        {
            "domain": "executable-trug.run-entry.v1",
            "body_base64": base64.b64encode(body).decode("ascii"),
        }
    )
    assert read_record(builder.run).input == {key: "one"}
    changed = clone(entry)
    changed["extensions"]["org.example"][key] = "two"
    assert entry_digest(changed) != entry["digest"]
    assert object_id(json_bytes({key: "one"})) != object_id(json_bytes({key: "two"}))
    assert object_id(body) != entry["digest"]
    builder.write(changed)
    with pytest.raises(RecordError, match="record_corrupt"):
        read_record(builder.run)


# AGENT SHALL VALIDATE RECORD content SUBJECT_TO INTERFACE deep_json.
def test_deep_json_and_large_integer_content_roundtrip(tmp_path):
    value = {
        "big": 2**200,
        "negative": -(2**200),
        "false": False,
        "null": None,
        "unicode": "雪",
    }
    for _ in range(2000):
        value = [value]
    builder = RecordBuilder(tmp_path / "run")
    builder.start(value=value, state={"tree": value})
    old_limit = sys.getrecursionlimit()
    try:
        sys.setrecursionlimit(300)
        result = read_record(builder.run)
        assert json_bytes(result.input) == json_bytes(value)
        assert json_bytes(result.state) == json_bytes({"tree": value})
    finally:
        sys.setrecursionlimit(old_limit)
    ref = builder.entries[0]["data"]["input_ref"]
    path = builder.run / "content/objects" / (ref["object_id"] + ".blob")
    path.write_bytes(path.read_bytes().replace(b"false", b"true "))
    with pytest.raises(RecordError, match="covering_digest_mismatch"):
        read_record(builder.run)


# AGENT SHALL VALIDATE RECORD content SUBJECT_TO INTERFACE private_bytes.
@pytest.mark.parametrize("fault", ["bytes", "size", "hardlink", "symlink", "fifo"])
def test_private_objects_verified_before_exposure(tmp_path, fault):
    builder = RecordBuilder(tmp_path / "run")
    builder.start()
    ref = builder.object(b"\xff\x00raw\x80", raw=True)
    assert read_object(builder.run, ref) == b"\xff\x00raw\x80"
    path = builder.run / "content/objects" / (ref["object_id"] + ".blob")
    if fault == "size":
        ref = dict(ref, byte_length=ref["byte_length"] + 1)
    elif fault == "bytes":
        path.write_bytes(b"\xff\x00bad\x80")
    else:
        saved = tmp_path / "outside"
        saved.write_bytes(path.read_bytes())
        path.unlink()
        if fault == "hardlink":
            os.link(saved, path)
        elif fault == "symlink":
            path.symlink_to(saved)
        else:
            os.mkfifo(path)
    with pytest.raises(RecordError):
        read_object(builder.run, ref)


# AGENT SHALL VALIDATE RECORD content SUBJECT_TO INTERFACE transitive_refs.
def test_nested_detail_and_extension_refs_are_verified(tmp_path):
    builder = RecordBuilder(tmp_path / "run")
    entry = builder.start(failed=True)
    ref = builder.object(b"stderr", raw=True)
    # R §7 manifest rows and Recorder §2 content_refs are defined positions.
    outer = builder.object([{"path": "stderr", "object_ref": ref, "executable": False}])
    outer["codec"] = "evidence-manifest-v1"
    entry["extensions"] = {
        "org.trugs.secure-runner": {
            "version": 1,
            "metadata": {},
            "content_refs": {"detail": outer},
            "head_evidence": [],
        }
    }
    entry["digest"] = entry_digest(entry)
    builder.write(entry)
    assert read_record(builder.run).content_status == "available"
    (builder.run / "content/objects" / (ref["object_id"] + ".blob")).write_bytes(
        b"BADerr"
    )
    with pytest.raises(RecordError, match="covering_digest_mismatch"):
        read_record(builder.run)


# AGENT SHALL VALIDATE RECORD content SUBJECT_TO INTERFACE codec_identity.
def test_reference_codecs_do_not_change_byte_identity():
    raw = b'{"x":1}'
    assert (
        content_reference(raw)["object_id"]
        == content_reference(raw, "json-utf8-v1")["object_id"]
    )
