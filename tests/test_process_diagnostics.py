# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Real subprocess diagnostics and reference custody, independent of outcomes."""

import base64
import sys

import pytest
from record_builder import RecordBuilder
from test_record_append import append_intent

from executable_trug.content import (
    decode_content,
    evidence_workspace,
    json_bytes,
    read_object,
)
from executable_trug.json_codec import loads
from executable_trug.process import (
    ProcessCapture,
    collect_process,
    diagnostic,
    publish_capture,
)
from executable_trug.record import OperationWriter, read_record
from executable_trug.record_schema import RecordError

INTENT = "intent-under-test"


# AGENT developer SHALL IMPLEMENT FUNCTION test_environment_has_only_declared_adapter_values.
def test_environment_has_only_declared_adapter_values(tmp_path, monkeypatch):
    import json
    import os
    from pathlib import Path

    from executable_trug.process import snapshot_launch

    for name in (
        "HOME",
        "PATH",
        "API_KEY",
        "PYTHONPATH",
        "DRIVER_SECRET",
        "EXECUTABLE_TRUG_AGENT",
    ):
        monkeypatch.setenv(name, "driver-poison")
    worker = tmp_path / "worker.py"
    worker.write_text("import json, os; print(json.dumps(dict(os.environ)))")
    action = tmp_path / "action.py"
    action.write_text(
        "import json, os, subprocess, sys; "
        "child = subprocess.run([sys.executable, os.environ['EXECUTABLE_TRUG_AGENT']], "
        "capture_output=True, check=True); "
        "print(json.dumps([dict(os.environ), json.loads(child.stdout)]))"
    )
    sdk = Path(__file__).resolve().parents[1] / "src"
    argv, env = snapshot_launch(
        action, tmp_path, sdk, adapter_values={"EXECUTABLE_TRUG_AGENT": str(worker)}
    )
    assert env == {
        "EXECUTABLE_TRUG_AGENT": str(worker),
        "PYTHONPATH": os.pathsep.join((str(tmp_path), str(sdk))),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONCOERCECLOCALE": "0",
    }
    capture = collect_process(
        argv, b"{}", env=env, intent_digest=INTENT, timeout_seconds=5
    )
    assert capture.diagnostics["exit_code"] == 0
    assert json.loads(capture.stdout) == [env, env]
    assert "driver-poison" not in capture.stdout.decode()
    assert not list(tmp_path.rglob("__pycache__"))
    _, default_env = snapshot_launch(action, tmp_path, sdk)
    assert "EXECUTABLE_TRUG_AGENT" not in default_env
    with pytest.raises(ValueError, match="undeclared") as caught:
        snapshot_launch(action, tmp_path, sdk, adapter_values={"API_KEY": "bad"})
    assert caught.value.evidence["declaration"] == {
        "target": str(action),
        "adapter_value_names": ["API_KEY"],
        "adapter_values_type": "dict",
        "allowed_adapter_values": ["EXECUTABLE_TRUG_AGENT"],
    }
    assert caught.value.evidence["cause"]["message"] == str(caught.value)
    assert len(caught.value.evidence["citations"]) == 2


# AGENT developer SHALL IMPLEMENT FUNCTION collect.
def collect(script, timeout=5, request=b"{}"):
    return collect_process(
        [sys.executable, "-c", script],
        request,
        intent_digest=INTENT,
        timeout_seconds=timeout,
    )


# AGENT developer SHALL IMPLEMENT FUNCTION test_binary_stderr_caps_drain_without_deadlock.
def test_binary_stderr_caps_drain_without_deadlock():
    limit = 1024 * 1024  # R §6, independent of the implementation constant
    size = limit * 3 + 73
    result = collect(
        f"import os; os.write(1, b'x' * 200000); os.write(2, b'\\xff' * {size}); "
        "os.write(1, b'end'); assert len(__import__('sys').stdin.buffer.read()) == 200000",
        request=b"q" * 200000,
    )
    diag = result.diagnostics
    assert result.stdout == b"x" * 200000 + b"end"
    assert diag["stderr_bytes_seen"] == size
    assert diag["stderr_bytes_kept"] == limit
    assert base64.b64decode(diag["stderr_base64"]) == b"\xff" * limit
    assert diag["stderr_truncated"] is True
    assert diag["capture_complete"] is True
    assert diag["timed_out"] is False
    assert diag["exit_code"] == 0


# AGENT developer SHALL IMPLEMENT FUNCTION test_failure_text_truncation_keeps_complete_codepoint.
def test_failure_text_truncation_keeps_complete_codepoint():
    limit = 16 * 1024  # R §6, independent of the implementation constant
    reason = "x" * (limit - 1) + "€" + "tail"
    diag = diagnostic(intent_digest=INTENT, timeout_seconds=5, failure_reason=reason)
    assert diag["failure_reason"] == "x" * (limit - 1)
    assert diag["failure_reason_bytes_seen"] == len(reason.encode("utf-8"))
    assert diag["failure_reason_bytes_kept"] == limit - 1
    assert diag["failure_reason_truncated"] is True
    assert diag["intent_digest"] == INTENT


# AGENT developer SHALL IMPLEMENT FUNCTION test_spawn_signal_timeout_and_missing_capture_distinct.
def test_spawn_signal_timeout_and_missing_capture_distinct(tmp_path):
    spawned = collect_process(
        [str(tmp_path / "absent")],
        b"",
        intent_digest=INTENT,
        timeout_seconds=5,
    ).diagnostics
    killed = collect(
        "import os, signal; os.kill(os.getpid(), signal.SIGTERM)"
    ).diagnostics
    timeout = collect(
        "import os, time; os.write(2, b'before'); time.sleep(30)", timeout=0.2
    ).diagnostics
    assert spawned["failure_code"] == "spawn_failed"
    assert spawned["exit_code"] is None and spawned["signal"] is None
    assert spawned["failure_reason"] and spawned["timed_out"] is False
    assert killed["signal"] == 15 and killed["exit_code"] is None
    assert killed["failure_code"] is None and killed["timed_out"] is False
    assert timeout["timed_out"] is True and timeout["failure_code"] == "timeout"
    assert timeout["exit_code"] is None and timeout["signal"] == 9
    assert base64.b64decode(timeout["stderr_base64"]) == b"before"
    for diag in (spawned, killed, timeout):
        assert diag["intent_digest"] == INTENT
        assert diag["capture_complete"] is True
    run = tmp_path / "run"
    with OperationWriter(run, None, create=True) as writer:
        with pytest.raises(RecordError) as caught:
            publish_capture(writer, ProcessCapture(b"partial", None))
        assert caught.value.reason == "missing_capture"
        refs = caught.value.evidence
        assert refs["diagnostics_ref"] is None
        assert read_object(run, refs["response_ref"]) == b"partial"
        assert read_object(run, refs["evidence_manifest_ref"]) == b"[]"


# AGENT developer SHALL IMPLEMENT FUNCTION test_nonzero_exit_and_stderr_do_not_override_valid_outcome.
def test_nonzero_exit_and_stderr_do_not_override_valid_outcome(tmp_path):
    result = collect(
        'import os; os.write(1, b\'{"outcome":"authored","state":{"a":0}}\'); os.write(2,b\'warning\'); raise SystemExit(7)'
    )
    assert loads(result.stdout.decode("utf-8")) == {
        "outcome": "authored",
        "state": {"a": 0},
    }
    assert result.diagnostics["exit_code"] == 7
    assert result.diagnostics["failure_code"] is None
    with OperationWriter(tmp_path / "run", None, create=True) as writer:
        refs = publish_capture(writer, result)
        assert (
            loads(read_object(writer.run, refs["response_ref"]).decode("utf-8"))[
                "outcome"
            ]
            == "authored"
        )
        diag = decode_content(
            read_object(writer.run, refs["diagnostics_ref"]), "json-utf8-v1"
        )
        assert base64.b64decode(diag["stderr_base64"]) == b"warning"
        assert not list((writer.run / "record/entries").iterdir())


# AGENT developer SHALL IMPLEMENT FUNCTION test_refused_result_retains_diagnostics_and_evidence_refs.
@pytest.mark.parametrize("stdout", [b"invalid\xff", b'{"outcome":"not-authored"}'])
def test_refused_result_retains_diagnostics_and_evidence_refs(tmp_path, stdout):
    run = tmp_path / "run"
    builder = RecordBuilder(run)
    builder.start(state={"unchanged": 1})
    with OperationWriter(run, builder.head) as writer:
        intent = append_intent(writer)["head"]["entry_digest"]
        result = collect_process(
            [
                sys.executable,
                "-c",
                f"import os; os.write(1, {stdout!r}); os.write(2, b'diagnostic'); raise SystemExit(2)",
            ],
            b"{}",
            intent_digest=intent,
            timeout_seconds=5,
        )
        evidence_workspace(run)
        (run / "content/evidence/tickets/proof").write_bytes(b"proof\x00")
        refs = publish_capture(writer, result)
        # Refusal validation belongs to the completing operation. Its detail
        # object retains this exact bundle, including unparseable raw response.
        detail_ref = writer.object(
            json_bytes(refs),
            "json-utf8-v1",
            "application/json",
        )
        detail = decode_content(read_object(run, detail_ref), "json-utf8-v1")
        assert read_object(run, detail["response_ref"]) == stdout
        diag = decode_content(
            read_object(run, detail["diagnostics_ref"]), "json-utf8-v1"
        )
        assert base64.b64decode(diag["stderr_base64"]) == b"diagnostic"
        assert diag["intent_digest"] == intent
        manifest = decode_content(
            read_object(run, detail["evidence_manifest_ref"]), "evidence-manifest-v1"
        )
        assert manifest[0]["path"] == "tickets/proof"
        assert read_object(run, manifest[0]["object_ref"]) == b"proof\x00"
        position = dict(writer.view.position)
        position.update(
            phase="halted",
            halt_reason="capability_result_refused",
            halt_node=position["cursor"],
            pending_intent=None,
        )
        writer.append(
            "refusal",
            {
                "attempted_operation": "invoke",
                "node": position["cursor"],
                "reason_code": "capability_result_refused",
                "detail_ref": detail_ref,
                "snapshot_check": None,
                "intent_digest": intent,
                "position": position,
            },
        )
    verified = read_record(run)
    assert [entry["kind"] for entry in verified.entries] == [
        "start",
        "step_intent",
        "refusal",
    ]
    assert verified.entries[-1]["data"]["detail_ref"] == detail_ref
    assert verified.position["pending_intent"] is None
    assert verified.state == {"unchanged": 1}
    assert verified.content_status == "available"


# AGENT developer SHALL IMPLEMENT FUNCTION test_capture_failure_retains_published_refs.
def test_capture_failure_retains_published_refs(tmp_path):
    run = tmp_path / "run"
    with OperationWriter(run, None, create=True) as writer:
        evidence_workspace(run)
        (run / "content/evidence/link").symlink_to("tickets")
        capture = collect(
            "import os; os.write(1, b'bad-json'); os.write(2, b'context')"
        )
        with pytest.raises(RecordError) as caught:
            publish_capture(writer, capture)
        assert caught.value.reason == "evidence_capture_failed"
        refs = caught.value.evidence
        assert read_object(run, refs["response_ref"]) == b"bad-json"
        diag = decode_content(read_object(run, refs["diagnostics_ref"]), "json-utf8-v1")
        assert base64.b64decode(diag["stderr_base64"]) == b"context"
        assert refs["evidence_manifest_ref"] is None
        assert refs["cause"]["path"] == "link"


# AGENT developer SHALL IMPLEMENT FUNCTION test_timeout_drains_descendant_held_pipes.
def test_timeout_drains_descendant_held_pipes():
    capture = collect(
        "import os, time; "
        "pid=os.fork(); "
        "os.write(2, b'child') if pid == 0 else None; "
        "time.sleep(30) if pid == 0 else None",
        timeout=0.3,
    )
    assert capture.diagnostics["timed_out"] is True
    assert capture.diagnostics["capture_complete"] is True
    assert base64.b64decode(capture.diagnostics["stderr_base64"]) == b"child"


# AGENT developer SHALL IMPLEMENT FUNCTION test_non_utf8_evidence_retains_published_refs.
def test_non_utf8_evidence_retains_published_refs(tmp_path):
    import os

    run = tmp_path / "run"
    with OperationWriter(run, None, create=True) as writer:
        evidence_workspace(run)
        with open(os.fsencode(run / "content/evidence") + b"/proof-\xff", "wb") as file:
            file.write(b"proof")
        capture = ProcessCapture(
            b"response", diagnostic(intent_digest=INTENT, timeout_seconds=5)
        )
        with pytest.raises(RecordError) as caught:
            publish_capture(writer, capture)
        assert caught.value.reason == "evidence_capture_failed"
        refs = caught.value.evidence
        assert read_object(run, refs["response_ref"]) == b"response"
        assert (
            decode_content(read_object(run, refs["diagnostics_ref"]), "json-utf8-v1")
            == capture.diagnostics
        )
        assert refs["evidence_manifest_ref"] is None


# AGENT developer SHALL IMPLEMENT FUNCTION test_invalid_diagnostic_encoding_retains_response.
def test_invalid_diagnostic_encoding_retains_response(tmp_path):
    with OperationWriter(tmp_path / "run", None, create=True) as writer:
        diag = diagnostic(intent_digest=INTENT, timeout_seconds=5)
        diag["failure_reason"] = "bad\udcff"
        with pytest.raises(RecordError) as caught:
            publish_capture(writer, ProcessCapture(b"response", diag))
        assert caught.value.reason == "invalid_content_encoding"
        assert (
            read_object(writer.run, caught.value.evidence["response_ref"])
            == b"response"
        )
        assert caught.value.evidence["diagnostics_ref"] is None


# AGENT developer SHALL IMPLEMENT FUNCTION test_unencodable_spawn_and_failure_reason_classified.
def test_unencodable_spawn_and_failure_reason_classified():
    capture = collect_process(
        ["bad\ud800"], b"", intent_digest=INTENT, timeout_seconds=5
    )
    assert capture.diagnostics["failure_code"] == "spawn_failed"
    json_bytes(capture.diagnostics)
    diag = diagnostic(
        intent_digest=INTENT, timeout_seconds=5, failure_reason="bad\udcff"
    )
    assert diag["failure_code"] == "capture_failed"
    assert diag["capture_complete"] is False
    json_bytes(diag)


# AGENT developer SHALL IMPLEMENT FUNCTION test_evidence_publication_preserves_storage_error.
def test_evidence_publication_preserves_storage_error(tmp_path, monkeypatch):
    run = tmp_path / "run"
    with OperationWriter(run, None, create=True) as writer:
        original = writer.object
        calls = [0]

        def publish(*args, **kwargs):
            calls[0] += 1
            if calls[0] == 3:
                raise RecordError("record_write_failed", recorded=False, stage="rename")
            return original(*args, **kwargs)

        monkeypatch.setattr(writer, "object", publish)
        capture = ProcessCapture(
            b"response", diagnostic(intent_digest=INTENT, timeout_seconds=5)
        )
        with pytest.raises(RecordError) as caught:
            publish_capture(writer, capture)
        assert caught.value.reason == "record_write_failed"
        refs = caught.value.evidence
        assert refs["recorded"] is False and refs["stage"] == "rename"
        assert read_object(run, refs["response_ref"]) == b"response"
        assert (
            decode_content(read_object(run, refs["diagnostics_ref"]), "json-utf8-v1")
            == capture.diagnostics
        )
        assert refs["evidence_manifest_ref"] is None
