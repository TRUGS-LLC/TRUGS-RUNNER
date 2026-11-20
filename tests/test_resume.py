# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""A stalled run resumes from its committed cursor through the CLI (SPEC clause 7)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from executable_trug import runner
from executable_trug.record import read_record

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "letter-classification"
GRAPH = EXAMPLE / "letter-classification.trug.json"
WORKER = EXAMPLE / "workers" / "deterministic_worker.py"
WORD = "Strawberry"


def _environment():
    return {
        **os.environ,
        "PYTHONPATH": str(ROOT / "src"),
        "EXECUTABLE_TRUG_AGENT": f"{sys.executable} {WORKER}",
    }


# AGENT SHALL VALIDATE RECORD test_letter_observed_resume_does_not_repeat_receipt_effect.
def test_letter_observed_resume_does_not_repeat_receipt_effect(tmp_path, monkeypatch):
    from letter_v2 import advance, drive, start

    run, view, adapter, _root = start(tmp_path)
    view = advance(run, view, adapter)

    def crash(*args):
        raise RuntimeError("after letter observation")

    with monkeypatch.context() as patch:
        patch.setattr(runner, "_route_observation", crash)
        with pytest.raises(RuntimeError, match="after letter observation"):
            advance(run, view, adapter)
    before = read_record(run)
    assert (
        before.position["cursor"] == "dispatch_worker"
        and before.position["pending_observation"]
    )
    receipt = run / "content/evidence/receipt-000000.json"
    raw = receipt.read_bytes()

    def forbidden(*args, **kw):
        pytest.fail("repeated accepted dispatch")

    with monkeypatch.context() as patch:
        patch.setattr(runner, "_invoke_action", forbidden)
        replayed = runner.continue_run(run, before.head, adapter_values=adapter)
    assert replayed["position"]["cursor"] == "check_execution"
    assert replayed["work_used"] == sum(
        e["kind"] == "step_intent" for e in before.entries
    )
    assert read_record(run).entries[:-1] == before.entries
    assert (
        read_record(run).entries[-1]["data"]["observation_digest"]
        == before.entries[-1]["digest"]
    )
    ended = drive(run, replayed, adapter)
    assert ended["position"]["cursor"] == "passed"
    assert receipt.read_bytes() == raw
    assert not list((run / "content/evidence").glob("preempted-*.json"))


# AGENT SHALL VALIDATE RECORD safe_observation_resume.
def test_v2_safe_action_observation_resume_keeps_effect_and_work(tmp_path, monkeypatch):
    """An accepted safe action is routed without repeating its effect or work."""
    from test_continue_v2 import continue_fixture, effect_path
    from test_gate_replay import leave_observed

    from executable_trug import rail

    def safe(document):
        next(n for n in document["nodes"] if n["id"] == "act")["properties"][
            "safe_to_repeat"
        ] = True

    run, head, _ = continue_fixture(tmp_path, edit=safe)
    head = leave_observed(run, head, monkeypatch)
    before = read_record(run, head)
    assert effect_path(run).read_text() == "effect\n"
    result = rail.continue_run(run, head)
    after = read_record(run, result["head"])
    assert result["head"] == after.head and result["status"] == "terminal"
    assert result["work_used"] == 1 and result["position"]["steps"] == 1
    assert effect_path(run).read_text() == "effect\n"
    assert after.entries[:-1] == before.entries
    assert after.state == before.state


# AGENT SHALL VALIDATE RECORD interrupted_driver SUBJECT_TO DATA verified_head.
@pytest.mark.parametrize("pending", ["observation", "intent"])
def test_interrupted_letter_driver_recovers_verified_head(tmp_path, pending):
    import json
    import signal
    import time

    run = tmp_path / "interrupted"
    head_file = tmp_path / "head.json"
    ready = tmp_path / "ready"
    driver = EXAMPLE / "driver.py"
    # Stop the real driver deterministically after the receipt effect, either
    # before observation publication or before routing the accepted observation.
    harness = """
import pathlib, runpy, sys, time
from executable_trug import runner
from executable_trug.record import OperationWriter
ready, pending, driver = sys.argv[1:4]
sys.argv = [driver, *sys.argv[4:]]
def pause():
    pathlib.Path(ready).write_text('ready')
    time.sleep(60)
if pending == 'observation':
    original = runner._route_observation
    def route(writer, *args, **kwargs):
        if (writer.run / 'content/evidence/receipt-000000.json').exists():
            pause()
        return original(writer, *args, **kwargs)
    runner._route_observation = route
else:
    original = OperationWriter.append
    def append(writer, kind, *args, **kwargs):
        if kind == 'observation' and (writer.run / 'content/evidence/receipt-000000.json').exists():
            pause()
        return original(writer, kind, *args, **kwargs)
    OperationWriter.append = append
runpy.run_path(driver, run_name='__main__')
"""
    command = [
        sys.executable,
        str(driver),
        "--run-dir",
        str(run),
        "--worker-command",
        f"{sys.executable} {WORKER}",
        "--head-file",
        str(head_file),
    ]
    process = subprocess.Popen(
        [
            sys.executable,
            "-c",
            harness,
            str(ready),
            pending,
            str(driver),
            *command[2:],
            "--snapshot-store",
            str(tmp_path / "store"),
        ],
        env=_environment(),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        deadline = time.monotonic() + 30
        while (
            not ready.exists()
            and process.poll() is None
            and time.monotonic() < deadline
        ):
            time.sleep(0.01)
        assert ready.exists(), "driver did not reach receipt interruption boundary"
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL)
        stdout, stderr = process.communicate(timeout=10)
    assert process.returncode == -signal.SIGKILL, (stdout, stderr)
    assert not head_file.exists()
    before = read_record(run)
    receipt = run / "content/evidence/receipt-000000.json"
    raw = receipt.read_bytes()
    assert bool(before.position["pending_observation"]) == (pending == "observation")

    def call(*options):
        return subprocess.run(
            command + list(options),
            env=_environment(),
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )

    missing = call("--expected-head", str(head_file))
    assert missing.returncode == 2
    assert json.loads(missing.stdout)["error"] == "authoring_json_invalid"
    refused = call("--recover-head")
    assert refused.returncode == 2 and not head_file.exists()
    recovered = call("--recover-head", "--processes-stopped")
    assert recovered.returncode == 0, (recovered.stdout, recovered.stderr)
    assert json.loads(head_file.read_text()) == before.head
    assert read_record(run).entries == before.entries

    # Recovery is explicit; continue never refreshes a stale external head.
    head_file.write_text(
        json.dumps(
            {
                **before.head,
                "sequence": 0,
                "entry_digest": before.entries[0]["digest"],
            }
        )
    )
    stale = call("--expected-head", str(head_file), "--processes-stopped")
    assert stale.returncode == 2 and json.loads(stale.stdout)["error"] == "stale_head"
    assert read_record(run).entries == before.entries
    assert call("--recover-head", "--processes-stopped").returncode == 0
    if pending == "intent":
        unknown = call("--expected-head", str(head_file))
        assert unknown.returncode == 2
        assert json.loads(unknown.stdout)["error"] == "process_quiescence_unknown"
        assert read_record(run).entries == before.entries
    continued = call("--expected-head", str(head_file), "--processes-stopped")
    if pending == "observation":
        assert continued.returncode == 0, (continued.stdout, continued.stderr)
        ended = read_record(run, json.loads(head_file.read_text()))
        assert ended.position["cursor"] == "passed"
        assert ended.entries[: len(before.entries)] == before.entries
        assert len(list((run / "content/evidence").glob("receipt-*.json"))) == len(WORD)
    else:
        assert continued.returncode == 2
        assert json.loads(continued.stdout)["error"] == "invocation_unresolved"
        stopped = read_record(run)
        assert stopped.entries[:-1] == before.entries
        assert stopped.position["pending_intent"] == before.position["pending_intent"]
        assert stopped.state == before.state
        assert call("--recover-head", "--processes-stopped").returncode == 0
        halted = call("--expected-head", str(head_file), "--processes-stopped")
        assert halted.returncode == 21
        assert (
            read_record(run, json.loads(head_file.read_text())).entries
            == stopped.entries
        )
        assert len(list((run / "content/evidence").glob("receipt-*.json"))) == 1
    assert receipt.read_bytes() == raw
    assert not list((run / "content/evidence").glob("preempted-*.json"))

    # Do not replace a usable external head with one from a corrupt record.
    retained_head_bytes = head_file.read_bytes()
    entry = run / "record/entries/00000000000000000000.json"
    document = json.loads(entry.read_text())
    document["digest"] = "tci1-sha256-" + "0" * 64
    from executable_trug.record_schema import canonical_bytes

    entry.write_bytes(canonical_bytes(document))
    corrupt = call("--recover-head", "--processes-stopped")
    assert corrupt.returncode == 2
    assert json.loads(corrupt.stdout)["error"] == "record_corrupt"
    assert (
        json.loads(corrupt.stdout)["evidence"]["corruption_reason"]
        == "entry_digest_mismatch"
    )
    assert head_file.read_bytes() == retained_head_bytes
