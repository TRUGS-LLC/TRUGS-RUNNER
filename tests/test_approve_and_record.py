# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""The approval boundary, composition and retained-head resume read from records."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from executable_trug import rail
from executable_trug.actions_record import NAMESPACE
from executable_trug.person import retained_person_value
from executable_trug.record import read_record

PATTERN = Path(__file__).resolve().parents[1] / "patterns/approve-and-record"
GRAPH = PATTERN / "rail.trug.json"
TEXT = "A decision: café.\nRetain this exact text."


# AGENT developer SHALL IMPLEMENT FUNCTION command.
def command(*arguments):
    result = subprocess.run(arguments, capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


# AGENT developer SHALL IMPLEMENT FUNCTION ledger.
def ledger(run):
    return run / "content/evidence/ledger.txt"


# AGENT developer SHALL IMPLEMENT FUNCTION observations.
def observations(view, node, kind="observation"):
    return [
        e for e in view.entries if e["kind"] == kind and e["data"].get("node") == node
    ]


# AGENT developer SHALL IMPLEMENT FUNCTION retained.
def retained(view, entry, field):
    return retained_person_value(view.values, entry["extensions"][NAMESPACE][field])


# AGENT developer SHALL IMPLEMENT FUNCTION to_pause_or_terminal.
def to_pause_or_terminal(run, status):
    for _ in range(12):
        if status["position"]["phase"] == "terminal" or status.get("pending_person"):
            return status
        status = rail.continue_run(run, status["head"])
    pytest.fail("The rail did not pause or finish within its declared work.")


# AGENT developer SHALL IMPLEMENT FUNCTION start_at_pause.
def start_at_pause(root, text=TEXT, prior=None, graph=GRAPH):
    root.mkdir(parents=True, exist_ok=True)
    run = root / "run"
    status = rail.start(graph, graph.parent, text, run, snapshot_store=root / "store")
    if prior is not None:
        ledger(run).write_bytes(prior)
    status = to_pause_or_terminal(run, status)
    view = read_record(run, status["head"])
    assert status.get("pending_person")
    assert view.position["cursor"] == "approve"
    assert not observations(view, "record", "step_intent")
    assert not observations(view, "record")
    assert (
        ledger(run).read_bytes() == prior
        if prior is not None
        else not ledger(run).exists()
    )
    return run, status


@pytest.mark.parametrize("persons", [["ACCEPT"], ["accept", "ACCEPT"]])
@pytest.mark.parametrize("prior", [None, b"Earlier text.\n"])
@pytest.mark.parametrize("text", [TEXT, "", "ACCEPT"])
# AGENT SHALL VALIDATE RECORD test_acceptance_governs_append_and_composes_declared_nodes.
def test_acceptance_governs_append_and_composes_declared_nodes(
    tmp_path, persons, prior, text
):
    run, status = start_at_pause(tmp_path, text=text, prior=prior)
    for person in persons:
        status = rail.continue_run(
            run, status["head"], person_input={"source": "person", "value": person}
        )
        before_record = read_record(run, status["head"])
        assert not observations(before_record, "record", "step_intent")
        assert (
            ledger(run).read_bytes() == prior
            if prior is not None
            else not ledger(run).exists()
        )
        status = to_pause_or_terminal(run, status)
    view = read_record(run, status["head"])
    assert view.position["phase"] == "terminal"
    assert view.position["cursor"] == "recorded"
    assert ledger(run).read_bytes() == (prior or b"") + (text + "\n").encode("utf-8")
    assert view.state == {"text": text}
    drafts = observations(view, "draft")
    approvals = observations(view, "approve")
    recordings = observations(view, "record")
    intents = observations(view, "record", "step_intent")
    assert len(drafts) == len(approvals) == len(persons)
    assert len(recordings) == len(intents) == 1
    assert view.entries.index(intents[0]) < view.entries.index(recordings[0])
    for draft in drafts:
        assert retained(view, draft, "input_ref") == {"text": text}
        assert retained(view, draft, "output_ref") == text
    for approval, person in zip(approvals, persons, strict=True):
        assert retained(view, approval, "input_ref") == {"text": text}
        assert retained(view, approval, "output_ref") == person
    assert retained(view, recordings[0], "input_ref") == {"text": text}
    assert retained(view, recordings[0], "output_ref") == "recorded"
    assert view.position["returns"] == ({"approve": 1} if len(persons) == 2 else {})


@pytest.mark.parametrize(
    "person",
    [
        "DENY",
        "accept",
        "ACCEPT ",
        " ACCEPT",
        "ACCEPT\n",
        "",
        None,
        False,
        True,
        0,
        1,
        [],
        {},
        ["ACCEPT"],
        {"value": "ACCEPT"},
    ],
)
@pytest.mark.parametrize("prior", [None, b"Earlier text.\n"])
# AGENT SHALL VALIDATE RECORD test_every_nonacceptance_withholds_effect_and_two_denials_refuse.
def test_every_nonacceptance_withholds_effect_and_two_denials_refuse(
    tmp_path, person, prior
):
    run, status = start_at_pause(tmp_path, prior=prior)
    for count in (1, 2):
        status = rail.continue_run(
            run, status["head"], person_input={"source": "person", "value": person}
        )
        status = to_pause_or_terminal(run, status)
        view = read_record(run, status["head"])
        assert not observations(view, "record", "step_intent")
        assert not observations(view, "record")
        assert (
            ledger(run).read_bytes() == prior
            if prior is not None
            else not ledger(run).exists()
        )
        approvals = observations(view, "approve")
        assert len(approvals) == count
        assert retained(view, approvals[-1], "output_ref") == person
        assert view.position["returns"] == {"approve": 1}
        if count == 1:
            assert status.get("pending_person")
            assert view.position["cursor"] == "approve"
        else:
            assert view.position["phase"] == "terminal"
            assert view.position["cursor"] == "refused"
            assert len(observations(view, "draft")) == 2


# AGENT SHALL VALIDATE RECORD test_page_output_checks_and_samples_cover_every_gate_case.
def test_page_output_checks_and_samples_cover_every_gate_case(tmp_path):
    page = PATTERN / "rail.py"
    lines = page.read_text().splitlines()
    assert len(lines) <= 80 and max(map(len, lines)) <= 100
    expected = {
        p.relative_to(PATTERN).as_posix(): p.read_bytes()
        for p in [
            GRAPH,
            PATTERN / "samples.json",
            *sorted((PATTERN / "endpoints").iterdir()),
        ]
    }
    for name in ("first", "second"):
        directory = tmp_path / name
        command(sys.executable, str(page), str(directory))
        generated = {
            p.relative_to(directory).as_posix(): p.read_bytes()
            for p in directory.rglob("*")
            if p.is_file()
        }
        assert generated == expected
    graph = tmp_path / "second/rail.trug.json"
    command(sys.executable, "-m", "executable_trug", "check", str(graph))
    command("trug", "validate", str(graph))
    command(sys.executable, "-m", "executable_trug", "check", str(GRAPH))
    command("trug", "validate", str(GRAPH))
    samples = json.loads((PATTERN / "samples.json").read_text())
    covered, terminals, stops = set(), set(), 0
    for index, sample in enumerate(samples):
        run, status = start_at_pause(
            tmp_path / f"sample-{index}", text=sample["input"], graph=graph
        )
        for submission in sample["person_inputs"]:
            status = rail.continue_run(run, status["head"], person_input=submission)
            status = to_pause_or_terminal(run, status)
        view = read_record(run, status["head"])
        transitions = [e for e in view.entries if e["kind"] == "transition"]
        covered.update(e["extensions"][NAMESPACE]["selected_edge"] for e in transitions)
        assert [e["data"]["outcome"] for e in transitions] == sample["expected_routes"]
        assert view.position["cursor"] == sample["expected_cursor"]
        stop = "person_input_required" if status.get("pending_person") else None
        assert stop == sample["expected_stop_reason"]
        if stop:
            stops += 1
            assert not ledger(run).exists()
        else:
            assert view.position["phase"] == "terminal"
            terminals.add(view.position["cursor"])
            if view.position["cursor"] == "recorded":
                assert ledger(run).read_text() == sample["input"] + "\n"
                assert observations(view, "record", "step_intent")
                assert observations(view, "record")
            else:
                assert not ledger(run).exists()
                assert not observations(view, "record", "step_intent")
    document = json.loads(graph.read_text())
    routes = {
        e["id"] for e in document["edges"] if e["relation"] in {"ROUTES", "RETURNS_TO"}
    }
    assert covered == routes
    assert terminals == {"recorded", "refused"}
    assert stops >= 1


# AGENT SHALL VALIDATE RECORD test_new_process_resumes_person_pause_from_retained_head.
def test_new_process_resumes_person_pause_from_retained_head(tmp_path):
    run = tmp_path / "run"
    input_file = tmp_path / "input.json"
    input_file.write_text(json.dumps(TEXT))
    person_file = tmp_path / "person.json"
    person_file.write_text(json.dumps({"source": "person", "value": "ACCEPT"}))
    head_file = tmp_path / "head.json"
    cli = (sys.executable, "-m", "executable_trug")
    status = json.loads(
        command(
            *cli,
            "start",
            str(GRAPH),
            "--run-dir",
            str(run),
            "--input-file",
            str(input_file),
            "--snapshot-store",
            str(tmp_path / "store"),
        )
    )
    for _ in range(2):
        head_file.write_text(json.dumps(status["head"]))
        status = json.loads(
            command(
                *cli,
                "continue",
                "--run-dir",
                str(run),
                "--expected-head",
                str(head_file),
            )
        )
    paused = read_record(run, status["head"])
    assert status.get("pending_person")
    assert paused.position["cursor"] == "approve"
    assert not ledger(run).exists()
    head_file.write_text(json.dumps(status["head"]))
    retained_head_bytes = head_file.read_bytes()
    status = json.loads(
        command(
            *cli,
            "continue",
            "--run-dir",
            str(run),
            "--expected-head",
            str(head_file),
            "--person-input-file",
            str(person_file),
        )
    )
    assert head_file.read_bytes() == retained_head_bytes
    accepted = read_record(run, status["head"])
    assert accepted.position["cursor"] == "record"
    assert (
        retained(accepted, observations(accepted, "approve")[0], "output_ref")
        == "ACCEPT"
    )
    head_file.write_text(json.dumps(status["head"]))
    status = json.loads(
        command(
            *cli,
            "continue",
            "--run-dir",
            str(run),
            "--expected-head",
            str(head_file),
        )
    )
    view = read_record(run, status["head"])
    assert view.position["phase"] == "terminal"
    assert view.position["cursor"] == "recorded"
    assert ledger(run).read_text() == TEXT + "\n"
    assert observations(view, "record", "step_intent")
    assert retained(view, observations(view, "record")[0], "input_ref") == {
        "text": TEXT
    }
