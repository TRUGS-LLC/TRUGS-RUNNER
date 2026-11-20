# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Bounded worker/tool cycles and person exits read from ordinary run records."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from executable_trug import rail
from executable_trug.actions_record import NAMESPACE
from executable_trug.authoring import drive
from executable_trug.person import retained_person_value
from executable_trug.record import read_record

PATTERN = Path(__file__).resolve().parents[1] / "patterns/bounded-tool-loop"
GRAPH = PATTERN / "rail.trug.json"


# AGENT developer SHALL IMPLEMENT FUNCTION command.
def command(*arguments):
    result = subprocess.run(arguments, capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


# AGENT developer SHALL IMPLEMENT FUNCTION entries.
def entries(view, kind, node=None):
    return [
        e
        for e in view.entries
        if e["kind"] == kind and (node is None or e["data"].get("node") == node)
    ]


# AGENT developer SHALL IMPLEMENT FUNCTION retained.
def retained(view, entry, field):
    return retained_person_value(view.values, entry["extensions"][NAMESPACE][field])


# AGENT developer SHALL IMPLEMENT FUNCTION declared_bound.
def declared_bound():
    document = json.loads(GRAPH.read_text())
    return next(n["properties"]["bound"] for n in document["nodes"] if n["id"] == "act")


# AGENT developer SHALL IMPLEMENT FUNCTION start.
def start(root, value, graph=GRAPH):
    run = root / "run"
    status = rail.start(graph, graph.parent, value, run, snapshot_store=root / "store")
    return run, status


@pytest.mark.parametrize(
    "person,terminal,outcome",
    [
        ("FINISH", "finished", "finish"),
        ("END", "ended", "end"),
        ("finish", "refused", "refused"),
        (None, "refused", "refused"),
        ({"value": "FINISH"}, "refused", "refused"),
    ],
)
# AGENT SHALL VALIDATE RECORD test_calls_reach_person_only_at_declared_return_bound.
def test_calls_reach_person_only_at_declared_return_bound(
    tmp_path, person, terminal, outcome
):
    bound = declared_bound()
    assert bound >= 2
    value = {
        "proposals": ["act"],
        "text": "Café: 水\nText",
        "bound": 1000,
        "return_counts": {"act": -1000},
        "proposal_index": 1000,
    }
    run, status = start(tmp_path, value)
    for count in range(bound + 1):
        assert status["position"]["cursor"] == "plan"
        status = rail.continue_run(run, status["head"])
        assert status["position"]["cursor"] == "act"
        before = read_record(run, status["head"])
        assert not entries(before, "step_intent", "decide")
        assert len(entries(before, "observation", "act")) == count
        proposal = entries(before, "observation", "plan")[-1]
        assert retained(before, proposal, "input_ref") == {
            "request": value,
            "index": count,
        }
        assert retained(before, proposal, "output_ref") == "act"
        status = rail.continue_run(run, status["head"])
        view = read_record(run, status["head"])
        result = entries(view, "observation", "act")[-1]
        assert retained(view, result, "input_ref") == {"request": value}
        assert retained(view, result, "output_ref") == value["text"].upper()
        evidence = retained(view, result, "runner_evidence_ref")
        assert evidence["return_counts"]["act"] == count
        assert view.position["returns"] == {"act": min(count + 1, bound)}
        assert view.position["cursor"] == ("plan" if count < bound else "decide")
        assert entries(view, "transition")[-1]["data"]["outcome"] == (
            "repeat" if count < bound else "limit"
        )
    status = rail.continue_run(run, status["head"])
    assert status["pending_person"]["input"] == {"request": value}
    paused = read_record(run, status["head"])
    assert paused.position["cursor"] == "decide"
    assert not entries(paused, "observation", "decide")
    status = rail.continue_run(
        run, status["head"], person_input={"source": "person", "value": person}
    )
    view = read_record(run, status["head"])
    assert view.position["phase"] == "terminal"
    assert view.position["cursor"] == terminal
    expected = ["plan", "act"] * (bound + 1) + ["decide"]
    for kind in ("step_intent", "observation"):
        assert [e["data"]["node"] for e in entries(view, kind)] == expected
    observations = entries(view, "observation", "act")
    assert [
        retained(view, e, "runner_evidence_ref")["return_counts"]["act"]
        for e in observations
    ] == list(range(bound + 1))
    decision = entries(view, "observation", "decide")[0]
    assert retained(view, decision, "input_ref") == {"request": value}
    assert retained(view, decision, "output_ref") == person
    decision_intent = entries(view, "step_intent", "decide")[0]
    assert view.entries.index(observations[-1]) < view.entries.index(decision_intent)
    assert not any(
        e["kind"] == "step_intent" and e["data"].get("node") == "act"
        for e in view.entries[view.entries.index(decision_intent) :]
    )
    assert entries(view, "transition")[-1]["data"]["outcome"] == outcome


@pytest.mark.parametrize("calls", [0, 1, 2])
# AGENT SHALL VALIDATE RECORD test_done_finishes_before_another_tool_or_person.
def test_done_finishes_before_another_tool_or_person(tmp_path, calls):
    assert calls <= declared_bound()
    value = {"proposals": ["act"] * calls + ["done"], "text": "Café"}
    run, status = start(tmp_path, value)
    status = drive(run, status)
    view = read_record(run, status["head"])
    assert view.position["phase"] == "terminal"
    assert view.position["cursor"] == "finished"
    assert [e["data"]["node"] for e in entries(view, "observation")] == (
        ["plan", "act"] * calls + ["plan"]
    )
    proposal = entries(view, "observation", "plan")[-1]
    assert retained(view, proposal, "input_ref") == {"request": value, "index": calls}
    assert retained(view, proposal, "output_ref") == "done"
    assert len(entries(view, "step_intent", "act")) == calls
    assert not entries(view, "step_intent", "decide")
    assert view.position["returns"] == ({"act": calls} if calls else {})
    assert [e["data"]["outcome"] for e in entries(view, "transition")] == (
        ["act", "repeat"] * calls + ["done"]
    )


@pytest.mark.parametrize(
    "proposal", ["undeclared", "ACT", "act ", None, False, 1, [], {}]
)
@pytest.mark.parametrize("calls", [0, 1])
# AGENT SHALL VALIDATE RECORD test_unlisted_proposal_cannot_invoke_another_tool.
def test_unlisted_proposal_cannot_invoke_another_tool(tmp_path, proposal, calls):
    value = {"proposals": ["act"] * calls + [proposal], "text": "Café"}
    run, status = start(tmp_path, value)
    status = drive(run, status)
    view = read_record(run, status["head"])
    assert view.position["phase"] == "terminal"
    assert view.position["cursor"] == "refused"
    assert len(entries(view, "step_intent", "act")) == calls
    assert len(entries(view, "observation", "act")) == calls
    assert not entries(view, "step_intent", "decide")
    result = entries(view, "observation", "plan")[-1]
    assert retained(view, result, "input_ref") == {"request": value, "index": calls}
    assert retained(view, result, "output_ref") == proposal
    assert entries(view, "transition")[-1]["data"]["outcome"] == "refused"


# AGENT SHALL VALIDATE RECORD test_page_validators_samples_every_gate_and_stop.
def test_page_validators_samples_every_gate_and_stop(tmp_path):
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
        assert {
            p.relative_to(directory).as_posix(): p.read_bytes()
            for p in directory.rglob("*")
            if p.is_file()
        } == expected
    graph = tmp_path / "second/rail.trug.json"
    for path in (GRAPH, graph):
        command(sys.executable, "-m", "executable_trug", "check", str(path))
        command("trug", "validate", str(path))
    samples = json.loads((PATTERN / "samples.json").read_text())
    covered, terminals, stops = set(), set(), set()
    for index, sample in enumerate(samples):
        run, status = start(tmp_path / f"sample-{index}", sample["input"], graph)
        status = drive(run, status)
        for person in sample["person_inputs"]:
            assert status.get("pending_person")
            paused = read_record(run, status["head"])
            assert paused.position["cursor"] == "decide"
            status = rail.continue_run(run, status["head"], person_input=person)
            status = drive(run, status)
        view = read_record(run, status["head"])
        transitions = entries(view, "transition")
        covered.update(e["extensions"][NAMESPACE]["selected_edge"] for e in transitions)
        assert [e["data"]["outcome"] for e in transitions] == sample["expected_routes"]
        assert view.position["cursor"] == sample["expected_cursor"]
        stop = (
            "person_input_required"
            if status.get("pending_person")
            else (view.position["halt_reason"])
        )
        assert stop == sample["expected_stop_reason"]
        if stop:
            stops.add(stop)
        else:
            assert view.position["phase"] == "terminal"
            terminals.add(view.position["cursor"])
        if "invalid" in sample["expected_routes"]:
            result = entries(view, "observation", "act")[0]
            assert retained(view, result, "output_ref") is None
        if stop == "step_response_incomplete":
            assert view.position["phase"] == "halted"
            assert entries(view, "step_intent", "plan")
            assert not entries(view, "observation", "plan")
    document = json.loads(graph.read_text())
    assert covered == {
        e["id"] for e in document["edges"] if e["relation"] in {"ROUTES", "RETURNS_TO"}
    }
    assert terminals == {"finished", "ended", "refused"}
    assert stops == {"person_input_required", "step_response_incomplete"}
    command(
        sys.executable,
        "-m",
        "executable_trug",
        "test",
        str(GRAPH),
        "--samples",
        str(PATTERN / "samples.json"),
    )


# AGENT SHALL VALIDATE RECORD test_new_process_resumes_retained_person_pause_without_tools.
def test_new_process_resumes_retained_person_pause_without_tools(tmp_path):
    run = tmp_path / "run"
    input_file, head_file = tmp_path / "input.json", tmp_path / "head.json"
    person_file = tmp_path / "person.json"
    value = {"proposals": ["act"], "text": "Café"}
    input_file.write_text(json.dumps(value))
    person_file.write_text(json.dumps({"source": "person", "value": "END"}))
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
    continuation = (
        *cli,
        "continue",
        "--run-dir",
        str(run),
        "--expected-head",
        str(head_file),
    )
    for _ in range(2 * (declared_bound() + 1) + 1):
        head_file.write_text(json.dumps(status["head"]))
        status = json.loads(command(*continuation))
    assert status.get("pending_person")
    paused = read_record(run, status["head"])
    assert paused.position["cursor"] == "decide"
    assert paused.position["returns"] == {"act": declared_bound()}
    assert not entries(paused, "observation", "decide")
    tools = entries(paused, "step_intent", "act")
    assert len(tools) == declared_bound() + 1
    head_file.write_text(json.dumps(status["head"]))
    saved = head_file.read_bytes()
    status = json.loads(command(*continuation, "--person-input", str(person_file)))
    assert head_file.read_bytes() == saved
    view = read_record(run, status["head"])
    assert view.position["phase"] == "terminal"
    assert view.position["cursor"] == "ended"
    assert entries(view, "step_intent", "act") == tools
    decision = entries(view, "observation", "decide")[0]
    assert retained(view, decision, "input_ref") == {"request": value}
    assert retained(view, decision, "output_ref") == "END"
    assert len(entries(view, "step_intent", "decide")) == 1
