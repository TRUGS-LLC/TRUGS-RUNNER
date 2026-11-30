# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Returned failures must release rejected payloads and collection workspace."""

import gc
import sys
import weakref
from typing import Any

import pytest

from executable_trug import process, step_protocol
from executable_trug.content import json_bytes
from executable_trug.record_schema import RecordError
from executable_trug.step_protocol import StepStream

INVOCATION = "memory-check"


def assert_detached(error: RecordError) -> None:
    # Each of these links can retain parser input and completed stack frames.
    assert error.__traceback__ is None
    assert error.__context__ is None
    assert error.__cause__ is None


class ParsedFrame(dict[str, Any]):
    """A weak reference observes lifetime without retaining the parsed value."""


def test_rejected_content_frame_is_released(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(step_protocol, "CONTENT_LIMIT", 1000)
    monkeypatch.setattr(step_protocol, "FRAME_LIMIT", 2048)
    original = step_protocol.loads
    frames: list[weakref.ReferenceType[ParsedFrame]] = []

    def parse(source: str, **options: Any) -> ParsedFrame:
        value = ParsedFrame(original(source, **options))
        frames.append(weakref.ref(value))
        return value

    monkeypatch.setattr(step_protocol, "loads", parse)
    stream = StepStream(INVOCATION)
    for sequence in range(2):
        stream.feed(
            json_bytes(
                {
                    "step_protocol_version": 2,
                    "invocation_token": INVOCATION,
                    "sequence": sequence,
                    "kind": "content",
                    "content": "x" * 700,
                }
            )
            + b"\n"
        )
    gc.collect()
    assert len(frames) == 2
    assert all(reference() is None for reference in frames)
    assert stream.chunks == ["x" * 700]
    assert len(json_bytes(stream.chunks)) == 704
    assert stream.error is not None
    assert stream.error.evidence["limit"] == "CONTENT_LIMIT"
    assert_detached(stream.error)


@pytest.mark.parametrize("newline", [False, True])
@pytest.mark.parametrize(
    "data",
    [b'{"kind":', b"\xff", b'{"kind":"unknown","padding":"' + b"x" * 700 + b'"}'],
)
def test_malformed_stream_error_is_detached(data: bytes, newline: bool) -> None:
    stream = StepStream(INVOCATION)
    stream.feed(data + (b"\n" if newline else b""))
    with pytest.raises(RecordError, match="step_response_invalid"):
        stream.finish()
    assert stream.error is not None
    assert_detached(stream.error)
    assert stream.chunks == []


def request() -> dict[str, Any]:
    return {
        "step_protocol_version": 2,
        "invocation_token": INVOCATION,
        "action_id": "action",
        "action_kind": "program",
        "input": {},
        "pre_state": {},
        "surface": {},
        "environment": "host",
        "response_contract": None,
        "evidence_workspace_ref": {
            "evidence_dir": "/run/evidence",
            "tickets_dir": "/run/evidence/tickets",
        },
    }


def output(case: str) -> bytes:
    if case == "content":
        return b"".join(
            json_bytes(
                {
                    "step_protocol_version": 2,
                    "invocation_token": INVOCATION,
                    "sequence": sequence,
                    "kind": "content",
                    "content": "x" * 700,
                }
            )
            + b"\n"
            for sequence in range(2)
        )
    return {
        "frame": b"x" * 2049,
        "transport": b"{bad}\n" + b"x" * 5000,
        "malformed": b'{"kind":' + b"x" * 700 + b"\n",
        "malformed-eof": b'{"kind":' + b"x" * 700,
        "plain-content": b"x" * 1001,
        "plain-malformed": b'{"kind":',
    }[case]


@pytest.mark.parametrize(
    "case",
    [
        "content",
        "frame",
        "transport",
        "malformed",
        "malformed-eof",
        "plain-content",
        "plain-malformed",
    ],
)
def test_returned_capture_errors_release_workspace(
    monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    monkeypatch.setattr(step_protocol, "CONTENT_LIMIT", 1000)
    monkeypatch.setattr(step_protocol, "FRAME_LIMIT", 2048)
    monkeypatch.setattr(process, "STDOUT_LIMIT", 4096)
    data = output(case)
    capture = process.collect_step_process(
        [sys.executable, "-c", f"import os; os.write(1, {data!r})"],
        request(),
        intent_digest="memory-check",
        timeout_seconds=5,
        streamed=not case.startswith("plain-"),
    )
    assert capture.response is None
    assert capture.error is not None
    assert_detached(capture.error)
    stream = capture.stream
    if stream.error is not None:
        assert_detached(stream.error)
    assert capture.process.stdout == data[:4096]
    assert capture.process.diagnostics is not None
    if case in {"content", "frame", "transport", "plain-content"}:
        assert capture.error.reason == "step_response_incomplete"
        assert capture.process.diagnostics["failure_code"] == "capture_limit_exceeded"
        assert capture.process.diagnostics["capture_complete"] is False
    else:
        assert capture.error.reason == "step_response_invalid"
        assert capture.process.diagnostics["capture_complete"] is True


class WorkBytes(bytearray):
    """Observe collection buffers after the returned capture is the sole owner."""


@pytest.mark.parametrize(
    "case",
    [
        "content",
        "frame",
        "transport",
        "malformed",
        "malformed-eof",
        "plain-content",
        "plain-malformed",
    ],
)
def test_returned_capture_releases_mutable_buffers(
    monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    buffers: list[weakref.ReferenceType[WorkBytes]] = []

    def make_buffer() -> WorkBytes:
        value = WorkBytes()
        buffers.append(weakref.ref(value))
        return value

    monkeypatch.setattr(process, "bytearray", make_buffer, raising=False)
    monkeypatch.setattr(step_protocol, "CONTENT_LIMIT", 1000)
    monkeypatch.setattr(step_protocol, "FRAME_LIMIT", 2048)
    monkeypatch.setattr(process, "STDOUT_LIMIT", 4096)
    data = output(case)
    capture = process.collect_step_process(
        [sys.executable, "-c", f"import os; os.write(1, {data!r})"],
        request(),
        intent_digest="memory-check",
        timeout_seconds=5,
        streamed=not case.startswith("plain-"),
    )
    gc.collect()
    assert len(buffers) == 2
    assert all(reference() is None for reference in buffers)
    assert capture.process.stdout == data[:4096]
    assert capture.error is not None
