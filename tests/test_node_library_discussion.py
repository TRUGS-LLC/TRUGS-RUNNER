# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Run the smallest admitted discussion and check each role's recorded interface."""

import json
import runpy
import subprocess
import sys
from functools import partial
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from support.scripted_model import ScriptedModel

from executable_trug import rail
from executable_trug.actions_record import NAMESPACE
from executable_trug.person import retained_person_value
from executable_trug.record import read_record
from trugs_runner.nodes import File, Node

FIXTURE = Path(__file__).parent / "fixtures/node-library"
D1, D2, D3 = ({"text": "draft " + str(i)} for i in (1, 2, 3))
SUMMARY = {"text": "reviewed summary"}
FEEDBACK = {"person_input": "revise the opening", "content": D1}
ROUNDS = [FEEDBACK, {"person_input": "DENY", "content": D2}]
DEFAULT_EVENTS = [
    ("draft", {"task": "write a note", "review": []}, D1, 0),
    ("evaluate", {"draft": D1}, "revise the opening", 1),
    ("draft", {"task": "write a note", "review": FEEDBACK}, D2, 1),
    ("evaluate", {"draft": D2}, "DENY", 2),
    ("summary", {"rounds": ROUNDS}, SUMMARY, 2),
    ("pause", {"summary": SUMMARY}, "ACCEPT", 2),
]


# AGENT developer SHALL IMPLEMENT FUNCTION declared_rail.
def declared_rail(**kwargs):
    page = runpy.run_path(str(FIXTURE / "discussion_page.py"))
    return page["discussion_rail"](**kwargs)


# AGENT developer SHALL IMPLEMENT FUNCTION script_bytes.
def script_bytes(declared, events, target):
    nodes = {n.id: n for n in declared.nodes}
    rows = []
    for identity, supplied, result, _ in events:
        node = nodes[identity]
        if identity != target:
            continue
        descriptor = json.loads(node.endpoint.content)
        rows.append(
            {
                "requested_model": node.surface["model"],
                "request": {
                    "step": {"id": identity, "operation": None},
                    "program": node.endpoint.id,
                    "input": supplied,
                    "instructions": {"skills": {}, "instruction_files": {}},
                    "prompt": descriptor["prompt"],
                    "response_contract": descriptor["response_contract"],
                },
                "status": "ok",
                "reported_model": node.surface["model"],
                "transport": "final",
                "token_usage": {"input": 3, "output": 1},
                "raw": json.dumps(
                    {
                        "step_protocol_version": 2,
                        "invocation_token": "$TOKEN",
                        "result": result,
                        "evidence_refs": {},
                    }
                ),
            }
        )
    return (json.dumps({"rows": rows}, sort_keys=True, indent=2) + "\n").encode()


# AGENT developer SHALL IMPLEMENT FUNCTION checked.
def checked(graph):
    for command in (
        [sys.executable, "-m", "executable_trug", "check", str(graph)],
        ["trug", "validate", str(graph)],
    ):
        result = subprocess.run(command, capture_output=True, text=True, check=False)
        assert result.returncode == 0, result.stdout + result.stderr


# AGENT developer SHALL IMPLEMENT FUNCTION run_discussion.
def run_discussion(root, declared, graph, events, terminal):
    checked(graph)
    nodes = {n.id: n for n in declared.nodes}
    assert all(isinstance(n, Node) for n in nodes.values())
    run = root / "run"
    status = rail.start(
        graph, graph.parent, "write a note", run, snapshot_store=root / "store"
    )
    stubs = {
        identity: ScriptedModel(script=identity + "-script")
        for identity in ("draft", "summary")
    }

    def _adapter(requested, request, token, action):
        return stubs[action.id](requested, request, token, action)

    for identity, supplied, result, rounds in events:
        assert status["position"]["cursor"] == identity
        if nodes[identity].action_kind == "person":
            pending = rail.continue_run(run, status["head"], _model_adapter=_adapter)
            assert pending["pending_person"]["input"] == supplied
            assert pending["head"] == status["head"]
            stopped = read_record(run, pending["head"])
            assert stopped.position["cursor"] == identity
            assert pending["discussion"]["completed_rounds"] == (
                rounds - 1 if identity == "evaluate" else rounds
            )
            status = rail.continue_run(
                run,
                pending["head"],
                person_input={"source": "person", "value": result},
                _model_adapter=_adapter,
            )
        else:
            status = rail.continue_run(run, status["head"], _model_adapter=_adapter)
    view = read_record(run, status["head"])
    assert view.position["phase"] == "terminal"
    assert view.position["cursor"] == terminal
    observations = [e for e in view.entries if e["kind"] == "observation"]
    assert len(observations) == len(events)
    model_calls = 0
    for observation, (identity, supplied, result, rounds) in zip(
        observations, events, strict=True
    ):
        node = nodes[identity]
        member = observation["extensions"][NAMESPACE]
        value = partial(retained_person_value, view.values)
        assert observation["data"]["node"] == identity
        actual_input = value(member["input_ref"])
        assert actual_input == supplied
        assert set(actual_input) == {b.name for b in node.inputs}
        assert value(member["output_ref"]) == result
        Draft202012Validator.check_schema(node.output)
        Draft202012Validator(node.output).validate(result)
        evidence = value(member["runner_evidence_ref"])
        assert evidence["completed_rounds"] == rounds
        for binding in node.inputs:
            assert binding.path == ()
            if binding.source == "run_input":
                assert actual_input[binding.name] == "write a note"
            else:
                assert binding.source == "recorded"
                assert (
                    binding.selector
                    == {
                        "draft": "reviewed_input",
                        "evaluate": "latest_result",
                        "summary": "reviewed_rounds",
                        "pause": "latest_result",
                    }[identity]
                )
        if node.action_kind == "model":
            model_calls += 1
            calls = value(member["model_calls_ref"])
            assert calls["provenance"] == "scripted-local-test"
            assert calls["gateway"] is None
            assert calls["calls"][0]["reported_model"] == "offline-model"
    assert sum(stub.row for stub in stubs.values()) == model_calls
    return view


@pytest.mark.parametrize(
    "limit,events,terminal",
    [
        (2, [DEFAULT_EVENTS[0], ("evaluate", {"draft": D1}, "ACCEPT", 1)], "accepted"),
        (2, DEFAULT_EVENTS, "accepted"),
        (
            2,
            DEFAULT_EVENTS[:3]
            + [
                ("evaluate", {"draft": D2}, "ACCEPT", 2),
                (
                    "summary",
                    {"rounds": [FEEDBACK, {"person_input": "ACCEPT", "content": D2}]},
                    SUMMARY,
                    2,
                ),
                ("pause", {"summary": SUMMARY}, None, 2),
            ],
            "refused",
        ),
        (
            1,
            [
                DEFAULT_EVENTS[0],
                ("evaluate", {"draft": D1}, "DENY", 1),
                (
                    "summary",
                    {"rounds": [{"person_input": "DENY", "content": D1}]},
                    SUMMARY,
                    1,
                ),
                ("pause", {"summary": SUMMARY}, "ACCEPT", 1),
            ],
            "accepted",
        ),
        (
            2,
            DEFAULT_EVENTS[:-1]
            + [
                ("pause", {"summary": SUMMARY}, "DISCUSS", 2),
                (
                    "draft",
                    {
                        "task": "write a note",
                        "review": {"person_input": "DISCUSS", "content": SUMMARY},
                    },
                    D3,
                    0,
                ),
                ("evaluate", {"draft": D3}, "ACCEPT", 1),
            ],
            "accepted",
        ),
    ],
    ids=["early-accept", "denial-limit", "accept-limit-refuse", "one-round", "restart"],
)
# AGENT SHALL VALIDATE RECORD test_discussion_roles_feedback_limit_and_restart.
def test_discussion_roles_feedback_limit_and_restart(tmp_path, limit, events, terminal):
    declared = declared_rail(limit=limit, files={})
    source = File(
        "stub-source",
        "scripted-model.txt",
        (Path(__file__).parent / "support/scripted_model.py").read_bytes(),
    )
    files = {
        identity: (
            source,
            File(
                identity + "-script",
                identity + "-script.json",
                script_bytes(declared, events, identity),
            ),
        )
        for identity in ("draft", "summary")
    }
    declared = declared_rail(limit=limit, files=files)
    built = declared.write(tmp_path / "install", samples=[])
    run_discussion(tmp_path, declared, Path(built["graph"]), events, terminal)


# AGENT SHALL VALIDATE RECORD test_discussion_page_determinism_and_record.
def test_discussion_page_determinism_and_record(tmp_path):
    page = FIXTURE / "discussion_page.py"
    lines = page.read_text().splitlines()
    assert len(lines) <= 80 and max(map(len, lines)) <= 100
    expected = {
        p.relative_to(FIXTURE / "discussion-generated").as_posix(): p.read_bytes()
        for p in (FIXTURE / "discussion-generated").rglob("*")
        if p.is_file()
    }
    for directory in (tmp_path / "first", tmp_path / "second"):
        result = subprocess.run(
            [sys.executable, str(page), str(directory)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stderr
        actual = {
            p.relative_to(directory).as_posix(): p.read_bytes()
            for p in directory.rglob("*")
            if p.is_file()
        }
        assert actual == expected
    declared = declared_rail()
    for identity in ("draft", "summary"):
        assert (
            script_bytes(declared, DEFAULT_EVENTS, identity)
            == (FIXTURE / (identity + "-script.json")).read_bytes()
        )
    run_discussion(
        tmp_path, declared, tmp_path / "first/rail.json", DEFAULT_EVENTS, "accepted"
    )
