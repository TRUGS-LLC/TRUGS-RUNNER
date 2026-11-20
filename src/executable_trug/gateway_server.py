"""Separate host gateway: operation leases own one endpoint and one call.

Provider factories are a private Python construction seam. The command reads
only the closed operator configuration; providers land in their owning PRs.
"""

from __future__ import annotations

import asyncio
import base64
import os
import socket
import stat
import time
import uuid
from pathlib import Path

from .content import json_bytes
from .gateway_config import GatewayConfigError
from .gateway_protocol import CAPTURE_FIELDS, GatewayProtocolError, encode_frame
from .gateway_transport import message, read_frame
from .json_codec import clone, loads
from .providers.local_vllm import LocalVllmProvider
from .providers.sol import SolProvider

# Linux sockaddr_un has room for 107 pathname bytes plus its terminator.
SOCKET_PATH_BYTES = 107


# AGENT developer SHALL IMPLEMENT FUNCTION check_socket_path.
def check_socket_path(path):
    if len(os.fsencode(path)) > SOCKET_PATH_BYTES:
        raise GatewayConfigError("gateway_socket_path_too_long")


# AGENT developer SHALL DEFINE RECORD call_capture.
class CallCapture:
    """Bounded, operation-local bytes updated while a provider is collecting.

    A provider marks invocation immediately before its external work and records
    its own exit/collection observations in execution. Cancellation is awaited
    before this object is transported; partial bytes remain available.
    """

    def __init__(self, limits):
        self.limit = limits.capture_bytes
        self.captures = dict.fromkeys(CAPTURE_FIELDS)
        self.status = "unavailable"
        self.reason_code = "model_unavailable"
        self.provider_status = None
        self.reported_model = None
        self.token_usage = None
        self.invocation_may_have_begun = False
        self.complete = True
        self.truncated = False
        self.bytes_seen = {}
        self.execution = {}

    # AGENT developer SHALL IMPLEMENT FUNCTION retain.
    def retain(self, name, source):
        if name not in CAPTURE_FIELDS or name == "execution":
            raise ValueError("invalid_capture_field")
        other = sum(
            len(raw)
            for key, raw in self.captures.items()
            if raw is not None and key != name
        )
        # Leave room for the collector's bounded execution observations.
        payload_limit = max(0, self.limit - 4096)
        kept = bytes(source[: max(0, payload_limit - other)])
        self.bytes_seen[name] = len(source)
        self.captures[name] = kept
        if len(kept) != len(source):
            self.truncated = True
            self.complete = False


# AGENT developer SHALL DEFINE RECORD attempt_lease.
class AttemptLease:
    def __init__(self, server, binding):
        self.server = server
        self.binding = clone(binding)
        self.binding_id = uuid.uuid4().hex
        self.path = server.runtime / ("a-" + self.binding_id[:12])
        self.endpoint = None
        self.writer = None
        self.provider_task = None
        self.timer = None
        self.claimed = False
        self.finished = asyncio.Event()
        self.finish_lock = asyncio.Lock()
        self.socket_removed = False
        self.capture = CallCapture(server.config.limits)
        self.provider_id = None
        self.requested_model = None
        self.started = time.monotonic()
        self.deadline = (
            asyncio.get_running_loop().time() + server.config.call_timeout_seconds
        )

    # AGENT developer SHALL IMPLEMENT FUNCTION identity.
    def identity(self):
        return {
            "gateway_instance_id": self.server.instance_id,
            "binding_id": self.binding_id,
        }

    # AGENT developer SHALL IMPLEMENT FUNCTION registered.
    def registered(self):
        return message(
            "registered",
            **self.identity(),
            attempt_socket=str(self.path),
            binding=self.binding,
        )

    # AGENT developer SHALL IMPLEMENT FUNCTION start.
    async def start(self):
        check_socket_path(self.path)
        self.endpoint = await self.server.listen(self.path, self.handle)
        self.timer = asyncio.create_task(self.expire())

    # AGENT developer SHALL IMPLEMENT FUNCTION expire.
    async def expire(self):
        try:
            async with asyncio.timeout_at(self.deadline):
                await self.finished.wait()
        except TimeoutError:
            await self.finish("timed_out")

    # AGENT developer SHALL IMPLEMENT FUNCTION finish.
    async def finish(self, cause):
        async with self.finish_lock:
            if self.finished.is_set():
                return
            if self.provider_task is not None and not self.provider_task.done():
                self.provider_task.cancel()
                await asyncio.gather(self.provider_task, return_exceptions=True)
            if cause != "completed":
                self.capture.status = (
                    "timed_out" if cause == "timed_out" else "cancelled"
                )
                self.capture.reason_code = "model_call_failed"
                self.capture.complete = False
            if self.endpoint is not None:
                self.endpoint.close()
            try:
                if self.endpoint is not None:
                    self.path.unlink(missing_ok=True)
                self.socket_removed = (
                    self.endpoint is not None or not self.path.exists()
                )
            except OSError:
                self.capture.execution["cleanup_failed"] = True
            self.capture.execution.update(
                cause=cause,
                elapsed_seconds=time.monotonic() - self.started,
                timeout_seconds=self.server.config.call_timeout_seconds,
                invocation_may_have_begun=self.capture.invocation_may_have_begun,
                capture_complete=self.capture.complete,
                truncated=self.capture.truncated,
                bytes_seen=self.capture.bytes_seen,
                bytes_kept={
                    key: len(raw)
                    for key, raw in self.capture.captures.items()
                    if raw is not None
                },
                socket_removed=self.socket_removed,
            )
            self.finished.set()
            if self.requested_model is None and self.writer is not None:
                self.writer.close()

    # AGENT developer SHALL IMPLEMENT FUNCTION completion.
    def completion(self):
        capture = self.capture
        raw_execution = json_bytes(capture.execution)
        remaining = capture.limit - sum(
            len(raw) for raw in capture.captures.values() if raw is not None
        )
        if len(raw_execution) <= remaining:
            capture.captures["execution"] = raw_execution
        else:
            capture.complete = False
            capture.status, capture.reason_code = "failed", "model_call_failed"
        return message(
            "completion",
            **self.identity(),
            provider_id=self.provider_id,
            requested_model=self.requested_model,
            attempted_model=self.requested_model,
            reported_model=capture.reported_model,
            status=capture.status,
            provider_status=capture.provider_status,
            token_usage=capture.token_usage,
            invocation_may_have_begun=capture.invocation_may_have_begun,
            capture_complete=capture.complete,
            reason_code=capture.reason_code,
            captures={
                key: None if raw is None else base64.b64encode(raw).decode("ascii")
                for key, raw in capture.captures.items()
            },
        )

    # AGENT developer SHALL IMPLEMENT FUNCTION invoke.
    async def invoke(self, call):
        capture = self.capture
        try:
            model = self.server.config.resolve(call["requested_model"])
        except GatewayConfigError:
            return
        self.provider_id = model.provider_id
        provider = self.server.providers.get(model.provider_id)
        if provider is None:
            return
        try:
            capture.invocation_may_have_begun = True
            await provider(model, clone(call["task"]), capture)
            if capture.status == "ok":
                if capture.truncated:
                    capture.status, capture.reason_code = "failed", "model_call_failed"
                    return
                if (
                    capture.reported_model is not None
                    and capture.reported_model != self.requested_model
                ):
                    capture.status, capture.reason_code = (
                        "failed",
                        "model_identity_mismatch",
                    )
                    return
                if capture.captures["raw_response"] is None:
                    capture.status, capture.reason_code = (
                        "failed",
                        "step_response_incomplete",
                    )
                    return
                answer = loads(
                    capture.captures["raw_response"].decode("utf-8"),
                    reject_duplicates=True,
                )
                if (
                    not isinstance(answer, dict)
                    or "result" not in answer
                    or set(answer) - {"result", "state_patch"}
                ):
                    raise ValueError("invalid_task_response")
                if "state_patch" in answer and not isinstance(
                    answer["state_patch"], dict
                ):
                    raise ValueError("invalid_task_response")
                capture.retain(
                    "final_response",
                    json_bytes(
                        {
                            "step_protocol_version": 2,
                            "invocation_token": self.binding["invocation_token"],
                            "evidence_refs": {},
                            **answer,
                        }
                    ),
                )
                if not capture.complete:
                    capture.status, capture.reason_code = "failed", "model_call_failed"
        except (ValueError, UnicodeError):
            capture.status, capture.reason_code = "failed", "step_response_invalid"
        except (OSError, RuntimeError):
            # Adapter exceptions become safe codes; configuration/credential text
            # remains in the daemon's custody rather than crossing the socket.
            capture.status, capture.reason_code = "failed", "model_call_failed"
            capture.complete = False

    # AGENT developer SHALL IMPLEMENT FUNCTION handle.
    async def handle(self, reader, writer):
        if self.claimed or self.finished.is_set():
            return
        self.claimed = True
        self.writer = writer
        self.endpoint.close()
        disconnect = None
        try:
            await self.server.send(writer, self.registered())
            call = await read_frame(reader, limits=self.server.config.limits)
            if call["kind"] != "call" or self.finished.is_set():
                raise GatewayProtocolError("invalid_gateway_message")
            self.requested_model = call["requested_model"]
            self.provider_task = asyncio.create_task(self.invoke(call))
            disconnect = asyncio.create_task(reader.read(1))
            done, _ = await asyncio.wait(
                (self.provider_task, disconnect), return_when=asyncio.FIRST_COMPLETED
            )
            if disconnect in done:
                await self.finish("cancelled")
                return
            await asyncio.gather(self.provider_task, return_exceptions=True)
            await self.finish(
                "timed_out"
                if asyncio.get_running_loop().time() >= self.deadline
                else "completed"
            )
            await self.server.send(writer, self.completion())
        except (OSError, ValueError):
            await self.finish("refused")
        finally:
            if disconnect is not None:
                disconnect.cancel()
                await asyncio.gather(disconnect, return_exceptions=True)


# AGENT developer SHALL DEFINE RECORD gateway_server.
class GatewayServer:
    def __init__(self, config, *, _providers=None):
        self.config = config
        self.runtime = Path(config.runtime_dir)
        self.instance_id = uuid.uuid4().hex
        self.providers = (
            {
                "sol": SolProvider(
                    config.call_timeout_seconds, config.limits.diagnostic_bytes
                ),
                "local-vllm": LocalVllmProvider(config.call_timeout_seconds),
            }
            if _providers is None
            else dict(_providers)
        )
        self.control = None
        self.leases = set()
        self.handlers = set()
        self.listeners = set()
        self.writers = set()
        self.created_runtime = False
        self.bound_control = False

    # AGENT developer SHALL IMPLEMENT FUNCTION track.
    def track(self, handler):
        async def tracked(reader, writer):
            task = asyncio.current_task()
            self.handlers.add(task)
            self.writers.add(writer)
            try:
                await handler(reader, writer)
            finally:
                writer.close()
                try:
                    await asyncio.wait_for(writer.wait_closed(), timeout=0.2)
                except (OSError, TimeoutError):
                    writer.transport.abort()
                self.writers.discard(writer)
                self.handlers.discard(task)

        return tracked

    # AGENT developer SHALL IMPLEMENT FUNCTION send.
    async def send(self, writer, value):
        writer.write(encode_frame(value, limits=self.config.limits))
        async with asyncio.timeout(min(2, self.config.call_timeout_seconds)):
            await writer.drain()

    # AGENT developer SHALL IMPLEMENT FUNCTION start.
    async def start(self):
        check_socket_path(self.config.control_socket)
        check_socket_path(self.runtime / ("a-" + "0" * 12))
        try:
            self.runtime.mkdir(mode=0o700)
            self.created_runtime = True
            self.runtime.chmod(0o700)
        except FileExistsError:
            info = self.runtime.lstat()
            if (
                not stat.S_ISDIR(info.st_mode)
                or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) != 0o700
            ):
                raise GatewayConfigError("gateway_runtime_not_private") from None
        self.control = await self.listen(
            Path(self.config.control_socket), self.handle_control
        )
        self.bound_control = True

    # AGENT developer SHALL IMPLEMENT FUNCTION listen.
    async def listen(self, path, handler):
        # Bind explicitly: a second daemon reports an occupied locator and leaves
        # the first daemon's socket alone. On Python 3.13+ asyncio removes the
        # supplied socket's pathname on close; on 3.11 finish unlinks it explicitly.
        endpoint = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        bound = False
        try:
            endpoint.bind(str(path))
            bound = True
            path.chmod(0o600)
            endpoint.listen()
            endpoint.setblocking(False)
            listener = await asyncio.start_unix_server(
                self.track(handler), sock=endpoint
            )
            self.listeners.add(listener)
            return listener
        except BaseException:
            endpoint.close()
            if bound:
                path.unlink(missing_ok=True)
            raise

    # AGENT developer SHALL IMPLEMENT FUNCTION handle_control.
    async def handle_control(self, reader, writer):
        lease = None
        phase = "registration"
        try:
            async with asyncio.timeout(self.config.call_timeout_seconds):
                registration = await read_frame(reader, limits=self.config.limits)
            if registration["kind"] != "register":
                raise GatewayProtocolError("invalid_gateway_message")
            binding = {
                key: value
                for key, value in registration.items()
                if key not in {"kind", "gateway_protocol_version"}
            }
            lease = AttemptLease(self, binding)
            self.leases.add(lease)
            await lease.start()
            await self.send(writer, lease.registered())
            phase = "closure"
            close_read = asyncio.create_task(
                read_frame(reader, limits=self.config.limits)
            )
            try:
                # A stranded lease also closes its control connection at deadline.
                async with asyncio.timeout_at(lease.deadline + 2):
                    request = await close_read
            finally:
                close_read.cancel()
                await asyncio.gather(close_read, return_exceptions=True)
            if request["kind"] != "close" or any(
                request[key] != value for key, value in lease.identity().items()
            ):
                raise GatewayProtocolError("invalid_gateway_message")
            await lease.finish(
                request["cause"]
                if request["cause"] in {"cancelled", "timed_out"}
                else "control_lost"
            )
            await self.send(
                writer,
                message(
                    "closed", **lease.identity(), socket_removed=lease.socket_removed
                ),
            )
        except (OSError, ValueError, TimeoutError):
            if lease is not None:
                await lease.finish("control_lost")
            try:
                await self.send(
                    writer,
                    message(
                        "error",
                        **(
                            lease.identity()
                            if lease
                            else {"gateway_instance_id": None, "binding_id": None}
                        ),
                        provider_id=None if lease is None else lease.provider_id,
                        reason_code="gateway_unreachable",
                        phase=phase,
                        invocation_may_have_begun=False
                        if lease is None
                        else lease.capture.invocation_may_have_begun,
                    ),
                )
            except (OSError, ValueError):
                pass
        finally:
            if lease is not None:
                await lease.finish("control_lost")
                if lease.timer is not None:
                    await lease.timer
                if lease.endpoint is not None:
                    await lease.endpoint.wait_closed()
                    self.listeners.discard(lease.endpoint)
                self.leases.discard(lease)

    # AGENT developer SHALL IMPLEMENT FUNCTION stop.
    async def stop(self):
        if self.control is not None:
            self.control.close()
        await asyncio.gather(
            *(lease.finish("control_lost") for lease in tuple(self.leases))
        )
        for writer in tuple(self.writers):
            writer.close()
        if self.handlers:
            await asyncio.gather(*tuple(self.handlers), return_exceptions=True)
        # Python 3.14 waits for accepted connections here; await only after
        # handlers have closed their writers, including the completion writer.
        await asyncio.gather(*(listener.wait_closed() for listener in self.listeners))
        self.listeners.clear()
        if self.bound_control:
            Path(self.config.control_socket).unlink(missing_ok=True)
            self.bound_control = False
        if self.created_runtime:
            self.runtime.rmdir()
            self.created_runtime = False
