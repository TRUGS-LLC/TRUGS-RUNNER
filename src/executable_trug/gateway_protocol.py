# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Gateway wire v1 codecs only; socket and provider operations follow in PR2.

A frame is a four-byte unsigned network-order length followed by UTF-8 JSON.
Received bytes on a codec error are bounded evidence, separate from safe codes.
"""

from __future__ import annotations

import base64
import binascii
import math
from dataclasses import dataclass

from .json_codec import clone, dumps, loads
from .record_schema import address

VERSION = 1
PROVIDERS = frozenset({"sol", "local-vllm"})
STATUSES = frozenset(
    {
        "ok",
        "unavailable",
        "failed",
        "timed_out",
        "cancelled",
        "interrupted",
        "gateway_unreachable",
    }
)
REASONS = frozenset(
    {
        "gateway_unreachable",
        "gateway_key_missing",
        "model_unavailable",
        "model_identity_mismatch",
        "model_call_failed",
        "step_response_incomplete",
        "step_response_invalid",
        "model_route_disobedience",
    }
)
PHASES = frozenset(
    {
        "configuration",
        "registration",
        "connect",
        "dispatch",
        "capture",
        "completion",
        "closure",
    }
)
BINDING_FIELDS = frozenset(
    {"run_id", "action_id", "attempt", "intent_digest", "invocation_token"}
)
CAPTURE_FIELDS = frozenset(
    {
        "provider_request",
        "raw_response",
        "provider_capture",
        "final_response",
        "execution",
    }
)
_FIELDS = {
    "register": BINDING_FIELDS,
    "registered": frozenset(
        {"gateway_instance_id", "binding_id", "attempt_socket", "binding"}
    ),
    "call": frozenset({"requested_model", "task"}),
    "completion": frozenset(
        {
            "gateway_instance_id",
            "binding_id",
            "provider_id",
            "requested_model",
            "attempted_model",
            "reported_model",
            "status",
            "provider_status",
            "token_usage",
            "invocation_may_have_begun",
            "capture_complete",
            "captures",
            "reason_code",
        }
    ),
    "close": frozenset({"gateway_instance_id", "binding_id", "cause"}),
    "closed": frozenset({"gateway_instance_id", "binding_id", "socket_removed"}),
    "error": frozenset(
        {
            "gateway_instance_id",
            "binding_id",
            "provider_id",
            "reason_code",
            "phase",
            "invocation_may_have_begun",
        }
    ),
}


# AGENT developer SHALL DEFINE RECORD gateway_limits.
@dataclass(frozen=True)
class GatewayLimits:
    frame_bytes: int = 8 * 1024 * 1024
    capture_bytes: int = 4 * 1024 * 1024
    diagnostic_bytes: int = 4096

    def __post_init__(self):
        for value, maximum in (
            (self.frame_bytes, 64 * 1024 * 1024),
            (self.capture_bytes, 48 * 1024 * 1024),
            (self.diagnostic_bytes, 64 * 1024),
        ):
            if type(value) is not int or not 0 < value <= maximum:
                raise ValueError("invalid_gateway_limits")


DEFAULT_LIMITS = GatewayLimits()


# AGENT developer SHALL DEFINE RECORD gateway_protocol_error.
class GatewayProtocolError(ValueError):
    def __init__(self, code, received=b"", *, limits=DEFAULT_LIMITS, bytes_seen=None):
        super().__init__(code)
        self.code = code
        self.received = bytes(received[: limits.diagnostic_bytes])
        self.bytes_seen = len(received) if bytes_seen is None else bytes_seen
        self.truncated = self.bytes_seen > len(self.received)


# AGENT developer SHALL IMPLEMENT FUNCTION require.
def require(condition, code="invalid_gateway_message"):
    if not condition:
        raise GatewayProtocolError(code)


# AGENT developer SHALL IMPLEMENT FUNCTION closed.
def closed(value, fields):
    require(isinstance(value, dict) and set(value) == set(fields))


# AGENT developer SHALL IMPLEMENT FUNCTION text_value.
def text_value(value, *, nullable=False, maximum=4096):
    if value is None and nullable:
        return
    require(isinstance(value, str) and bool(value))
    try:
        require(len(value.encode("utf-8")) <= maximum and "\x00" not in value)
    except UnicodeError:
        raise GatewayProtocolError("invalid_gateway_message") from None


# AGENT developer SHALL IMPLEMENT FUNCTION json_value.
def json_value(value):
    """Check the JSON domain iteratively, including finite numeric values."""
    pending = [(value, False)]
    active = set()
    while pending:
        item, leaving = pending.pop()
        if leaving:
            active.remove(id(item))
            continue
        if isinstance(item, (dict, list)):
            require(id(item) not in active)
            active.add(id(item))
            pending.append((item, True))
            if isinstance(item, dict):
                require(all(isinstance(key, str) for key in item))
                pending.extend((child, False) for child in item)
                pending.extend((child, False) for child in item.values())
            else:
                pending.extend((child, False) for child in item)
        elif isinstance(item, str):
            try:
                item.encode("utf-8")
            except UnicodeError:
                raise GatewayProtocolError("invalid_gateway_message") from None
        elif isinstance(item, float):
            require(math.isfinite(item))
        else:
            require(item is None or type(item) in {int, bool})


# AGENT developer SHALL IMPLEMENT FUNCTION validate_binding.
def validate_binding(value):
    closed(value, BINDING_FIELDS)
    for name in ("run_id", "action_id", "invocation_token"):
        text_value(value[name])
    require(type(value["attempt"]) is int and value["attempt"] > 0)
    require(address(value["intent_digest"]))


# AGENT developer SHALL IMPLEMENT FUNCTION capture_length.
def capture_length(value):
    if value is None:
        return 0
    require(isinstance(value, str))
    require(len(value) % 4 == 0, "invalid_gateway_capture")
    padding = 2 if value.endswith("==") else 1 if value.endswith("=") else 0
    return len(value) // 4 * 3 - padding


# AGENT developer SHALL IMPLEMENT FUNCTION capture_bytes.
def capture_bytes(value, *, limits=DEFAULT_LIMITS):
    """Decode a nullable transport capture after checking its encoded size."""
    if value is None:
        return None
    require(isinstance(value, str))
    require(capture_length(value) <= limits.capture_bytes, "gateway_capture_limit")
    try:
        result = base64.b64decode(value, validate=True)
    except (ValueError, binascii.Error):
        raise GatewayProtocolError("invalid_gateway_capture") from None
    require(len(result) <= limits.capture_bytes, "gateway_capture_limit")
    require(
        base64.b64encode(result).decode("ascii") == value, "invalid_gateway_capture"
    )
    return result


# AGENT developer SHALL IMPLEMENT FUNCTION validate_message.
def validate_message(value, *, limits=DEFAULT_LIMITS):
    require(isinstance(value, dict))
    require(
        type(value.get("gateway_protocol_version")) is int
        and value["gateway_protocol_version"] == VERSION,
        "unsupported_gateway_protocol",
    )
    kind = value.get("kind")
    require(isinstance(kind, str) and kind in _FIELDS)
    closed(value, _FIELDS[kind] | {"gateway_protocol_version", "kind"})
    json_value(value)
    if kind == "register":
        validate_binding({name: value[name] for name in BINDING_FIELDS})
    if kind in {"registered", "completion", "close", "closed", "error"}:
        for name in ("gateway_instance_id", "binding_id"):
            text_value(value[name], nullable=kind == "error")
        if kind == "error":
            require(
                (value["gateway_instance_id"] is None) == (value["binding_id"] is None)
            )
    if kind == "registered":
        text_value(value["attempt_socket"])
        require(value["attempt_socket"].startswith("/"))
        validate_binding(value["binding"])
    elif kind == "call":
        text_value(value["requested_model"])
        require(isinstance(value["task"], dict))
    elif kind == "completion":
        text_value(value["requested_model"])
        require(value["attempted_model"] == value["requested_model"])
        text_value(value["reported_model"], nullable=True)
        require(isinstance(value["status"], str) and value["status"] in STATUSES)
        require(
            value["provider_id"] is None
            or (
                isinstance(value["provider_id"], str)
                and value["provider_id"] in PROVIDERS
            )
        )
        require(
            value["reason_code"] is None
            or (
                isinstance(value["reason_code"], str)
                and value["reason_code"] in REASONS
            )
        )
        require(
            value["provider_status"] is None
            or type(value["provider_status"]) is int
            or isinstance(value["provider_status"], str)
        )
        if isinstance(value["provider_status"], str):
            text_value(value["provider_status"])
        require(type(value["invocation_may_have_begun"]) is bool)
        require(type(value["capture_complete"]) is bool)
        usage = value["token_usage"]
        require(usage is None or isinstance(usage, dict))
        if usage is not None:
            require(set(usage) <= {"input", "output", "total"})
            require(all(type(count) is int and count >= 0 for count in usage.values()))
        closed(value["captures"], CAPTURE_FIELDS)
        require(
            sum(capture_length(item) for item in value["captures"].values())
            <= limits.capture_bytes,
            "gateway_capture_limit",
        )
        for capture in value["captures"].values():
            capture_bytes(capture, limits=limits)
        if value["status"] == "ok":
            require(
                (
                    isinstance(value["provider_id"], str)
                    and value["provider_id"] in PROVIDERS
                )
                and value["reason_code"] is None
            )
            require(value["invocation_may_have_begun"] and value["capture_complete"])
            require(
                value["captures"]["raw_response"] is not None
                and value["captures"]["final_response"] is not None,
                "incomplete_gateway_completion",
            )
        else:
            require(
                isinstance(value["reason_code"], str)
                and value["reason_code"] in REASONS
            )
    elif kind == "close":
        require(
            isinstance(value["cause"], str)
            and value["cause"]
            in {"completed", "refused", "timed_out", "cancelled", "control_lost"}
        )
    elif kind == "closed":
        require(type(value["socket_removed"]) is bool)
    elif kind == "error":
        require(
            value["provider_id"] is None
            or (
                isinstance(value["provider_id"], str)
                and value["provider_id"] in PROVIDERS
            )
        )
        require(
            (isinstance(value["reason_code"], str) and value["reason_code"] in REASONS)
            and (isinstance(value["phase"], str) and value["phase"] in PHASES)
        )
        require(type(value["invocation_may_have_begun"]) is bool)
    return clone(value)


# AGENT developer SHALL IMPLEMENT FUNCTION encode_frame.
def encode_frame(value, *, limits=DEFAULT_LIMITS):
    checked = validate_message(value, limits=limits)
    payload = dumps(checked, ensure_ascii=False).encode("utf-8")
    require(0 < len(payload) <= limits.frame_bytes, "gateway_frame_limit")
    return len(payload).to_bytes(4, "big") + payload


# AGENT developer SHALL DEFINE RECORD gateway_decoder.
class GatewayDecoder:
    """Incremental decoder with a length check before accumulating the body.

    A failed decoder retains its first error; callers stop that connection.
    Socket readers use bounded reads and their own operation deadline.
    """

    def __init__(self, *, limits=DEFAULT_LIMITS):
        self.limits = limits
        self._header = bytearray()
        self._body = bytearray()
        self._length = None
        self._ended = False
        self.error = None

    def _fail(self, code):
        self.error = GatewayProtocolError(
            code,
            self._header + self._body[: self.limits.diagnostic_bytes],
            limits=self.limits,
            bytes_seen=len(self._header) + len(self._body),
        )
        raise self.error from None

    # AGENT developer SHALL IMPLEMENT FUNCTION feed.
    def feed(self, source):
        if self.error is not None:
            raise self.error from None
        require(not self._ended, "gateway_bytes_after_eof")
        pending = memoryview(source)
        messages = []
        while pending:
            if self._length is None:
                count = min(4 - len(self._header), len(pending))
                self._header.extend(pending[:count])
                pending = pending[count:]
                if len(self._header) < 4:
                    break
                self._length = int.from_bytes(self._header, "big")
                if not 0 < self._length <= self.limits.frame_bytes:
                    self._fail("gateway_frame_limit")
            count = min(self._length - len(self._body), len(pending))
            self._body.extend(pending[:count])
            pending = pending[count:]
            if len(self._body) < self._length:
                break
            try:
                value = loads(self._body.decode("utf-8"), reject_duplicates=True)
                messages.append(validate_message(value, limits=self.limits))
            except (ValueError, UnicodeError) as exc:
                self._fail(
                    exc.code
                    if isinstance(exc, GatewayProtocolError)
                    else "malformed_gateway_json"
                )
            self._header.clear()
            self._body.clear()
            self._length = None
        return messages

    # AGENT developer SHALL IMPLEMENT FUNCTION finish.
    def finish(self):
        if self.error is not None:
            raise self.error from None
        self._ended = True
        if self._header:
            self._fail("incomplete_gateway_frame")


# AGENT developer SHALL IMPLEMENT FUNCTION decode_frame.
def decode_frame(source, *, limits=DEFAULT_LIMITS):
    decoder = GatewayDecoder(limits=limits)
    messages = decoder.feed(source)
    decoder.finish()
    if len(messages) != 1:
        raise GatewayProtocolError("gateway_frame_count", source, limits=limits)
    return messages[0]
