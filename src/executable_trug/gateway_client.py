"""Synchronous host client for one registered gateway attempt.

The caller owns its durable intent and uses a lease in a finally path (or with).
No runner operation or automatic retry is performed here.
"""

from __future__ import annotations

import os
import socket
import time

from .gateway_protocol import DEFAULT_LIMITS, GatewayProtocolError, encode_frame
from .gateway_transport import message, receive_frame
from .json_codec import clone


# AGENT developer SHALL DEFINE RECORD gateway_client_error.
class GatewayClientError(ValueError):
    def __init__(
        self, phase, *, invoked=False, cause=None, completion=None, provider_id=None
    ):
        super().__init__("gateway_unreachable")
        self.reason_code = "gateway_unreachable"
        self.phase = phase
        self.invocation_may_have_begun = invoked
        self.provider_id = provider_id
        self.diagnostic_code = getattr(cause, "code", "gateway_transport_failed")
        self.received = getattr(cause, "received", b"")
        self.bytes_seen = getattr(cause, "bytes_seen", 0)
        self.truncated = getattr(cause, "truncated", False)
        self.completion = completion


# AGENT developer SHALL DEFINE RECORD gateway_lease.
class GatewayLease:
    def __init__(
        self, control_socket, binding, *, timeout_seconds=305, limits=DEFAULT_LIMITS
    ):
        if timeout_seconds <= 0:
            raise ValueError("invalid_gateway_client_timeout")
        self.binding = clone(binding)
        self.limits = limits
        self.deadline = time.monotonic() + timeout_seconds
        self.control = None
        self.attempt = None
        self.registration = None
        self.completion = None
        self.dispatched = False
        self.closed = False
        try:
            request = encode_frame(message("register", **self.binding), limits=limits)
            self.control = self.connect(control_socket)
            self.control.sendall(request)
            reply = receive_frame(self.control, limits=limits, deadline=self.deadline)
            if reply["kind"] != "registered" or reply["binding"] != self.binding:
                raise GatewayProtocolError("gateway_binding_mismatch")
            self.registration = reply
        except (OSError, ValueError) as exc:
            self.drop()
            raise GatewayClientError("registration", cause=exc) from None

    # AGENT developer SHALL IMPLEMENT FUNCTION connect.
    def connect(self, path):
        connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            self.arm(connection)
            if path is None:
                raise GatewayProtocolError("gateway_locator_missing")
            connection.connect(os.fspath(path))
            return connection
        except BaseException:
            connection.close()
            raise

    # AGENT developer SHALL IMPLEMENT FUNCTION arm.
    def arm(self, connection, *, deadline=None):
        remaining = (self.deadline if deadline is None else deadline) - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("gateway_client_deadline")
        connection.settimeout(remaining)

    # AGENT developer SHALL IMPLEMENT FUNCTION identity.
    def identity(self):
        return {
            key: self.registration[key] for key in ("gateway_instance_id", "binding_id")
        }

    # AGENT developer SHALL IMPLEMENT FUNCTION dispatch.
    def dispatch(self, requested_model, task):
        phase = "connect"
        try:
            if self.closed or self.attempt is not None:
                raise GatewayProtocolError("gateway_attempt_already_used")
            frame = encode_frame(
                message("call", requested_model=requested_model, task=task),
                limits=self.limits,
            )
            self.attempt = self.connect(self.registration["attempt_socket"])
            greeting = receive_frame(
                self.attempt, limits=self.limits, deadline=self.deadline
            )
            if greeting != self.registration:
                raise GatewayProtocolError("gateway_binding_mismatch")
            phase = "dispatch"
            # Once sending starts, a transport loss leaves invocation uncertain.
            self.dispatched = True
            self.requested_model = requested_model
            self.arm(self.attempt)
            self.attempt.sendall(frame)
        except (OSError, ValueError) as exc:
            raise GatewayClientError(
                phase, invoked=self.dispatched, cause=exc
            ) from None

    # AGENT developer SHALL IMPLEMENT FUNCTION receive.
    def receive(self, *, _deadline=None):
        deadline = self.deadline if _deadline is None else _deadline
        try:
            if not self.dispatched or self.closed:
                raise GatewayProtocolError("gateway_call_not_dispatched")
            self.arm(self.attempt, deadline=deadline)
            reply = receive_frame(self.attempt, limits=self.limits, deadline=deadline)
            if (
                reply["kind"] != "completion"
                or any(reply[key] != value for key, value in self.identity().items())
                or reply["requested_model"] != self.requested_model
            ):
                raise GatewayProtocolError("gateway_binding_mismatch")
            # A completion is final only after EOF; retain a complete received
            # frame if trailing bytes or loss of EOF makes acceptance incomplete.
            self.completion = reply
            self.arm(self.attempt, deadline=deadline)
            trailing = self.attempt.recv(1)
            if trailing:
                raise GatewayProtocolError(
                    "gateway_trailing_bytes", trailing, limits=self.limits
                )
            return clone(reply)
        except (OSError, ValueError) as exc:
            raise GatewayClientError(
                "completion",
                invoked=self.dispatched,
                cause=exc,
                completion=self.completion,
                provider_id=None
                if self.completion is None
                else self.completion["provider_id"],
            ) from None

    # AGENT developer SHALL IMPLEMENT FUNCTION call.
    def call(self, requested_model, task):
        self.dispatch(requested_model, task)
        return self.receive()

    # AGENT developer SHALL IMPLEMENT FUNCTION close.
    def close(self, cause="completed"):
        if self.closed:
            return
        try:
            # Cleanup gets a small independent transport budget even after the
            # caller's call deadline, so a failed call still closes its lease.
            self.control.settimeout(2)
            self.control.sendall(
                encode_frame(
                    message("close", **self.identity(), cause=cause), limits=self.limits
                )
            )
            reply = receive_frame(
                self.control, limits=self.limits, deadline=time.monotonic() + 2
            )
            if reply != message("closed", **self.identity(), socket_removed=True):
                raise GatewayProtocolError("gateway_cleanup_incomplete")
            if (
                cause in {"cancelled", "timed_out"}
                and self.dispatched
                and self.completion is None
            ):
                # The daemon has stopped work and unlinked the endpoint. Drain
                # the resulting bounded partial capture before dropping transport.
                self.receive(_deadline=time.monotonic() + 2)
            return reply
        except (OSError, ValueError) as exc:
            raise GatewayClientError(
                "closure",
                invoked=self.dispatched,
                cause=exc,
                completion=self.completion,
                provider_id=None
                if self.completion is None
                else self.completion["provider_id"],
            ) from None
        finally:
            self.drop()

    # AGENT developer SHALL IMPLEMENT FUNCTION drop.
    def drop(self):
        """Close local descriptors; control EOF asks the daemon to stop its call."""
        for connection in (self.attempt, self.control):
            if connection is not None:
                connection.close()
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        try:
            self.close("completed" if exc is None else "cancelled")
        except GatewayClientError as cleanup:
            if exc is None:
                raise
            # Keep the original dispatch/completion failure and expose cleanup
            # failure beside it for the later runner evidence publisher.
            exc.cleanup_error = cleanup
