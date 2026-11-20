"""One external Codex exec call, with bounded capture and a versioned decoder.

The JSONL vocabulary below is a synthetic contract. PR8's host check compares
actual harness events with it; CLI help alone establishes no event vocabulary.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import os
import signal
import tempfile
import time
from pathlib import Path

from ..content import json_bytes
from ..json_codec import clone, dumps, loads

DECODER_VERSION = "codex-jsonl-v1"
SEARCH_PATH = "/usr/local/bin:/usr/bin:/bin"
ARGV_TEMPLATE = (
    "<absolute-codex>",
    "exec",
    "--model",
    "<requested-model>",
    "--sandbox",
    "read-only",
    "--cd",
    "<fresh-empty-folder>",
    "--skip-git-repo-check",
    "--ephemeral",
    "--ignore-user-config",
    "--ignore-rules",
    "--output-schema",
    "<schema-file-outside-folder>",
    "--color",
    "never",
    "--json",
    "-",
)


# AGENT developer SHALL DEFINE RECORD event_decoder.
class EventDecoder:
    def __init__(self):
        self.answer = None
        self.final_answer = False
        self.model = None
        self.usage = None
        self.status = None
        self.error_code = None
        self.error_message = None
        self.started = False
        self.completed = False

    # AGENT developer SHALL IMPLEMENT FUNCTION event.
    def event(self, value):
        if not isinstance(value, dict) or not isinstance(value.get("type"), str):
            raise ValueError("malformed_event")  # noqa: TRY004 - Invalid JSON event value.
        kind = value["type"]
        if self.completed and not (self.status == "error" and kind == "turn.failed"):
            raise ValueError("event_after_completion")
        if kind in {"thread.started", "turn.started", "turn.completed"}:
            model = value.get("model")
            if model is not None:
                if (
                    not isinstance(model, str)
                    or not model
                    or (self.model is not None and model != self.model)
                ):
                    raise ValueError("malformed_model_metadata")
                self.model = model
        if kind == "thread.started":
            if not isinstance(value.get("thread_id"), str):
                raise ValueError("malformed_thread_event")
        elif kind == "turn.started":
            if self.started:
                raise ValueError("multiple_turns")
            self.started = True
        elif kind in {"item.started", "item.updated", "item.completed"}:
            item = value.get("item")
            if (
                not self.started
                or not isinstance(item, dict)
                or not isinstance(item.get("id"), str)
            ):
                raise ValueError("malformed_item_event")
            item_type = item.get("type")
            if not isinstance(item_type, str) or item_type not in {
                "agent_message",
                "reasoning",
                "command_execution",
            }:
                raise ValueError("unsupported_item_event")
            if item_type in {"agent_message", "reasoning"} and not isinstance(
                item.get("text"), str
            ):
                raise ValueError("malformed_message_event")
            # Only the synthetic command payload is supported. Other tool
            # item variants need their own structural contract before use.
            if item_type == "command_execution" and (
                not isinstance(item.get("command"), str)
                or not isinstance(item.get("status"), str)
                or (
                    "aggregated_output" in item
                    and not isinstance(item["aggregated_output"], str)
                )
                or (
                    item.get("exit_code") is not None
                    and type(item["exit_code"]) is not int
                )
                or (
                    kind == "item.completed"
                    and not {"aggregated_output", "exit_code"} <= item.keys()
                )
            ):
                raise ValueError("malformed_command_event")
            if item_type == "agent_message":
                if self.final_answer:
                    raise ValueError("multiple_final_answers")
                self.answer = item["text"].encode("utf-8")
                self.final_answer = kind == "item.completed"
        elif kind == "turn.completed":
            if not self.started:
                raise ValueError("completion_without_turn")
            usage = value.get("usage")
            if usage is not None:
                if not isinstance(usage, dict):
                    raise ValueError("malformed_usage")
                self.usage = {}
                for source, target in (
                    ("input_tokens", "input"),
                    ("output_tokens", "output"),
                    ("total_tokens", "total"),
                ):
                    if source in usage:
                        count = usage[source]
                        if type(count) is not int or count < 0:
                            raise ValueError("malformed_usage")
                        self.usage[target] = count
            self.completed = True
            self.status = kind
        elif kind in {"turn.failed", "error"}:
            error = value.get("error", value)
            if not isinstance(error, dict) or not isinstance(error.get("message"), str):
                raise ValueError("malformed_error_event")
            # Codex 0.163.0 wraps the service's JSON error in message text.
            try:
                service = loads(error["message"], reject_duplicates=True)
            except ValueError:
                service = None
            if isinstance(service, dict) and isinstance(service.get("error"), dict):
                error = service["error"]
            if not isinstance(error.get("message"), str):
                raise ValueError("malformed_error_event")
            code = error.get("code")
            if code is not None and not isinstance(code, str):
                raise ValueError("malformed_error_event")
            self.error_code = code or self.error_code or "provider_error"
            self.error_message = error["message"]
            self.status = kind
            self.completed = True
        else:
            raise ValueError("unsupported_event")

    # AGENT developer SHALL IMPLEMENT FUNCTION decode.
    def decode(self, source):
        for line in source.splitlines(keepends=True):
            if not line.endswith(b"\n"):
                raise ValueError("incomplete_event_line")
            self.event(loads(line.decode("utf-8"), reject_duplicates=True))


# AGENT developer SHALL DEFINE RECORD process_capture.
class ProcessCapture:
    """Drain both pipes and write stdin concurrently, retaining bounded bytes."""

    def __init__(self, stdout_limit, stderr_limit):
        self.stdout = bytearray()
        self.stderr = bytearray()
        self.limits = {"stdout": stdout_limit, "stderr": stderr_limit}
        self.seen = {"stdout": 0, "stderr": 0}
        self.signals = []
        self.stdin_complete = False
        self.complete = False
        self.process = None
        self.collection = None

    # AGENT developer SHALL IMPLEMENT FUNCTION drain.
    async def drain(self, name, stream):
        kept = getattr(self, name)
        while chunk := await stream.read(65536):
            self.seen[name] += len(chunk)
            kept.extend(chunk[: max(0, self.limits[name] - len(kept))])

    # AGENT developer SHALL IMPLEMENT FUNCTION write.
    async def write(self, source):
        try:
            self.process.stdin.write(source)
            await self.process.stdin.drain()
            self.stdin_complete = True
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            self.process.stdin.close()
            try:
                await self.process.stdin.wait_closed()
            except (BrokenPipeError, ConnectionResetError):
                pass

    # AGENT developer SHALL IMPLEMENT FUNCTION start.
    async def start(self, argv, environment, cwd, source):
        spawning = asyncio.create_task(
            asyncio.create_subprocess_exec(
                *argv,
                cwd=cwd,
                env=environment,
                start_new_session=True,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        )
        cancelled = False
        try:
            self.process = await asyncio.shield(spawning)
        except asyncio.CancelledError:
            # Obtain the pid even when cancellation arrives during spawn, so the
            # provider's finally path can stop and collect this process group.
            self.process = await spawning
            cancelled = True
        self.collection = asyncio.gather(
            self.drain("stdout", self.process.stdout),
            self.drain("stderr", self.process.stderr),
            self.write(source),
            self.process.wait(),
        )
        if cancelled:
            raise asyncio.CancelledError

    # AGENT developer SHALL IMPLEMENT FUNCTION collect.
    async def collect(self):
        await asyncio.shield(self.collection)
        self.complete = True

    # AGENT developer SHALL IMPLEMENT FUNCTION send_signal.
    def send_signal(self, number):
        try:
            os.killpg(self.process.pid, number)
            self.signals.append(number)
        except ProcessLookupError:
            pass

    # AGENT developer SHALL IMPLEMENT FUNCTION stop.
    async def stop(self):
        if self.process is None:
            return
        # Pipes can remain open in group children after the leader exits.
        self.send_signal(signal.SIGTERM)
        try:
            await asyncio.wait_for(asyncio.shield(self.collection), timeout=2)
        except TimeoutError:
            self.send_signal(signal.SIGKILL)
            try:
                await asyncio.wait_for(asyncio.shield(self.collection), timeout=2)
            except TimeoutError:
                self.collection.cancel()
                await asyncio.gather(self.collection, return_exceptions=True)
                return
        self.complete = True


# AGENT developer SHALL IMPLEMENT FUNCTION prepare_request.
def prepare_request(task):
    contract = task.get("response_contract")
    result = (
        clone(contract.get("result", contract))
        if isinstance(contract, dict)
        else contract
        if type(contract) is bool
        else {}
    )
    output = {
        "type": "object",
        "required": ["result"],
        "additionalProperties": False,
        "properties": {"result": result, "state_patch": {"type": "object"}},
    }
    schema = json_bytes(output)
    prompt = json_bytes(
        {
            "instruction": "Return only the task JSON object: required result and optional state_patch.",
            "task": task,
        }
    )
    return prompt, schema


# AGENT developer SHALL DEFINE RECORD sol_provider.
class SolProvider:
    def __init__(self, timeout_seconds=300, diagnostic_bytes=4096):
        self.timeout = timeout_seconds
        self.diagnostic_limit = diagnostic_bytes

    # AGENT developer SHALL IMPLEMENT FUNCTION __call__.
    async def __call__(self, model, task, capture):
        started = time.monotonic()
        settings = model.settings
        capture.invocation_may_have_begun = False
        capture.status, capture.reason_code = "failed", "model_call_failed"
        capture.execution.update(
            observation_scope="external-codex-exec",
            internal_model_calls="unobserved",
            usage_scope="harness-reported",
            decoder_version=DECODER_VERSION,
            timeout_seconds=self.timeout,
            spawned=False,
            cancelled=False,
            exit_code=None,
            signal=None,
            signals_sent=[],
        )
        login = settings["login_home"]
        if login is None or not (Path(login) / "auth.json").is_file():
            capture.reason_code = "gateway_key_missing"
            capture.execution["diagnostic_code"] = "codex_login_missing"
            return
        prompt, schema = prepare_request(task)
        # Sol owns the envelope; the rail's result contract passes through intact.
        envelope = loads(schema.decode("utf-8"))
        envelope["required"] = ["result", "state_patch"]
        envelope["properties"]["state_patch"] = {"type": ["object", "null"]}
        schema = json_bytes(envelope)
        capture.retain(
            "provider_request",
            json_bytes(
                {
                    "prompt": prompt.decode("utf-8"),
                    "output_schema": schema.decode("utf-8"),
                }
            ),
        )
        if capture.truncated:
            capture.execution["diagnostic_code"] = "request_capture_limit"
            return
        process = None
        version = None
        decoder = EventDecoder()
        diagnostic = None
        cancelled = False
        temporary = tempfile.TemporaryDirectory(prefix="sol-")
        try:
            private = Path(temporary.name)
            working = private / "work"
            working.mkdir(mode=0o700)
            home = private / "home"
            home.mkdir(mode=0o700)
            schema_path = private / "output-schema.json"
            schema_path.write_bytes(schema)
            schema_path.chmod(0o600)
            environment = {
                "PATH": SEARCH_PATH,
                "HOME": str(home),
                "CODEX_HOME": login,
                "TMPDIR": str(private),
                "LANG": "C.UTF-8",
                "LC_ALL": "C.UTF-8",
            }
            async with asyncio.timeout_at(
                asyncio.get_running_loop().time()
                + self.timeout
                - (time.monotonic() - started)
            ):
                executable = settings["executable"]
                # Preparation is complete. Re-read bytes and version for this call.
                identity = (
                    "sha256:"
                    + hashlib.sha256(Path(executable).read_bytes()).hexdigest()
                )
                capture.execution["executable_sha256"] = identity
                if identity != settings["executable_sha256"]:
                    diagnostic = "executable_identity_mismatch"
                    return
                version = ProcessCapture(1024, self.diagnostic_limit)
                await version.start([executable, "--version"], environment, home, b"")
                await version.collect()
                observed_version = bytes(version.stdout).decode("utf-8").strip()
                if (
                    version.process.returncode != 0
                    or version.seen["stdout"] != len(version.stdout)
                    or observed_version != settings["expected_version"]
                ):
                    diagnostic = "executable_version_mismatch"
                    return
                # The version subprocess is another preparation gap.
                if (
                    "sha256:"
                    + hashlib.sha256(Path(executable).read_bytes()).hexdigest()
                    != identity
                ):
                    diagnostic = "executable_identity_mismatch"
                    return
                capture.execution.update(
                    codex_version=observed_version,
                    argv_shape=list(ARGV_TEMPLATE),
                    working_folder_initially_empty=not any(working.iterdir()),
                )
                argv = [
                    executable
                    if part == "<absolute-codex>"
                    else model.requested_model
                    if part == "<requested-model>"
                    else str(working)
                    if part == "<fresh-empty-folder>"
                    else str(schema_path)
                    if part == "<schema-file-outside-folder>"
                    else part
                    for part in ARGV_TEMPLATE
                ]
                process = ProcessCapture(
                    max(1, capture.limit // 8), self.diagnostic_limit
                )
                await process.start(argv, environment, working, prompt)
                capture.invocation_may_have_begun = True
                capture.execution["spawned"] = True
                await process.collect()
        except TimeoutError:
            capture.status = "timed_out"
            diagnostic = "deadline_expired"
        except asyncio.CancelledError:
            cancelled = True
            capture.status = "cancelled"
            diagnostic = "call_cancelled"
        except (OSError, UnicodeError, ValueError):
            diagnostic = "provider_preparation_or_spawn_failed"
        finally:
            for collector in (process, version):
                if (
                    collector is not None
                    and collector.process is not None
                    and not collector.complete
                ):
                    await collector.stop()
            if version is not None and version.process is not None:
                capture.execution.update(
                    version_check_exit_code=version.process.returncode,
                    version_check_signals_sent=version.signals,
                    version_check_pipes_drained=version.complete,
                    version_check_output_omitted=True,
                )
            if process is not None and process.process is not None:
                capture.invocation_may_have_begun = True
                capture.execution["spawned"] = True
                redacted = False

                def safe(raw):
                    nonlocal redacted
                    result = bytes(raw)
                    forms = {login.encode()} | {
                        dumps(login, ensure_ascii=ascii_only).encode("utf-8")[1:-1]
                        for ascii_only in (False, True)
                    }
                    forms |= {path.replace(b"/", b"\\/") for path in forms}
                    for path in sorted(forms, key=len, reverse=True):
                        if path in result:
                            result = result.replace(path, b"<login-home-omitted>")
                            redacted = True
                    return result

                events, stderr = safe(process.stdout), safe(process.stderr)
                decode_error = None
                try:
                    decoder.decode(events)
                except (ValueError, UnicodeError):
                    # Parser exception text can quote provider content; use a fixed code.
                    decode_error = "invalid_or_unsupported_events"
                capture.reported_model, capture.token_usage = (
                    decoder.model,
                    decoder.usage,
                )
                capture.provider_status = decoder.status
                if decoder.answer is not None:
                    capture.retain("raw_response", decoder.answer)
                exit_code = process.process.returncode
                truncated = any(
                    process.seen[name] > len(getattr(process, name))
                    for name in process.seen
                )
                capture.execution.update(
                    exit_code=exit_code,
                    child_pid=process.process.pid,
                    signal=-exit_code
                    if exit_code is not None and exit_code < 0
                    else None,
                    signals_sent=process.signals,
                    cancelled=cancelled,
                    stdout_bytes_seen=process.seen["stdout"],
                    stderr_bytes_seen=process.seen["stderr"],
                    stdout_bytes_kept=len(events),
                    stderr_bytes_kept=len(stderr),
                    pipes_drained=process.complete,
                    stdin_complete=process.stdin_complete,
                    events_complete=decoder.completed and decode_error is None,
                    reported_model_absent=decoder.model is None,
                )
                capture.retain(
                    "provider_capture",
                    json_bytes(
                        {
                            "decoder_version": DECODER_VERSION,
                            "events_base64": base64.b64encode(events).decode("ascii"),
                            "stderr_base64": base64.b64encode(stderr).decode("ascii"),
                            "redacted": redacted,
                            "decode_error": decode_error,
                            "provider_error_code": decoder.error_code,
                            "provider_error_message": None
                            if decoder.error_message is None
                            else decoder.error_message.encode("utf-8")[
                                : self.diagnostic_limit
                            ].decode("utf-8", errors="ignore"),
                        }
                    ),
                )
                capture.truncated = capture.truncated or truncated
                capture.complete = (
                    capture.complete
                    and process.complete
                    and not truncated
                    and not redacted
                )
                if diagnostic is None:
                    if exit_code is not None and exit_code < 0:
                        capture.status = "interrupted"
                        diagnostic = "process_signalled"
                    elif decoder.error_code in {"model_not_found", "model_unavailable"}:
                        capture.status, capture.reason_code = (
                            "unavailable",
                            "model_unavailable",
                        )
                    elif exit_code != 0 or decoder.status in {"error", "turn.failed"}:
                        diagnostic = "provider_process_failed"
                    elif decode_error or not decoder.completed:
                        diagnostic = decode_error or "incomplete_event_stream"
                    elif not process.stdin_complete or not capture.complete:
                        diagnostic = "incomplete_capture"
                    elif not decoder.final_answer:
                        capture.reason_code = "step_response_incomplete"
                    else:
                        try:
                            answer = loads(
                                decoder.answer.decode("utf-8"), reject_duplicates=True
                            )
                            if (
                                isinstance(answer, dict)
                                and answer.get("state_patch", False) is None
                            ):
                                del answer["state_patch"]
                                # Events retain the original answer. The gateway
                                # receives the provider's normalized task bytes.
                                capture.retain("raw_response", json_bytes(answer))
                            if (
                                not isinstance(answer, dict)
                                or "result" not in answer
                                or set(answer) - {"result", "state_patch"}
                                or (
                                    "state_patch" in answer
                                    and not isinstance(answer["state_patch"], dict)
                                )
                            ):
                                raise ValueError("invalid_task_answer")
                        except (ValueError, UnicodeError):
                            capture.reason_code = "step_response_invalid"
                        else:
                            capture.status, capture.reason_code = "ok", None
                if diagnostic is not None:
                    capture.complete = False
            capture.execution.update(
                diagnostic_code=diagnostic,
                elapsed_seconds=time.monotonic() - started,
            )
            try:
                temporary.cleanup()
                capture.execution["temporary_removed"] = True
            except OSError:
                capture.execution["cleanup_failed"] = True
                capture.status, capture.reason_code = "failed", "model_call_failed"
                capture.complete = False
        if cancelled:
            raise asyncio.CancelledError
