# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""PR1 codec behavior, using synthetic settings and in-memory transport bytes."""

import base64
from dataclasses import replace

import pytest

from executable_trug.content import json_bytes
from executable_trug.gateway_config import (
    MAX_CONFIG_BYTES,
    GatewayConfigError,
    decode_config,
    encode_config,
)
from executable_trug.gateway_protocol import (
    GatewayDecoder,
    GatewayLimits,
    GatewayProtocolError,
    capture_bytes,
    decode_frame,
    encode_frame,
)
from executable_trug.identity import bytes_sha256
from executable_trug.json_codec import clone
from executable_trug.record_schema import entry_digest


# AGENT developer SHALL IMPLEMENT FUNCTION configuration.
def configuration():
    return {
        "gateway_protocol_version": 1,
        "runtime_dir": "/private/runtime",
        "control_socket": "/private/runtime/control.sock",
        "models": {
            "exact-sol": {
                "provider_id": "sol",
                "settings": {
                    "executable": "/private/bin/codex",
                    "expected_version": "synthetic-version",
                    "executable_sha256": bytes_sha256(b"synthetic-executable"),
                    "login_home": "/private/login",
                },
            },
            "exact-local": {
                "provider_id": "local-vllm",
                "settings": {
                    "base_url": "http://127.0.0.1:8000/v1",
                    "served_model": "exact-local",
                    "credential": "synthetic-private-credential",
                },
            },
        },
    }


# AGENT developer SHALL IMPLEMENT FUNCTION message.
def message(kind, **fields):
    return {"gateway_protocol_version": 1, "kind": kind, **fields}


# AGENT developer SHALL IMPLEMENT FUNCTION task.
def task():
    return {
        "step": {"id": "classify", "operation": "WRITE"},
        "program": "classifier",
        "input": {"text": "任务"},
        "instructions": {"skills": {}, "instruction_files": {}},
        "prompt": "Classify the selected text.",
        "response_contract": {"type": "object"},
    }


# AGENT developer SHALL IMPLEMENT FUNCTION completion.
def completion():
    return message(
        "completion",
        gateway_instance_id="gateway-one",
        binding_id="binding-one",
        provider_id="sol",
        requested_model="exact-sol",
        attempted_model="exact-sol",
        reported_model=None,
        status="ok",
        provider_status=0,
        token_usage={"input": 7},
        invocation_may_have_begun=True,
        capture_complete=True,
        reason_code=None,
        captures={
            "provider_request": base64.b64encode(json_bytes(task())).decode(),
            "raw_response": base64.b64encode(b'\xff\x00{"result":1}').decode(),
            "provider_capture": None,
            "final_response": base64.b64encode(
                json_bytes(
                    {
                        "step_protocol_version": 2,
                        "invocation_token": "token-one",
                        "result": 1,
                        "evidence_refs": {},
                    }
                )
            ).decode(),
            "execution": base64.b64encode(b'{"elapsed_seconds":0.25}').decode(),
        },
    )


# AGENT SHALL VALIDATE RECORD test_gateway_config_resolves_exact_model_and_private_settings.
def test_gateway_config_resolves_exact_model_and_private_settings():
    config = decode_config(json_bytes(configuration()))
    sol = config.resolve("exact-sol")
    assert sol.provider_id == "sol"
    assert sol.settings["login_home"] == "/private/login"
    assert (
        config.resolve("exact-local").settings["credential"]
        == "synthetic-private-credential"
    )
    assert config.call_timeout_seconds == 300
    assert config.limits == GatewayLimits()
    assert encode_config(decode_config(encode_config(config))) == encode_config(config)
    assert sol.public_identity() == {
        "requested_model": "exact-sol",
        "provider_id": "sol",
    }
    call = decode_frame(
        encode_frame(message("call", requested_model=sol.requested_model, task=task()))
    )
    assert call == message("call", requested_model="exact-sol", task=task())
    assert b"/private" not in json_bytes(call)
    assert "synthetic-private-credential" not in repr(config)
    assert "/private/login" not in repr(sol)
    for missing in ("absent", "EXACT-SOL", "exact-sol "):
        with pytest.raises(GatewayConfigError) as error:
            config.resolve(missing)
        assert error.value.code == "model_unavailable"
        assert error.value.invocation_may_have_begun is False
    explicit = configuration() | {
        "call_timeout_seconds": 2.5,
        "limits": {"frame_bytes": 2048, "capture_bytes": 256, "diagnostic_bytes": 64},
    }
    assert decode_config(json_bytes(explicit)).limits.capture_bytes == 256
    assert decode_config(json_bytes(explicit)).call_timeout_seconds == 2.5
    for host in ("localhost", "[::1]", "127.0.0.2"):
        local = configuration()
        local["models"]["exact-local"]["settings"]["base_url"] = (
            f"http://{host}:8000/v1"
        )
        assert (
            decode_config(json_bytes(local)).resolve("exact-local").provider_id
            == "local-vllm"
        )
    bad_configs = [
        configuration() | {field: value}
        for field, value in (
            ("gateway_protocol_version", True),
            ("gateway_protocol_version", 2),
            ("call_timeout_seconds", 0),
            ("call_timeout_seconds", float("inf")),
            ("control_socket", "/elsewhere/control.sock"),
            ("runtime_dir", "relative"),
            ("extra", "synthetic-private-credential"),
            (
                "limits",
                {"frame_bytes": False, "capture_bytes": 1, "diagnostic_bytes": 1},
            ),
        )
    ]
    for provider in ("scripted", "hosted", []):
        bad = configuration()
        bad["models"]["exact-sol"]["provider_id"] = provider
        bad_configs.append(bad)
    for key, value in (
        ("served_model", "alias"),
        ("base_url", "http://192.0.2.1/v1"),
        ("base_url", "http://user:secret@localhost/v1"),
        ("base_url", "http://localhost:bad/v1"),
        ("extra", "secret"),
    ):
        bad = configuration()
        bad["models"]["exact-local"]["settings"][key] = value
        bad_configs.append(bad)
    for bad in bad_configs:
        with pytest.raises(GatewayConfigError) as error:
            decode_config(json_bytes(bad))
        assert str(error.value) in {
            "invalid_gateway_configuration",
            "unsupported_gateway_protocol",
            "unsupported_gateway_provider",
            "invalid_gateway_limits",
            "gateway_model_alias",
        }
        assert "secret" not in str(error.value)
    for source in (
        b'{"models":{},"models":{}}',
        b"\xff",
        b"x" * (MAX_CONFIG_BYTES + 1),
    ):
        with pytest.raises(GatewayConfigError):
            decode_config(source)


# AGENT SHALL VALIDATE RECORD test_gateway_wire_registration_call_completion_and_close.
def test_gateway_wire_registration_call_completion_and_close():
    binding = {
        "run_id": "run-one",
        "action_id": "classify",
        "attempt": 1,
        "intent_digest": entry_digest({"kind": "step_intent", "attempt": 1}),
        "invocation_token": "token-one",
    }
    identity = {"gateway_instance_id": "gateway-one", "binding_id": "binding-one"}
    messages = [
        message("register", **binding),
        message(
            "registered",
            **identity,
            attempt_socket="/private/runtime/attempt-one.sock",
            binding=binding,
        ),
        message("call", requested_model="exact-sol", task=task()),
        completion(),
        message("close", **identity, cause="completed"),
        message("closed", **identity, socket_removed=True),
        message(
            "error",
            **identity,
            provider_id="sol",
            reason_code="gateway_key_missing",
            phase="dispatch",
            invocation_may_have_begun=False,
        ),
    ]
    stream = GatewayDecoder()
    received = []
    for expected in messages:
        frame = encode_frame(expected)
        assert int.from_bytes(frame[:4], "big") == len(frame) - 4
        assert decode_frame(frame) == expected
        for index in range(0, len(frame), 7):
            received.extend(stream.feed(frame[index : index + 7]))
    stream.finish()
    assert received == messages
    assert (
        GatewayDecoder().feed(b"".join(encode_frame(row) for row in messages))
        == messages
    )
    completed = received[3]
    assert (
        capture_bytes(completed["captures"]["raw_response"]) == b'\xff\x00{"result":1}'
    )
    assert capture_bytes(completed["captures"]["provider_capture"]) is None
    assert completed["reported_model"] is None and completed["token_usage"] == {
        "input": 7
    }
    partial = completion() | {
        "status": "timed_out",
        "reason_code": "model_call_failed",
        "capture_complete": False,
    }
    partial["captures"]["raw_response"] = (
        ""  # Received empty bytes differ from absent capture.
    )
    partial["captures"]["final_response"] = None
    assert decode_frame(encode_frame(partial)) == partial
    assert capture_bytes("") == b""
    for row in messages:
        for field in ("gateway_protocol_version", "binding_id"):
            if field in row:
                bad = clone(row)
                del bad[field]
                with pytest.raises(GatewayProtocolError):
                    encode_frame(bad)
    for bad in (
        completion() | {"capture_complete": False},
        completion()
        | {"captures": completion()["captures"] | {"final_response": None}},
    ):
        with pytest.raises(GatewayProtocolError):
            encode_frame(bad)


# AGENT SHALL VALIDATE RECORD test_gateway_protocol_reports_bad_frames_and_limits.
def test_gateway_protocol_reports_bad_frames_and_limits():
    limits = GatewayLimits(frame_bytes=1024, capture_bytes=8, diagnostic_bytes=16)
    raw_frames = [
        (b"\xff", "malformed_gateway_json"),
        (b"{broken-json-longer-than-diagnostic-cap", "malformed_gateway_json"),
        (
            b'{"gateway_protocol_version":1,"gateway_protocol_version":1}',
            "malformed_gateway_json",
        ),
        (
            json_bytes(
                message("call", requested_model="exact-sol", task={})
                | {"gateway_protocol_version": 2}
            ),
            "unsupported_gateway_protocol",
        ),
    ]
    for body, code in raw_frames:
        wire = len(body).to_bytes(4, "big") + body
        decoder = GatewayDecoder(limits=limits)
        with pytest.raises(GatewayProtocolError) as error:
            decoder.feed(wire)
        assert error.value.code == code
        assert error.value.received == wire[:16]
        assert error.value.bytes_seen == len(wire)
        assert error.value.truncated == (len(wire) > 16)
        with pytest.raises(GatewayProtocolError) as repeated:
            decoder.finish()
        assert repeated.value is error.value
    for length in (0, 1025, 2**32 - 1):
        header = length.to_bytes(4, "big")
        with pytest.raises(GatewayProtocolError) as error:
            GatewayDecoder(limits=limits).feed(header)
        assert (
            error.value.code == "gateway_frame_limit" and error.value.received == header
        )
    good = encode_frame(message("call", requested_model="exact-sol", task={}))
    for source in (good[:2], good[:-1]):
        decoder = GatewayDecoder(limits=limits)
        assert decoder.feed(source) == []
        with pytest.raises(GatewayProtocolError) as error:
            decoder.finish()
        assert error.value.code == "incomplete_gateway_frame"
        assert error.value.received == source[:16]
    for source in (b"", good + good):
        with pytest.raises(GatewayProtocolError, match="gateway_frame_count"):
            decode_frame(source)
    with pytest.raises(GatewayProtocolError, match="gateway_frame_limit"):
        encode_frame(
            message("call", requested_model="exact-sol", task={}),
            limits=replace(limits, frame_bytes=16),
        )
    for capture, code in (
        ("@@", "invalid_gateway_capture"),
        (base64.b64encode(b"123456789").decode(), "gateway_capture_limit"),
    ):
        with pytest.raises(GatewayProtocolError, match=code):
            capture_bytes(capture, limits=limits)
    for field, value in (
        ("status", []),
        ("provider_id", []),
        ("token_usage", {"total": True}),
        ("attempted_model", "other"),
        ("extra", "unknown"),
    ):
        with pytest.raises(GatewayProtocolError):
            encode_frame(completion() | {field: value})
    with pytest.raises(GatewayProtocolError, match="gateway_capture_limit"):
        encode_frame(completion(), limits=limits)
    with pytest.raises(ValueError, match="invalid_gateway_limits"):
        GatewayLimits(frame_bytes=True)
