# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Ordinary process byte capture; completing operations own outcome validation.

No record append, route, state patch, nested-worker attribution or model
transport is implemented here. V2 framing is an explicitly selected internal seam.
"""

from __future__ import annotations

import base64
import os
import selectors
import signal
import subprocess
import sys
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from time import monotonic
from typing import Any

from .bindings import supply_boundary
from .content import capture_evidence, json_bytes
from .record_schema import RecordError

# Retain at most 64 MiB of action stdout, including malformed transport.
STDOUT_LIMIT = 64 * 1024 * 1024
STDERR_LIMIT = 1024 * 1024
FAILURE_REASON_LIMIT = 16 * 1024
TIMEOUT_CLEANUP_SECONDS = 1.0


# AGENT developer SHALL IMPLEMENT FUNCTION diagnostic.
def diagnostic(
    *,
    intent_digest,
    timeout_seconds,
    origin="capability",
    exit_code=None,
    signal_number=None,
    timed_out=False,
    failure_code=None,
    failure_reason="",
    stderr=b"",
    stderr_bytes_seen=0,
    capture_complete=True,
):
    try:
        reason_bytes = failure_reason.encode("utf-8")
    except UnicodeError:
        failure_code = "capture_failed"
        capture_complete = False
        reason_bytes = b"diagnostic failure reason is not UTF-8 encodable"
    reason = reason_bytes[:FAILURE_REASON_LIMIT].decode("utf-8", errors="ignore")
    kept_reason = len(reason.encode("utf-8"))
    return {
        "exit_code": exit_code,
        "signal": signal_number,
        "timed_out": timed_out,
        "timeout_seconds": timeout_seconds,
        "failure_code": failure_code,
        "failure_reason": reason,
        "stderr_base64": base64.b64encode(stderr).decode("ascii"),
        "stderr_bytes_seen": stderr_bytes_seen,
        "stderr_bytes_kept": len(stderr),
        "stderr_truncated": stderr_bytes_seen > len(stderr),
        "capture_complete": capture_complete,
        "failure_reason_bytes_seen": len(reason_bytes),
        "failure_reason_bytes_kept": kept_reason,
        "failure_reason_truncated": len(reason_bytes) > kept_reason,
        "origin": origin,
        "intent_digest": intent_digest,
    }


# AGENT developer SHALL DEFINE RECORD process_capture.
@dataclass(frozen=True)
class ProcessCapture:
    stdout: bytes
    diagnostics: dict | None


class CaptureBuffers:
    """Mutable collection workspace; only bounded immutable output escapes."""

    def __init__(self, consumer: Callable[[bytes], None] | None) -> None:
        self.stdout = bytearray()
        self.stderr = bytearray()
        self.seen = 0
        self.supplied = 0
        self.consumer = consumer
        self.limit_error: RecordError | None = None

    def keep_stdout(self, chunk: bytes) -> None:
        from .step_protocol import detached_error, limit_exceeded

        available = STDOUT_LIMIT - len(self.stdout)
        kept = chunk[:available]
        self.stdout.extend(kept)
        if len(chunk) > available:
            self.limit_error = limit_exceeded("STDOUT_LIMIT", STDOUT_LIMIT)
        if self.consumer is not None and kept:
            try:
                self.consumer(kept)
            except RecordError as exc:
                if (
                    exc.reason != "step_response_incomplete"
                    or "limit" not in exc.evidence
                ):
                    raise
                self.limit_error = detached_error(exc)

    def read(self, pipe: Any, stderr_pipe: Any) -> bool:
        chunk = os.read(pipe.fileno(), 65536)
        if not chunk:
            return False
        if pipe is stderr_pipe:
            self.seen += len(chunk)
            self.stderr.extend(chunk[: max(0, STDERR_LIMIT - len(self.stderr))])
        else:
            self.keep_stdout(chunk)
        return True


def register_pipes(selector: Any, process: Any, request: bytes) -> None:
    for pipe in (process.stdin, process.stdout, process.stderr):
        os.set_blocking(pipe.fileno(), False)
        if pipe is not process.stdin:
            selector.register(pipe, selectors.EVENT_READ)
        elif request:
            selector.register(pipe, selectors.EVENT_WRITE)
        else:
            pipe.close()


def transfer_ready(
    selector: Any,
    process: Any,
    buffers: CaptureBuffers,
    request: bytes,
    remaining: float,
    errors: list[str],
) -> None:
    for key, _ in selector.select(timeout=min(remaining, 0.05)):
        pipe = key.fileobj
        try:
            if pipe is process.stdin:
                buffers.supplied += os.write(
                    pipe.fileno(),
                    memoryview(request)[buffers.supplied : buffers.supplied + 65536],
                )
                if buffers.supplied < len(request):
                    continue
            elif buffers.read(pipe, process.stderr):
                if buffers.limit_error is not None:
                    return
                continue
        except BlockingIOError:
            continue
        except BrokenPipeError:
            pass  # An early process exit is described by its status.
        except OSError as exc:
            errors.append(str(exc))
        selector.unregister(pipe)
        pipe.close()


def stop_process(process: Any) -> None:
    with suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGKILL)
    # The direct child also gets a signal independently of its group.
    if process.poll() is None:
        process.kill()


def finish_limit(process: Any, errors: list[str]) -> None:
    stop_process(process)
    try:
        process.wait(timeout=TIMEOUT_CLEANUP_SECONDS)
    except subprocess.TimeoutExpired:
        errors.append("limit cleanup ended before process exit")


# AGENT developer SHALL IMPLEMENT FUNCTION collect_process.
def collect_process(
    argv: list[str],
    request: bytes,
    *,
    intent_digest: str,
    timeout_seconds: float,
    cwd: Any = None,
    env: dict[str, str] | None = None,
    stdout_consumer: Callable[[bytes], None] | None = None,
) -> ProcessCapture:
    """Capture bounded stdout and drain stderr concurrently, discarding its excess.

    A stdout or consumer limit stops collection and terminates the action.

    A separate session lets timeout stop managed descendants holding pipe ends.
    Nonblocking pipes share a deadline; cleanup has a separate fixed bound even
    when a descendant escapes that session. Unfinished capture is incomplete.
    Negative return codes denote signals, never ordinary exit codes.
    """
    try:
        process = subprocess.Popen(
            argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=cwd,
            env=env,
            start_new_session=True,
        )
    except (OSError, UnicodeError) as exc:
        return ProcessCapture(
            b"",
            diagnostic(
                intent_digest=intent_digest,
                timeout_seconds=timeout_seconds,
                failure_code="spawn_failed",
                failure_reason=str(exc),
            ),
        )
    buffers = CaptureBuffers(stdout_consumer)
    errors: list[str] = []
    timed_out = False
    deadline = monotonic() + timeout_seconds
    with selectors.DefaultSelector() as selector:
        pipes = (process.stdin, process.stdout, process.stderr)
        try:
            register_pipes(selector, process, request)
            while buffers.limit_error is None and (
                selector.get_map() or process.poll() is None
            ):
                remaining = deadline - monotonic()
                if remaining <= 0:
                    if timed_out:
                        errors.append("timeout cleanup ended before capture completed")
                        break
                    timed_out = True
                    stop_process(process)
                    deadline = monotonic() + TIMEOUT_CLEANUP_SECONDS
                    continue
                transfer_ready(selector, process, buffers, request, remaining, errors)
        finally:
            for pipe in pipes:
                pipe.close()
            if buffers.limit_error is not None:
                finish_limit(process, errors)
    limit_error = buffers.limit_error
    code = process.poll()
    failure_code = (
        "capture_limit_exceeded"
        if limit_error is not None
        else "timeout"
        if timed_out
        else "capture_failed"
        if errors
        else None
    )
    reason = (
        limit_error.evidence["detail"]
        if limit_error is not None
        else f"execution timed out after {timeout_seconds}s"
        if timed_out
        else "; ".join(errors)
    )
    return ProcessCapture(
        bytes(buffers.stdout),
        diagnostic(
            intent_digest=intent_digest,
            timeout_seconds=timeout_seconds,
            exit_code=code
            if code is not None and code >= 0 and not timed_out
            else None,
            signal_number=-code if code is not None and code < 0 else None,
            timed_out=timed_out,
            failure_code=failure_code,
            failure_reason=reason,
            stderr=bytes(buffers.stderr),
            stderr_bytes_seen=buffers.seen,
            capture_complete=not errors and limit_error is None,
        ),
    )


# AGENT developer SHALL IMPLEMENT FUNCTION publish_capture.
def publish_capture(writer, capture):
    """Return references for accepted AND refused work without deciding outcomes.

    Raw stdout is retained even if it cannot be parsed. The completing operation
    can store its parsed response separately; refusal detail links this bundle.
    Missing diagnostics explicitly refuse completion, with all available refs.
    Storage errors preserve writer evidence and all references published so far.
    """
    refs = {
        "response_ref": None,
        "diagnostics_ref": None,
        "evidence_manifest_ref": None,
    }
    try:
        refs["response_ref"] = writer.object(capture.stdout)
        if capture.diagnostics is not None:
            refs["diagnostics_ref"] = writer.object(
                json_bytes(capture.diagnostics),
                "json-utf8-v1",
                "application/json",
            )
        refs["evidence_manifest_ref"] = capture_evidence(writer)
        if capture.diagnostics is None or not capture.diagnostics["capture_complete"]:
            raise RecordError("missing_capture", **refs)
        return refs
    except RecordError as exc:
        exc.evidence.update(refs)
        raise


# AGENT developer SHALL IMPLEMENT FUNCTION snapshot_launch.
@supply_boundary(
    lambda target, definition_root, runner_root, *, adapter_values=None: {
        "target": str(target),
        "adapter_value_names": list(adapter_values)
        if isinstance(adapter_values, dict)
        else [],
        "adapter_values_type": type(adapter_values).__name__,
        "allowed_adapter_values": ["EXECUTABLE_TRUG_AGENT"],
    }
)
def snapshot_launch(target, definition_root, runner_root, *, adapter_values=None):
    """Disable Python bytecode and replace caller-supplied definition searches.

    The runner/SDK import location remains an environment resource. Definitions
    are selected through the captured script directory and captured definition root.
    """
    argv = (
        [sys.executable, "-B", str(target)] if target.suffix == ".py" else [str(target)]
    )
    # Start with an empty environment and add only declared adapter values.
    env = {} if adapter_values is None else dict(adapter_values)
    if set(env) - {"EXECUTABLE_TRUG_AGENT"} or any(
        not isinstance(value, str) or "\0" in value for value in env.values()
    ):
        raise ValueError("undeclared adapter environment value")
    env["PYTHONPATH"] = os.pathsep.join((str(definition_root), str(runner_root)))
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONCOERCECLOCALE"] = "0"
    return argv, env


# AGENT developer SHALL DEFINE RECORD step_capture.
@dataclass(frozen=True)
class StepCapture:
    process: ProcessCapture
    stream: object
    response: dict | None
    error: RecordError | None


# AGENT developer SHALL IMPLEMENT FUNCTION collect_step_process.
def collect_step_process(
    argv, request, *, intent_digest, timeout_seconds, cwd=None, env=None, streamed=True
):
    """Drain incrementally; EOF and complete capture precede final acceptance.

    Even malformed streams retain stdout and capped raw process diagnostics.
    This never merges state, completes an intent or chooses a route.
    """
    from .step_protocol import (
        CONTENT_LIMIT,
        StepStream,
        decode_response,
        detached_error,
        limit_exceeded,
        validate_request,
    )

    selected = validate_request(
        request, request.get("invocation_token") if isinstance(request, dict) else None
    )
    stream = StepStream(selected["invocation_token"])

    content_seen = 0

    def consume(source: bytes) -> None:
        nonlocal content_seen
        if not streamed:
            content_seen += len(source)
            if content_seen > CONTENT_LIMIT:
                raise limit_exceeded("CONTENT_LIMIT", CONTENT_LIMIT)
            return
        stream.feed(source)
        if stream.error is not None and "limit" in stream.error.evidence:
            raise detached_error(stream.error)

    capture = collect_process(
        argv,
        json_bytes(selected),
        intent_digest=intent_digest,
        timeout_seconds=timeout_seconds,
        cwd=cwd,
        env=env,
        stdout_consumer=consume,
    )
    response, error = None, None
    try:
        if (
            capture.diagnostics is not None
            and capture.diagnostics["failure_code"] == "capture_limit_exceeded"
        ):
            if stream.error is not None and "limit" in stream.error.evidence:
                raise detached_error(stream.error)
            raise RecordError(
                "step_response_incomplete",
                detail=capture.diagnostics["failure_reason"],
            )
        response = (
            stream.finish()
            if streamed
            else decode_response(capture.stdout, stream.token)
        )
        if (
            capture.diagnostics is None
            or not capture.diagnostics["capture_complete"]
            or capture.diagnostics["failure_code"] is not None
        ):
            raise RecordError("missing_capture", spec="SPEC-261003-run-record §6")
    except RecordError as exc:
        response, error = None, detached_error(exc)
    return StepCapture(capture, stream, response, error)


# AGENT developer SHALL IMPLEMENT FUNCTION publish_step_capture.
def publish_step_capture(writer, capture):
    """Publish all transport evidence before reporting a protocol refusal.

    Payloads are referenced content, never inline record metadata. Non-null
    declared action evidence references are verified by the later record reader.
    """
    from .content import publish_step_content

    refs = {}
    try:
        try:
            refs.update(publish_capture(writer, capture.process))
        except RecordError as exc:
            if (
                exc.reason != "missing_capture"
                or capture.process.diagnostics is None
                or capture.process.diagnostics["failure_code"]
                != "capture_limit_exceeded"
            ):
                raise
            refs.update(exc.evidence)
        refs.update(publish_step_content(writer, capture))
    except RecordError as exc:
        exc.evidence.update(refs)
        exc.evidence["recorded"] = False
        if capture.error is not None:
            raise RecordError(
                capture.error.reason,
                **refs,
                recorded=False,
                protocol_cause=capture.error.evidence,
                storage_cause={"reason": exc.reason, **exc.evidence},
            ) from exc
        raise
    if capture.error is not None:
        raise RecordError(capture.error.reason, **refs)
    return refs
