# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Inspection keeps chain integrity separate from content availability."""

import pytest
from record_builder import RecordBuilder
from test_record_erasure import erase_confirmed, store_bytes

from executable_trug import cli, maintenance
from executable_trug.record import read_record
from executable_trug.record_schema import RecordError, entry_digest, references


# AGENT SHALL VALIDATE RECORD test_lost_pending_erased_and_inconsistent_content_distinguished.
def test_lost_pending_erased_and_inconsistent_content_distinguished(
    tmp_path, monkeypatch
):
    builder = RecordBuilder(tmp_path / "run")
    builder.start(value="private")
    source = (
        builder.run
        / "content/objects"
        / (builder.entries[0]["data"]["input_ref"]["object_id"] + ".blob")
    )
    source.unlink()
    lost = maintenance.inspect_record(builder.run)
    assert lost["content_status"] == "content_lost"
    assert lost["chain_integrity"] is True and lost["head"] == builder.head
    assert lost["content_evidence"]["object_id"]
    assert lost["references"]
    original = maintenance.delete_content

    def crash(run):
        raise OSError(5, "interrupted")

    with monkeypatch.context() as patch:
        patch.setattr(maintenance, "delete_content", crash)
        with pytest.raises(RecordError):
            erase_confirmed(builder.run, builder.head)
    pending = maintenance.inspect_record(builder.run)
    assert pending["content_status"] == "erasure_pending"
    assert pending["chain_integrity"] is True
    assert (
        pending["content_evidence"]["request_digest"]
        == read_record(builder.run).entries[-1]["digest"]
    )
    assert pending["content_evidence"]["scope"]["content"] == "entire-run-store"
    assert maintenance.delete_content is original
    erase_confirmed(builder.run, pending["head"])
    erased = maintenance.inspect_record(builder.run)
    assert (
        erased["content_status"] == "content_erased"
        and erased["chain_integrity"] is True
    )
    assert sorted(r["object_id"] for r in erased["references"]) == sorted(
        r["object_id"]
        for r in pending["references"]
        + list(references(read_record(builder.run).entries[-1:]))
    )
    (builder.run / "content/unexpected").write_bytes(b"reintroduced")
    inconsistent = maintenance.inspect_record(builder.run)
    assert inconsistent["content_status"] == "erasure_inconsistent"
    assert inconsistent["content_evidence"]["remaining"] == ["content/unexpected"]
    assert inconsistent["head"] == erased["head"]
    before = store_bytes(builder.run)
    with pytest.raises(RecordError) as caught:
        erase_confirmed(builder.run, inconsistent["head"])
    assert caught.value.reason == "erasure_inconsistent"
    assert caught.value.evidence["remaining"] == ["content/unexpected"]
    assert store_bytes(builder.run) == before


# AGENT SHALL VALIDATE RECORD test_erased_chain_checks_without_payloads.
def test_erased_chain_checks_without_payloads(tmp_path):
    builder = RecordBuilder(tmp_path / "run")
    builder.start(value={"secret": "private"})
    builder.intent()
    builder.observation()
    prefix = builder.head
    (builder.run / "record/staging/unpublished").write_bytes(b"torn")
    erase_confirmed(builder.run, prefix, processes_stopped=True)
    before = store_bytes(builder.run)
    view = cli.inspect(builder.run, prefix)
    assert view["chain_integrity"] is True
    assert view["content_status"] == "content_erased"
    assert view["head"] == read_record(builder.run).head
    assert view["references"] and all("object_id" in r for r in view["references"])
    assert view["unpublished_tail"] == ["unpublished"]
    assert store_bytes(builder.run) == before
    entry = builder.run / "record/entries/00000000000000000001.json"
    entry.write_bytes(entry.read_bytes() + b"\n")
    with pytest.raises(RecordError) as caught:
        cli.inspect(builder.run, prefix)
    assert caught.value.reason == "record_corrupt"
    assert caught.value.evidence["sequence"] == 1
    assert caught.value.evidence["last_verified_head"]["sequence"] == 0


# AGENT SHALL VALIDATE RECORD test_inspection_payload_mismatch_and_cli_stale_head.
def test_inspection_payload_mismatch_and_cli_stale_head(tmp_path, monkeypatch):
    builder = RecordBuilder(tmp_path / "run")
    builder.start()
    source = (
        builder.run
        / "content/objects"
        / (builder.entries[0]["data"]["input_ref"]["object_id"] + ".blob")
    )
    source.write_bytes(b"changed")
    view = cli.inspect(builder.run)
    assert view["chain_integrity"] is True
    assert view["content_status"] == "covering_digest_mismatch"
    assert view["content_evidence"]["expected"] != view["content_evidence"]["observed"]
    original = cli.inspect

    def inspect(run):
        result = original(run)
        builder.transition()
        return result

    monkeypatch.setattr(cli, "inspect", inspect)
    with pytest.raises(RecordError) as caught:
        cli.erase_content(
            builder.run, cli.inspect(builder.run)["head"], external_writers_stopped=True
        )
    assert caught.value.reason == "stale_head"
    assert caught.value.evidence["expected"] == view["head"]
    assert caught.value.evidence["observed"] == builder.head
    assert not any(
        e["kind"] == "erasure_requested"
        for e in read_record(builder.run, verify_payloads=False).entries
    )


# AGENT SHALL VALIDATE RECORD test_inspection_exposes_transitive_references_without_payloads.
def test_inspection_exposes_transitive_references_without_payloads(tmp_path):
    builder = RecordBuilder(tmp_path / "run")
    inner = builder.object(b"\xffsecret", raw=True)
    entry = builder.start(failed=True)
    # R §6 defines the diagnostic link in a detail envelope; input is opaque.
    entry["data"]["detail_ref"] = builder.object({"diagnostics_ref": inner})
    entry["digest"] = entry_digest(entry)
    builder.write(entry)
    before = store_bytes(builder.run)
    view = cli.inspect(builder.run)
    assert view["content_status"] == "available"
    assert view["content_references"] == [inner]
    assert "input" not in view and "state" not in view
    assert store_bytes(builder.run) == before


# AGENT SHALL VALIDATE RECORD test_erasure_every_path_compares_exact_head.
@pytest.mark.parametrize(
    "phase", ["fresh", "lost", "pending", "erased", "inconsistent"]
)
def test_erasure_every_path_compares_exact_head(tmp_path, phase):
    builder = RecordBuilder(tmp_path / "run")
    builder.start()
    if phase == "lost":
        (
            builder.run
            / "content/objects"
            / (builder.entries[0]["data"]["input_ref"]["object_id"] + ".blob")
        ).unlink()
    if phase == "pending":
        builder.erase(complete=False)
    if phase in {"erased", "inconsistent"}:
        erase_confirmed(builder.run, builder.head)
        if phase == "inconsistent":
            (builder.run / "content/new").write_bytes(b"new")
    head = read_record(builder.run, verify_payloads=False).head
    for key in head:
        wrong = head | {key: False}
        before = store_bytes(builder.run)
        with pytest.raises(RecordError) as caught:
            erase_confirmed(builder.run, wrong)
        assert caught.value.reason == "stale_head"
        assert caught.value.evidence["expected"] == wrong
        assert caught.value.evidence["observed"] == head
        assert caught.value.evidence["recorded"] is False
        assert store_bytes(builder.run) == before
