"""Offline Sol calls through completion capture and the ordinary run store.

AttemptLease.invoke/completion run without binding a socket. The test supplies
that completion to the runner's existing call-content publisher, so assertions
read retained bytes and the independently checked gate/stop record.
"""

import asyncio
import base64
import json
import os
import shutil
import signal
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from support.gateway_exit import verifier
from test_actions_v2 import action_fixture, write_action
from test_model_v2 import retained

from executable_trug import rail
from executable_trug.actions_record import NAMESPACE
from executable_trug.content import json_bytes
from executable_trug.gateway_config import validate_config
from executable_trug.gateway_protocol import validate_message
from executable_trug.gateway_server import AttemptLease, GatewayServer
from executable_trug.identity import bytes_sha256
from executable_trug.model_call_record import retain_gateway_call
from executable_trug.providers.sol import EventDecoder
from executable_trug.record import head_of, read_record
from executable_trug.record_schema import RecordError

FIXTURES = Path(__file__).parent / "fixtures/model-gateway/sol"


@pytest.mark.parametrize("patch_value", [None, {"count": 0}])
# AGENT SHALL VALIDATE RECORD test_sol_nullable_state_patch_keeps_task_response.
def test_sol_nullable_state_patch_keeps_task_response(tmp_path, patch_value):
    from jsonschema import Draft202012Validator

    config = configured_fake(tmp_path / "fake")
    answer = {"result": 7, "state_patch": patch_value}
    raw = (
        (FIXTURES / "reported.jsonl")
        .read_text()
        .replace('{\\"result\\":7}', json.dumps(answer).replace('"', '\\"'))
    )
    (tmp_path / "fake/events.jsonl").write_text(raw)
    result, view, call, _, _, _, _ = recorded_call(
        tmp_path / "case", config, contract={"type": "integer"}
    )
    request = json.loads(retained(view, call["provider_request_ref"]))
    schema = json.loads(request["output_schema"])
    assert schema == {
        "type": "object",
        "required": ["result", "state_patch"],
        "additionalProperties": False,
        "properties": {
            "result": {"type": "integer"},
            "state_patch": {"type": ["object", "null"]},
        },
    }
    assert json_bytes(schema["properties"]["result"]) == b'{"type":"integer"}'
    Draft202012Validator(schema).validate(answer)
    assert result["status"] == "terminal"
    final = retained(view, call["final_response_ref"])
    assert final["result"] == 7
    if patch_value is None:
        assert "state_patch" not in final
        assert retained(view, call["raw_response_ref"]) == b'{"result":7}'
    else:
        assert final["state_patch"] == {"count": 0}
        assert view.state == {"count": 0}


@pytest.mark.parametrize("null_patch", [False, True])
# AGENT SHALL VALIDATE RECORD test_sol_nested_contract_and_answer_pass_through.
def test_sol_nested_contract_and_answer_pass_through(tmp_path, null_patch):
    from jsonschema import Draft202012Validator

    contract = {
        "type": "object",
        "properties": {
            "label": {"type": "string"},
            "detail": {
                "type": "object",
                "properties": {
                    "count": {"type": "integer"},
                    "note": {"type": ["string", "null"]},
                    "optional": {"type": "string"},
                },
                "required": ["count"],
            },
        },
        "required": ["label"],
        "additionalProperties": False,
    }
    expected = {"label": "ok", "detail": {"count": 3, "note": None}}
    answer = {"result": expected}
    if null_patch:
        answer["state_patch"] = None
    config = configured_fake(tmp_path / "fake")
    events = [
        json.loads(line)
        for line in (FIXTURES / "reported.jsonl").read_text().splitlines()
    ]
    for event in events:
        if event.get("item", {}).get("type") == "agent_message":
            event["item"]["text"] = json.dumps(answer)
    (tmp_path / "fake/events.jsonl").write_bytes(
        b"".join(json_bytes(event) + b"\n" for event in events)
    )
    case = tmp_path / "case"
    result, view, call, *_ = recorded_call(case, config, contract=contract)
    request = json.loads(retained(view, call["provider_request_ref"]))
    schema = json.loads(request["output_schema"])
    assert schema == {
        "type": "object",
        "required": ["result", "state_patch"],
        "additionalProperties": False,
        "properties": {
            "result": contract,
            "state_patch": {"type": ["object", "null"]},
        },
    }
    # Compare serialized task-contract bytes as well as the complete envelope.
    assert json_bytes(schema["properties"]["result"]) == json_bytes(contract)
    Draft202012Validator(schema).validate({"result": expected, "state_patch": None})
    final = retained(view, call["final_response_ref"])
    assert final["result"] == expected
    Draft202012Validator(contract).validate(final["result"])
    assert "state_patch" not in final
    raw = retained(view, call["raw_response_ref"])
    assert json.loads(raw) == {"result": expected}
    assert raw == (
        json_bytes({"result": expected}) if null_patch else json.dumps(answer).encode()
    )
    assert call["status"] == "ok"
    # The existing integer gate independently rejects this object result.
    assert result["reason"] == "gate_result_invalid"
    shutil.copytree(case / "store", case / "snapshots")
    (case / "receipt.json").write_bytes(
        json_bytes(
            {
                "initial_head": head_of(view.entries[0]),
                "final_head": view.head,
                "reason": "gate_result_invalid",
            }
        )
    )
    report = verifier.verify(
        case,
        {
            "provider": "sol",
            "model": "offline-model",
            "input": "reviewed λ",
            "outputs": {"act": expected},
            "state": {"count": 0},
            "cursor": "act",
            "trace": [],
            "reason": "gate_result_invalid",
            "call_status": "ok",
        },
    )
    assert report["status"] == "passed", [
        row for row in report["checks"] if row["status"] == "mismatch"
    ]
    assert {"field": "2.answer_source", "status": "passed"} in report["checks"]


# AGENT SHALL VALIDATE RECORD test_sol_recorded_service_error_is_decoded_and_stops.
def test_sol_recorded_service_error_is_decoded_and_stops(tmp_path):
    events = (FIXTURES / "live-schema-error.jsonl").read_bytes()
    decoder = EventDecoder()
    decoder.decode(events)
    message = (
        "Invalid schema for response_format 'codex_output_schema': 'schema.required' "
        "is required to include every key in properties. Missing 'state_patch'."
    )
    assert decoder.status == "turn.failed" and decoder.completed
    assert decoder.error_code == "invalid_json_schema"
    assert decoder.error_message == message
    assert decoder.answer is None and decoder.model is None and decoder.usage is None
    config = configured_fake(tmp_path / "fake", scenario={"exit_code": 1})
    (tmp_path / "fake/events.jsonl").write_bytes(events)
    result, _, call, execution, provider, capture, _ = recorded_call(
        tmp_path / "case", config
    )
    assert result["reason"] == execution["reason_code"] == "model_call_failed"
    assert call["status"] == "failed" and call["provider_status"] == "turn.failed"
    assert capture["decode_error"] is None
    assert capture["provider_error_code"] == "invalid_json_schema"
    assert capture["provider_error_message"] == message
    assert base64.b64decode(capture["events_base64"]) == events
    assert provider["events_complete"] and provider["exit_code"] == 1


# AGENT developer SHALL IMPLEMENT FUNCTION configured_fake.
def configured_fake(
    root, *, events="reported", scenario=None, timeout=5, login_name="private-login"
):
    root.mkdir()
    executable = root / "codex-fixture"
    executable.write_bytes(
        f"#!{sys.executable}\n".encode() + (FIXTURES / "fake_codex.py").read_bytes()
    )
    executable.chmod(0o700)
    (root / "scenario.json").write_text(json.dumps(scenario or {}))
    (root / "events.jsonl").write_bytes((FIXTURES / f"{events}.jsonl").read_bytes())
    login = root / login_name
    login.mkdir()
    (login / "auth.json").write_text("fixture login; never read by the provider")
    config = validate_config(
        {
            "gateway_protocol_version": 1,
            "runtime_dir": str(root / "runtime"),
            "control_socket": str(root / "runtime/c"),
            "call_timeout_seconds": timeout,
            "models": {
                "offline-model": {
                    "provider_id": "sol",
                    "settings": {
                        "executable": str(executable),
                        "executable_sha256": bytes_sha256(executable.read_bytes()),
                        "expected_version": "codex-cli 0.163.0",
                        "login_home": str(login),
                    },
                }
            },
        }
    )
    return config


# AGENT developer SHALL IMPLEMENT FUNCTION launches.
def launches(config):
    path = (
        Path(config.models["offline-model"].settings["executable"]).parent
        / "launches.jsonl"
    )
    return (
        []
        if not path.exists()
        else [json.loads(line) for line in path.read_text().splitlines()]
    )


# AGENT developer SHALL IMPLEMENT FUNCTION recorded_call.
def recorded_call(root, config, *, cancel=False, contract=None, server=None):
    server = GatewayServer(config) if server is None else server
    entry, install, document = action_fixture(root / "install", "model")
    if contract is not None:
        endpoint = install / "endpoint.json"
        endpoint.write_bytes(
            json_bytes(
                {
                    "action_id": "act",
                    "action_kind": "model",
                    "response_contract": contract,
                }
            )
        )
        next(n for n in document["nodes"] if n["id"] == "endpoint")["properties"][
            "digest"
        ] = bytes_sha256(endpoint.read_bytes())
    write_action(entry, document)
    run = root / "run"
    start = rail.start(
        entry,
        install,
        "reviewed λ",
        run,
        snapshot_store=root / "store",
        actions_v2=True,
    )
    completions = []

    def call(writer, node, intent, task, token, adapter=None):
        intent_entry = next(e for e in writer.view.entries if e["digest"] == intent)
        checks = {
            field: intent_entry["extensions"][NAMESPACE][field]
            for field in (
                "input_ref",
                "pre_state_ref",
                "post_state_ref",
                "output_ref",
            )
        }
        binding = {
            "run_id": writer.view.entries[0]["run_id"],
            "action_id": node.id,
            "attempt": writer.view.position["invocations"][node.id],
            "intent_digest": intent,
            "invocation_token": token,
        }

        async def invoke():
            lease = AttemptLease(server, binding)
            lease.requested_model = "offline-model"
            registration = lease.registered()
            lease.provider_task = asyncio.create_task(
                lease.invoke(
                    {
                        "requested_model": "offline-model",
                        "task": task,
                    }
                )
            )
            if cancel:
                ready = (
                    Path(config.models["offline-model"].settings["executable"]).parent
                    / "ready"
                )
                async with asyncio.timeout(3):
                    while not ready.exists():
                        await asyncio.sleep(0.005)
                await lease.finish("cancelled")
            else:
                await lease.provider_task
                await lease.finish(
                    "timed_out" if lease.capture.status == "timed_out" else "completed"
                )
            completion = lease.completion()
            validate_message(completion, limits=config.limits)
            return registration, completion

        registration, completion = asyncio.run(invoke())
        completions.append(completion)
        return retain_gateway_call(
            writer,
            binding,
            "offline-model",
            task,
            checks=checks,
            registration=registration,
            completion=completion,
        )

    with patch("executable_trug.model.call_model", call):
        try:
            result = rail.continue_run(run, start["head"])
        except RecordError as exc:
            result = {"reason": exc.reason}
    view = read_record(run)
    entry = next(
        e for e in reversed(view.entries) if e["kind"] in {"observation", "halt"}
    )
    evidence = retained(view, entry["extensions"][NAMESPACE]["model_calls_ref"])
    call = evidence["calls"][0]
    execution = retained(view, call["execution_ref"])
    provider_execution = json.loads(retained(view, execution["provider_execution_ref"]))
    capture = None
    if call["provider_capture_ref"] is not None:
        capture_ref = retained(view, call["provider_capture_ref"])["capture_ref"]
        if capture_ref is not None:
            capture = json.loads(retained(view, capture_ref))
    return result, view, call, execution, provider_execution, capture, completions[0]


# AGENT SHALL VALIDATE RECORD test_sol_argv_stdin_schema_and_empty_readonly_working_folder.
def test_sol_argv_stdin_schema_and_empty_readonly_working_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("SOL_TEST_UNRELATED", "omitted")
    config = configured_fake(tmp_path / "fake")
    server = GatewayServer(config)
    folders = []
    for index in range(2):
        result, view, call, _, execution, _, completion = recorded_call(
            tmp_path / str(index),
            config,
            contract={"result": {"type": "integer"}},
            server=server,
        )
        assert result["status"] == "terminal" and completion["status"] == "ok"
        rows = launches(config)
        assert len(rows) == (index + 1) * 2
        assert rows[-2] == {"version_check": True}
        launch = rows[-1]
        working, schema_path = Path(launch["cwd"]), Path(launch["schema_path"])
        assert launch["argv"] == [
            "exec",
            "--model",
            "offline-model",
            "--sandbox",
            "read-only",
            "--cd",
            str(working),
            "--skip-git-repo-check",
            "--ephemeral",
            "--ignore-user-config",
            "--ignore-rules",
            "--output-schema",
            str(schema_path),
            "--color",
            "never",
            "--json",
            "-",
        ]
        help_text = (FIXTURES / "codex-exec-help.txt").read_text()
        for flag in launch["argv"]:
            if flag.startswith("--"):
                assert flag in help_text
        assert "instructions are read from stdin" in help_text
        assert launch["initial_files"] == [] and schema_path.parent != working
        assert not working.exists() and not schema_path.exists()
        assert (
            execution["temporary_removed"]
            and execution["working_folder_initially_empty"]
        )
        folders.append(working)
        environment = launch["environment"]
        assert set(environment) <= {
            "PATH",
            "HOME",
            "CODEX_HOME",
            "TMPDIR",
            "LANG",
            "LC_ALL",
            "LC_CTYPE",
        }
        assert environment["PATH"] == "/usr/local/bin:/usr/bin:/bin"
        assert (
            environment["CODEX_HOME"]
            == config.models["offline-model"].settings["login_home"]
        )
        assert Path(environment["HOME"]) != working
        request = json.loads(retained(view, call["provider_request_ref"]))
        assert request == {"prompt": launch["stdin"], "output_schema": launch["schema"]}
        assert json.loads(request["prompt"]) == {
            "instruction": "Return only the task JSON object: required result and optional state_patch.",
            "task": retained(view, call["request_ref"]),
        }
        assert json.loads(request["output_schema"]) == {
            "type": "object",
            "required": ["result", "state_patch"],
            "additionalProperties": False,
            "properties": {
                "result": {"type": "integer"},
                "state_patch": {"type": ["object", "null"]},
            },
        }
        assert retained(view, call["final_response_ref"])["result"] == 7
    assert folders[0] != folders[1]


@pytest.mark.parametrize(
    "case",
    [
        "reported",
        "absent",
        "partial_usage",
        "mismatch",
        "failed",
        "unavailable",
        "nonzero",
        "missing_final",
        "incomplete",
        "unsupported",
        "malformed",
        "malformed_command",
        "malformed_command_text",
        "malformed_command_output",
        "malformed_command_status",
        "malformed_command_exit",
        "unsupported_item",
        "unsupported_item_type",
        "bad_task",
        "empty_answer",
        "flood",
        "redaction",
        "redaction_escaped",
        "login_missing",
        "spawn_failed",
    ],
)
# AGENT SHALL VALIDATE RECORD test_sol_events_return_answer_reported_metadata_and_status.
def test_sol_events_return_answer_reported_metadata_and_status(tmp_path, case):
    config = configured_fake(
        tmp_path / "fake",
        events="absent" if case == "absent" else "reported",
        login_name='private-"login-λ'
        if case == "redaction_escaped"
        else "private-login",
    )
    folder = Path(config.models["offline-model"].settings["executable"]).parent
    events = (folder / "events.jsonl").read_text()
    expected_reason = None
    expected_status = "ok"
    if case == "partial_usage":
        events = events.replace(
            '"input_tokens":3,"output_tokens":1,"cached_input_tokens":2',
            '"output_tokens":1,"total_tokens":9',
        )
    elif case == "mismatch":
        events = events.replace('"model":"offline-model"', '"model":"reported-other"')
        expected_reason, expected_status = "model_identity_mismatch", "failed"
    elif case in {"failed", "unavailable"}:
        code = "model_unavailable" if case == "unavailable" else "service_error"
        events = (
            '{"type":"turn.failed","error":{"message":"synthetic failure","code":"'
            + code
            + '"}}\n'
        )
        expected_reason = (
            "model_unavailable" if case == "unavailable" else "model_call_failed"
        )
        expected_status = "unavailable" if case == "unavailable" else "failed"
    elif case in {"nonzero", "flood"}:
        (folder / "scenario.json").write_text(
            json.dumps({"exit_code": 7} if case == "nonzero" else {"mode": "flood"})
        )
        expected_reason, expected_status = "model_call_failed", "failed"
    elif case == "missing_final":
        events = (
            "\n".join(
                line for line in events.splitlines() if '"id":"answer"' not in line
            )
            + "\n"
        )
        expected_reason, expected_status = "step_response_incomplete", "failed"
    elif case in {"incomplete", "unsupported", "malformed"}:
        events = events.rsplit("\n", 2)[0] + "\n"
        events += {
            "incomplete": '{"type":',
            "unsupported": '{"type":"future.event"}\n',
            "malformed": "[]\n",
        }[case]
        expected_reason, expected_status = "model_call_failed", "failed"
    elif case.startswith(("malformed_command", "unsupported_item")):
        rows = [json.loads(line) for line in events.splitlines()]
        item = rows[3]["item"]
        item.update(
            {
                "malformed_command": {"exit_code": "not-an-integer", "status": False},
                "malformed_command_text": {"command": []},
                "malformed_command_output": {"aggregated_output": False},
                "malformed_command_status": {"status": False},
                "malformed_command_exit": {"exit_code": True},
                "unsupported_item": {"type": "file_change"},
                "unsupported_item_type": {"type": []},
            }[case]
        )
        events = "".join(json.dumps(row) + "\n" for row in rows)
        expected_reason, expected_status = "model_call_failed", "failed"
    elif case in {"bad_task", "empty_answer"}:
        events = events.replace(
            '{\\"result\\":7}', "not-json" if case == "bad_task" else ""
        )
        expected_reason, expected_status = "step_response_invalid", "failed"
    elif case in {"redaction", "redaction_escaped"}:
        (folder / "scenario.json").write_text(
            json.dumps(
                {
                    "stderr": json.dumps(
                        config.models["offline-model"].settings["login_home"],
                        ensure_ascii=True,
                    )
                    if case == "redaction_escaped"
                    else config.models["offline-model"].settings["login_home"]
                }
            )
        )
        expected_reason, expected_status = "model_call_failed", "failed"
    elif case == "login_missing":
        (folder / "private-login/auth.json").unlink()
        expected_reason, expected_status = "gateway_key_missing", "failed"
    elif case == "spawn_failed":
        (folder / "codex-fixture").chmod(0o600)
        expected_reason, expected_status = "model_call_failed", "failed"
    (folder / "events.jsonl").write_text(events)
    result, view, call, execution, provider, capture, completion = recorded_call(
        tmp_path / "case", config
    )
    assert completion["status"] == call["status"] == expected_status
    assert execution["reason_code"] == expected_reason
    assert (
        result["reason"] == expected_reason
        if expected_reason
        else result["status"] == "terminal"
    )
    assert call["reported_model"] == (
        None
        if case
        in {"absent", "failed", "unavailable", "flood", "login_missing", "spawn_failed"}
        else "reported-other"
        if case == "mismatch"
        else "offline-model"
    )
    assert execution["reported_model_absent"] is (call["reported_model"] is None)
    if case == "reported":
        assert call["token_usage"] == {"input": 3, "output": 1}
        assert call["provider_status"] == "turn.completed"
        assert retained(view, call["raw_response_ref"]) == b'{"result":7}'
        assert base64.b64decode(capture["events_base64"]) == events.encode()
        assert base64.b64decode(capture["stderr_base64"]) == b"fixture stderr\n"
        assert (
            provider["exit_code"] == 0
            and provider["codex_version"]
            == (FIXTURES / "codex-version.txt").read_text().strip()
        )
    if case == "absent":
        assert call["token_usage"] is None
    if case == "partial_usage":
        assert call["token_usage"] == {"output": 1, "total": 9}
    if case == "malformed" or case.startswith(
        ("malformed_command", "unsupported_item")
    ):
        assert capture["decode_error"] == "invalid_or_unsupported_events"
        assert base64.b64decode(capture["events_base64"]) == events.encode()
        assert base64.b64decode(capture["stderr_base64"]) == b"fixture stderr\n"
        assert provider["exit_code"] == 0 and provider["pipes_drained"]
        assert not provider["events_complete"] and not completion["capture_complete"]
        assert call["final_response_ref"] is None
    if case == "empty_answer":
        assert retained(view, call["raw_response_ref"]) == b""
    if case == "nonzero":
        assert (
            provider["exit_code"] == 7 and call["provider_status"] == "turn.completed"
        )
    if case == "flood":
        assert provider["stderr_bytes_seen"] == provider["stdout_bytes_seen"] == 131072
        assert provider["stderr_bytes_kept"] == 4096 and execution["truncated"]
    if case in {"redaction", "redaction_escaped"}:
        assert capture["redacted"] and b"<login-home-omitted>" in base64.b64decode(
            capture["stderr_base64"]
        )
    if case in {"login_missing", "spawn_failed"}:
        assert not execution["invocation_may_have_begun"] and not provider["spawned"]
    if case == "login_missing":
        assert not launches(config)
    # Gateway-side configuration locations are omitted from retained captures.
    login = config.models["offline-model"].settings["login_home"].encode()
    assert all(
        login not in base64.b64decode(raw)
        for raw in completion["captures"].values()
        if raw is not None
    )


@pytest.mark.parametrize("mode", ["timeout", "stubborn", "cancel", "signal"])
# AGENT SHALL VALIDATE RECORD test_sol_timeout_signal_and_partial_output_are_recorded.
def test_sol_timeout_signal_and_partial_output_are_recorded(tmp_path, mode):
    config = configured_fake(
        tmp_path / "fake",
        scenario={"mode": mode},
        timeout=0.5 if mode in {"timeout", "stubborn"} else 5,
    )
    result, view, call, execution, provider, capture, completion = recorded_call(
        tmp_path / "case", config, cancel=mode == "cancel"
    )
    assert result["reason"] == "model_call_failed"
    assert (
        call["status"]
        == {
            "timeout": "timed_out",
            "stubborn": "timed_out",
            "cancel": "cancelled",
            "signal": "interrupted",
        }[mode]
    )
    assert (
        completion["capture_complete"] is False
        and execution["invocation_may_have_begun"]
    )
    assert provider["pipes_drained"] and provider["temporary_removed"]
    if mode != "signal":
        assert retained(view, call["raw_response_ref"]) == b'{"result":'
        assert base64.b64decode(capture["events_base64"]).endswith(
            b'{"type":"item.updated"'
        )
        assert base64.b64decode(capture["stderr_base64"]) == b"partial stderr\n"
        assert provider["signals_sent"] == (
            [signal.SIGTERM, signal.SIGKILL] if mode == "stubborn" else [signal.SIGTERM]
        )
    else:
        assert provider["signals_sent"] == []
        assert base64.b64decode(capture["stderr_base64"]) == b"signal stderr\n"
    assert provider["exit_code"] == (
        -signal.SIGKILL if mode == "stubborn" else -signal.SIGTERM
    )
    assert provider["signal"] == -provider["exit_code"]
    assert provider["cancelled"] is (mode == "cancel")
    assert len([row for row in launches(config) if "argv" in row]) == 1
    pid = launches(config)[-1]["pid"]
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


# AGENT SHALL VALIDATE RECORD test_sol_rechecks_executable_identity_before_each_launch.
def test_sol_rechecks_executable_identity_before_each_launch(tmp_path):
    config = configured_fake(tmp_path / "fake")
    server = GatewayServer(config)
    assert (
        recorded_call(tmp_path / "first", config, server=server)[0]["status"]
        == "terminal"
    )
    executable = Path(config.models["offline-model"].settings["executable"])
    executable.write_bytes(executable.read_bytes() + b"\n# updated executable\n")
    result, _, call, execution, provider, _, _ = recorded_call(
        tmp_path / "second", config, server=server
    )
    assert result["reason"] == "model_call_failed" and call["reported_model"] is None
    assert provider["diagnostic_code"] == "executable_identity_mismatch"
    assert provider["executable_sha256"] == bytes_sha256(executable.read_bytes())
    assert not execution["invocation_may_have_begun"] and len(launches(config)) == 2
    for mode in ("version", "change_after_version"):
        other = configured_fake(tmp_path / mode)
        other_server = GatewayServer(other)
        if mode == "version":
            assert (
                recorded_call(tmp_path / "version-first", other, server=other_server)[
                    0
                ]["status"]
                == "terminal"
            )
        (tmp_path / mode / "scenario.json").write_text(
            json.dumps(
                {
                    mode: "codex-cli changed" if mode == "version" else True,
                }
            )
        )
        result, _, _, execution, provider, _, _ = recorded_call(
            tmp_path / (mode + "-run"), other, server=other_server
        )
        assert result["reason"] == "model_call_failed"
        assert provider["diagnostic_code"] == (
            "executable_version_mismatch"
            if mode == "version"
            else "executable_identity_mismatch"
        )
        assert not execution["invocation_may_have_begun"]
        assert launches(other)[-1] == {"version_check": True}
        assert len(launches(other)) == (3 if mode == "version" else 1)


# AGENT SHALL VALIDATE RECORD test_sol_call_records_external_observation_scope.
def test_sol_call_records_external_observation_scope(tmp_path):
    config = configured_fake(tmp_path / "fake")
    _, view, call, execution, provider, capture, completion = recorded_call(
        tmp_path / "case", config
    )
    for observed in (
        execution,
        provider,
        json.loads(base64.b64decode(completion["captures"]["execution"])),
    ):
        assert observed["observation_scope"] == "external-codex-exec"
        assert observed["internal_model_calls"] == "unobserved"
    assert provider["usage_scope"] == "harness-reported"
    assert provider["decoder_version"] == capture["decoder_version"] == "codex-jsonl-v1"
    assert b'"type":"command_execution"' in base64.b64decode(capture["events_base64"])
    assert call["fallback_cause"] is None
    assert retained(view, call["final_response_ref"])["result"] == 7
