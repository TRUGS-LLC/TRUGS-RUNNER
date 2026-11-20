# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Closed private operator configuration for the future host gateway.

Parsing performs no filesystem, environment, provider or network discovery.
Settings stay on the gateway side; model resolution returns an exact match.
"""

from __future__ import annotations

import ipaddress
import math
import re
from dataclasses import asdict, dataclass
from pathlib import PurePosixPath
from types import MappingProxyType
from urllib.parse import urlsplit

from .gateway_protocol import (
    PROVIDERS,
    VERSION,
    GatewayLimits,
    GatewayProtocolError,
    json_value,
)
from .json_codec import dumps, loads

MAX_CONFIG_BYTES = 1024 * 1024
MAX_MODELS = 256


# AGENT developer SHALL DEFINE RECORD gateway_config_error.
class GatewayConfigError(ValueError):
    def __init__(self, code, *, provider_id=None):
        super().__init__(code)
        self.code = code
        self.provider_id = provider_id
        self.invocation_may_have_begun = False


# AGENT developer SHALL IMPLEMENT FUNCTION require.
def require(condition, code="invalid_gateway_configuration"):
    if not condition:
        raise GatewayConfigError(code)


# AGENT developer SHALL IMPLEMENT FUNCTION closed.
def closed(value, required, optional=frozenset()):
    require(
        isinstance(value, dict)
        and set(required) <= set(value)
        and not set(value) - set(required) - set(optional)
    )


# AGENT developer SHALL IMPLEMENT FUNCTION text_value.
def text_value(value):
    require(isinstance(value, str) and bool(value) and len(value) <= 4096)
    require("\x00" not in value and not any(ord(char) < 32 for char in value))


# AGENT developer SHALL IMPLEMENT FUNCTION absolute_path.
def absolute_path(value):
    text_value(value)
    require(
        PurePosixPath(value).is_absolute() and ".." not in PurePosixPath(value).parts
    )


# AGENT developer SHALL IMPLEMENT FUNCTION local_url.
def local_url(value):
    text_value(value)
    try:
        url = urlsplit(value)
        require(url.scheme in {"http", "https"} and url.hostname is not None)
        require(
            url.username is None
            and url.password is None
            and not url.query
            and not url.fragment
        )
        require(url.port is None or 0 < url.port <= 65535)
        host = url.hostname
        require(host == "localhost" or ipaddress.ip_address(host).is_loopback)
        require(".." not in PurePosixPath(url.path).parts)
    except ValueError:
        raise GatewayConfigError("invalid_gateway_configuration") from None


# AGENT developer SHALL DEFINE RECORD gateway_model_config.
@dataclass(frozen=True, repr=False)
class GatewayModelConfig:
    requested_model: str
    provider_id: str
    settings: MappingProxyType

    # AGENT developer SHALL IMPLEMENT FUNCTION public_identity.
    def public_identity(self):
        return {
            "requested_model": self.requested_model,
            "provider_id": self.provider_id,
        }


# AGENT developer SHALL DEFINE RECORD gateway_config.
@dataclass(frozen=True, repr=False)
class GatewayConfig:
    runtime_dir: str
    control_socket: str
    models: MappingProxyType
    call_timeout_seconds: float
    limits: GatewayLimits
    gateway_protocol_version: int = VERSION

    # AGENT developer SHALL IMPLEMENT FUNCTION resolve.
    def resolve(self, requested_model):
        if not isinstance(requested_model, str) or requested_model not in self.models:
            raise GatewayConfigError("model_unavailable")
        return self.models[requested_model]


# AGENT developer SHALL IMPLEMENT FUNCTION validate_config.
def validate_config(value):
    closed(
        value,
        {"gateway_protocol_version", "runtime_dir", "control_socket", "models"},
        {"call_timeout_seconds", "limits"},
    )
    try:
        json_value(value)
    except GatewayProtocolError:
        raise GatewayConfigError("invalid_gateway_configuration") from None
    require(
        type(value["gateway_protocol_version"]) is int
        and value["gateway_protocol_version"] == VERSION,
        "unsupported_gateway_protocol",
    )
    absolute_path(value["runtime_dir"])
    absolute_path(value["control_socket"])
    require(
        PurePosixPath(value["control_socket"]).parent
        == PurePosixPath(value["runtime_dir"])
    )
    timeout = value.get("call_timeout_seconds", 300)
    require(type(timeout) in {int, float})
    # Avoid converting arbitrarily large JSON integers to a C double.
    require(0 < timeout <= 1e9 and math.isfinite(timeout))
    limits_value = value.get("limits", asdict(GatewayLimits()))
    closed(limits_value, {"frame_bytes", "capture_bytes", "diagnostic_bytes"})
    try:
        limits = GatewayLimits(**limits_value)
    except ValueError:
        raise GatewayConfigError("invalid_gateway_limits") from None
    registry = value["models"]
    require(isinstance(registry, dict) and len(registry) <= MAX_MODELS)
    models = {}
    for requested, entry in registry.items():
        text_value(requested)
        closed(entry, {"provider_id", "settings"})
        provider = entry["provider_id"]
        require(
            isinstance(provider, str) and provider in PROVIDERS,
            "unsupported_gateway_provider",
        )
        settings = entry["settings"]
        if provider == "sol":
            closed(
                settings,
                {"executable", "expected_version", "executable_sha256", "login_home"},
            )
            absolute_path(settings["executable"])
            text_value(settings["expected_version"])
            require(
                isinstance(settings["executable_sha256"], str)
                and re.fullmatch(r"sha256:[0-9a-f]{64}", settings["executable_sha256"])
                is not None
            )
            if settings["login_home"] is not None:
                absolute_path(settings["login_home"])
        else:
            closed(settings, {"base_url", "served_model"}, {"credential"})
            local_url(settings["base_url"])
            text_value(settings["served_model"])
            require(settings["served_model"] == requested, "gateway_model_alias")
            if settings.get("credential") is not None:
                text_value(settings["credential"])
        models[requested] = GatewayModelConfig(
            requested, provider, MappingProxyType(dict(settings))
        )
    return GatewayConfig(
        value["runtime_dir"],
        value["control_socket"],
        MappingProxyType(models),
        timeout,
        limits,
    )


# AGENT developer SHALL IMPLEMENT FUNCTION decode_config.
def decode_config(source):
    require(
        isinstance(source, bytes) and len(source) <= MAX_CONFIG_BYTES,
        "gateway_configuration_limit",
    )
    try:
        value = loads(source.decode("utf-8"), reject_duplicates=True)
    except (ValueError, UnicodeError):
        raise GatewayConfigError("invalid_gateway_configuration") from None
    return validate_config(value)


# AGENT developer SHALL IMPLEMENT FUNCTION encode_config.
def encode_config(config):
    """Serialize private configuration bytes for gateway custody only."""
    value = {
        "gateway_protocol_version": config.gateway_protocol_version,
        "runtime_dir": config.runtime_dir,
        "control_socket": config.control_socket,
        "call_timeout_seconds": config.call_timeout_seconds,
        "limits": asdict(config.limits),
        "models": {
            name: {"provider_id": model.provider_id, "settings": dict(model.settings)}
            for name, model in config.models.items()
        },
    }
    validate_config(value)
    source = dumps(value, ensure_ascii=False).encode("utf-8")
    require(len(source) <= MAX_CONFIG_BYTES, "gateway_configuration_limit")
    return source
