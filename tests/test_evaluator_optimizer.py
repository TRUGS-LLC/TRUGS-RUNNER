# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Read bounded person feedback and offline model calls from ordinary records."""

import json
import subprocess
import sys
from pathlib import Path

from support.scripted_model import ScriptedModel

from executable_trug import rail
from executable_trug.actions_record import NAMESPACE
from executable_trug.person import retained_person_value
from executable_trug.record import read_record

PATTERN = Path(__file__).resolve().parents[1] / "patterns/evaluator-optimizer"
GRAPH = PATTERN / "rail.trug.json"


# AGENT developer SHALL IMPLEMENT FUNCTION entries.
def entries(view, kind):
    return [entry for entry in view.entries if entry["kind"] == kind]


# AGENT developer SHALL IMPLEMENT FUNCTION retained.
def retained(view, entry, field):
    return retained_person_value(view.values, entry["extensions"][NAMESPACE][field])


# AGENT developer SHALL IMPLEMENT FUNCTION run_sample.
def run_sample(root, index, graph=GRAPH):
    samples = json.loads((graph.parent / "samples.json").read_text())
    scripts = json.loads((graph.parent / "offline/scenarios.json").read_text())
    sample = samples[index]
    name = scripts["sample_names"][index]
    adapters = {
        identity: ScriptedModel(script=name + "-" + identity + "-script")
        for identity in ("draft", "summary")
    }

    # AGENT developer SHALL IMPLEMENT FUNCTION adapter.
    def adapter(requested, request, token, action):
        return adapters[action.id](requested, request, token, action)

    document = json.loads(graph.read_text())
    limit = document["nodes"][0]["properties"]["discussion_limit"]
    assert limit == 3
    run = root / "run"
    status = rail.start(
        graph, graph.parent, sample["input"], run, snapshot_store=root / "store"
    )
    supplied = iter(sample["person_inputs"])
    for _ in range(40):
        if status["position"]["phase"] != "running":
            break
        status = rail.continue_run(run, status["head"], _model_adapter=adapter)
        if not status.get("pending_person"):
            continue
        paused = read_record(run, status["head"])
        identity = paused.position["cursor"]
        assert identity in ("evaluate", "pause")
        assert len(entries(paused, "observation")) == len(entries(paused, "transition"))
        # A retained person stop has no new observation or model call on polling.
        before = {identity: stub.row for identity, stub in adapters.items()}
        again = rail.continue_run(run, status["head"], _model_adapter=adapter)
        assert again["head"] == status["head"]
        assert {identity: stub.row for identity, stub in adapters.items()} == before
        assert read_record(run, again["head"]).position == paused.position
        assert again["pending_person"] == status["pending_person"]
        submission = next(supplied, None)
        if submission is None:
            break
        # A new client adapter resumes at the captured script row, without a socket.
        for identity, row in before.items():
            adapters[identity] = ScriptedModel(script=name + "-" + identity + "-script")
            adapters[identity].row = row
        status = rail.continue_run(
            run, status["head"], person_input=submission, _model_adapter=adapter
        )
    else:
        raise AssertionError("discussion did not stop within the expected steps")
    assert next(supplied, None) is None
    for identity, stub in adapters.items():
        script = graph.parent / ("offline/" + name + "-" + identity + "-script.json")
        assert stub.row == len(json.loads(script.read_text())["rows"])
    view = read_record(run, status["head"])
    assert view.position["cursor"] == sample["expected_cursor"]
    stop = (
        "person_input_required"
        if status.get("pending_person") is not None
        else view.position["halt_reason"]
    )
    assert stop == sample["expected_stop_reason"]
    assert view.position["phase"] == (
        "terminal" if sample["expected_stop_reason"] is None else "running"
    )
    transitions = entries(view, "transition")
    assert [entry["data"]["outcome"] for entry in transitions] == sample[
        "expected_routes"
    ]
    observations = entries(view, "observation")
    assert [entry["data"]["node"] for entry in observations] == [
        entry["data"]["node"] for entry in entries(view, "step_intent")
    ]
    assert len(observations) == len(transitions)
    rounds, review, pairs, latest, person_index, calls = 0, [], [], None, 0, 0
    for observation, transition in zip(observations, transitions, strict=True):
        identity = observation["data"]["node"]
        actual_input = retained(view, observation, "input_ref")
        result = retained(view, observation, "output_ref")
        outcome = transition["data"]["outcome"]
        if identity == "draft":
            assert rounds < limit
            assert actual_input == {"task": sample["input"], "review": review}
            assert outcome == "review"
        elif identity == "evaluate":
            assert actual_input == {"draft": latest}
            assert result == sample["person_inputs"][person_index]["value"]
            person_index += 1
            rounds += 1
            review = {"person_input": result, "content": latest}
            pairs.append(review)
            expected = "accept" if result == "ACCEPT" else "deny"
            assert outcome == expected + ("_limit" if rounds == limit else "")
        elif identity == "summary":
            assert rounds == limit
            assert actual_input == {"rounds": pairs}
            assert outcome == "review"
        else:
            assert identity == "pause" and rounds == limit
            assert actual_input == {"summary": latest}
            assert result == sample["person_inputs"][person_index]["value"]
            person_index += 1
            assert outcome == (
                "accept"
                if result == "ACCEPT"
                else "restart"
                if result == "DISCUSS"
                else "refuse"
            )
        evidence = retained(view, observation, "runner_evidence_ref")
        assert evidence["completed_rounds"] == rounds
        assert 0 <= rounds <= limit
        if identity in ("draft", "summary"):
            assert isinstance(result, dict) and isinstance(result["text"], str)
            model = retained(view, observation, "model_calls_ref")
            assert model["provenance"] == "scripted-local-test"
            assert model["gateway"] is None
            call = model["calls"][0]
            request = retained_person_value(view.values, call["request_ref"])
            assert request["input"] == actual_input
            assert call["reported_model"] == "offline-model"
            calls += 1
            latest = result
        if identity == "pause" and outcome == "restart":
            review = {"person_input": result, "content": latest}
            rounds, pairs = 0, []
    assert calls == sum(stub.row for stub in adapters.values())
    if status.get("discussion"):
        assert status["discussion"]["completed_rounds"] == rounds
    if status.get("pending_person"):
        assert status["pending_person"]["input"] == (
            {"draft": latest}
            if view.position["cursor"] == "evaluate"
            else {"summary": latest}
        )
    return view, status, stop


# AGENT SHALL VALIDATE RECORD test_feedback_limits_restarts_and_every_gate_from_records.
def test_feedback_limits_restarts_and_every_gate_from_records(tmp_path):
    scripts = json.loads((PATTERN / "offline/scenarios.json").read_text())
    assert (PATTERN / "offline/stub-source.txt").read_bytes() == (
        Path(__file__).parent / "support/scripted_model.py"
    ).read_bytes()
    samples = json.loads((PATTERN / "samples.json").read_text())
    assert samples == scripts["samples"]
    selected, terminals, stops = set(), set(), set()
    for index, name in enumerate(scripts["sample_names"]):
        view, _, stop = run_sample(tmp_path / name, index)
        selected.update(
            entry["extensions"][NAMESPACE]["selected_edge"]
            for entry in entries(view, "transition")
        )
        if view.position["phase"] == "terminal":
            terminals.add(view.position["cursor"])
        if stop:
            stops.add((view.position["cursor"], stop))
    document = json.loads(GRAPH.read_text())
    assert selected == {
        edge["id"]
        for edge in document["edges"]
        if edge["relation"] in ("ROUTES", "RETURNS_TO")
    }
    assert terminals == {"accepted", "ended"}
    assert stops == {
        ("evaluate", "person_input_required"),
        ("pause", "person_input_required"),
    }


# AGENT SHALL VALIDATE RECORD test_page_bytes_dimensions_validators_and_generated_run.
def test_page_bytes_dimensions_validators_and_generated_run(tmp_path):
    page = PATTERN / "rail.py"
    lines = page.read_text().splitlines()
    assert len(lines) <= 80 and max(map(len, lines)) <= 100
    expected = {
        path.relative_to(PATTERN).as_posix(): path.read_bytes()
        for path in (
            GRAPH,
            PATTERN / "samples.json",
            *(PATTERN / "endpoints").glob("*"),
            *(PATTERN / "offline").glob("*"),
        )
    }
    graphs = [GRAPH]
    for name in ("first", "second"):
        destination = tmp_path / name
        result = subprocess.run(
            [sys.executable, str(page), str(destination)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        actual = {
            path.relative_to(destination).as_posix(): path.read_bytes()
            for path in destination.rglob("*")
            if path.is_file()
        }
        assert actual == expected
        graphs.append(destination / GRAPH.name)
    for graph in graphs:
        for command in (
            [sys.executable, "-m", "executable_trug", "check", str(graph)],
            ["trug", "validate", str(graph)],
        ):
            result = subprocess.run(
                command, capture_output=True, text=True, check=False
            )
            assert result.returncode == 0, result.stdout + result.stderr
    view, _, _ = run_sample(tmp_path / "regenerated-run", 1, graphs[1])
    assert view.position["cursor"] == "accepted"
