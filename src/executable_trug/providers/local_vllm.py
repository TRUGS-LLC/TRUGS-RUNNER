"""One nonstreaming request to the operator's loopback vLLM service.

The async HTTP transport owns its connection and closes it on every exit. Tests
inject a transport in Python; private configuration selects only this provider.
"""

from __future__ import annotations

import asyncio
import base64
import time
from urllib.parse import quote, urlsplit

from ..content import json_bytes
from ..gateway_config import local_url
from ..gateway_protocol import json_value, text_value
from ..json_codec import loads
from .sol import prepare_request


# AGENT developer SHALL DEFINE RECORD invalid_task_response.
class InvalidTaskResponse(ValueError):
    """The extracted message content failed the task JSON contract."""


# AGENT developer SHALL DEFINE RECORD http_capture.
class HTTPCapture:
    def __init__(self, limit):
        self.limit = limit
        self.status = None
        self.body = bytearray()
        self.seen = 0
        self.started = False
        self.complete = False
        self.request_sent = False

    # AGENT developer SHALL IMPLEMENT FUNCTION receive.
    def receive(self, chunk):
        self.started = True
        self.seen += len(chunk)
        self.body.extend(chunk[: max(0, self.limit - len(self.body))])
        if self.seen > self.limit:
            raise ValueError("http_capture_limit")


# AGENT developer SHALL DEFINE RECORD http_transport.
class HTTPTransport:
    """HTTP/1.0 and HTTP/1.1, with bounded headers and one response body.

    No proxy, redirect, decompression or retry is applied. A private connection
    seam lets offline tests supply streams instead of opening a network socket.
    """

    def __init__(self, *, _connect=None):
        self.connect = asyncio.open_connection if _connect is None else _connect

    # AGENT developer SHALL IMPLEMENT FUNCTION post.
    async def post(self, endpoint, body, credential, response, capture):
        url = urlsplit(endpoint)
        # localhost is an explicit loopback destination, independent of DNS.
        host = "127.0.0.1" if url.hostname == "localhost" else url.hostname
        reader, writer = await self.connect(
            host,
            url.port or (443 if url.scheme == "https" else 80),
            ssl=True if url.scheme == "https" else None,
            limit=min(65536, response.limit),
            **({"server_hostname": url.hostname} if url.scheme == "https" else {}),
        )
        try:
            path = quote(url.path, safe="/%:@!$&'()*+,;=-._~")
            headers = (
                f"POST {path} HTTP/1.1\r\nHost: {url.netloc}\r\n"
                "Content-Type: application/json\r\nAccept: application/json\r\n"
                f"Content-Length: {len(body)}\r\nConnection: close\r\n"
            ).encode("ascii")
            if credential is not None:
                headers += (
                    b"Authorization: Bearer " + credential.encode("utf-8") + b"\r\n"
                )
            # Mark before write: a failed drain leaves delivery uncertain.
            capture.invocation_may_have_begun = True
            writer.write(headers + b"\r\n" + body)
            await writer.drain()
            response.request_sent = True
            header_bytes = 0

            async def line():
                nonlocal header_bytes
                # Read within the budget before allocation, including when a
                # peer omits a newline. The stream also has a bounded buffer.
                raw = bytearray()
                while header_bytes < min(65536, response.limit):
                    char = await reader.read(1)
                    if not char:
                        raise EOFError("incomplete_http_headers")
                    header_bytes += 1
                    raw.extend(char)
                    if char == b"\n":
                        break
                if not raw.endswith(b"\r\n"):
                    raise ValueError("invalid_http_headers")
                return bytes(raw[:-2])

            status = (await line()).split(b" ", 2)
            if (
                len(status) < 2
                or status[0] not in {b"HTTP/1.0", b"HTTP/1.1"}
                or len(status[1]) != 3
                or not status[1].isdigit()
                or not 200 <= int(status[1]) <= 599
            ):
                raise ValueError("unsupported_http_status")
            response.status = int(status[1])
            fields = {}
            while raw := await line():
                name, colon, value = raw.partition(b":")
                name = name.lower()
                if (
                    not colon
                    or not name
                    or name in fields
                    or any(
                        c not in b"!#$%&'*+-.^_`|~0123456789abcdefghijklmnopqrstuvwxyz"
                        for c in name
                    )
                    or any(c < 32 and c != 9 or c == 127 for c in value)
                ):
                    raise ValueError("invalid_http_headers")
                fields[name] = value.strip().lower()
            if fields.get(b"content-encoding", b"identity") != b"identity":
                raise ValueError("unsupported_http_encoding")

            async def read_size(size):
                while size:
                    chunk = await reader.read(
                        min(65536, size, response.limit - len(response.body) + 1)
                    )
                    if not chunk:
                        raise EOFError("incomplete_http_body")
                    response.receive(chunk)
                    size -= len(chunk)

            if b"transfer-encoding" in fields:
                if (
                    fields[b"transfer-encoding"] != b"chunked"
                    or b"content-length" in fields
                ):
                    raise ValueError("unsupported_http_framing")
                while True:
                    size_text = (await line()).split(b";", 1)[0]
                    if not size_text or any(
                        c not in b"0123456789abcdefABCDEF" for c in size_text
                    ):
                        raise ValueError("invalid_http_chunk")
                    size = int(size_text, 16)
                    if size == 0:
                        while await line():
                            pass  # Trailers, like all response headers, stay transient.
                        break
                    await read_size(size)
                    if await reader.readexactly(2) != b"\r\n":
                        raise ValueError("invalid_http_chunk")
            elif b"content-length" in fields:
                length = fields[b"content-length"]
                if not length.isdigit():
                    raise ValueError("invalid_http_length")
                await read_size(int(length))
            else:
                while chunk := await reader.read(
                    min(65536, response.limit - len(response.body) + 1)
                ):
                    response.receive(chunk)
            response.started = response.complete = True
        finally:
            writer.close()
            # Closing the local connection supplies no remote generation status.
            try:
                await asyncio.wait_for(writer.wait_closed(), 0.2)
            except (OSError, TimeoutError):
                writer.transport.abort()


# AGENT developer SHALL IMPLEMENT FUNCTION decode_response.
def decode_response(body, capture, metadata):
    value = loads(body.decode("utf-8"), reject_duplicates=True)
    json_value(value)
    if not isinstance(value, dict):
        raise ValueError("invalid_http_response")  # noqa: TRY004 - Invalid JSON value.
    if "model" in value:
        model = value["model"]
        text_value(model)
        capture.reported_model = model
    if "usage" in value:
        usage = value["usage"]
        if not isinstance(usage, dict):
            raise ValueError("invalid_usage")
        mapped = {}
        for source, target in (
            ("prompt_tokens", "input"),
            ("completion_tokens", "output"),
            ("total_tokens", "total"),
        ):
            if source in usage:
                count = usage[source]
                if type(count) is not int or count < 0:
                    raise ValueError("invalid_usage")
                mapped[target] = count
        capture.token_usage = mapped
        metadata["usage"] = usage
    if "error" in value:
        error = value["error"]
        if not isinstance(error, dict):
            raise ValueError("invalid_provider_error")
        for name in ("message", "type", "code", "param"):
            if (
                name in error
                and error[name] is not None
                and not isinstance(error[name], str)
            ):
                raise ValueError("invalid_provider_error")
        metadata["error"] = error
        if error.get("code") in {"model_not_found", "model_unavailable"}:
            capture.status, capture.reason_code = "unavailable", "model_unavailable"
        return
    choices = value.get("choices")
    if not isinstance(choices, list) or len(choices) != 1:
        raise ValueError("unsupported_choices")
    choice = choices[0]
    if not isinstance(choice, dict):
        raise ValueError("invalid_choice")  # noqa: TRY004 - Invalid JSON value.
    if "index" in choice and (type(choice["index"]) is not int or choice["index"] != 0):
        raise ValueError("unsupported_choice_index")
    if "finish_reason" in choice:
        finish = choice["finish_reason"]
        if not isinstance(finish, str):
            raise ValueError("invalid_finish_reason")
        metadata["finish_reason"] = finish
    message = choice.get("message")
    if not isinstance(message, dict):
        raise ValueError("invalid_message")  # noqa: TRY004 - Invalid JSON value.
    if "role" in message and (
        not isinstance(message["role"], str) or message["role"] != "assistant"
    ):
        raise ValueError("unsupported_message_role")
    content = message.get("content")
    if not isinstance(content, str):
        raise ValueError("invalid_message_content")  # noqa: TRY004 - Invalid JSON value.
    capture.retain("raw_response", content.encode("utf-8"))
    if (
        message.get("tool_calls") is not None
        or message.get("function_call") is not None
    ):
        raise ValueError("unsupported_tool_response")
    if metadata.get("finish_reason", "stop") not in {
        "stop",
        "length",
        "content_filter",
    }:
        raise ValueError("unsupported_finish_reason")
    try:
        answer = loads(content, reject_duplicates=True)
        json_value(answer)
    except ValueError:
        raise InvalidTaskResponse("invalid_task_json") from None
    if (
        not isinstance(answer, dict)
        or "result" not in answer
        or set(answer) - {"result", "state_patch"}
        or ("state_patch" in answer and not isinstance(answer["state_patch"], dict))
    ):
        raise InvalidTaskResponse("invalid_task_response")
    if metadata.get("finish_reason") in {"length", "content_filter"}:
        capture.reason_code = "step_response_incomplete"
        return
    if capture.provider_status == 200:
        capture.status, capture.reason_code = "ok", None


# AGENT developer SHALL DEFINE RECORD local_vllm_provider.
class LocalVllmProvider:
    def __init__(self, timeout_seconds=300, *, _transport=None):
        self.timeout = timeout_seconds
        self.transport = HTTPTransport() if _transport is None else _transport

    # AGENT developer SHALL IMPLEMENT FUNCTION __call__.
    async def __call__(self, model, task, capture):
        started = time.monotonic()
        capture.status, capture.reason_code = "failed", "model_call_failed"
        capture.invocation_may_have_begun = False
        response = HTTPCapture(max(1, capture.limit // 8))
        metadata = {}
        diagnostic = None
        cancelled = False
        capture.execution.update(
            timeout_seconds=self.timeout,
            cancelled=False,
            remote_generation_stopped=None,
        )
        try:
            settings = model.settings
            local_url(settings["base_url"])
            if settings["served_model"] != model.requested_model:
                raise ValueError("model_alias")
            prompt, schema = prepare_request(task)
            body = json_bytes(
                {
                    "model": model.requested_model,
                    "stream": False,
                    "messages": [
                        {
                            "role": "system",
                            "content": "Return the task JSON object matching this output schema: "
                            + schema.decode("utf-8"),
                        },
                        {"role": "user", "content": prompt.decode("utf-8")},
                    ],
                }
            )
            capture.retain("provider_request", body)
            if capture.truncated:
                diagnostic = "request_capture_limit"
                return
            async with asyncio.timeout(self.timeout):
                await self.transport.post(
                    settings["base_url"].rstrip("/") + "/chat/completions",
                    body,
                    settings.get("credential"),
                    response,
                    capture,
                )
            capture.provider_status = response.status
            if not response.complete:
                raise EOFError("incomplete_http_body")
            # Decode supplied evidence before selecting the HTTP outcome. A
            # stopped redirect or credential rejection still reports metadata.
            try:
                decode_response(bytes(response.body), capture, metadata)
            except InvalidTaskResponse:
                capture.reason_code = "step_response_invalid"
                diagnostic = "invalid_task_response"
            except (ValueError, UnicodeError):
                # An unsupported envelope is itself the received invalid
                # response; no extracted task answer is accepted from it.
                capture.retain("raw_response", bytes(response.body))
                capture.reason_code = "step_response_invalid"
                diagnostic = "invalid_or_unsupported_response"
            if 300 <= response.status < 400:
                capture.status, capture.reason_code = "failed", "model_call_failed"
                diagnostic = "http_redirect_stopped"
            elif response.status in {401, 403}:
                capture.status, capture.reason_code = "failed", "model_call_failed"
                diagnostic = "local_credential_rejected"
            elif response.status != 200 and capture.reason_code != "model_unavailable":
                capture.status, capture.reason_code = "failed", "model_call_failed"
                diagnostic = "http_error"
            elif "error" in metadata and capture.reason_code != "model_unavailable":
                diagnostic = "provider_error"
        except TimeoutError:
            capture.status = "timed_out"
            capture.complete = False
            diagnostic = "deadline_expired"
        except asyncio.CancelledError:
            capture.status = "cancelled"
            capture.complete = False
            cancelled = True
            diagnostic = "call_cancelled"
        except (OSError, EOFError):
            capture.complete = False
            diagnostic = (
                "http_interrupted" if response.started else "http_connection_failed"
            )
        except ValueError:
            capture.complete = False
            diagnostic = "invalid_http_or_configuration"
        finally:
            capture.provider_status = response.status
            capture.execution.update(
                diagnostic_code=diagnostic,
                elapsed_seconds=time.monotonic() - started,
                cancelled=cancelled,
                request_sent=response.request_sent,
                http_body_complete=response.complete,
                http_body_bytes_seen=response.seen,
                http_body_bytes_kept=len(response.body),
                reported_model_absent=capture.reported_model is None,
            )
            capture.retain(
                "provider_capture",
                json_bytes(
                    {
                        "http_status": response.status,
                        "body_base64": base64.b64encode(response.body).decode("ascii")
                        if response.started
                        else None,
                        "metadata": metadata,
                        "diagnostic_code": diagnostic,
                    }
                ),
            )
            capture.truncated = capture.truncated or response.seen > len(response.body)
            if capture.truncated:
                capture.complete = False
                capture.status, capture.reason_code = "failed", "model_call_failed"
        if cancelled:
            raise asyncio.CancelledError
