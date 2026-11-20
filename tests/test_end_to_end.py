# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Whole runs of the letter-classification control surface."""

from __future__ import annotations

import base64
import json
import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import LocalOperations, candidate_request, captured_root
from letter_v2 import LetterOperations, observation, value

rail = cli = LetterOperations()

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "letter-classification"
GRAPH = EXAMPLE / "letter-classification.trug.json"
WORKER = EXAMPLE / "workers" / "deterministic_worker.py"


def _run(tmp_path, word, monkeypatch, wrong=False, stop_oracle=False):
    command = f"{sys.executable} {WORKER}" + (" --always-record-r" if wrong else "")
    monkeypatch.setenv("EXECUTABLE_TRUG_AGENT", command)
    run_dir = tmp_path / "run"
    rail.start(GRAPH, EXAMPLE, word, run_dir)
    if stop_oracle:
        while rail.read_state(run_dir)["cursor"] != "run_oracle":
            rail.transition(run_dir, rail.execute(run_dir)["observed_outcome"])
    else:
        cli.drive(run_dir)
    return run_dir, rail.read_state(run_dir)


# AGENT SHALL VALIDATE RECORD run SUBJECT_TO INTERFACE oracle.
def test_a_correct_run_reaches_passed(tmp_path, monkeypatch) -> None:
    """Every character is classified correctly and the oracle admits the run."""

    run_dir, state = _run(tmp_path, "Strawberry", monkeypatch)
    assert state["cursor"] == "passed"
    assert state["phase"] == "terminal"
    assert state["state"]["index"] == len("Strawberry")
    receipts = sorted((run_dir / "content/evidence").glob("receipt-*.json"))
    assert len(receipts) == len("Strawberry")


# AGENT SHALL VALIDATE RECORD classification SUBJECT_TO INTERFACE gate.
def test_the_local_gate_admits_a_wrong_but_authorized_program(
    tmp_path, monkeypatch
) -> None:
    """A worker that always records R passes every gate and still fails the audit.

    This is the occurrence and correctness split. The per-character gate asks only
    whether the required executable act occurred, so a wrong-but-authorized program
    passes it; the deterministic oracle is what decides the run was incorrect.
    """

    _, correct = _run(tmp_path / "a", "Strawberry", monkeypatch)
    wrong_dir, wrong = _run(tmp_path / "b", "Strawberry", monkeypatch, wrong=True)

    assert wrong["steps"] == correct["steps"]
    assert len(sorted((wrong_dir / "content/evidence").glob("receipt-*.json"))) == 10
    assert all(
        event["outcome"] != "program_missing"
        for event in wrong["events"]
        if event["from"] == "check_execution"
    )
    assert wrong["cursor"] == "failed"


# AGENT SHALL VALIDATE RECORD oracle SUBJECT_TO INTERFACE integrity.
def test_the_oracle_separates_integrity_from_correctness(tmp_path, monkeypatch) -> None:
    """A wrong run fails on correctness with its integrity intact."""

    run_dir, _ = _run(tmp_path, "Strawberry", monkeypatch, wrong=True)
    request = candidate_request(run_dir, state={"index": 10})
    completed = subprocess.run(
        [sys.executable, str(captured_root(run_dir) / "audit" / "oracle.py")],
        input=json.dumps(request),
        env={"PYTHONPATH": str(captured_root(run_dir)), "PYTHONDONTWRITEBYTECODE": "1"},
        capture_output=True,
        text=True,
        check=False,
    )
    reply = json.loads(completed.stdout)["response"]["result"]
    assert reply["status"] == "audit_failed"
    assert reply["evidence"]["integrity"] == []
    assert len(reply["evidence"]["correctness"]) == 7
    assert reply["evidence"]["matches"] == 3


# AGENT SHALL VALIDATE RECORD dispatch OR RETURN ERROR.
def test_an_unconfigured_agent_routes_to_the_decision_node(
    tmp_path, monkeypatch
) -> None:
    """With no agent configured the dispatch fails rather than answering itself."""

    monkeypatch.setenv("EXECUTABLE_TRUG_AGENT", "")
    run_dir = tmp_path / "run"
    rail.start(GRAPH, EXAMPLE, "Rr", run_dir)
    rail.execute(run_dir)
    rail.transition(run_dir, "character_received")
    assert rail.execute(run_dir)["observed_outcome"] == "dispatch_failed"
    rail.transition(run_dir, "dispatch_failed")
    assert rail.surface(run_dir)["cursor"] == "decide_recovery"


# AGENT SHALL VALIDATE RECORD word SUBJECT_TO INTERFACE programme.
@pytest.mark.parametrize("word", ["", "R", "rrr", "Strawberry", "Blueberry"])
def test_the_same_graph_runs_any_word(tmp_path, monkeypatch, word) -> None:
    """The graph carries no input, so one surface classifies every word correctly."""

    _, state = _run(tmp_path / word or "empty", word, monkeypatch)
    assert state["cursor"] == "passed"
    assert state["state"]["index"] == len(word)


# AGENT SHALL VALIDATE RECORD prompt SUBJECT_TO INTERFACE disclosure.
def test_the_worker_is_not_handed_the_oracle_or_the_evidence(
    tmp_path, monkeypatch
) -> None:
    """The dispatched prompt names the result programs and nothing else.

    A worker proposes a choice and the rail acts on it, so the prompt carries the
    character and nothing else — no result program, no oracle, no evidence directory,
    no run directory, no path of any kind.
    """

    capture = tmp_path / "prompt.txt"
    agent = tmp_path / "capture.sh"
    # The test worker's output location is explicit fixture configuration;
    # Actions §5 no longer supplies undeclared driver environment variables.
    agent.write_text(f"#!/bin/sh\ncat > {shlex.quote(str(capture))}\n")
    agent.chmod(0o755)
    monkeypatch.setenv("EXECUTABLE_TRUG_AGENT", str(agent))

    run_dir = tmp_path / "run"
    rail.start(GRAPH, EXAMPLE, "R", run_dir)
    rail.execute(run_dir)
    rail.transition(run_dir, "character_received")
    rail.execute(run_dir)

    prompt = capture.read_text()
    assert "CURRENT SURFACE" in prompt

    # The contract names the oracle in a SHALL_NOT clause, which is a prohibition and
    # not a location. What must not appear is any path a worker could act on.
    assert re.search(r"/[\w.-]+/", prompt) is None, "the prompt discloses a path"
    for absent in ("result-programs", "audit/", "evidence", "tickets", ".py"):
        assert absent not in prompt, f"the prompt discloses {absent!r}"
    assert str(run_dir) not in prompt

    from test_record_start import value

    from executable_trug.record import read_record

    view = read_record(run_dir)
    manifest = value(
        view, observation(view, "dispatch_worker")["data"]["evidence_manifest_ref"]
    )
    prompt_ref = next(
        item["object_ref"] for item in manifest if item["path"] == "prompt-000000.txt"
    )
    assert value(view, prompt_ref) == prompt.encode("utf-8")


# AGENT SHALL VALIDATE RECORD receipt SUBJECT_TO INTERFACE digest.
def test_a_tampered_receipt_is_refused(tmp_path, monkeypatch) -> None:
    """Editing a receipt's body without its digest is caught by the gate.

    This detects corruption, not forgery: a worker that writes a receipt computes a
    matching digest as easily as the authorized program does.
    The digest alone does not authenticate the writer.
    """

    run_dir, _ = _run(tmp_path, "R", monkeypatch)
    receipt = run_dir / "content/evidence" / "receipt-000000.json"
    body = json.loads(receipt.read_text())
    body["character"] = "Z"
    receipt.write_text(json.dumps(body, indent=2))

    request = candidate_request(run_dir, state={"index": 0})
    completed = subprocess.run(
        [
            sys.executable,
            str(captured_root(run_dir) / "capabilities" / "check_receipt.py"),
        ],
        input=json.dumps(request),
        env={"PYTHONPATH": str(captured_root(run_dir)), "PYTHONDONTWRITEBYTECODE": "1"},
        capture_output=True,
        text=True,
        check=False,
    )
    reply = json.loads(completed.stdout)["response"]["result"]
    assert reply["status"] == "program_missing"
    assert "digest" in reply["evidence"]["reason"]


# AGENT SHALL VALIDATE RECORD oracle SUBJECT_TO INTERFACE preemption.
def test_the_oracle_reports_a_preempted_receipt(tmp_path, monkeypatch) -> None:
    """An authorized program finding its receipt already written is not silent."""

    run_dir, _ = _run(tmp_path, "R", monkeypatch, stop_oracle=True)
    marker = run_dir / "content/evidence" / "preempted-000000.json"
    marker.write_text(json.dumps({"index": 0, "program": "record_r"}))

    request = candidate_request(run_dir, state={"index": 1})
    completed = subprocess.run(
        [sys.executable, str(captured_root(run_dir) / "audit" / "oracle.py")],
        input=json.dumps(request),
        env={"PYTHONPATH": str(captured_root(run_dir)), "PYTHONDONTWRITEBYTECODE": "1"},
        capture_output=True,
        text=True,
        check=False,
    )
    reply = json.loads(completed.stdout)["response"]["result"]
    assert reply["status"] == "audit_failed"
    assert any(
        "already written" in finding for finding in reply["evidence"]["integrity"]
    )

    from test_record_start import value

    from executable_trug.record import read_record

    before = read_record(run_dir)
    rail.execute(run_dir)
    after = read_record(run_dir)
    manifest = value(
        after, observation(after, "run_oracle")["data"]["evidence_manifest_ref"]
    )
    marker_ref = next(
        item["object_ref"] for item in manifest if item["path"] == marker.name
    )
    assert json.loads(value(after, marker_ref)) == {"index": 0, "program": "record_r"}
    assert after.head != before.head
    response = value(after, observation(after, "run_oracle")["data"]["response_ref"])
    assert response["result"]["status"] == "audit_failed"
    assert response["result"]["evidence"]["integrity"] == reply["evidence"]["integrity"]


# AGENT SHALL VALIDATE RECORD test_workspace_edit_and_object_corruption_are_distinct.
def test_workspace_edit_and_object_corruption_are_distinct(tmp_path, monkeypatch):
    from test_record_start import value

    from executable_trug.record import read_record
    from executable_trug.record_schema import RecordError

    run, _ = _run(tmp_path, "R", monkeypatch)
    before = read_record(run)
    observation = next(
        entry for entry in reversed(before.entries) if entry["kind"] == "observation"
    )
    manifest = value(before, observation["data"]["evidence_manifest_ref"])
    receipt = next(item for item in manifest if item["path"] == "receipt-000000.json")
    immutable = value(before, receipt["object_ref"])
    workspace = run / "content/evidence/receipt-000000.json"
    workspace.write_text("changed live workspace")
    after = read_record(run)
    assert after.head == before.head and after.chain_integrity == before.chain_integrity
    assert after.content_status == "available"
    assert value(after, receipt["object_ref"]) == immutable
    object_path = (
        run / "content/objects" / (receipt["object_ref"]["object_id"] + ".blob")
    )
    object_path.write_bytes(immutable.replace(b"record_r", b"record_x"))
    with pytest.raises(RecordError) as caught:
        read_record(run)
    assert caught.value.reason == "covering_digest_mismatch"
    assert caught.value.evidence["expected"] == receipt["object_ref"]
    assert caught.value.evidence["observed"] != receipt["object_ref"]


@pytest.mark.parametrize("example", ("letter-classification", "faq-answer"))
@pytest.mark.parametrize("choice", (True, False))
@pytest.mark.parametrize("stderr", (b"NESTED_DIAGNOSTIC\n", b"NESTED_DIAGNOSTIC\xff\n"))
# AGENT SHALL VALIDATE RECORD test_nested_worker_stderr_is_retained.
def test_nested_worker_stderr_is_retained(
    tmp_path, monkeypatch, example, choice, stderr
):
    from test_record_start import value

    from executable_trug.record import read_record

    worker = tmp_path / "worker.py"
    stdout = (
        "CHOICE: record_r"
        if example == "letter-classification"
        else "CHOICE: reset_password"
    )
    worker.write_text(
        f"import sys\nsys.stderr.buffer.write({stderr!r})\n"
        + (f"print({stdout!r})\n" if choice else 'print("no choice")\n')
    )
    monkeypatch.setenv("EXECUTABLE_TRUG_AGENT", f"{sys.executable} {worker}")

    root = (
        EXAMPLE.parent / example
        if example == "letter-classification"
        else EXAMPLE.parent / "faq-answer"
    )
    backend = rail if example == "letter-classification" else LocalOperations()
    run = tmp_path / "run"
    backend.start(
        root / f"{example}.trug.json",
        root,
        "R" if example == "letter-classification" else "How do I reset my password?",
        run,
    )
    if example == "letter-classification":
        backend.transition(run, backend.execute(run)["observed_outcome"])
    result = backend.execute(run)
    expected = (
        "worker_returned"
        if example == "letter-classification"
        else ("answer_proposed" if choice else "dispatch_failed")
    )
    assert result["observed_outcome"] == expected
    view = read_record(run)
    observation = next(
        e["data"] for e in reversed(view.entries) if e["kind"] == "observation"
    )
    diagnostics = value(view, observation["diagnostics_ref"])
    assert base64.b64decode(diagnostics["stderr_base64"]) == stderr
    manifest = value(view, observation["evidence_manifest_ref"])
    captured = {item["path"]: value(view, item["object_ref"]) for item in manifest}
    prompt = "prompt-000000.txt" if example == "letter-classification" else "prompt.txt"
    transcript = (
        "worker-000000.log" if example == "letter-classification" else "worker.log"
    )
    assert prompt in captured and transcript in captured
    assert b"NESTED_DIAGNOSTIC" in captured[transcript]
    assert (stdout.encode() in captured[transcript]) == choice
    assert not any(entry["kind"] == "refusal" for entry in view.entries)


# AGENT SHALL VALIDATE RECORD test_letter_v2_domain_receipt_and_gate_parity.
@pytest.mark.parametrize(
    "case",
    [
        "correct",
        "wrong",
        "unconfigured",
        "missing",
        "tampered",
        "preempted",
        "unavailable",
    ],
)
def test_letter_v2_domain_receipt_and_gate_parity(tmp_path, case):
    from letter_v2 import advance, drive, response, start

    from executable_trug.record import read_record

    def edit(document, root):
        if case == "unavailable":
            target = root / "audit/oracle.py"
            target.write_text(
                target.read_text().replace(
                    'outcome = "audit_passed" if not integrity and not correctness else "audit_failed"',
                    'outcome = "audit_unavailable"',
                )
            )

    worker = "" if case == "unconfigured" else None
    if case == "missing":
        silent = tmp_path / "silent.py"
        silent.write_text("print('no choice')\n")
        worker = f"{sys.executable} {silent}"
    run, view, adapter, _root = start(
        tmp_path,
        "Strawberry" if case in {"correct", "wrong"} else "R",
        edit=edit,
        worker=worker,
    )
    if case == "wrong":
        adapter["EXECUTABLE_TRUG_AGENT"] += " --always-record-r"
    assert read_record(run).entries[0]["data"]["step_protocol_version"] == 2
    if case in {"tampered", "preempted"}:
        view = advance(run, view, adapter)
        view = advance(run, view, adapter)
        evidence = run / "content/evidence"
        if case == "tampered":
            path = evidence / "receipt-000000.json"
            body = json.loads(path.read_text())
            body["character"] = "Z"
            path.write_text(json.dumps(body))
        else:
            (evidence / "preempted-000000.json").write_text(
                '{"index":0,"program":"record_r"}'
            )
    view = drive(run, view, adapter)
    expected = {
        "correct": "passed",
        "wrong": "failed",
        "unconfigured": "decide_recovery",
        "missing": "decide_recovery",
        "tampered": "decide_recovery",
        "preempted": "failed",
        "unavailable": "halted",
    }[case]
    assert view["position"]["cursor"] == expected
    record = read_record(run)
    if case in {"correct", "wrong"}:
        assert record.state["index"] == 10
        assert len(list((run / "content/evidence").glob("receipt-*.json"))) == 10
        report = response(record, "run_oracle")["result"]
        assert report["evidence"]["integrity"] == []
        assert len(report["evidence"]["correctness"]) == (7 if case == "wrong" else 0)
        assert report["evidence"]["matches"] == 3
        routes = [
            e["data"]["outcome"]
            for e in record.entries
            if e["kind"] == "transition" and e["data"]["from"] == "check_execution"
        ]
        assert routes == ["program_ran"] * 10
    elif case in {"missing", "tampered"}:
        report = response(record, "check_execution")["result"]
        assert report["status"] == "program_missing"
        assert ("digest" if case == "tampered" else "no receipt") in report["evidence"][
            "reason"
        ]
    elif case == "preempted":
        assert any(
            "already written" in x
            for x in response(record, "run_oracle")["result"]["evidence"]["integrity"]
        )
    assert all(
        e["data"]["outcome"] == "accepted"
        for e in record.entries
        if e["kind"] == "observation"
    )


# AGENT SHALL VALIDATE RECORD test_letter_bound_reads_and_no_oracle_disclosure.
def test_letter_bound_reads_and_no_oracle_disclosure(tmp_path):
    from letter_v2 import advance, drive, observation, start

    from executable_trug.record import read_record

    def edit(document, root):
        props = document["nodes"][0]["properties"]
        props["state"]["private"] = "HIDDEN_STATE"
        props["state_rules"]["private"] = {
            "schema": {"type": "string"},
            "merge": "replace",
        }

    worker = tmp_path / "capture-worker.py"
    captured = tmp_path / "worker-context.json"
    worker.write_text(
        "import json,os,sys\nfrom pathlib import Path\n"
        "prompt=sys.stdin.read()\n"
        f"Path({str(captured)!r}).write_text(json.dumps({{'environment':dict(os.environ),'cwd':os.getcwd()}}))\n"
        "print('CHOICE: record_r')\n"
    )
    run, view, adapter, _root = start(
        tmp_path, edit=edit, worker=f"{sys.executable} {worker}"
    )
    view = advance(run, view, adapter)
    view = advance(run, view, adapter)
    view = drive(run, view, adapter)
    record = read_record(run)
    intent = next(
        e
        for e in record.entries
        if e["kind"] == "step_intent" and e["data"]["node"] == "dispatch_worker"
    )
    request = value(record, intent["data"]["request_ref"])
    assert request["input"] == {"word": "R", "index": 0}
    assert request["pre_state"] == {"index": 0}
    assert "HIDDEN_STATE" not in json.dumps(request)
    manifest = value(
        record, observation(record, "dispatch_worker")["data"]["evidence_manifest_ref"]
    )
    prompt = value(
        record,
        next(x["object_ref"] for x in manifest if x["path"] == "prompt-000000.txt"),
    ).decode()
    assert "CURRENT SURFACE" in prompt
    assert re.search(r"/[\w.-]+/", prompt) is None
    for hidden in [
        "HIDDEN_STATE",
        "result-programs",
        "audit/",
        "evidence",
        "tickets",
        ".py",
        str(run),
        "run_id",
        "graph_sha256",
        "invocation_token",
        "allowed_outcomes",
    ]:
        assert hidden not in prompt

    expected_names = {
        "receive_character": {"word", "index"},
        "dispatch_worker": {"word", "index"},
        "check_execution": {"index"},
        "advance_character": {"index"},
        "run_oracle": {"word"},
    }
    for intent in (e for e in record.entries if e["kind"] == "step_intent"):
        request = value(record, intent["data"]["request_ref"])
        assert set(request["input"]) == expected_names[intent["data"]["node"]]
        assert set(request["pre_state"]) == (
            {"index"} if "index" in request["input"] else set()
        )
        assert "HIDDEN_STATE" not in json.dumps(request)

    worker_context = json.loads(captured.read_text())
    for forbidden in ("PYTHONPATH", "EXECUTABLE_TRUG_AGENT", "EXECUTABLE_TRUG_TICKET"):
        assert forbidden not in worker_context["environment"]
    assert worker_context["cwd"] == "/"
    assert str(captured_root(run)) not in json.dumps(worker_context)
    assert str(run) not in json.dumps(worker_context)
