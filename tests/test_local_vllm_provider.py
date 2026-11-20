"""Synthetic HTTP streams through provider completion and retained run content."""

import asyncio
import base64
import json
from pathlib import Path

import pytest
from test_model_v2 import retained
from test_sol_provider import recorded_call

from executable_trug.content import json_bytes
from executable_trug.gateway_config import GatewayConfigError, validate_config
from executable_trug.gateway_server import GatewayServer
from executable_trug.providers.local_vllm import HTTPTransport, LocalVllmProvider

FIXTURES = Path(__file__).parent / "fixtures/model-gateway/vllm"


# AGENT developer SHALL IMPLEMENT FUNCTION configuration.
def configuration(root, *, base="http://127.0.0.1:8000/v1/", timeout=1):
    return validate_config(
        {
            "gateway_protocol_version": 1,
            "runtime_dir": str(root / "runtime"),
            "control_socket": str(root / "runtime/c"),
            "call_timeout_seconds": timeout,
            "models": {
                "offline-model": {
                    "provider_id": "local-vllm",
                    "settings": {
                        "base_url": base,
                        "served_model": "offline-model",
                        "credential": "synthetic-local-credential",
                    },
                }
            },
        }
    )


# AGENT developer SHALL DEFINE RECORD synthetic_http.
class SyntheticHTTP:
    def __init__(self, reply, mode="normal"):
        self.reply, self.mode = reply, mode
        self.connections = []
        self.requests = []
        self.closed = False
        self.cancelled = False

    # AGENT developer SHALL IMPLEMENT FUNCTION connect.
    async def connect(self, host, port, **options):
        self.connections.append((host, port, options))
        if self.mode == "connect_failed":
            raise OSError("synthetic connection failure with private configuration")
        if self.mode == "connect_timeout":
            await asyncio.Future()
        reader = asyncio.StreamReader(limit=options["limit"])
        reader.feed_data(self.reply)
        if self.mode not in {"read_timeout", "cancel"}:
            reader.feed_eof()
        if self.mode == "cancel":
            # Cancellation arrives after the response headers and partial body.
            original_read = reader.read

            async def read(size):
                if not reader._buffer:
                    raise asyncio.CancelledError
                return await original_read(size)

            reader.read = read
        return reader, self

    # AGENT developer SHALL IMPLEMENT FUNCTION write.
    def write(self, raw):
        self.requests.append(raw)

    # AGENT developer SHALL IMPLEMENT FUNCTION drain.
    async def drain(self):
        if self.mode == "write_failed":
            raise OSError("synthetic interrupted send")

    # AGENT developer SHALL IMPLEMENT FUNCTION close.
    def close(self):
        self.closed = True

    # AGENT developer SHALL IMPLEMENT FUNCTION wait_closed.
    async def wait_closed(self):
        pass


# AGENT developer SHALL IMPLEMENT FUNCTION http_reply.
def http_reply(body, *, status=200, framing="length"):
    if framing == "chunked":
        return (
            f"HTTP/1.1 {status} Synthetic\r\nTransfer-Encoding: chunked\r\n\r\n".encode()
            + f"{len(body):x}\r\n".encode()
            + body
            + b"\r\n0\r\n\r\n"
        )
    header = f"Content-Length: {len(body)}\r\n" if framing == "length" else ""
    return f"HTTP/1.1 {status} Synthetic\r\n{header}\r\n".encode() + body


# AGENT developer SHALL IMPLEMENT FUNCTION run_http.
def run_http(
    root, raw, *, mode="normal", base="http://127.0.0.1:8000/v1/", contract=None
):
    config = configuration(root, base=base, timeout=0.01 if "timeout" in mode else 1)
    http = SyntheticHTTP(raw, mode)
    provider = LocalVllmProvider(
        config.call_timeout_seconds, _transport=HTTPTransport(_connect=http.connect)
    )

    async def invoke(*args):
        try:
            await provider(*args)
        except asyncio.CancelledError:
            # Retrieve the stopped capture after the provider propagates cancel.
            http.cancelled = True

    server = GatewayServer(config, _providers={"local-vllm": invoke})
    outcome = recorded_call(root, config, server=server, contract=contract)
    return http, outcome


@pytest.mark.parametrize("framing", ["length", "chunked", "close"])
# AGENT SHALL VALIDATE RECORD test_vllm_sends_exact_model_task_and_records_response.
def test_vllm_sends_exact_model_task_and_records_response(tmp_path, framing):
    body = (FIXTURES / "reported.http").read_bytes().split(b"\r\n\r\n", 1)[1]
    http, (result, view, call, execution, provider, capture, completion) = run_http(
        tmp_path, http_reply(body, framing=framing), contract={"type": "integer"}
    )
    assert isinstance(
        GatewayServer(configuration(tmp_path)).providers["local-vllm"],
        LocalVllmProvider,
    )
    assert (
        result["status"] == "terminal"
        and completion["status"] == call["status"] == "ok"
    )
    assert call["provider_id"] == "local-vllm" and call["provider_status"] == 200
    assert (
        call["requested_model"]
        == call["attempted_model"]
        == call["reported_model"]
        == "offline-model"
    )
    assert call["token_usage"] == {"input": 3, "output": 1, "total": 4}
    assert len(http.connections) == len(http.requests) == 1 and http.closed
    assert http.connections == [("127.0.0.1", 8000, {"ssl": None, "limit": 65536})]
    headers, sent = http.requests[0].split(b"\r\n\r\n", 1)
    assert headers.startswith(b"POST /v1/chat/completions HTTP/1.1\r\n")
    assert b"Authorization: Bearer synthetic-local-credential" in headers
    assert f"Content-Length: {len(sent)}".encode() in headers
    assert retained(view, call["provider_request_ref"]) == sent
    request = json.loads(sent)
    assert set(request) == {"model", "stream", "messages"}
    assert request["model"] == "offline-model" and request["stream"] is False
    system = request["messages"][0]
    prefix = "Return the task JSON object matching this output schema: "
    assert system["role"] == "system" and system["content"].startswith(prefix)
    assert json.loads(system["content"][len(prefix) :]) == {
        "type": "object",
        "required": ["result"],
        "additionalProperties": False,
        "properties": {
            "result": {"type": "integer"},
            "state_patch": {"type": "object"},
        },
    }
    prompt = json.loads(request["messages"][1]["content"])
    assert request["messages"][1]["role"] == "user"
    assert prompt == {
        "instruction": "Return only the task JSON object: required result and optional state_patch.",
        "task": retained(view, call["request_ref"]),
    }
    assert prompt["task"]["input"] == {"data": 7, "state": 0, "run_input": "reviewed λ"}
    assert retained(view, call["raw_response_ref"]) == b'{"result":7}'
    assert retained(view, call["final_response_ref"])["result"] == 7
    assert base64.b64decode(capture["body_base64"]) == body
    assert capture["metadata"]["finish_reason"] == "stop"
    assert capture["metadata"]["usage"]["prompt_tokens_details"] == {"cached_tokens": 2}
    assert provider["http_body_complete"] and provider["request_sent"]
    assert execution["invocation_may_have_begun"] and completion["capture_complete"]
    assert not execution["reported_model_absent"]
    assert all(
        b"synthetic-local-credential" not in base64.b64decode(raw)
        for raw in completion["captures"].values()
        if raw is not None
    )


@pytest.mark.parametrize("fixture", ["partial", "absent"])
# AGENT SHALL VALIDATE RECORD test_vllm_preserves_partial_usage_and_absent_fields.
def test_vllm_preserves_partial_usage_and_absent_fields(tmp_path, fixture):
    raw = (FIXTURES / f"{fixture}.http").read_bytes()
    http, (result, view, call, execution, provider, capture, completion) = run_http(
        tmp_path, raw, base="http://localhost:8000/v1"
    )
    assert result["status"] == "terminal" and completion["status"] == "ok"
    assert call["reported_model"] is None and execution["reported_model_absent"]
    assert call["token_usage"] == ({"output": 1} if fixture == "partial" else None)
    assert call["provider_status"] == 200 and capture["http_status"] == 200
    assert "finish_reason" not in capture["metadata"]
    assert ("usage" in capture["metadata"]) is (fixture == "partial")
    if fixture == "partial":
        assert capture["metadata"]["usage"]["completion_tokens_details"] == {
            "reasoning_tokens": 0
        }
    assert base64.b64decode(capture["body_base64"]) == raw.split(b"\r\n\r\n", 1)[1]
    assert retained(view, call["raw_response_ref"]) == b'{"result":7}'
    assert provider["remote_generation_stopped"] is None
    assert http.connections[0][0] == "127.0.0.1" and http.closed


@pytest.mark.parametrize(
    "case",
    [
        "error",
        "unavailable",
        "redirect",
        "credential",
        "redirect_reported",
        "credential_reported",
        "forbidden_reported",
        "forbidden_invalid",
        "connect_failed",
        "write_failed",
        "connect_timeout",
        "read_timeout",
        "cancel",
        "interrupted",
        "empty",
        "prose",
        "bad_task",
        "state_patch",
        "control",
        "mismatch",
        "length",
        "body_array",
        "model_type",
        "model_null",
        "model_nul",
        "model_long_utf8",
        "usage_type",
        "input_bool",
        "output_float",
        "total_negative",
        "choices_type",
        "choice_type",
        "multi_choice",
        "message_type",
        "content_type",
        "finish_type",
        "finish_unknown",
        "index_bool",
        "role_type",
        "tool_response",
        "error_code_type",
        "error_type",
        "nonfinite",
        "bad_headers",
        "header_limit",
        "large_length",
        "large_chunk",
        "duplicate_content",
        "capture_limit",
        "chunked_capture_limit",
        "close_capture_limit",
        "nonlocal",
    ],
)
# AGENT SHALL VALIDATE RECORD test_vllm_reports_http_errors_timeout_and_invalid_output.
def test_vllm_reports_http_errors_timeout_and_invalid_output(tmp_path, case):
    body = json.loads(
        (FIXTURES / "reported.http").read_bytes().split(b"\r\n\r\n", 1)[1]
    )
    raw = None
    mode = "normal"
    expected_status, reason = "failed", "step_response_invalid"
    base = "http://127.0.0.1:8000/v1"
    if case in {"error", "unavailable"}:
        raw = (FIXTURES / f"{case}.http").read_bytes()
        expected_status, reason = (
            ("unavailable", "model_unavailable")
            if case == "unavailable"
            else ("failed", "model_call_failed")
        )
    elif case in {"redirect", "credential"}:
        raw = http_reply(
            b"synthetic status body", status=307 if case == "redirect" else 401
        )
        reason = "model_call_failed"
    elif case in {
        "redirect_reported",
        "credential_reported",
        "forbidden_reported",
        "forbidden_invalid",
    }:
        if case == "forbidden_invalid":
            body["usage"]["prompt_tokens"] = True
        raw = http_reply(
            json_bytes(body),
            status=307
            if case == "redirect_reported"
            else 401
            if case == "credential_reported"
            else 403,
        )
        reason = "model_call_failed"
    elif case in {
        "connect_failed",
        "write_failed",
        "connect_timeout",
        "read_timeout",
        "cancel",
        "interrupted",
    }:
        mode = case
        raw = b"HTTP/1.1 200 Synthetic\r\nContent-Length: 100\r\n\r\npartial body"
        expected_status = (
            "timed_out"
            if "timeout" in case
            else "cancelled"
            if case == "cancel"
            else "failed"
        )
        reason = "model_call_failed"
    elif case == "nonlocal":
        with pytest.raises(GatewayConfigError):
            configuration(tmp_path, base="https://example.invalid/v1")
        return
    elif case == "bad_headers":
        raw = b"HTTP/1.1 200 Synthetic\r\nContent-Length: nope\r\n\r\n"
        reason = "model_call_failed"
    elif case == "header_limit":
        raw = b"HTTP/1.1 200 Synthetic\r\nX-Long: " + b"x" * 65536
        reason = "model_call_failed"
    elif case in {"large_length", "large_chunk"}:
        raw = (
            b"HTTP/1.1 200 Synthetic\r\nContent-Length: 18446744073709551615\r\n\r\nshort"
            if case == "large_length"
            else b"HTTP/1.1 200 Synthetic\r\nTransfer-Encoding: chunked\r\n\r\nffffffffffffffff\r\nshort"
        )
        reason = "model_call_failed"
    elif case.endswith("capture_limit"):
        framing = case.split("_")[0] if case != "capture_limit" else "length"
        raw = http_reply(b"x" * 600000, framing=framing)
        reason = "model_call_failed"
    elif case == "duplicate_content":
        body["choices"][0]["message"]["content"] = '{"result":7,"result":8}'
    elif case in {"empty", "prose", "bad_task", "state_patch", "control"}:
        body["choices"][0]["message"]["content"] = {
            "empty": "",
            "prose": 'Here: {"result":7}',
            "bad_task": '{"result":7,"extra":true}',
            "state_patch": '{"result":7,"state_patch":false}',
            "control": '{"result":{"route":"done"}}',
        }[case]
        if case == "control":
            expected_status, reason = "ok", "model_route_disobedience"
    elif case == "mismatch":
        body["model"] = "other-model"
        reason = "model_identity_mismatch"
    elif case == "length":
        body["choices"][0]["finish_reason"] = "length"
        reason = "step_response_incomplete"
    elif case == "body_array":
        body = []
    elif case.startswith("model_"):
        body["model"] = {
            "model_null": None,
            "model_type": [],
            "model_nul": "bad\x00id",
            "model_long_utf8": "λ" * 2049,
        }[case]
    elif case == "usage_type":
        body["usage"] = []
    elif case in {"input_bool", "output_float", "total_negative"}:
        field, value = {
            "input_bool": ("prompt_tokens", True),
            "output_float": ("completion_tokens", 1.5),
            "total_negative": ("total_tokens", -1),
        }[case]
        body["usage"][field] = value
    elif case in {"choices_type", "choice_type", "multi_choice"}:
        body["choices"] = {
            "choices_type": {},
            "choice_type": [False],
            "multi_choice": body["choices"] * 2,
        }[case]
    elif case == "error_code_type":
        body = {"error": {"code": [], "message": "Synthetic failure"}}
    elif case == "error_type":
        body = {"error": []}
    elif case == "nonfinite":
        raw = http_reply(b'{"usage":{"other":NaN},"choices":[]}')
    else:
        choice = body["choices"][0]
        if case == "message_type":
            choice["message"] = []
        elif case == "content_type":
            choice["message"]["content"] = {"result": 7}
        elif case.startswith("finish_"):
            choice["finish_reason"] = False if case == "finish_type" else "tool_calls"
        elif case == "index_bool":
            choice["index"] = True
        elif case == "role_type":
            choice["message"]["role"] = []
        elif case == "tool_response":
            choice["message"]["tool_calls"] = [{"type": "function"}]
    raw = http_reply(json_bytes(body)) if raw is None else raw
    http, (result, view, call, execution, provider, capture, completion) = run_http(
        tmp_path, raw, mode=mode, base=base
    )
    assert result["reason"] == execution["reason_code"] == reason
    assert call["status"] == completion["status"] == expected_status
    assert call["final_response_ref"] is None
    assert len(http.connections) == 1 and len(http.requests) <= 1
    assert http.closed is (case not in {"connect_failed", "connect_timeout"})
    assert execution["invocation_may_have_begun"] is (
        case not in {"connect_failed", "connect_timeout"}
    )
    assert http.cancelled is (case == "cancel")
    if case not in {
        "connect_failed",
        "connect_timeout",
        "write_failed",
        "bad_headers",
        "header_limit",
        "large_chunk",
        "large_length",
        "capture_limit",
        "chunked_capture_limit",
        "close_capture_limit",
    }:
        assert call["provider_status"] == int(raw.split(b" ")[1])
        assert base64.b64decode(capture["body_base64"]) == raw.split(b"\r\n\r\n", 1)[1]
    if case in {"read_timeout", "cancel", "interrupted", "large_length", "large_chunk"}:
        assert not completion["capture_complete"] and not provider["http_body_complete"]
        assert provider["remote_generation_stopped"] is None
    if case in {"empty", "prose", "bad_task", "state_patch", "length", "mismatch"}:
        assert (
            retained(view, call["raw_response_ref"])
            == body["choices"][0]["message"]["content"].encode()
        )
    if case == "unavailable":
        assert call["reported_model"] is None and call["token_usage"] is None
    if case in {"redirect_reported", "credential_reported", "forbidden_reported"}:
        assert completion["reported_model"] == call["reported_model"] == "offline-model"
        assert (
            completion["token_usage"]
            == call["token_usage"]
            == {
                "input": 3,
                "output": 1,
                "total": 4,
            }
        )
        assert not execution["reported_model_absent"]
        assert capture["metadata"] == {
            "usage": {
                "prompt_tokens": 3,
                "completion_tokens": 1,
                "total_tokens": 4,
                "prompt_tokens_details": {"cached_tokens": 2},
            },
            "finish_reason": "stop",
        }
        assert retained(view, call["raw_response_ref"]) == b'{"result":7}'
    if case in {"redirect", "credential", "forbidden_invalid"}:
        assert retained(view, call["raw_response_ref"]) == raw.split(b"\r\n\r\n", 1)[1]
        assert call["token_usage"] is None
    if (
        case in {"redirect", "credential"}
        or case.endswith("_reported")
        or case == "forbidden_invalid"
    ):
        assert (
            provider["diagnostic_code"]
            == capture["diagnostic_code"]
            == (
                "http_redirect_stopped"
                if case.startswith("redirect")
                else "local_credential_rejected"
            )
        )
        assert completion["reason_code"] == "model_call_failed"
        assert completion["capture_complete"] and provider["http_body_complete"]
    if case.endswith("capture_limit"):
        assert execution["truncated"] and not completion["capture_complete"]
        assert provider["http_body_bytes_kept"] == 4 * 1024 * 1024 // 8
        assert provider["http_body_bytes_seen"] == provider["http_body_bytes_kept"] + 1
