# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Real-process operation serialization and compare-and-append invariants."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from record_builder import RecordBuilder

from executable_trug.content import json_bytes
from executable_trug.json_codec import clone
from executable_trug.record import OperationWriter, read_runnable
from executable_trug.record_schema import RecordError


# AGENT developer SHALL IMPLEMENT FUNCTION seed_writer.
def seed_writer(run, template):
    builder = RecordBuilder(template)
    builder.start(value={"input": "original"}, state={"state": 0})
    with OperationWriter(run, None, create=True) as writer:
        for blob in (template / "content/objects").iterdir():
            writer.object(blob.read_bytes())
        result = writer.append("start", builder.entries[0]["data"])
        assert result["sequence_interval"] == [0, 0]
    return result["head"]


# AGENT developer SHALL IMPLEMENT FUNCTION append_intent.
def append_intent(writer):
    position = clone(writer.view.position)
    position["invocations"][position["cursor"]] = 1
    position["pending_intent"] = "self"
    request = writer.object(
        json_bytes({"request": 1}), "json-utf8-v1", "application/json"
    )
    from executable_trug.identity import bytes_sha256

    return writer.append(
        "step_intent",
        {
            "node": position["cursor"],
            "capability": "cap",
            "attempt": 1,
            "capability_bytes_sha256": bytes_sha256(b"cap"),
            "request_ref": request,
            "position": position,
        },
    )


# AGENT developer SHALL IMPLEMENT FUNCTION append_observation.
def append_observation(writer):
    position = clone(writer.view.position)
    intent = position["pending_intent"]
    position.update(pending_intent=None, pending_observation="self")
    response = writer.object(
        json_bytes({"outcome": "ok"}), "json-utf8-v1", "application/json"
    )
    return writer.append(
        "observation",
        {
            "intent_digest": intent,
            "node": position["cursor"],
            "capability": "cap",
            "outcome": "ok",
            "response_ref": response,
            "evidence_manifest_ref": None,
            "diagnostics_ref": None,
            "position": position,
        },
    )


# AGENT developer SHALL IMPLEMENT FUNCTION launch.
def launch(script, *args):
    environment = os.environ.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        (str(Path("src").absolute()), str(Path("tests").absolute()))
    )
    return subprocess.Popen(
        [sys.executable, "-u", "-c", script, *map(str, args)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=environment,
    )


WORKER = """
import sys
from pathlib import Path
from executable_trug.json_codec import loads
from executable_trug.record import OperationWriter
from executable_trug.record_schema import RecordError
from test_record_append import append_intent, append_observation
run, head, effect, wait = sys.argv[1:]
print("attempting", flush=True)
try:
    with OperationWriter(run, loads(head)) as writer:
        print("locked", flush=True)
        if wait == "yes":
            sys.stdin.readline()
        append_intent(writer)
        with open(effect, "ab") as stream:
            stream.write(b"effect\\n")
        append_observation(writer)
        assert writer.result["sequence_interval"] == [1, 2]
    print("committed", flush=True)
except RecordError as error:
    print(error.reason, flush=True)
"""


# AGENT SHALL VALIDATE RECORD operation SUBJECT_TO INTERFACE concurrent_writers.
def test_two_writers_one_head_one_effect(tmp_path):
    import select

    from executable_trug.json_codec import dumps

    run, effect = tmp_path / "run", tmp_path / "effect"
    head = seed_writer(run, tmp_path / "template")
    first = launch(WORKER, run, dumps(head), effect, "yes")
    second = None
    try:
        assert first.stdout.readline().strip() == "attempting"
        assert first.stdout.readline().strip() == "locked"
        second = launch(WORKER, run, dumps(head), effect, "no")
        assert second.stdout.readline().strip() == "attempting"
        assert not select.select([second.stdout], [], [], 0.2)[0]
        first.stdin.write("go\n")
        first.stdin.flush()
        out, err = first.communicate(timeout=10)
        assert first.returncode == 0, err
        assert out.strip() == "committed"
        out, err = second.communicate(timeout=10)
        assert second.returncode == 0, err
        assert out.strip() == "stale_head"
        assert effect.read_bytes() == b"effect\n"
        view = read_runnable(run)
        assert [entry["kind"] for entry in view.entries] == [
            "start",
            "step_intent",
            "observation",
        ]
        assert view.position["pending_intent"] is None
    finally:
        for process in (first, second):
            if process is not None and process.poll() is None:
                process.kill()
                process.wait()


@pytest.mark.parametrize(
    "field,value",
    [
        ("run_id", "other"),
        ("record_version", 2),
        ("sequence", 1),
        ("entry_digest", "other"),
        ("record_version", True),
        ("sequence", False),
        ("extra", 1),
        (None, None),
    ],
)
# AGENT SHALL VALIDATE RECORD operation SUBJECT_TO INTERFACE exact_expected_head.
def test_stale_head_appends_and_invokes_nothing(tmp_path, field, value):
    run = tmp_path / "run"
    head = seed_writer(run, tmp_path / "template")
    expected = clone(head)
    if field is None:
        expected = None
    else:
        expected[field] = value
    before = {
        str(p.relative_to(run)): p.read_bytes() for p in run.rglob("*") if p.is_file()
    }
    effects = []
    with pytest.raises(RecordError) as caught, OperationWriter(run, expected) as writer:
        effects.append("invoked")
        append_intent(writer)
    assert caught.value.reason == "stale_head"
    assert caught.value.evidence == {
        "expected": expected,
        "observed": head,
        "run_locator": str(run),
        "recorded": False,
    }
    assert effects == []
    assert before == {
        str(p.relative_to(run)): p.read_bytes() for p in run.rglob("*") if p.is_file()
    }


# AGENT SHALL VALIDATE RECORD operation SUBJECT_TO INTERFACE stable_noninherited_lock.
def test_lock_inode_stable_and_fd_not_inherited(tmp_path):
    import fcntl

    run = tmp_path / "run"
    head = seed_writer(run, tmp_path / "template")
    lock = run / "record/lock"
    inode = lock.stat().st_ino
    child = None
    try:
        with OperationWriter(run, head):
            # close_fds=False deliberately exercises CLOEXEC, not Popen's usual
            # blanket close. A surviving descendant cannot retain the lock.
            child = subprocess.Popen(
                [sys.executable, "-c", "import sys; sys.stdin.readline()"],
                stdin=subprocess.PIPE,
                close_fds=False,
            )
            fd = os.open(lock, os.O_RDONLY)
            try:
                with pytest.raises(BlockingIOError):
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            finally:
                os.close(fd)
        assert child.poll() is None
        fd = os.open(lock, os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            os.close(fd)
        with OperationWriter(run, head):
            assert lock.stat().st_ino == inode
        assert lock.stat().st_ino == inode
    finally:
        if child is not None:
            child.communicate(input=b"done\n", timeout=10)


# AGENT SHALL VALIDATE RECORD reader SUBJECT_TO INTERFACE shared_operation_lock.
def test_runnable_reader_waits_for_operation(tmp_path):
    import select

    run = tmp_path / "run"
    head = seed_writer(run, tmp_path / "template")
    with OperationWriter(run, head):
        child = launch(
            """
import sys
from executable_trug.record import read_runnable
print("attempting", flush=True)
read_runnable(sys.argv[1])
print("read", flush=True)
""",
            run,
        )
        try:
            assert child.stdout.readline().strip() == "attempting"
            assert not select.select([child.stdout], [], [], 0.2)[0]
        except BaseException:
            child.kill()
            child.wait()
            raise
    out, err = child.communicate(timeout=10)
    assert child.returncode == 0, err
    assert out.strip() == "read"


@pytest.mark.parametrize("ambiguous", [False, True])
# AGENT SHALL VALIDATE RECORD reader SUBJECT_TO INTERFACE legacy_layout.
def test_locked_reads_and_writes_preserve_legacy_refusal(tmp_path, ambiguous):
    run = tmp_path / "run"
    run.mkdir()
    legacy = run / "run.json"
    legacy.write_bytes(b'{"protocol_version":1}')
    if ambiguous:
        (run / "record").mkdir()
    reason = (
        "ambiguous_record_layout"
        if ambiguous
        else "legacy_record_requires_original_runner"
    )
    with pytest.raises(RecordError) as caught:
        read_runnable(run)
    assert caught.value.reason == reason
    assert caught.value.evidence["legacy_path"] == str(legacy)
    with pytest.raises(RecordError) as caught, OperationWriter(run, None):
        pytest.fail("legacy operation entered")
    assert caught.value.reason == reason
    assert legacy.read_bytes() == b'{"protocol_version":1}'
    assert not (run / "record/lock").exists()


# AGENT SHALL VALIDATE RECORD test_two_v2_continues_one_head_one_effect(tmp_path):
def test_two_v2_continues_one_head_one_effect(tmp_path):
    from test_continue_v2 import continue_fixture, effect_path

    from executable_trug.json_codec import dumps
    from executable_trug.record import read_record

    run, head, _ = continue_fixture(tmp_path)
    script = """import sys
from executable_trug.runner import continue_run
from executable_trug.json_codec import loads
from executable_trug.record_schema import RecordError
try:
    result = continue_run(sys.argv[1], loads(sys.argv[2]))
    print(result["status"])
except RecordError as exc:
    print(exc.reason)
"""
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
    callers = [
        subprocess.Popen(
            [sys.executable, "-c", script, str(run), dumps(head)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )
        for _ in range(2)
    ]
    try:
        outputs = []
        for proc in callers:
            out, err = proc.communicate(timeout=30)
            assert proc.returncode == 0, err
            outputs.append(out.strip())
        assert sorted(outputs) == ["stale_head", "terminal"]
        view = read_record(run)
        assert [e["kind"] for e in view.entries] == [
            "start",
            "step_intent",
            "observation",
            "transition",
        ]
        assert effect_path(run).read_text() == "effect\n"
    finally:
        for proc in callers:
            if proc.poll() is None:
                proc.kill()
                proc.communicate()
