# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Root authorization, detached-pipe timeout and receipt index regressions."""

import json
import subprocess
import sys
from pathlib import Path

import pytest
from test_continue_v2 import continue_fixture, effect_path

from executable_trug import captured, program, rail, runner
from executable_trug.record import read_record
from executable_trug.record_schema import RecordError


# AGENT developer SHALL VALIDATE RECORD root_actor_authorization.
@pytest.mark.parametrize("loader", ["installed", "captured"])
@pytest.mark.parametrize("root_first", [True, False])
@pytest.mark.parametrize("allowed", [True, False])
def test_invocation_uses_root_actor(tmp_path, monkeypatch, loader, root_first, allowed):
    def edit(document):
        actor = next(n for n in document["nodes"] if n["id"] == "actor")
        document["nodes"].append(dict(actor, id="other"))
        document["nodes"][0]["contains"].append("other")
        root_modal = {
            "from_id": "actor",
            "to_id": "endpoint",
            "relation": "MAY" if allowed else "SHALL_NOT",
        }
        other_modal = {
            "from_id": "other",
            "to_id": "endpoint",
            "relation": "SHALL_NOT" if allowed else "MAY",
        }
        modals = [root_modal, other_modal] if root_first else [other_modal, root_modal]
        document["edges"] = [
            e for e in document["edges"] if e["relation"] != "MAY"
        ] + modals

    run, head, _ = continue_fixture(tmp_path, edit=edit)
    loaded = []

    def load(binding, *, actions_v2):
        if loader == "installed":
            root = Path(binding["snapshot_store"]) / binding["snapshot_id"] / "tree"
            selected = program.load_program(
                root / binding["rail_path"], root, actions_v2=actions_v2
            )
        else:
            selected = captured.load_captured_program(binding, actions_v2=actions_v2)
        loaded.append(selected)
        return selected

    monkeypatch.setattr(runner, "load_captured_program", load)
    if allowed:
        assert rail.continue_run(run, head)["status"] == "terminal"
        assert effect_path(run).read_text() == "effect\n"
        assert read_record(run).state == {"count": 1}
    else:
        with pytest.raises(RecordError, match="permission_refused"):
            rail.continue_run(run, head)
        assert not effect_path(run).exists()
        view = read_record(run)
        assert view.state == {"count": 0}
        assert [e["kind"] for e in view.entries] == ["start", "refusal"]
    assert len(loaded) == 1
    assert loaded[0].actor == "actor"
    assert loaded[0].may_invoke("actor", "endpoint") is allowed
    assert loaded[0].may_invoke("other", "endpoint") is not allowed


# AGENT developer SHALL VALIDATE RECORD detached_pipe_timeout.
@pytest.mark.parametrize("detach", ["session", "group"])
def test_detached_descendant_pipe_capture_is_bounded(tmp_path, detach):
    # A separate subreaper owns the escaped process even if the collector fails.
    # Its alarm interrupts the old unbounded join; finally kills and reaps the
    # descendant, so failure also leaves no process for the host to clean up.
    pidfile = tmp_path / "descendant.pid"
    action = tmp_path / "action.py"
    action.write_text(
        "import os, pathlib, time\n"
        "pid = os.fork()\n"
        "if pid == 0:\n"
        + ("    os.setsid()\n" if detach == "session" else "    os.setpgid(0, 0)\n")
        + f"    pathlib.Path({str(pidfile)!r}).write_text(str(os.getpid()))\n"
        "    os.write(1, b'partial stdout')\n"
        "    os.write(2, b'partial stderr')\n"
        "    time.sleep(30)\n"
        "else:\n"
        "    os.waitpid(pid, 0)\n"
    )
    supervisor = tmp_path / "supervisor.py"
    supervisor.write_text(
        "import ctypes, json, os, pathlib, signal, sys, time\n"
        "from executable_trug.process import collect_process\n"
        "assert ctypes.CDLL(None, use_errno=True).prctl(36, 1, 0, 0, 0) == 0\n"
        "def expired(*args):\n"
        "    raise TimeoutError('collector exceeded watchdog')\n"
        "signal.signal(signal.SIGALRM, expired)\n"
        "signal.alarm(4)\n"
        "started = time.monotonic()\n"
        "try:\n"
        f"    result = collect_process([sys.executable, {str(action)!r}], b'', "
        "intent_digest='detached', timeout_seconds=0.5)\n"
        "    elapsed = time.monotonic() - started\n"
        "finally:\n"
        "    signal.alarm(0)\n"
        f"    path = pathlib.Path({str(pidfile)!r})\n"
        "    if path.exists():\n"
        "        pid = int(path.read_text())\n"
        "        os.kill(pid, signal.SIGKILL)\n"
        "        assert os.waitpid(pid, 0)[0] == pid\n"
        "        try:\n"
        "            os.kill(pid, 0)\n"
        "        except ProcessLookupError:\n"
        "            pass\n"
        "        else:\n"
        "            raise AssertionError('descendant survived cleanup')\n"
        "print(json.dumps({'elapsed': elapsed, 'stdout': result.stdout.decode(), "
        "'diagnostics': result.diagnostics}))\n"
    )
    completed = subprocess.run(
        [sys.executable, str(supervisor)],
        capture_output=True,
        text=True,
        timeout=8,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    result = json.loads(completed.stdout)
    assert result["elapsed"] < 2.5
    assert result["stdout"] == "partial stdout"
    diagnostic = result["diagnostics"]
    assert diagnostic["timed_out"] is True
    assert diagnostic["failure_code"] == "timeout"
    assert diagnostic["capture_complete"] is False
    assert diagnostic["stderr_base64"] == "cGFydGlhbCBzdGRlcnI="


# AGENT developer SHALL VALIDATE RECORD receipt_index.
@pytest.mark.parametrize("index", [None, -1, False, True, 2])
def test_letter_oracle_rejects_invalid_receipt_indices(tmp_path, index):
    example = Path(__file__).resolve().parents[1] / "examples/letter-classification"
    receipts = [0, 1]
    if type(index) is bool:
        receipts[int(index)] = index  # No duplicate can mask Boolean acceptance.
    elif index is not None:
        receipts.append(index)
    for number, value in enumerate(receipts):
        (tmp_path / f"receipt-{number}.json").write_text(
            json.dumps(
                {
                    "index": value,
                    "run_id": "run",
                    "graph_sha256": "graph",
                    "program": "record_r",
                }
            )
        )
    wire = {
        "invocation_token": "oracle-test",
        "input": {"word": "rr", "index": 2},
        "evidence_workspace_ref": {
            "run_id": "run",
            "graph_sha256": "graph",
            "evidence_dir": str(tmp_path),
            "tickets_dir": str(tmp_path),
        },
    }
    completed = subprocess.run(
        [sys.executable, str(example / "audit/oracle.py")],
        input=json.dumps(wire),
        env={"PYTHONPATH": str(example), "PYTHONDONTWRITEBYTECODE": "1"},
        capture_output=True,
        text=True,
        timeout=5,
        check=True,
    )
    report = json.loads(completed.stdout)["response"]["result"]
    assert report["status"] == ("audit_passed" if index is None else "audit_failed")
    assert bool(report["evidence"]["integrity"]) is (index is not None)
    assert report["evidence"]["correctness"] == []
