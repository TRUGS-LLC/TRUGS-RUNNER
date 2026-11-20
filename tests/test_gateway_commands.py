"""Literal operator examples and wrappers through public runner operations."""

import contextlib
import json
import os
import selectors
import shlex
import signal
import subprocess
import sys
from pathlib import Path

import pytest
from test_actions_v2 import action_fixture, action_properties, write_action
from test_gateway_lifecycle import (  # noqa: F401
    configuration,
    gateway,
    unix_socket_runtime,
)
from test_gateway_runner import model_run
from test_model_v2 import retained

from executable_trug import authoring, rail, runner, snapshot
from executable_trug import gateway as gateway_entry
from executable_trug.cli import main
from executable_trug.record import read_record
from executable_trug.record_schema import RecordError

REPO = Path(__file__).resolve().parents[1]


# AGENT developer SHALL IMPLEMENT FUNCTION documented.
def documented(marker):
    readme = (REPO / "README.md").read_text()
    return readme.split(f"<!-- {marker} -->\n```bash\n", 1)[1].split("\n```", 1)[0]


# AGENT developer SHALL IMPLEMENT FUNCTION run_documented.
def run_documented(command):
    args = shlex.split(os.path.expandvars(command))
    assert args[:3] == ["python3", "-m", "executable_trug"]
    output = args.index(">")
    with (
        Path(args[output + 1]).open("w") as destination,
        contextlib.redirect_stdout(destination),
    ):
        status = main(args[3:output])
    return status, json.loads(Path(args[output + 1]).read_text())


@pytest.mark.parametrize("transport", ["absent", "socket"])
# AGENT SHALL VALIDATE RECORD test_documented_gateway_commands_reach_same_runner_path.
def test_documented_gateway_commands_reach_same_runner_path(
    tmp_path, monkeypatch, request, transport
):
    if transport == "socket":
        request.getfixturevalue("unix_socket_runtime")
    monkeypatch.chdir(tmp_path)
    _run, start, row, graph, install = model_run(tmp_path)
    # Identical selected tasks across fresh runs and the three wrappers.
    rows = [dict(row, name=str(i)) for i in range(6)]
    context = (
        gateway(tmp_path, rows)
        if transport == "socket"
        else contextlib.nullcontext(None)
    )
    with context as daemon:
        locator = daemon.control if daemon else str(tmp_path / "absent.sock")
        for key, value in {
            "GRAPH": graph,
            "INPUT": tmp_path / "input.json",
            "SAMPLES": tmp_path / "samples.json",
            "SNAPSHOTS": tmp_path / "store",
            "GATEWAY_SOCKET": locator,
        }.items():
            monkeypatch.setenv(key, str(value))
        Path(os.environ["INPUT"]).write_text(json.dumps("reviewed λ"))
        Path("head.json").write_text(json.dumps(start["head"]))
        sample = {
            "input": "reviewed λ",
            "person_inputs": [],
            "expected_routes": ["done"] if daemon else [],
            "expected_cursor": "done" if daemon else "act",
            "expected_stop_reason": None if daemon else "gateway_unreachable",
        }
        Path(os.environ["SAMPLES"]).write_text(json.dumps([sample]))
        original = runner.continue_run
        continued = []

        def advance(run_dir, head, **kwargs):
            assert str(kwargs.get("gateway_socket")) == locator
            assert head == read_record(run_dir).head
            try:
                result = original(run_dir, head, **kwargs)
            except RecordError as exc:
                assert not daemon and exc.reason == "gateway_unreachable"
                record = read_record(run_dir, exc.evidence["head"])
                continued.append((record.head, record.position, None))
                raise
            record = read_record(run_dir, result["head"])
            assert result["position"] == record.position
            call = result["model_call_summary"]["calls"][0]
            assert retained(record, call["request_ref"]) == row["task"]
            assert result["status"] == "terminal"
            continued.append((record.head, record.position, call))
            return result

        monkeypatch.setattr(runner, "continue_run", advance)
        commands = documented("PR7 operator commands").splitlines()
        assert len(commands) == 3
        for verb, command in zip(("run", "test", "continue"), commands, strict=True):
            assert shlex.split(command)[3] == verb
            status, output = run_documented(command)
            assert status == (
                0 if daemon or verb == "test" else 21 if verb == "run" else 2
            )
            if verb == "test":
                assert output == {
                    "passed": True,
                    "samples": [
                        {
                            "passed": True,
                            "routes": sample["expected_routes"],
                            "cursor": sample["expected_cursor"],
                            "stop_reason": sample["expected_stop_reason"],
                        }
                    ],
                }
            else:
                driver = (
                    output if verb == "run" or daemon else output["evidence"]["driver"]
                )
                actual_run = tmp_path / ("gateway-run" if verb == "run" else "run")
                record = read_record(actual_run)
                assert driver["head"] == record.head
                assert driver["model_call_summary"]["calls"][0]["status"] == (
                    "ok" if daemon else "gateway_unreachable"
                )
        assert len(continued) == 3
        # Exercise the API wrappers, including a direct drive call.
        api_run = tmp_path / "api-run"
        result = authoring.run(
            graph,
            "reviewed λ",
            api_run,
            snapshot_store=tmp_path / "store",
            gateway_socket=locator,
        )
        assert result["status"] == ("terminal" if daemon else "halted")
        driven = tmp_path / "driven"
        initial = rail.start(
            graph, install, "reviewed λ", driven, snapshot_store=tmp_path / "store"
        )
        result = authoring.drive(driven, initial, gateway_socket=locator)
        assert result["head"] == read_record(driven).head
        assert authoring.test_samples(graph, [sample], gateway_socket=locator)["passed"]
        assert len(continued) == 6
        if daemon:
            for _ in range(6):
                assert daemon.event("called")["task"] == row["task"]
    # Person resume and the drive after it also carry the explicit locator.
    monkeypatch.setattr(runner, "continue_run", original)
    draft = authoring.create(tmp_path / "draft")
    person_calls = []

    def person_continue(*args, **kwargs):
        assert kwargs["gateway_socket"] == locator
        person_calls.append("person_input" in kwargs)
        return original(*args, **kwargs)

    monkeypatch.setattr(runner, "continue_run", person_continue)
    assert authoring.test_samples(
        draft["graph"], authoring.read_json(draft["samples"]), gateway_socket=locator
    )["passed"]
    assert True in person_calls
    assert all(head["run_id"] for head, _, _ in continued)


@pytest.mark.parametrize("mode", ["parser", "socket"])
# AGENT SHALL VALIDATE RECORD test_documented_gateway_daemon_start_and_stop.
def test_documented_gateway_daemon_start_and_stop(tmp_path, monkeypatch, request, mode):
    # Production registry is empty: starting/stopping this process makes no call.
    if mode == "socket":
        runtime = request.getfixturevalue("unix_socket_runtime") / "operator"
    else:
        runtime = tmp_path / "runtime"
    config = configuration(runtime, 1)
    config["models"] = {}
    path = tmp_path / "gateway.json"
    path.write_text(json.dumps(config))
    monkeypatch.setenv("GATEWAY_CONFIG", str(path))
    args = shlex.split(os.path.expandvars(documented("PR7 gateway daemon")))
    assert args[:3] == ["python3", "-m", "executable_trug.gateway"]
    if mode == "parser":
        observed = []

        async def serve(value, **kwargs):
            observed.append(value)

        monkeypatch.setattr(gateway_entry, "serve", serve)
        assert gateway_entry.main(args[3:]) == 0
        assert observed[0].control_socket == str(runtime / "c")
        assert dict(observed[0].models) == {}
        return
    assert not runtime.exists()
    process = subprocess.Popen(
        [sys.executable, *args[1:]],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=dict(os.environ, PYTHONPATH=str(REPO / "src")),
    )
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            assert selector.select(5), "gateway readiness deadline"
            assert json.loads(process.stdout.readline(4096))["event"] == "ready"
        assert (runtime / "c").is_socket()
        process.send_signal(signal.SIGINT)  # The documented Ctrl-C stop.
        stdout, stderr = process.communicate(timeout=5)
        assert process.returncode == 0 and stdout == stderr == b""
        assert not (runtime / "c").exists()
        assert not list(runtime.glob("a-*"))
        assert not runtime.exists()
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate(timeout=5)


# AGENT SHALL VALIDATE RECORD test_gateway_cutover_keeps_deferred_admission_and_actions_v2.
def test_gateway_cutover_keeps_deferred_admission_and_actions_v2(tmp_path):
    run, start, _, graph, install = model_run(tmp_path / "accepted")
    record = read_record(run, start["head"])
    binding = record.entries[0]["data"]["program"]
    assert (
        snapshot.readmit_snapshot(
            binding["snapshot_store"], binding["snapshot_id"], actions_v2=True
        )
        .programs["rail.json"]
        .step_protocol_version
        == 2
    )
    assert [e["kind"] for e in record.entries] == ["start"]
    for value in (False, None, 1):
        with pytest.raises(RecordError, match="invalid_actions_v2"):
            rail.start(
                graph, install, "x", tmp_path / f"invalid-{value}", actions_v2=value
            )
        with pytest.raises(snapshot.SnapshotError, match="actions_v2"):
            snapshot.readmit_snapshot(
                binding["snapshot_store"], binding["snapshot_id"], actions_v2=value
            )
    for feature in ("agent_program", "child", "fan_out", "container"):
        entry, root, doc = action_fixture(tmp_path / feature, "model")
        props = action_properties(doc)
        if feature == "container":
            props["command_surface"]["environment"] = "container"
        else:
            props["action_kind"] = feature
        write_action(entry, doc)
        with pytest.raises(RecordError) as failed:
            rail.start(
                entry,
                root,
                "x",
                root / "run",
                snapshot_store=root / "store",
                actions_v2=True,
            )
        assert failed.value.reason == "snapshot_start_refused"
        refused = read_record(root / "run")
        assert [e["kind"] for e in refused.entries] == ["failed_start"]
        assert failed.value.evidence["detail"]["check"] == "unsupported_feature"
