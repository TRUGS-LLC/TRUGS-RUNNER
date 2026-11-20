# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Library declarations exercised through ordinary start/continue records."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from executable_trug import rail
from executable_trug.actions_record import NAMESPACE
from executable_trug.person import retained_person_value
from executable_trug.record import read_record
from trugs_runner.author import Rail
from trugs_runner.nodes import Binding, File, approve, choose, tool, worker

ECHO = """import json, sys
request = json.load(sys.stdin)
response = {"step_protocol_version": 2, "invocation_token": request["invocation_token"],
            "result": request["input"]["task"], "evidence_refs": {}}
print(json.dumps({"step_protocol_version": 2, "invocation_token": request["invocation_token"],
                  "sequence": 0, "kind": "final", "response": response}))
"""
INPUTS = (Binding("task", "run_input"),)


# AGENT developer SHALL IMPLEMENT FUNCTION endpoint.
def endpoint(identity="act"):
    return File.text(identity + "-endpoint", "endpoints/" + identity + ".py", ECHO)


# AGENT developer SHALL IMPLEMENT FUNCTION checked.
def checked(graph):
    for command in (
        [sys.executable, "-m", "executable_trug", "check", str(graph)],
        ["trug", "validate", str(graph)],
    ):
        result = subprocess.run(command, capture_output=True, text=True, check=False)
        assert result.returncode == 0, result.stdout + result.stderr


# AGENT developer SHALL IMPLEMENT FUNCTION run_node.
def run_node(root, node, value, persons=()):
    routes = {
        (node.id, c.outcome): node.id if c.returning else c.outcome for c in node.cases
    }
    terminals = tuple(c.outcome for c in node.cases if not c.returning)
    built = Rail("single-node", (node,), routes, terminals).write(
        root / "install", samples=[]
    )
    graph = Path(built["graph"])
    checked(graph)
    run = root / "run"
    status = rail.start(graph, graph.parent, value, run, snapshot_store=root / "store")
    persons = iter(persons)
    pauses = 0
    for _ in range(20):
        if status["position"]["phase"] == "terminal":
            break
        status = rail.continue_run(run, status["head"])
        if status.get("pending_person"):
            pauses += 1
            status = rail.continue_run(
                run,
                status["head"],
                person_input={"source": "person", "value": next(persons)},
            )
    view = read_record(run, status["head"])
    assert view.position["phase"] == "terminal"
    observations = [e for e in view.entries if e["kind"] == "observation"]
    assert observations
    for observation in observations:
        member = observation["extensions"][NAMESPACE]
        supplied = retained_person_value(view.values, member["input_ref"])
        result = retained_person_value(view.values, member["output_ref"])
        assert supplied == {"task": value}
        assert set(supplied) == {b.name for b in node.inputs}
        Draft202012Validator.check_schema(node.output)
        # A rejection case deliberately records a value outside the tool's schema.
        if observation["data"]["node"] == node.id and node.action_kind != "tool":
            Draft202012Validator(node.output).validate(result)
    return view, observations, pauses


@pytest.mark.parametrize(
    "value,terminal", [("left", "left"), ("right", "right"), ("other", "refused")]
)
# AGENT SHALL VALIDATE RECORD test_worker_membership_and_declared_interface.
def test_worker_membership_and_declared_interface(tmp_path, value, terminal):
    node = worker(
        "act",
        endpoint(),
        inputs=INPUTS,
        output={"type": "string"},
        choices=("left", "right"),
    )
    view, observations, _ = run_node(tmp_path, node, value)
    assert view.position["cursor"] == terminal
    assert (
        retained_person_value(
            view.values, observations[0]["extensions"][NAMESPACE]["output_ref"]
        )
        == value
    )


@pytest.mark.parametrize(
    "value,bound,terminal,count",
    [(7, None, "valid", 1), ("wrong", None, "invalid", 1), (7, 2, "limit", 3)],
)
# AGENT SHALL VALIDATE RECORD test_tool_schema_and_bounded_returns.
def test_tool_schema_and_bounded_returns(tmp_path, value, bound, terminal, count):
    node = tool(
        "act", endpoint(), inputs=INPUTS, output={"type": "integer"}, bound=bound
    )
    view, observations, _ = run_node(tmp_path, node, value)
    assert view.position["cursor"] == terminal
    assert len(observations) == count
    for observation in observations:
        result = retained_person_value(
            view.values, observation["extensions"][NAMESPACE]["output_ref"]
        )
        assert result == value
        assert Draft202012Validator(node.output).is_valid(result) == (
            terminal != "invalid"
        )
    if bound:
        assert view.position["returns"] == {"act": bound}


@pytest.mark.parametrize(
    "persons,terminal",
    [
        (["ACCEPT"], "accept"),
        (["accept", "ACCEPT"], "accept"),
        (["DENY", None], "limit"),
    ],
)
# AGENT SHALL VALIDATE RECORD test_approve_exact_token_denial_bound_and_pause.
def test_approve_exact_token_denial_bound_and_pause(tmp_path, persons, terminal):
    node = approve("act", inputs=INPUTS, denials=2)
    view, observations, pauses = run_node(tmp_path, node, "text to review", persons)
    assert view.position["cursor"] == terminal
    assert pauses == len(persons)
    results = [
        retained_person_value(view.values, e["extensions"][NAMESPACE]["output_ref"])
        for e in observations
    ]
    assert results == persons
    assert view.position["returns"] == ({"act": 1} if len(persons) == 2 else {})


@pytest.mark.parametrize(
    "person,terminal",
    [("GO", "proceed"), ("END", "end"), ("go", "refused"), (None, "refused")],
)
# AGENT SHALL VALIDATE RECORD test_choose_exact_finite_map.
def test_choose_exact_finite_map(tmp_path, person, terminal):
    node = choose("act", inputs=INPUTS, choices={"proceed": "GO", "end": "END"})
    view, observations, pauses = run_node(tmp_path, node, "choice context", [person])
    assert view.position["cursor"] == terminal
    assert pauses == 1
    assert (
        retained_person_value(
            view.values, observations[0]["extensions"][NAMESPACE]["output_ref"]
        )
        == person
    )


# AGENT SHALL VALIDATE RECORD test_page_bytes_pins_samples_and_runner_composition.
def test_page_bytes_pins_samples_and_runner_composition(tmp_path):
    fixture = Path(__file__).parent / "fixtures/node-library"
    page = fixture / "page.py"
    lines = page.read_text().splitlines()
    assert len(lines) <= 80 and max(map(len, lines)) <= 100
    builds = []
    for name in ("first", "second"):
        directory = tmp_path / name
        result = subprocess.run(
            [sys.executable, str(page), str(directory)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stderr
        files = {
            p.relative_to(directory).as_posix(): p.read_bytes()
            for p in directory.rglob("*")
            if p.is_file()
        }
        builds.append(files)
    committed = {
        p.relative_to(fixture / "generated").as_posix(): p.read_bytes()
        for p in (fixture / "generated").rglob("*")
        if p.is_file()
    }
    assert builds[0] == builds[1] == committed
    graph = tmp_path / "first/rail.json"
    checked(graph)
    pinned = subprocess.run(
        [sys.executable, "-m", "executable_trug", "pin", str(graph)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert pinned.returncode == 0, pinned.stdout + pinned.stderr
    checked(graph)
    run = tmp_path / "run"
    status = rail.start(
        graph, graph.parent, "ok", run, snapshot_store=tmp_path / "store"
    )
    for _ in range(5):
        if status["position"]["phase"] == "terminal":
            break
        status = rail.continue_run(run, status["head"])
    view = read_record(run, status["head"])
    assert (
        view.position["phase"] == "terminal" and view.position["cursor"] == "finished"
    )
    observations = [e for e in view.entries if e["kind"] == "observation"]
    assert [e["data"]["node"] for e in observations] == ["work", "custom"]
    for observation in observations:
        member = observation["extensions"][NAMESPACE]
        assert retained_person_value(view.values, member["input_ref"]) == {"task": "ok"}
        assert retained_person_value(view.values, member["output_ref"]) == "ok"
    samples = json.loads((graph.parent / "samples.json").read_text())
    from executable_trug import authoring

    assert authoring.test_samples(graph, samples)["passed"]
    assert os.environ.get("PYTHONDONTWRITEBYTECODE") == "1"


# AGENT SHALL VALIDATE RECORD test_custom_node_binds_captured_data_state_and_run_input.
def test_custom_node_binds_captured_data_state_and_run_input(tmp_path):
    from trugs_runner.nodes import Case, Node
    from trugs_runner.nodes.interface import schema_valid

    inputs = (
        Binding("task", "run_input", ("task",)),
        Binding("prior", "state", ("prior",)),
        Binding("config", "data", ("limit",), definition="config"),
    )
    output = {"type": "object", "required": ["task", "prior", "config"]}
    body = ECHO.replace('request["input"]["task"]', 'request["input"]')
    node = Node(
        "custom",
        "program",
        File.text("endpoint", "endpoint.py", body),
        inputs,
        output,
        (Case("finished", schema_valid("result", output)),),
        files=(File.text("config", "config.json", '{"limit": 3}\n'),),
    )
    built = Rail(
        "binding-sources",
        (node,),
        {("custom", "finished"): "finished"},
        ("finished",),
        state={"prior": "recorded task"},
        state_rules={"prior": {"schema": {"type": "string"}, "merge": "replace"}},
    ).write(tmp_path / "install", samples=[])
    graph = Path(built["graph"])
    checked(graph)
    run = tmp_path / "run"
    status = rail.start(
        graph,
        graph.parent,
        {"task": "new task", "extra": "omitted"},
        run,
        snapshot_store=tmp_path / "store",
    )
    status = rail.continue_run(run, status["head"])
    view = read_record(run, status["head"])
    assert view.position["phase"] == "terminal"
    observation = next(e for e in view.entries if e["kind"] == "observation")
    member = observation["extensions"][NAMESPACE]
    expected = {"task": "new task", "prior": "recorded task", "config": 3}
    assert retained_person_value(view.values, member["input_ref"]) == expected
    result = retained_person_value(view.values, member["output_ref"])
    assert result == expected
    Draft202012Validator(node.output).validate(result)
