# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Real v2 process capture, provisional streaming and referenced refusal evidence."""

import base64
import sys

import pytest
from test_step_protocol_v2 import TOKEN, request, response

from executable_trug.content import decode_content, json_bytes, read_object
from executable_trug.process import collect_step_process, publish_step_capture
from executable_trug.record import OperationWriter
from executable_trug.record_schema import RecordError
from executable_trug.step_protocol import StepStream


def frame(kind, sequence, **payload):
    return {
        "step_protocol_version": 2,
        "invocation_token": TOKEN,
        "sequence": sequence,
        "kind": kind,
    } | payload


def wire(*frames):
    return b"".join(json_bytes(item) + b"\n" for item in frames)


def finish(data):
    stream = StepStream(TOKEN)
    stream.feed(data)
    return stream.finish()


# AGENT developer SHALL IMPLEMENT FUNCTION test_stream_order_identity_single_final_and_eof.
def test_stream_order_identity_single_final_and_eof():
    content = frame("content", 0, content={"text": "provisional"})
    final = frame("final", 1, response=response())
    assert finish(wire(content, final)) == response()
    assert finish(wire(final | {"sequence": 0}).rstrip(b"\n")) == response()
    invalids = [
        wire(content, content, final),
        wire(content | {"sequence": 2}, final),
        wire(content | {"sequence": True}, final),
        wire(content | {"sequence": 0.0}, final),
        wire(content | {"invocation_token": "other"}, final),
        wire(content | {"step_protocol_version": 1}, final),
        wire(content, final, final | {"sequence": 2}),
        wire(content, final, content | {"sequence": 2}),
        wire(content | {"state_patch": {"x": 9}}, final),
        wire(content | {"route": "GO"}, final),
        wire(final | {"sequence": 0, "response": response(invocation_token="other")}),
        wire(final | {"sequence": 0, "response": response(outcome="GO")}),
        wire(content | {"kind": []}, final),
        wire(frame("diagnostic", 0, diagnostic_base64="%"), final),
        b'{"kind":"content","kind":"final"}\n',
        b"\xff\n",
        b"[]\n",
        b"\n",
        wire(content, final) + b"garbage",
    ]
    for data in invalids:
        with pytest.raises(RecordError) as caught:
            finish(data)
        assert caught.value.reason in {
            "step_response_invalid",
            "unsupported_step_protocol",
        }
        assert caught.value.evidence["spec"]
    for data in (
        b"",
        wire(content),
        wire(frame("diagnostic", 0, diagnostic_base64="AA==")),
    ):
        with pytest.raises(RecordError) as caught:
            finish(data)
        assert caught.value.reason == "step_response_incomplete"
    stream = StepStream(TOKEN)
    stream.feed(wire(content, final))
    assert stream.finish() == response()
    with pytest.raises(RecordError):
        stream.feed(b"more")
    with pytest.raises(RecordError):
        stream.finish()


# AGENT developer SHALL IMPLEMENT FUNCTION test_chunks_are_provisional_and_diagnostics_retained.
def test_chunks_are_provisional_and_diagnostics_retained(tmp_path):
    raw = b"\xff\x00\r\n\x80"
    chunk = frame(
        "content",
        0,
        content={"result": "not accepted", "state_patch": {"x": 9}, "route": "GO"},
    )
    diagnostic = frame(
        "diagnostic", 1, diagnostic_base64=base64.b64encode(raw).decode()
    )
    provisional = StepStream(TOKEN)
    provisional.feed(wire(chunk, diagnostic))
    assert provisional.chunks == [chunk["content"]]
    with pytest.raises(RecordError, match="step_response_incomplete"):
        provisional.finish()
    valid = frame("final", 2, response=response(state_patch={"x": 7}))
    for suffix, reason in (
        (b"", "step_response_incomplete"),
        (b"{bad}\n", "step_response_invalid"),
        (wire(valid), None),
        (wire(valid, valid | {"sequence": 3}), "step_response_invalid"),
    ):
        data = wire(chunk, diagnostic) + suffix
        script = f"import os,sys; sys.stdin.buffer.read(); os.write(1,{data!r}); os.write(2,{raw!r})"
        capture = collect_step_process(
            [sys.executable, "-c", script],
            request(),
            intent_digest="intent",
            timeout_seconds=5,
        )
        assert capture.process.stdout == data
        assert capture.stream.chunks == [chunk["content"]]
        assert bytes(capture.stream.diagnostics) == raw
        assert base64.b64decode(capture.process.diagnostics["stderr_base64"]) == raw
        assert capture.process.diagnostics["intent_digest"] == "intent"
        assert capture.process.diagnostics["capture_complete"]
        run = tmp_path / (reason or "valid") / str(len(data))
        run.parent.mkdir(exist_ok=True)
        with OperationWriter(run, None, create=True) as writer:
            if reason:
                assert capture.response is None
                with pytest.raises(RecordError) as caught:
                    publish_step_capture(writer, capture)
                assert caught.value.reason == reason
                refs = caught.value.evidence
                detail = decode_content(
                    read_object(run, refs["protocol_detail_ref"]), "json-utf8-v1"
                )
                assert detail["reason"] == reason
                assert detail["spec"]
                assert refs["final_response_ref"] is None
            else:
                refs = publish_step_capture(writer, capture)
                assert capture.response == response(state_patch={"x": 7})
                assert (
                    decode_content(
                        read_object(run, refs["final_response_ref"]), "json-utf8-v1"
                    )
                    == capture.response
                )
            assert read_object(run, refs["response_ref"]) == data
            assert read_object(run, refs["stream_diagnostics_ref"]) == raw
            assert decode_content(
                read_object(run, refs["chunks_ref"]), "json-utf8-v1"
            ) == [chunk["content"]]
            diag = decode_content(
                read_object(run, refs["diagnostics_ref"]), "json-utf8-v1"
            )
            assert base64.b64decode(diag["stderr_base64"]) == raw
            # Publication is content-only; no observation, state or route entry.
            assert not list((run / "record/entries").glob("*.json"))


def test_incremental_consumer_receives_chunks_before_process_eof(tmp_path):
    from executable_trug.process import collect_process

    marker = tmp_path / "drained"
    seen = []

    def consume(data):
        seen.append(data)
        marker.touch()

    # Child waits for the consumer before finishing: buffered EOF-only capture
    # cannot satisfy this positive control (and will timeout).
    script = f"""import os,time,pathlib
os.write(1,b'first')
p=pathlib.Path({str(marker)!r})
while not p.exists(): time.sleep(.01)
os.write(1,b'last')
"""
    capture = collect_process(
        [sys.executable, "-c", script],
        b"",
        intent_digest="intent",
        timeout_seconds=3,
        stdout_consumer=consume,
    )
    assert not capture.diagnostics["timed_out"]
    assert b"".join(seen) == capture.stdout == b"firstlast"


def test_stream_diagnostic_cap_and_timeout_retains_refusal(tmp_path):
    raw = b"\xff" * (1024 * 1024 + 73)
    data = wire(
        frame("diagnostic", 0, diagnostic_base64=base64.b64encode(raw).decode()),
        frame("final", 1, response=response()),
    )
    stream = StepStream(TOKEN)
    stream.feed(data)
    assert stream.finish() == response()
    assert stream.diagnostic_bytes_seen == len(raw)
    assert bytes(stream.diagnostics) == raw[: 1024 * 1024]
    script = (
        "import os,time; os.write(1,"
        + repr(wire(frame("final", 0, response=response())))
        + "); os.write(2,b'\\xff'); time.sleep(10)"
    )
    capture = collect_step_process(
        [sys.executable, "-c", script],
        request(),
        intent_digest="intent",
        timeout_seconds=0.2,
    )
    assert capture.response is None
    assert capture.error.reason == "missing_capture"
    assert capture.process.diagnostics["timed_out"]
    assert base64.b64decode(capture.process.diagnostics["stderr_base64"]) == b"\xff"


def test_explicit_nonstreamed_final_and_no_format_fallback():
    from executable_trug.step_protocol import decode_response

    data = json_bytes(response())
    script = f"import os; os.write(1,{data!r})"
    capture = collect_step_process(
        [sys.executable, "-c", script],
        request(),
        intent_digest="intent",
        timeout_seconds=5,
        streamed=False,
    )
    assert capture.response == response()
    assert capture.error is None
    assert capture.process.stdout == data
    streamed = collect_step_process(
        [sys.executable, "-c", script],
        request(),
        intent_digest="intent",
        timeout_seconds=5,
    )
    assert streamed.response is None
    assert streamed.error.reason == "step_response_invalid"
    for bad in (
        b"{}",
        b"\xff",
        b'{"result":1,"result":2}',
        data + b"{}",
        wire(frame("final", 0, response=response())),
    ):
        with pytest.raises(RecordError) as caught:
            decode_response(bad, TOKEN)
        assert caught.value.reason == "step_response_invalid"
        assert caught.value.evidence["spec"]


def test_protocol_refusal_preserves_original_and_storage_failure(tmp_path, monkeypatch):
    script = "import os; os.write(1,b'{bad}\\n'); os.write(2,b'context')"
    capture = collect_step_process(
        [sys.executable, "-c", script],
        request(),
        intent_digest="intent",
        timeout_seconds=5,
    )
    assert capture.error.reason == "step_response_invalid"
    with OperationWriter(tmp_path / "run", None, create=True) as writer:
        real = writer.object
        calls = 0

        def fail_chunks(*args):
            nonlocal calls
            calls += 1
            if calls == 4:
                raise RecordError("record_write_failed", stage="content")
            return real(*args)

        monkeypatch.setattr(writer, "object", fail_chunks)
        with pytest.raises(RecordError) as caught:
            publish_step_capture(writer, capture)
        assert caught.value.reason == "step_response_invalid"
        assert caught.value.evidence["recorded"] is False
        assert caught.value.evidence["protocol_cause"]["spec"]
        assert caught.value.evidence["storage_cause"]["reason"] == "record_write_failed"
        assert (
            read_object(writer.run, caught.value.evidence["response_ref"])
            == capture.process.stdout
        )
        assert caught.value.evidence["diagnostics_ref"]
