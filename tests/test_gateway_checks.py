"""Small operation tests of the checker and the files/records it retains."""

import asyncio
import base64
import importlib.util
import io
import json
import os
import re
import shlex
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from support.gateway_exit import bundle, driver, layout, replay, verifier
from test_local_vllm_provider import SyntheticHTTP, configuration, http_reply
from test_sol_provider import configured_fake

from executable_trug.content import json_bytes
from executable_trug.gateway_server import AttemptLease, GatewayServer
from executable_trug.providers.local_vllm import HTTPTransport, LocalVllmProvider
from executable_trug.providers.sol import ProcessCapture, SolProvider
from executable_trug.record import read_record

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/check-model-gateway.py"


# AGENT developer SHALL IMPLEMENT FUNCTION checker.
def checker():
    spec = importlib.util.spec_from_file_location("gateway_checker", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@contextmanager
def deadline_capture(
    monkeypatch: pytest.MonkeyPatch, provider: str, action: str, fake: Path | None
) -> Iterator[None]:
    with monkeypatch.context() as deadline_patch:
        if provider == "sol" and action == "deadline":
            assert fake is not None
            ready = fake / "ready"
            ready.unlink(missing_ok=True)
            deadline_patch.setattr(
                "executable_trug.providers.sol.ProcessCapture",
                deadline_capture_type(ready),
            )
        yield


def deadline_capture_type(ready: Path) -> type[ProcessCapture]:
    class DeadlineCapture(ProcessCapture):
        async def start(
            self, argv: list[str], environment: dict[str, str], cwd: Path, source: bytes
        ) -> None:
            self.version_check = argv[1:] == ["--version"]
            await super().start(argv, environment, cwd, source)

        async def collect(self) -> Any:
            if self.version_check:
                return await super().collect()
            # The ready marker follows partial stdout and stderr writes.
            # A real deadline interrupts the real collector and cleanup.
            async with asyncio.timeout(10):
                while not ready.exists():
                    await asyncio.sleep(0.005)
            async with asyncio.timeout(0):
                await super().collect()

    return DeadlineCapture


# AGENT developer SHALL IMPLEMENT FUNCTION scripted_transport.
def scripted_transport(
    tmp_path, monkeypatch, provider, *, wrong=False, malformed_length=False
):
    """Real provider collectors and public runner, with test-only transports.

    The lease carries the same completion and cleanup without binding a socket.
    Real daemon/socket behavior is covered by the container variant below.
    """
    if provider == "sol":
        config = configured_fake(tmp_path / "fake", timeout=2)
        fake = Path(config.models["offline-model"].settings["executable"]).parent
    else:
        config = configuration(tmp_path)
    requests = []

    # AGENT developer SHALL DEFINE RECORD transport_lease.
    class TransportLease:
        def __init__(self, locator, binding):
            self.binding = binding
            self.lease = None
            self.server = GatewayServer(config)

            async def registered():
                return AttemptLease(self.server, binding).registered()

            self.registration = asyncio.run(registered())

        # AGENT developer SHALL IMPLEMENT FUNCTION call.
        def call(self, model, task):
            action = task["step"]["id"]
            requests.append((model, action))
            if provider == "sol":
                scenario = {"mode": "timeout"} if action == "deadline" else {}
                (fake / "scenario.json").write_bytes(json_bytes(scenario))
                # Preparation must not consume the deadline probe. The test
                # expires collection after the fake child has emitted output.
                timeout = 30 if action == "deadline" else 2
                self.server.providers["sol"] = SolProvider(timeout)
                if wrong and action == "act":
                    raw = (
                        (fake / "events.jsonl")
                        .read_bytes()
                        .replace(b'\\"result\\":7', b'\\"result\\":8')
                    )
                    (fake / "events.jsonl").write_bytes(raw)
                elif action == "second":
                    fixture = ROOT / "tests/fixtures/model-gateway/sol/reported.jsonl"
                    (fake / "events.jsonl").write_bytes(fixture.read_bytes())
            else:
                result = 8 if wrong and action == "act" else 7
                body = json_bytes(
                    {
                        "model": "offline-model",
                        "choices": [
                            {
                                "message": {"content": json.dumps({"result": result})},
                                "finish_reason": "stop",
                            }
                        ],
                        "usage": {"prompt_tokens": 3, "completion_tokens": 1},
                    }
                )
                reply = (
                    b"HTTP/1.1 200 Synthetic\r\nContent-Length: invalid\r\n\r\n"
                    if malformed_length and action == "act"
                    else http_reply(body)
                )
                http = SyntheticHTTP(reply)
                self.server.providers["local-vllm"] = LocalVllmProvider(
                    1, _transport=HTTPTransport(_connect=http.connect)
                )

            # AGENT developer SHALL IMPLEMENT FUNCTION invoke.
            async def invoke():
                lease = AttemptLease(self.server, self.binding)
                lease.binding_id = self.registration["binding_id"]
                lease.requested_model = model
                lease.provider_task = asyncio.create_task(
                    lease.invoke({"requested_model": model, "task": task})
                )
                await lease.provider_task
                await lease.finish(
                    "timed_out" if lease.capture.status == "timed_out" else "completed"
                )
                return lease.completion()

            with deadline_capture(
                monkeypatch, provider, action, fake if provider == "sol" else None
            ):
                return asyncio.run(invoke())

        # AGENT developer SHALL IMPLEMENT FUNCTION close.
        def close(self, cause):
            return None

    monkeypatch.setattr("executable_trug.gateway_client.GatewayLease", TransportLease)
    return requests


# AGENT developer SHALL IMPLEMENT FUNCTION execute.
def execute(directory, provider, model, case, socket):
    driver.execute_case(directory, provider, model, case, socket)


@pytest.mark.parametrize("provider", ["sol", "local-vllm"])
# AGENT SHALL VALIDATE RECORD test_live_checker_collects_every_mismatch_and_labels_unrun_cases.
def test_live_checker_collects_every_mismatch_and_labels_unrun_cases(
    tmp_path, monkeypatch, provider
):
    requests = scripted_transport(tmp_path, monkeypatch, provider, wrong=True)
    result = driver.run_checks(
        provider,
        "/scripted/socket",
        "offline-model",
        tmp_path / "mismatches",
        _execute=execute,
    )
    assert [r["case"] for r in result["results"]] == list(driver.CASES[provider])
    assert result["status"] == "incomplete"
    ordinary, fresh, last = result["results"]
    assert ordinary["status"] == "mismatch", ordinary
    fields = {r["field"] for r in ordinary["checks"] if r["status"] == "mismatch"}
    assert {
        "2.task_oracle",
        "expected.trace",
        "expected.reason",
        "expected.cursor",
    } <= fields
    assert fresh["status"] == last["status"] == "passed", (fresh, last)
    # The ordinary wrong answer really reached the captured gate and failed it.
    failed = verifier.verify(
        tmp_path / "mismatches/ordinary",
        {
            "provider": provider,
            "model": "offline-model",
            "input": "reviewed λ",
            "outputs": {"act": 8},
            "state": {"count": 0},
            "cursor": "act",
            "trace": [],
            "reason": "gate_result_invalid",
        },
    )
    assert failed["status"] == "passed", failed
    assert [
        r
        for r in failed["checks"]
        if r["field"].startswith("3.gate_stop.") or r["field"] == "3.available_edges"
    ] == [
        {"field": "3." + field, "status": "passed"}
        for field in (
            "gate_stop.retained_operands",
            "available_edges",
            "gate_stop.failed",
            "gate_stop.reason",
            "gate_stop.evidence",
            "gate_stop.selection",
        )
    ]
    assert requests == [
        ("offline-model", "act"),
        ("offline-model", "second"),
        (
            (
                "offline-model"
                if provider == "sol"
                else "offline-model.gateway-check-unknown"
            ),
            ("deadline" if provider == "sol" else "unknown"),
        ),
    ]

    # A limit labels dependent cases explicitly; output is never overwritten.
    limited = driver.run_checks(
        provider,
        "/scripted/socket",
        "offline-model",
        tmp_path / "limited",
        call_limit=0,
        _execute=execute,
    )
    assert [(r["status"], r["cause"]) for r in limited["results"]] == [
        ("unrun", "operator_call_or_resource_limit")
    ] * 3
    with pytest.raises(FileExistsError):
        driver.run_checks(
            provider,
            "/scripted/socket",
            "offline-model",
            tmp_path / "limited",
            _execute=execute,
        )

    # An observed safety stop preserves the current evidence and stops calls.
    # AGENT developer SHALL IMPLEMENT FUNCTION stop.
    def stop(directory, *args):
        execute(directory, *args)
        return "unexpected_destination_or_configuration"

    stopped = driver.run_checks(
        provider,
        "/scripted/socket",
        "offline-model",
        tmp_path / "stopped",
        _execute=stop,
    )
    assert stopped["results"][1:] == [
        {
            "case": case,
            "status": "unrun",
            "cause": "unexpected_destination_or_configuration",
        }
        for case in driver.CASES[provider][1:]
    ]
    assert (tmp_path / "stopped/ordinary/run/record/entries").is_dir()

    missing = driver.run_checks(
        provider,
        "/scripted/socket",
        "not-configured",
        tmp_path / "missing-model",
        _execute=execute,
    )
    assert [row["status"] for row in missing["results"]] == [
        "blocked",
        "unrun",
        "unrun",
    ]
    assert all(
        row["cause"] == "provider_prerequisite_missing" for row in missing["results"]
    )
    assert missing["results"][0]["calls"][0]["status"] == "unavailable"

    if provider == "local-vllm":
        # An ordinary HTTP parser failure retains its checks and evidence while
        # later isolated cases still run through the public runner.
        requests = scripted_transport(
            tmp_path, monkeypatch, provider, malformed_length=True
        )
        output = tmp_path / "malformed-length"
        parsed = driver.run_checks(
            provider, "/scripted/socket", "offline-model", output, _execute=execute
        )
        assert parsed["status"] == "incomplete"
        assert [r["status"] for r in parsed["results"]] == [
            "mismatch",
            "passed",
            "passed",
        ]
        assert requests == [
            ("offline-model", "act"),
            ("offline-model", "second"),
            ("offline-model.gateway-check-unknown", "unknown"),
        ]
        ordinary = parsed["results"][0]
        assert [r["kind"] for r in ordinary["entries"]] == [
            "start",
            "step_intent",
            "halt",
        ]
        assert {
            "field": "record.full_chain_and_content",
            "status": "passed",
        } in ordinary["checks"]
        call = ordinary["calls"][0]
        assert (call["status"], call["reason_code"], call["provider_status"]) == (
            "failed",
            "model_call_failed",
            200,
        )
        execution = call["execution"]
        assert execution["diagnostic_code"] == "invalid_http_or_configuration"
        assert execution["request_sent"] is True
        assert execution["http_body_complete"] is False
        assert execution["socket_removed"] is True
        assert (
            json.loads((output / "ordinary/verification.json").read_bytes()) == ordinary
        )
        assert (output / "ordinary/evidence-layout.json").is_file()


@pytest.mark.parametrize("transport", ["process", "http", "socket"])
# AGENT SHALL VALIDATE RECORD test_gateway_exit_checks_recorded_task_gate_and_call_evidence.
def test_gateway_exit_checks_recorded_task_gate_and_call_evidence(
    tmp_path, monkeypatch, transport, request
):
    if transport == "socket":
        request.getfixturevalue("unix_socket_runtime")
        from test_gateway_lifecycle import gateway

        from executable_trug.program import load_program
        from executable_trug.views import action_presentations

        case = tmp_path / "ordinary"
        case.mkdir()
        entry, install = driver.prepare(case, "exact-local", "ordinary")
        program = load_program(entry, install, actions_v2=True)
        task = action_presentations(
            program, program.nodes["act"], {"returns": {}}, "reviewed λ", {"count": 0}
        )["agent"]
        # execute_case prepares its own identical declaration.
        import shutil

        shutil.rmtree(install)
        row = {
            "name": "exit",
            "model": "exact-local",
            "task": task,
            "raw": '{"result":7}',
            "reported_model": "exact-local",
        }
        with gateway(tmp_path, [row]) as daemon:
            driver.execute_case(
                case, "local-vllm", "exact-local", "ordinary", daemon.control
            )
            assert daemon.event("called")["task"] == task
        expected = {
            "provider": "local-vllm",
            "model": "exact-local",
            "scripted": True,
            "input": "reviewed λ",
            "outputs": {"act": 7},
            "state": {"count": 0},
            "cursor": "done",
            "trace": [["act", "done"]],
            "reason": None,
            "call_count": 1,
        }
    else:
        provider = "sol" if transport == "process" else "local-vllm"
        scripted_transport(tmp_path, monkeypatch, provider)
        case = tmp_path / "ordinary"
        case.mkdir()
        driver.execute_case(
            case, provider, "offline-model", "ordinary", "/scripted/socket"
        )
        # Independently authored values, not taken from the driver's report.
        expected = {
            "provider": provider,
            "model": "offline-model",
            "input": "reviewed λ",
            "outputs": {"act": 7},
            "state": {"count": 0},
            "cursor": "done",
            "trace": [["act", "done"]],
            "reason": None,
            "call_count": 1,
        }
    report = verifier.verify(case, expected)
    assert report["status"] == "passed", report
    assert [r["kind"] for r in report["entries"]] == [
        "start",
        "step_intent",
        "observation",
        "transition",
    ]
    fields = {r["field"] for r in report["checks"] if r["status"] == "passed"}
    assert {
        "1.agent_task",
        "2.gateway_provenance",
        "2.exact_task",
        "2.atomic_post_state",
        "2.task_oracle",
        "3.matched_case",
        "3.selected_edge",
        "snapshot.rail_bytes_sha256",
    } <= fields
    view = read_record(case / "run")
    call = report["calls"][0]
    assert call["binding"]["intent_digest"] == view.entries[1]["digest"]
    assert call["binding"]["action_id"] == "act" and call["binding"]["attempt"] == 1
    assert call["status"] == "ok"
    # Concrete call comparisons must have run, including retained references and
    # normalization, rather than merely a successful top-level call label.
    assert [
        r
        for r in report["checks"]
        if r["field"]
        in {
            "2.model.check_refs",
            "2.model.current_intent",
            "2.model.gateway_intent_digest",
            "2.model.call_intent_digest",
            "2.model.request",
            "2.model.response_derivation",
            "2.model.gateway_normalization",
        }
    ] == [
        {"field": "2.model." + field, "status": "passed"}
        for field in (
            "check_refs",
            "current_intent",
            "gateway_intent_digest",
            "call_intent_digest",
            "request",
            "response_derivation",
            "gateway_normalization",
        )
    ]

    # The stage 2 test adapter produces ordinary historical provenance. This
    # fixture is separate from the live checker and its gateway-only driver.
    from test_model_v2 import model_fixture

    from executable_trug import rail

    historical = tmp_path / "unconfigured"
    run, head, stub, _ = model_fixture(historical)
    result = rail.continue_run(run, head, _model_adapter=stub)
    (historical / "store").rename(historical / "snapshots")
    (historical / "receipt.json").write_bytes(
        json_bytes(
            {
                "initial_head": head,
                "final_head": result["head"],
                "reason": None,
            }
        )
    )
    historical_report = verifier.verify(historical, expected)
    assert next(
        r for r in historical_report["checks"] if r["field"] == "2.gateway_provenance"
    ) == {
        "field": "2.gateway_provenance",
        "status": "mismatch",
        "actual_sha256": layout.digest(json_bytes("scripted-local-test")),
        "expected_sha256": layout.digest(json_bytes("model-gateway")),
    }


@pytest.mark.parametrize("provider", ["sol", "local-vllm"])
# AGENT SHALL VALIDATE RECORD test_provider_parser_difference_keeps_independent_checks.
def test_provider_parser_difference_keeps_independent_checks(
    tmp_path, monkeypatch, provider
):
    # Synthetic retained provider values exercise the comparison helper directly;
    # no historical record is authored or changed here.
    refs = {
        "execution": {
            "provider_execution_ref": "observed",
            "capture_complete": True,
            "invocation_may_have_begun": True,
        },
        "observed": {"socket_removed": True, "http_body_complete": False},
        "wrapper": {"capture_ref": "capture"},
        "request": {
            "messages": [{"content": "bad-schema"}, {"content": "bad-prompt"}],
            "model": "offline-model",
            "stream": False,
        },
        "capture": {
            "http_status": 503,
            "body_base64": base64.b64encode(
                json_bytes(
                    {
                        "model": "different-model",
                        "usage": {"prompt_tokens": 4},
                        "choices": [{"message": {"content": '{"result":8}'}}],
                    }
                )
            ).decode(),
        },
        "answer": b'{"result":7}',
    }
    if provider == "sol":
        refs["request"] = {"prompt": "bad-prompt", "output_schema": "bad-schema"}
        refs["capture"] = {
            "decoder_version": "codex-jsonl-v1",
            "decode_error": "unsupported_event",
            "events_base64": base64.b64encode(
                b"null\n"
                + json_bytes(
                    {
                        "type": "turn.completed",
                        "model": "different-model",
                        "usage": {"input_tokens": 4},
                    }
                )
                + b"\n"
                + json_bytes(
                    {
                        "type": "item.completed",
                        "item": {"type": "agent_message", "text": '{"result":8}'},
                    }
                )
                + b"\n"
            ).decode(),
        }
    call = {
        "execution_ref": "execution",
        "provider_capture_ref": "wrapper",
        "provider_id": provider,
        "provider_request_ref": "request",
        "reported_model": "offline-model",
        "attempted_model": "offline-model",
        "provider_status": "turn.failed" if provider == "sol" else 200,
        "token_usage": {"input": 3},
        "raw_response_ref": "answer",
    }
    monkeypatch.setattr(verifier, "value", lambda view, ref: refs.get(ref))
    checks = verifier.Checks()
    verifier.provider_evidence(None, call, {"response_contract": {}}, checks, "2")
    fields = [r["field"] for r in checks.rows if r["status"] == "mismatch"]
    if provider == "sol":
        assert fields[-6:] == [
            "2.provider_decode",
            "2.complete_jsonl",
            "2.reported_model_source",
            "2.provider_status_source",
            "2.usage_source",
            "2.answer_source",
        ]
    else:
        assert fields == [
            "2.prompt_decode",
            "2.schema_decode",
            "2.http_status",
            "2.http_complete",
            "2.reported_model_source",
            "2.usage_source",
            "2.answer_source",
        ]
    assert [r for r in checks.rows if r["status"] == "incomplete"] == [
        {"field": "2." + field, "status": "incomplete", "cause": "2." + cause}
        for field, cause in (
            ("prompt_task", "prompt_decode"),
            ("prompt_instruction", "prompt_decode"),
            ("schema", "schema_decode"),
        )
    ]
    # A truncated capture still leaves the retained execution and request
    # available. Its dependent comparisons stay incomplete, never passed.
    refs["capture"] = b'{"partial":'
    partial = verifier.Checks()
    verifier.provider_evidence(None, call, {"response_contract": {}}, partial, "2")
    assert partial.rows[0] == {
        "field": "2.capture_decode",
        "status": "mismatch",
        "error_type": "JSONDecodeError",
    }
    assert {"field": "2.socket_removed", "status": "passed"} in partial.rows
    assert {
        "field": "2.prompt_decode",
        "status": "mismatch",
        "error_type": "JSONDecodeError",
    } in partial.rows
    assert {
        "field": "2.schema_decode",
        "status": "mismatch",
        "error_type": "JSONDecodeError",
    } in partial.rows
    sources = {"2.reported_model_source", "2.usage_source", "2.answer_source"}
    assert [r for r in partial.rows if r["field"] in sources] == [
        {"field": field, "status": "incomplete", "cause": "2.capture_decode"}
        for field in ("2.reported_model_source", "2.usage_source", "2.answer_source")
    ]
    if provider == "local-vllm":
        assert {
            "field": "2.http_complete",
            "status": "mismatch",
            "actual_sha256": layout.digest(json_bytes(False)),
            "expected_sha256": layout.digest(json_bytes(True)),
        } in partial.rows
    if provider == "sol":
        # Also check genuine operation-produced evidence: the provider decoder
        # stops at the unsupported event, while the verifier inspects later
        # retained usage rather than abandoning that independent comparison.
        monkeypatch.undo()
        scripted_transport(tmp_path, monkeypatch, "sol")
        events = tmp_path / "fake/events.jsonl"
        events.write_bytes(
            events.read_bytes().replace(
                b'{"type":"turn.completed"', b'null\n{"type":"turn.completed"'
            )
        )
        case = tmp_path / "parser-case"
        case.mkdir()
        driver.execute_case(
            case, "sol", "offline-model", "ordinary", "/scripted/socket"
        )
        report = verifier.verify(
            case,
            {
                "provider": "sol",
                "model": "offline-model",
                "input": "reviewed λ",
                "outputs": {},
                "state": {"count": 0},
                "cursor": "act",
                "trace": [],
                "reason": "model_call_failed",
                "call_status": "failed",
            },
        )
        assert [
            r
            for r in report["checks"]
            if r["field"]
            in {
                "2.provider_decode",
                "2.usage_source",
            }
        ] == [
            {
                "field": "2.provider_decode",
                "status": "mismatch",
                "error_type": "TypeError",
            },
            {
                "field": "2.usage_source",
                "status": "mismatch",
                "actual_sha256": layout.digest(json_bytes(None)),
                "expected_sha256": layout.digest(json_bytes({"input": 3, "output": 1})),
            },
        ]


# Fixture import makes the real socket branch fail (not skip) in the container.
from test_gateway_lifecycle import unix_socket_runtime  # noqa: F401


@pytest.mark.parametrize("reported", ["reported-other", "offline-model"])
# AGENT SHALL VALIDATE RECORD test_exit_verifier_model_identity_stop.
def test_exit_verifier_model_identity_stop(tmp_path, monkeypatch, reported):
    scripted_transport(tmp_path, monkeypatch, "sol")
    if reported == "offline-model":
        collect = SolProvider.__call__

        # AGENT developer SHALL IMPLEMENT FUNCTION equal_identity_stop.
        async def equal_identity_stop(provider, model, task, capture):
            await collect(provider, model, task, capture)
            # A supplied completion whose stop and identity disagree. The runner
            # publishes it normally; the verifier checks that relationship.
            capture.status, capture.reason_code = "failed", "model_identity_mismatch"

        monkeypatch.setattr(SolProvider, "__call__", equal_identity_stop)
    events = tmp_path / "fake/events.jsonl"
    events.write_bytes(
        events.read_bytes()
        .replace(b'"model":"offline-model"', ('"model":"' + reported + '"').encode())
        .replace(b'{\\"result\\":7}', b'{\\"result\\":7,\\"state_patch\\":null}')
    )
    case = tmp_path / "case"
    case.mkdir()
    driver.execute_case(case, "sol", "offline-model", "ordinary", "/scripted/socket")
    expected = {
        "provider": "sol",
        "model": "offline-model",
        "input": "reviewed λ",
        "outputs": {"act": 7},
        "state": {"count": 0},
        "cursor": "act",
        "trace": [],
        "reason": "model_identity_mismatch",
        "call_status": "failed",
    }
    report = verifier.verify(case, expected)
    identity = [
        r
        for r in report["checks"]
        if r["field"] in {"2.reported_model", "3.reported_model"}
    ]
    if reported == "reported-other":
        assert report["status"] == "passed", report
        assert [r["kind"] for r in report["entries"]] == [
            "start",
            "step_intent",
            "halt",
        ]
        assert identity == [{"field": "2.reported_model", "status": "passed"}]
        assert {"field": "2.observation_after_stop", "status": "passed"} in report[
            "checks"
        ]
    else:
        assert report["status"] == "mismatch"
        assert identity and identity[0]["status"] == "mismatch"


# AGENT SHALL VALIDATE RECORD test_exit_verifier_failed_sol_answer_keeps_original_bytes.
def test_exit_verifier_failed_sol_answer_keeps_original_bytes(tmp_path, monkeypatch):
    scripted_transport(tmp_path, monkeypatch, "sol")
    events = tmp_path / "fake/events.jsonl"
    events.write_bytes(
        events.read_bytes().replace(
            b'{\\"result\\":7}', b'{\\"result\\":7,\\"state_patch\\":null}'
        )
    )
    collect = SolProvider.__call__

    # AGENT developer SHALL IMPLEMENT FUNCTION nonzero.
    async def nonzero(provider, model, task, capture):
        (tmp_path / "fake/scenario.json").write_text('{"exit_code":7}')
        await collect(provider, model, task, capture)

    monkeypatch.setattr(SolProvider, "__call__", nonzero)
    case = tmp_path / "case"
    case.mkdir()
    driver.execute_case(case, "sol", "offline-model", "ordinary", "/scripted/socket")
    report = verifier.verify(
        case,
        {
            "provider": "sol",
            "model": "offline-model",
            "input": "reviewed λ",
            "outputs": {},
            "state": {"count": 0},
            "cursor": "act",
            "trace": [],
            "reason": "model_call_failed",
            "call_status": "failed",
        },
    )
    assert report["status"] == "passed", report
    assert [entry["kind"] for entry in report["entries"]] == [
        "start",
        "step_intent",
        "halt",
    ]
    assert {"field": "2.answer_source", "status": "passed"} in report["checks"]
    view = read_record(case / "run")
    from test_model_v2 import retained

    halt = view.entries[-1]["extensions"]["org.trugs.actions-gates-v2"]
    call = retained(view, halt["model_calls_ref"])["calls"][0]
    assert (
        retained(view, call["raw_response_ref"]) == b'{"result":7,"state_patch":null}'
    )
    execution = retained(view, call["execution_ref"])
    assert execution["exit_code"] == 7
    assert call["final_response_ref"] is None


@pytest.mark.parametrize("connection", ["no-locator", "lost-completion"])
# AGENT SHALL VALIDATE RECORD test_exit_verifier_no_locator_has_no_provider_evidence.
def test_exit_verifier_no_locator_has_no_provider_evidence(tmp_path, connection):
    if connection == "no-locator":
        driver.execute_case(tmp_path, "local-vllm", "offline-model", "ordinary", None)
    else:
        import shutil

        from test_gateway_records import gateway_record

        from executable_trug.record import head_of

        # The existing socket-free completion-loss fixture publishes a normal
        # stop record with uncertain invocation and no returned provider bytes.
        _, _, view, _, _ = gateway_record(
            tmp_path, {"failure": "lost", "reason": "gateway_unreachable"}
        )
        shutil.copytree(tmp_path / "store", tmp_path / "snapshots")
        (tmp_path / "receipt.json").write_bytes(
            json_bytes(
                {
                    "initial_head": head_of(view.entries[0]),
                    "final_head": view.head,
                    "reason": "gateway_unreachable",
                }
            )
        )
    report = verifier.verify(
        tmp_path,
        {
            "provider": None,
            "model": "offline-model",
            "scripted": True,
            "input": "reviewed λ",
            "outputs": {},
            "state": {"count": 0},
            "cursor": "act",
            "trace": [],
            "reason": "gateway_unreachable",
            "call_status": "gateway_unreachable",
        },
    )
    assert report["status"] == "passed", report
    assert [r["kind"] for r in report["entries"]] == ["start", "step_intent", "halt"]
    assert report["calls"][0]["execution"] == {}
    assert {"field": "2.provider_request_absent", "status": "passed"} in report[
        "checks"
    ]


# AGENT SHALL VALIDATE RECORD test_exit_verifier_checks_absence_before_provider_work.
def test_exit_verifier_checks_absence_before_provider_work(monkeypatch):
    # Direct helper input, independent of a run record or its byte identities.
    values = {
        "execution": {
            "provider_execution_ref": None,
            "invocation_may_have_begun": False,
        },
        "request": b'{"task":"unexpected"}',
    }
    monkeypatch.setattr(verifier, "value", lambda view, ref: values.get(ref))
    call = {
        "provider_id": None,
        "execution_ref": "execution",
        "provider_capture_ref": None,
        "provider_request_ref": "request",
        "raw_response_ref": None,
        "final_response_ref": None,
        "reported_model": None,
        "token_usage": None,
        "provider_status": None,
    }
    checks = verifier.Checks()
    verifier.provider_evidence(
        None, call, {}, checks, "call", stopped=True, scripted=True
    )
    assert (
        next(r for r in checks.rows if r["field"] == "call.provider_request_absent")[
            "status"
        ]
        == "mismatch"
    )


# AGENT developer SHALL IMPLEMENT FUNCTION retained_output.
def retained_output(tmp_path, monkeypatch):
    scripted_transport(tmp_path, monkeypatch, "local-vllm")
    output = tmp_path / "original"
    result = driver.run_checks(
        "local-vllm", "/scripted/socket", "offline-model", output, _execute=execute
    )
    assert result["status"] == "passed", result
    return output


# AGENT SHALL VALIDATE RECORD test_gateway_replay_restores_layout_modes_and_empty_directories.
def test_gateway_replay_restores_layout_modes_and_empty_directories(
    tmp_path, monkeypatch
):
    output = retained_output(tmp_path, monkeypatch)
    source = output / "ordinary"
    before = layout.inventory(source)
    # These values follow the authored fixture and engine's private layout.
    assert (source / "install/file.txt").read_bytes() == b'{"value":7}'
    assert (source / "run/record/staging").stat().st_mode & 0o777 == 0o700
    assert not list((source / "run/record/staging").iterdir())
    entry = source / "run/record/entries/00000000000000000000.json"
    original = entry.read_bytes()
    original_locator = json.loads(original)["data"]["program"]["snapshot_store"]
    assert original_locator == str(source / "snapshots")
    checkout = tmp_path / "checkout"
    import shutil

    shutil.copytree(output, checkout)
    # A plain checkout supplies files and ordinary modes; empty dirs are absent.
    for path in sorted(checkout.rglob("*"), reverse=True):
        path.chmod(0o755 if path.is_dir() else 0o644)
        if path.is_dir() and not any(path.iterdir()):
            path.rmdir()
    layout.make_writable(output)
    shutil.rmtree(output)
    with layout.restored(checkout / "ordinary") as restored:
        assert layout.inventory(restored) == before
        assert (restored / "run/record/staging").is_dir()
        assert (
            restored / "run/record/entries/00000000000000000000.json"
        ).read_bytes() == original
    assert not restored.exists()
    result = replay.replay(checkout)
    assert result["status"] == "passed", result
    assert [r["case"] for r in result["results"]] == [
        "fresh-attempt",
        "ordinary",
        "unknown-model",
    ]


# AGENT SHALL VALIDATE RECORD test_gateway_evidence_bundle_roundtrip_preserves_original_inventory.
def test_gateway_evidence_bundle_roundtrip_preserves_original_inventory(
    tmp_path, monkeypatch
):
    output = retained_output(tmp_path, monkeypatch)
    original_inventory = layout.inventory(output, include_layout=True)
    stream = io.BytesIO()
    frame = bundle.emit(output, stream)
    raw = stream.getvalue()
    payload = raw.split(b"\n", 1)[1][: -len(bundle.END)]
    assert frame == {"bytes": len(payload), "sha256": layout.digest(payload)}
    log = tmp_path / "container.log"
    log.write_bytes(b"container diagnostics\n" + raw + b"container exited\n")
    extracted = tmp_path / "extracted"
    receipt = bundle.extract(log, extracted)
    assert receipt["inventory"] == original_inventory
    assert layout.inventory(extracted, include_layout=True) == original_inventory
    assert (extracted / "ordinary/install/file.txt").read_bytes() == b'{"value":7}'
    assert (extracted / "ordinary/run/record/staging").stat().st_mode & 0o777 == 0o700
    assert not list((extracted / "ordinary/run/record/staging").iterdir())
    assert replay.replay(extracted)["status"] == "passed"
    supplied = []

    # AGENT developer SHALL IMPLEMENT FUNCTION rail_verifier.
    def rail_verifier(case, expected):
        assert (case / "run/record/entries").is_dir()
        supplied.append((next(iter(expected["outputs"])), expected["model"]))
        return {
            "status": "mismatch",
            "checks": [{"field": "rail", "status": "mismatch"}],
        }

    receipt = bundle.extract(log, tmp_path / "rail-extracted", verify=rail_verifier)
    assert supplied == [
        ("second", "offline-model"),
        ("act", "offline-model"),
        ("unknown", "offline-model.gateway-check-unknown"),
    ]
    assert receipt["status"] == "incomplete"
    assert all(
        r["checks"] == [{"field": "rail", "status": "mismatch"}]
        for r in receipt["replay"]["results"]
    )
    log.write_bytes(raw[:-20])
    with pytest.raises(ValueError, match="bundle frame end"):
        bundle.extract(log, tmp_path / "partial")
    assert not (tmp_path / "partial").exists()


# AGENT SHALL VALIDATE RECORD test_gateway_check_commands_are_offline_by_default.
def test_gateway_check_commands_are_offline_by_default(tmp_path, monkeypatch):
    output = retained_output(tmp_path, monkeypatch)
    module = checker()
    readme = (ROOT / "README.md").read_text()
    live_examples = re.search(
        r"<!-- gateway checker live -->\n```bash\n(.*?)```", readme, re.DOTALL
    )[1].splitlines()
    # Execute the actual documented entry points with a test-only driver spy.
    observed = []

    # AGENT developer SHALL IMPLEMENT FUNCTION live_spy.
    def live_spy(provider, socket, model, output, **options):
        observed.append((provider, str(socket), model, str(output), options))
        return {"status": "incomplete"}

    monkeypatch.setattr(driver, "run_checks", live_spy)
    for line in live_examples:
        assert module.main(shlex.split(line)[2:]) == 1
    assert observed == [
        (
            provider,
            "/operator/runtime/control.sock",
            "MODEL",
            "OUTPUT",
            {"call_limit": 3, "case_timeout": 310},
        )
        for provider in ("sol", "local-vllm")
    ]
    args = module.parser().parse_args(
        shlex.split(live_examples[0])[2:] + ["--call-limit", "0", "--case-timeout", "1"]
    )
    assert args.call_limit == 0 and args.case_timeout == 1
    monkeypatch.undo()

    # AGENT developer SHALL IMPLEMENT FUNCTION missing_git.
    def missing_git(*args, **kwargs):
        raise FileNotFoundError("git")

    with monkeypatch.context() as without_git:
        without_git.setattr(driver.subprocess, "run", missing_git)
        identity = driver.tool_identity()
    assert (
        identity["engine_commit"] is None and identity["engine_commit_absent"] is True
    )
    assert any(
        row["path"] == "scripts/check-model-gateway.py" for row in identity["sources"]
    )
    blocked = driver.run_checks(
        "sol", tmp_path / "missing.sock", "MODEL", tmp_path / "blocked"
    )
    assert [r["status"] for r in blocked["results"]] == ["blocked", "unrun", "unrun"]
    assert blocked["results"][0]["cause"] == "gateway_socket_missing"
    environment = dict(os.environ, HOME=str(tmp_path / "empty-home"))
    environment.pop("CODEX_HOME", None)
    log = tmp_path / "OFFLINE.log"
    empty = tmp_path / "layout-command"
    empty.mkdir()
    extracted = tmp_path / "extracted-command"
    offline_examples = re.search(
        r"<!-- gateway checker offline -->\n```bash\n(.*?)```", readme, re.DOTALL
    )[1].splitlines()
    commands = [[], ["--help"], ["live", "--help"]]
    for line in offline_examples:
        expanded = (
            line.replace("OUTPUT", str(output))
            .replace("CASE", str(empty))
            .replace("EXTRACTED", str(extracted))
            .replace("OFFLINE.log", str(log))
        )
        tokens = shlex.split(expanded)[2:]
        if ">" in tokens:
            tokens = tokens[: tokens.index(">")]
        commands.append(tokens)
    for args in commands:
        completed = subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            env=environment,
            capture_output=True,
            timeout=10,
            check=False,
        )
        assert completed.returncode == (2 if args == [] else 0), completed.stdout
        if args and args[0] == "bundle":
            log.write_bytes(completed.stdout)
    assert (empty / layout.LAYOUT).is_file()
    assert replay.replay(extracted)["status"] == "passed"
