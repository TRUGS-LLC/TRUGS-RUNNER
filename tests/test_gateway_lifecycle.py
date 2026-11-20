"""Real gateway process/socket behavior with a finite offline provider."""

from __future__ import annotations

import json
import os
import selectors
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

import pytest

from executable_trug.content import json_bytes
from executable_trug.gateway_client import GatewayClientError, GatewayLease
from executable_trug.gateway_protocol import capture_bytes
from executable_trug.gateway_transport import receive_frame
from executable_trug.record_schema import entry_digest

ROOT = Path(__file__).resolve().parents[1]


# AGENT developer SHALL IMPLEMENT FUNCTION unix_socket_runtime.
@pytest.fixture(scope="module")
def unix_socket_runtime():
    with tempfile.TemporaryDirectory(prefix="g-") as temporary:
        path = str(Path(temporary) / "p")
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as endpoint:
            try:
                endpoint.bind(path)
            except PermissionError as exc:
                reason = f"host Unix socket bind unavailable at {path}: {exc.strerror}"
                if os.environ.get("TRUGS_CONTAINER_CHECK") == "1":
                    pytest.fail(reason)
                pytest.skip(reason)
        Path(path).unlink()
        yield Path(temporary)


# AGENT developer SHALL IMPLEMENT FUNCTION binding.
def binding(attempt=1):
    return {
        "run_id": "run-one",
        "action_id": "classify",
        "attempt": attempt,
        "intent_digest": entry_digest({"kind": "step_intent", "attempt": attempt}),
        "invocation_token": "token-" + str(attempt),
    }


# AGENT developer SHALL IMPLEMENT FUNCTION row.
def row(name="one", mode="ok"):
    return {"name": name, "model": "exact-local", "task": {"input": name}, "mode": mode}


# AGENT developer SHALL IMPLEMENT FUNCTION configuration.
def configuration(runtime, timeout):
    return {
        "gateway_protocol_version": 1,
        "runtime_dir": str(runtime),
        "control_socket": str(runtime / "c"),
        "call_timeout_seconds": timeout,
        "models": {
            "exact-local": {
                "provider_id": "local-vllm",
                "settings": {
                    "base_url": "http://127.0.0.1:8000/v1",
                    "served_model": "exact-local",
                },
            }
        },
    }


# AGENT developer SHALL DEFINE RECORD daemon.
class Daemon:
    def __init__(self, process, runtime, output):
        self.process, self.runtime, self.output = process, runtime, output
        self.control = str(runtime / "c")
        self.pending = bytearray()
        self.children = set()

    # AGENT developer SHALL IMPLEMENT FUNCTION event.
    def event(self, expected, timeout=3):
        deadline = time.monotonic() + timeout
        with selectors.DefaultSelector() as selector:
            selector.register(self.process.stdout, selectors.EVENT_READ)
            while True:
                if b"\n" in self.pending:
                    line, _, self.pending = self.pending.partition(b"\n")
                    self.output.write(line + b"\n")
                    self.output.flush()
                    value = json.loads(line)
                    if value["event"] == "started":
                        self.children.add(value["pid"])
                    if value["event"] == "stopped":
                        self.children.discard(value["pid"])
                    assert value["event"] == expected, value
                    return value
                assert selector.select(max(0, deadline - time.monotonic())), (
                    f"missing event {expected}"
                )
                chunk = os.read(self.process.stdout.fileno(), 4096)
                assert chunk, f"daemon ended before {expected}"
                self.pending.extend(chunk)


# AGENT developer SHALL IMPLEMENT FUNCTION gateway.
@contextmanager
def gateway(tmp_path, rows, *, timeout=1, production=False):
    # The runtime path stays short even under a long pytest node directory.
    runtime = Path(tempfile.mkdtemp(prefix="g-"))
    config = tmp_path / "gateway.json"
    config.write_bytes(json_bytes(configuration(runtime, timeout)))
    environment = dict(
        os.environ, PYTHONPATH=os.pathsep.join((str(ROOT / "src"), str(ROOT / "tests")))
    )
    command = (
        [sys.executable, "-m", "executable_trug.gateway"]
        if production
        else [sys.executable, str(ROOT / "tests/support/gateway_process.py")]
    )
    with (
        (tmp_path / "daemon.stderr").open("wb") as errors,
        (tmp_path / "events.jsonl").open("wb") as output,
    ):
        process = subprocess.Popen(
            command + ["--config", str(config)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=errors,
            env=environment,
        )
        daemon = Daemon(process, runtime, output)
        try:
            if not production:
                process.stdin.write(json_bytes({"rows": rows}) + b"\n")
                process.stdin.flush()
            daemon.event("ready")
            yield daemon
        finally:
            if process.poll() is None:
                process.terminate()
            try:
                process.communicate(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate(timeout=3)
                pytest.fail("daemon required forced termination")
            finally:
                # Even a failed assertion leaves no scripted child running.
                for pid in daemon.children:
                    try:
                        os.killpg(pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                sockets = list(runtime.iterdir())
                for path in sockets:
                    path.unlink()
                runtime.rmdir()
            assert not sockets, sockets
            assert not (tmp_path / "daemon.stderr").read_bytes()
            assert process.returncode == 0


# AGENT developer SHALL IMPLEMENT FUNCTION decoded.
def decoded(completion, field):
    raw = capture_bytes(completion["captures"][field])
    return None if raw is None else json.loads(raw)


# AGENT SHALL VALIDATE RECORD test_gateway_attempt_socket_binds_run_action_attempt.
def test_gateway_attempt_socket_binds_run_action_attempt(tmp_path, unix_socket_runtime):
    request = row()
    with (
        gateway(tmp_path, [request]) as daemon,
        GatewayLease(daemon.control, binding()) as lease,
    ):
        registered = lease.registration
        assert registered["binding"] == binding()
        assert stat.S_IMODE(daemon.runtime.stat().st_mode) == 0o700
        for path in (daemon.control, registered["attempt_socket"]):
            assert stat.S_IMODE(Path(path).stat().st_mode) == 0o600
        result = lease.call(request["model"], request["task"])
        assert {
            key: result[key] for key in ("gateway_instance_id", "binding_id")
        } == lease.identity()
        assert result["status"] == "ok" and result["provider_id"] == "local-vllm"
        assert result["reported_model"] is None and result["token_usage"] is None
        assert decoded(result, "final_response") == {
            "step_protocol_version": 2,
            "invocation_token": "token-1",
            "result": "accepted",
            "evidence_refs": {},
        }
        assert decoded(result, "provider_request") == request["task"]
        assert (
            decoded(result, "provider_capture")["provenance"] == "scripted-gateway-test"
        )
        assert daemon.event("called")["task"] == request["task"]
        assert not Path(registered["attempt_socket"]).exists()
        assert lease.close()["socket_removed"]

    with (
        gateway(tmp_path, [], production=True) as daemon,
        GatewayLease(daemon.control, binding()) as lease,
    ):
        result = lease.call("unconfigured-model", {"input": "ordinary-config"})
        assert result["status"] == "unavailable"
        assert result["provider_id"] is None
        assert not result["invocation_may_have_begun"]


@pytest.mark.parametrize(
    "mode",
    ["ok", "failed", "unavailable", "cancelled", "control_lost", "timed_out", "idle"],
)
# AGENT SHALL VALIDATE RECORD test_gateway_socket_is_fresh_and_removed_for_each_exit.
def test_gateway_socket_is_fresh_and_removed_for_each_exit(
    tmp_path, mode, unix_socket_runtime
):
    waiting = mode in {"cancelled", "control_lost", "timed_out"}
    request = row(mode="wait" if waiting else "failed" if mode == "failed" else "ok")
    with gateway(
        tmp_path,
        [request, row("two")],
        timeout=0.3 if mode in {"timed_out", "idle"} else 1,
    ) as daemon:
        lease = GatewayLease(daemon.control, binding())
        first = lease.registration["attempt_socket"]
        try:
            if mode == "idle":
                lease.attempt = lease.connect(first)
                assert receive_frame(lease.attempt) == lease.registration
                assert lease.attempt.recv(1) == b""
                lease.close()
            elif waiting:
                lease.dispatch(request["model"], request["task"])
                started = daemon.event("started")
                if mode == "cancelled":
                    assert lease.close("cancelled")["socket_removed"]
                    assert lease.completion["status"] == "cancelled"
                    assert (
                        capture_bytes(lease.completion["captures"]["raw_response"])
                        == b"partial-answer\n"
                    )
                elif mode == "control_lost":
                    lease.control.close()
                    assert lease.receive()["status"] == "cancelled"
                else:
                    result = lease.receive()
                    assert result["status"] == "timed_out"
                    lease.close()
                stopped = daemon.event("stopped")
                assert stopped["pid"] == started["pid"] and stopped["exit_code"] < 0
            else:
                result = lease.call(
                    "unknown" if mode == "unavailable" else request["model"],
                    request["task"],
                )
                assert (
                    result["status"]
                    == {"ok": "ok", "failed": "failed", "unavailable": "unavailable"}[
                        mode
                    ]
                )
                if mode != "unavailable":
                    daemon.event("called")
                else:
                    assert not result["invocation_may_have_begun"]
                lease.close()
            assert not Path(first).exists()
        finally:
            lease.drop()
        with GatewayLease(daemon.control, binding(2)) as second:
            assert second.registration["attempt_socket"] != first
            assert second.registration["binding_id"] != lease.registration["binding_id"]
            result = second.call("exact-local", {"input": "two"})
            assert result["status"] == "ok"
            assert decoded(result, "final_response")["invocation_token"] == "token-2"
            daemon.event("called")
            assert not Path(second.registration["attempt_socket"]).exists()
    assert not Path(daemon.control).exists()


# AGENT SHALL VALIDATE RECORD test_gateway_missing_and_lost_connection_report_invocation_state.
def test_gateway_missing_and_lost_connection_report_invocation_state(
    tmp_path, unix_socket_runtime
):
    with pytest.raises(GatewayClientError) as missing:
        GatewayLease(str(unix_socket_runtime / "missing"), binding())
    assert (
        missing.value.phase == "registration"
        and not missing.value.invocation_may_have_begun
    )
    with gateway(tmp_path, []) as daemon:
        lease = GatewayLease(daemon.control, binding())
        try:
            daemon.process.terminate()
            daemon.process.wait(timeout=3)
            with pytest.raises(GatewayClientError) as disconnected:
                lease.dispatch("exact-local", {"input": "before-dispatch"})
            assert disconnected.value.phase == "connect"
            assert not disconnected.value.invocation_may_have_begun
        finally:
            lease.drop()
    request = row(mode="wait")
    with gateway(tmp_path, [request]) as daemon:
        lease = GatewayLease(daemon.control, binding())
        try:
            lease.dispatch(request["model"], request["task"])
            daemon.event("started")
            lease.attempt.shutdown(socket.SHUT_RDWR)
            with pytest.raises(GatewayClientError) as lost:
                lease.receive()
            assert (
                lost.value.phase == "completion"
                and lost.value.invocation_may_have_begun
            )
            assert lease.close()["socket_removed"]
            stopped = daemon.event("stopped")
            assert stopped["exit_code"] < 0
        finally:
            lease.drop()


# AGENT SHALL VALIDATE RECORD test_gateway_deadline_cancels_and_retains_partial_capture.
def test_gateway_deadline_cancels_and_retains_partial_capture(
    tmp_path, unix_socket_runtime
):
    request = row(mode="wait")
    with (
        gateway(tmp_path, [request], timeout=0.3) as daemon,
        GatewayLease(daemon.control, binding()) as lease,
    ):
        lease.dispatch(request["model"], request["task"])
        started = daemon.event("started")
        result = lease.receive()
        stopped = daemon.event("stopped")
        assert (
            result["status"] == "timed_out"
            and result["reason_code"] == "model_call_failed"
        )
        assert result["invocation_may_have_begun"] and not result["capture_complete"]
        assert capture_bytes(result["captures"]["raw_response"]) == b"partial-answer\n"
        assert result["captures"]["final_response"] is None
        execution = decoded(result, "execution")
        assert execution["cause"] == "timed_out" and execution["socket_removed"]
        assert execution["exit_code"] == stopped["exit_code"] == -signal.SIGTERM
        assert execution["signals_sent"] == [signal.SIGTERM]
        assert execution["child_pid"] == started["pid"] == stopped["pid"]
        with pytest.raises(ProcessLookupError):
            os.kill(started["pid"], 0)
        assert not Path(lease.registration["attempt_socket"]).exists()


# AGENT SHALL VALIDATE RECORD test_gateway_command_reports_long_socket_path.
def test_gateway_command_reports_long_socket_path(tmp_path):
    long_config = configuration(tmp_path / ("x" * 110), 1)
    config = tmp_path / "long.json"
    config.write_bytes(json_bytes(long_config))
    result = subprocess.run(
        [sys.executable, "-m", "executable_trug.gateway", "--config", str(config)],
        capture_output=True,
        timeout=3,
        check=False,
    )
    assert result.returncode == 2 and result.stderr == b"gateway_socket_path_too_long\n"
    assert not Path(long_config["runtime_dir"]).exists()
