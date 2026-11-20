"""Finite request-matched gateway provider, supplied only by test bootstrap."""

from __future__ import annotations

import asyncio
import os
import signal
import sys

from executable_trug.content import json_bytes


# AGENT developer SHALL DEFINE RECORD scripted_gateway_provider.
class ScriptedGatewayProvider:
    def __init__(self, rows, events):
        self.rows = list(rows)
        self.events = events

    # AGENT developer SHALL IMPLEMENT FUNCTION emit.
    def emit(self, value):
        self.events.write(json_bytes(value) + b"\n")
        self.events.flush()

    async def __call__(self, model, task, capture):
        row = next(
            (
                row
                for row in self.rows
                if row["model"] == model.requested_model and row["task"] == task
            ),
            None,
        )
        if row is None:
            capture.status, capture.reason_code = "failed", "model_call_failed"
            return
        self.rows.remove(row)
        capture.invocation_may_have_begun = True
        capture.retain("provider_request", json_bytes(task))
        capture.retain(
            "provider_capture",
            json_bytes({"provenance": "scripted-gateway-test", "row": row["name"]}),
        )
        mode = row.get("mode", "ok")
        if mode != "wait":
            self.emit(
                {
                    "event": "called",
                    "row": row["name"],
                    "model": model.requested_model,
                    "task": task,
                }
            )
            if row.get("raw", "present") is not None:
                capture.retain(
                    "raw_response", row.get("raw", '{"result":"accepted"}').encode()
                )
            capture.status = "ok" if mode == "ok" else "failed"
            capture.reason_code = None if mode == "ok" else "model_call_failed"
            capture.provider_status = row.get(
                "provider_status", 0 if mode == "ok" else 7
            )
            capture.reported_model = row.get("reported_model")
            capture.token_usage = row.get("token_usage")
            capture.status = row.get("status", capture.status)
            capture.reason_code = row.get("reason_code", capture.reason_code)
            capture.invocation_may_have_begun = row.get("invoked", True)
            capture.execution.update(row.get("execution", {}))
            return
        # This ordinary child emits partial bytes and waits on stdin. The test
        # observes its pid and the actual signal/exit, rather than a fake flag.
        child = await asyncio.create_subprocess_exec(
            sys.executable,
            "-u",
            "-c",
            'import sys; print("partial-answer", flush=True); sys.stdin.buffer.read()',
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )
        try:
            partial = await child.stdout.readline()
            capture.retain("raw_response", partial)
            self.emit(
                {"event": "started", "row": row["name"], "pid": child.pid, "task": task}
            )
            await child.wait()
        finally:
            signals = []
            if child.returncode is None:
                os.killpg(child.pid, signal.SIGTERM)
                signals.append(signal.SIGTERM)
            try:
                await asyncio.wait_for(child.communicate(), timeout=0.2)
            except TimeoutError:
                os.killpg(child.pid, signal.SIGKILL)
                signals.append(signal.SIGKILL)
                await child.communicate()
            capture.execution.update(
                exit_code=child.returncode, signals_sent=signals, child_pid=child.pid
            )
            self.emit(
                {
                    "event": "stopped",
                    "row": row["name"],
                    "pid": child.pid,
                    "exit_code": child.returncode,
                    "signals_sent": signals,
                }
            )
