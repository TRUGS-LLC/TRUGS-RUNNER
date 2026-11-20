# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Checked proposals, distinct tools and continuation read from runner records."""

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

PATTERN = Path(__file__).resolve().parents[1] / "patterns/router"
GRAPH = PATTERN / "rail.trug.json"
TOOLS = ("uppercase", "reverse")


# AGENT developer SHALL IMPLEMENT FUNCTION command.
def command(*arguments):
    result = subprocess.run(arguments, capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


# AGENT developer SHALL IMPLEMENT FUNCTION entries.
def entries(view, kind, node):
    return [
        e for e in view.entries if e["kind"] == kind and e["data"].get("node") == node
    ]


# AGENT developer SHALL IMPLEMENT FUNCTION retained.
def retained(view, entry, field):
    return retained_person_value(view.values, entry["extensions"][NAMESPACE][field])


# AGENT developer SHALL IMPLEMENT FUNCTION run_request.
def run_request(root, value, graph=GRAPH):
    run = root / "run"
    status = rail.start(graph, graph.parent, value, run, snapshot_store=root / "store")
    status = drive(run, status)
    return status, read_record(run, status["head"])


@pytest.mark.parametrize("route", TOOLS)
@pytest.mark.parametrize("text", ["", "Café: 水\nText"])
# AGENT SHALL VALIDATE RECORD test_each_declared_proposal_invokes_only_its_tool.
def test_each_declared_proposal_invokes_only_its_tool(tmp_path, route, text):
    value = {"route": route, "text": text}
    _, view = run_request(tmp_path, value)
    assert view.position["phase"] == "terminal"
    assert view.position["cursor"] == "routed"
    observations = [e for e in view.entries if e["kind"] == "observation"]
    assert [e["data"]["node"] for e in observations] == ["propose", route]
    assert retained(view, observations[0], "input_ref") == {"request": value}
    assert retained(view, observations[0], "output_ref") == route
    expected = text.upper() if route == "uppercase" else text[::-1]
    assert retained(view, observations[1], "input_ref") == {"request": value}
    assert retained(view, observations[1], "output_ref") == expected
    for tool in TOOLS:
        intents = entries(view, "step_intent", tool)
        results = entries(view, "observation", tool)
        assert len(intents) == len(results) == (1 if tool == route else 0)
        if intents:
            assert view.entries.index(intents[0]) < view.entries.index(results[0])
    transitions = [e for e in view.entries if e["kind"] == "transition"]
    assert [e["data"]["outcome"] for e in transitions] == [route, "valid"]


@pytest.mark.parametrize(
    "proposal",
    ["undeclared", "UPPERCASE", "uppercase ", "", None, False, 1, [], {}, ["reverse"]],
)
# AGENT SHALL VALIDATE RECORD test_undeclared_proposal_reaches_no_tool.
def test_undeclared_proposal_reaches_no_tool(tmp_path, proposal):
    value = {"route": proposal, "text": "Café"}
    _, view = run_request(tmp_path, value)
    assert view.position["phase"] == "terminal"
    assert view.position["cursor"] == "refused"
    proposal_record = entries(view, "observation", "propose")
    assert len(proposal_record) == 1
    assert retained(view, proposal_record[0], "input_ref") == {"request": value}
    assert retained(view, proposal_record[0], "output_ref") == proposal
    for tool in TOOLS:
        assert not entries(view, "step_intent", tool)
        assert not entries(view, "observation", tool)
    transitions = [e for e in view.entries if e["kind"] == "transition"]
    assert [e["data"]["outcome"] for e in transitions] == ["refused"]


# AGENT SHALL VALIDATE RECORD test_page_validators_and_samples_cover_every_gate_and_stop.
def test_page_validators_and_samples_cover_every_gate_and_stop(tmp_path):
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
    for path in (GRAPH, graph):
        command(sys.executable, "-m", "executable_trug", "check", str(path))
        command("trug", "validate", str(path))
    samples = json.loads((PATTERN / "samples.json").read_text())
    covered, terminals, stops = set(), set(), 0
    for index, sample in enumerate(samples):
        assert sample["person_inputs"] == []
        status, view = run_request(tmp_path / f"sample-{index}", sample["input"], graph)
        transitions = [e for e in view.entries if e["kind"] == "transition"]
        covered.update(e["extensions"][NAMESPACE]["selected_edge"] for e in transitions)
        assert [e["data"]["outcome"] for e in transitions] == sample["expected_routes"]
        assert view.position["cursor"] == sample["expected_cursor"]
        assert view.position["halt_reason"] == sample["expected_stop_reason"]
        if sample["expected_stop_reason"]:
            stops += 1
            assert view.position["phase"] == "halted"
            assert entries(view, "step_intent", "propose")
            assert not entries(view, "observation", "propose")
        else:
            assert view.position["phase"] == "terminal"
            terminals.add(view.position["cursor"])
        for tool in TOOLS:
            expected_count = int(tool in sample["expected_routes"])
            assert len(entries(view, "step_intent", tool)) == expected_count
            results = entries(view, "observation", tool)
            assert len(results) == expected_count
            if results:
                assert retained(view, results[0], "input_ref") == {
                    "request": sample["input"]
                }
                if sample["expected_routes"][-1] == "invalid":
                    assert retained(view, results[0], "output_ref") is None
        assert status["head"] == view.head
    document = json.loads(graph.read_text())
    edges = {e["id"] for e in document["edges"] if e["relation"] == "ROUTES"}
    assert covered == edges
    assert terminals == {"routed", "refused"}
    assert stops >= 1
    command(
        sys.executable,
        "-m",
        "executable_trug",
        "test",
        str(GRAPH),
        "--samples",
        str(PATTERN / "samples.json"),
    )


@pytest.mark.parametrize("route", TOOLS)
# AGENT SHALL VALIDATE RECORD test_new_process_continues_sample_from_retained_proposal_head.
def test_new_process_continues_sample_from_retained_proposal_head(tmp_path, route):
    sample = next(
        s
        for s in json.loads((PATTERN / "samples.json").read_text())
        if s["input"].get("route") == route and s["expected_cursor"] == "routed"
    )
    run = tmp_path / "run"
    input_file, head_file = tmp_path / "input.json", tmp_path / "head.json"
    input_file.write_text(json.dumps(sample["input"]))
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
    head_file.write_text(json.dumps(status["head"]))
    status = json.loads(command(*continuation))
    stopped = read_record(run, status["head"])
    assert stopped.position["phase"] == "running"
    assert stopped.position["cursor"] == route
    assert (
        retained(stopped, entries(stopped, "observation", "propose")[0], "output_ref")
        == route
    )
    for tool in TOOLS:
        assert not entries(stopped, "step_intent", tool)
    head_file.write_text(json.dumps(status["head"]))
    saved = head_file.read_bytes()
    status = json.loads(command(*continuation))
    assert head_file.read_bytes() == saved
    view = read_record(run, status["head"])
    assert view.position["phase"] == "terminal"
    assert view.position["cursor"] == sample["expected_cursor"]
    assert len(entries(view, "step_intent", route)) == 1
    result = entries(view, "observation", route)
    assert len(result) == 1
    assert retained(view, result[0], "input_ref") == {"request": sample["input"]}
    transitions = [e for e in view.entries if e["kind"] == "transition"]
    assert [e["data"]["outcome"] for e in transitions] == sample["expected_routes"]
