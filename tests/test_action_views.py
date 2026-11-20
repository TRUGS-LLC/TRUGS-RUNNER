# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""PR4 presentation and resource boundaries; model routing is never exposed."""

import sys
from dataclasses import replace
from pathlib import Path

import pytest
from test_actions_v2 import action_fixture, action_properties, write_action
from test_bindings import compiled

from executable_trug import snapshot
from executable_trug.identity import bytes_sha256
from executable_trug.json_codec import dumps
from executable_trug.process import collect_process
from executable_trug.program import available_routes, load_program
from executable_trug.runner import prepare_action_supply
from executable_trug.views import action_presentations, surface_resources


def test_agent_view_excludes_control_identity_and_unbound_values(tmp_path):
    program, node = compiled(tmp_path, "model")
    driver = {
        "run_id": "private-run",
        "head": {"sequence": 8},
        "intent": "private-intent",
        "evidence_dir": "/private/path",
        "halt_reason": "private-halt",
    }
    views = action_presentations(
        program,
        node,
        {"returns": {}, "steps": 99},
        "question",
        {"count": 2, "secret": "unbound-value"},
        driver=driver,
    )
    assert views["agent"] == {
        "step": {"id": "act", "operation": None},
        "program": "endpoint",
        "input": {"data": 7, "state": 2, "run_input": "question"},
        "instructions": {
            "skills": {"skill": "skill instructions"},
            "instruction_files": {"prompt": "prompt instructions"},
        },
        "prompt": None,
        "response_contract": None,
    }
    raw = dumps(views["agent"])
    for secret in (
        "private-",
        "unbound-value",
        "done",
        "gate",
        "not_enforced",
        "digest",
        str(tmp_path),
    ):
        assert secret not in raw
    assert views["person"] is None
    assert views["driver"]["run_id"] == "private-run"
    assert (
        views["driver"]["capability"]["digest"]
        == program.capabilities["endpoint"].digest
    )
    assert views["driver"]["available_routes"] == {"done": "done"}
    assert views["driver"]["unenforced_controls"][0]["status"] == "not_enforced"
    supply = prepare_action_supply(
        program,
        node,
        {"returns": {}},
        "question",
        {"count": 2},
        definition_root=tmp_path,
        artifact_root=tmp_path / "output",
        runner_root=Path(__file__).resolve().parents[1] / "src",
        driver=driver,
    )
    assert supply["launch_content"] is None
    assert supply["presentations"]["agent"] == views["agent"]
    assert "resources" not in supply["presentations"]["program"]


@pytest.mark.parametrize("kind", ["program", "person", "model"])
@pytest.mark.parametrize(
    "count,expected", [(0, ["retry"]), (1, ["limit"]), (2, ["accept"])]
)
def test_all_presentations_share_available_routes(tmp_path, kind, count, expected):
    program, node = compiled(tmp_path, kind)
    field = {"source": "runner_evidence", "path": ["return_counts", "act"]}
    cases = [
        {
            "id": "retry",
            "outcome": "retry",
            "edge": "retry-edge",
            "predicate": {"equals": {"field": field, "constant": {"value": 0}}},
        },
        {
            "id": "limit",
            "outcome": "limit",
            "edge": "limit-edge",
            "predicate": {"equals": {"field": field, "constant": {"value": 1}}},
        },
        {
            "id": "accept",
            "outcome": "accept",
            "edge": "accept-edge",
            "predicate": {"otherwise": True},
        },
    ]
    node = replace(
        node,
        bound=1,
        returning=frozenset({"retry"}),
        routes={"retry": "act", "limit": "stopped", "accept": "done"},
        action=replace(node.action, gate={"cases": cases}),
    )
    views = action_presentations(
        program, node, {"returns": {"act": count}}, "q", {"count": 3}
    )
    assert views["driver"]["allowed_outcomes"] == sorted(expected)
    if kind == "model":
        assert "allowed_outcomes" not in views["program"]
    else:
        assert views["program"]["allowed_outcomes"] == sorted(expected)
    if kind == "person":
        assert views["person"]["allowed_outcomes"] == sorted(expected)
        assert views["agent"] is None
    else:
        assert "allowed_outcomes" not in views["agent"]


# AGENT developer SHALL VALIDATE RECORD admitted_default_limit_across_bound_states.
@pytest.mark.parametrize("kind", ["program", "model", "person"])
def test_admitted_default_limit_across_bound_states(tmp_path, kind):
    from executable_trug.gates import evaluate_gate

    entry, root, document = action_fixture(tmp_path, kind)
    action_properties(document)["bound"] = 1
    route = next(e for e in document["edges"] if e.get("id") == "route")
    route.update(id="limit-edge", properties={"on": "limit"})
    document["edges"].append(
        {
            "id": "retry-edge",
            "from_id": "act",
            "to_id": "act",
            "relation": "RETURNS_TO",
            "properties": {"on": "retry"},
        }
    )
    field = {"source": "runner_evidence", "path": ["return_counts", "act"]}
    gate = next(n for n in document["nodes"] if n["id"] == "gate")
    gate["properties"]["route_gate"]["cases"] = [
        {
            "id": "retry",
            "outcome": "retry",
            "edge": "retry-edge",
            "predicate": {"equals": {"field": field, "constant": {"value": 0}}},
        },
        {
            "id": "limit",
            "outcome": "limit",
            "edge": "limit-edge",
            "predicate": {"otherwise": True},
        },
    ]
    if kind == "model":
        # PR10 requires a whole-content check on both the return and limit path.
        from test_model_admission import full_check

        cases = gate["properties"]["route_gate"]["cases"]
        cases[0]["predicate"] = {"all": [cases[0]["predicate"], full_check()]}
        cases[1]["predicate"] = {
            "all": [
                {
                    "schema_valid": {
                        "field": field,
                        "schema": {"value": {"type": "integer", "minimum": 1}},
                    }
                },
                full_check(),
            ]
        }
    write_action(entry, document)
    program = load_program(entry, root, actions_v2=True)
    node = program.nodes["act"]
    assert node.returning == {"retry"}
    for count, expected in ((0, "retry"), (1, "limit"), (2, "limit")):
        position = {"returns": {"act": count}}
        assert available_routes(node, position) == {expected}
        selected = evaluate_gate(
            node.action,
            {
                "runner_evidence": {"return_counts": {"act": count}},
                "result": 7,
                "input": {"data": 7},
                "pre_state": {"count": 3},
                "post_state": {"count": 3},
            },
            {expected + "-edge"},
            {"retry-edge", "limit-edge"},
        )
        assert selected.route_outcome == expected
        views = action_presentations(program, node, position, "q", {"count": 3})
        assert views["driver"]["available_routes"] == {expected: node.routes[expected]}
        assert views["driver"]["allowed_outcomes"] == [expected]
        if kind == "model":
            for view in ("agent", "program"):
                assert "allowed_outcomes" not in views[view]
                assert "available_routes" not in views[view]
        else:
            assert views["program"]["allowed_outcomes"] == [expected]
        if kind == "person":
            assert views["person"]["allowed_outcomes"] == [expected]


def test_definition_and_runner_import_resources_stay_distinct(tmp_path):
    entry, installed, document = action_fixture(tmp_path / "installed")
    sdk_root = Path(__file__).resolve().parents[1] / "src"
    (installed / "helper.py").write_text("VALUE = 'captured'\n")
    (installed / "capabilities").mkdir()
    script = installed / "capabilities/action.py"
    script.write_text(
        "import helper, executable_trug, json, sys; "
        "print(json.dumps([helper.VALUE, executable_trug.__file__, sys.dont_write_bytecode]))\n"
    )
    endpoint = next(n for n in document["nodes"] if n["id"] == "endpoint")
    endpoint["properties"] = {
        "path": "capabilities/action.py",
        "digest": bytes_sha256(script.read_bytes()),
    }
    helper = dict(next(n for n in document["nodes"] if n["id"] == "file"))
    helper.update(
        id="helper",
        properties={
            "path": "helper.py",
            "digest": bytes_sha256((installed / "helper.py").read_bytes()),
        },
    )
    document["nodes"].append(helper)
    document["nodes"][0]["contains"].append("helper")
    action_properties(document)["command_surface"]["files"] = [
        "file",
        "helper",
        {"run_artifact": "output", "path": "reports/result.json"},
    ]
    write_action(entry, document)
    published = snapshot.publish_snapshot(
        snapshot.capture_snapshot(entry, installed, tmp_path / "store", actions_v2=True)
    )
    root = published.snapshot_store / published.snapshot_id / "tree"
    program = published.programs[published.manifest["entry_rail"]]
    node = program.nodes["act"]
    # A moving installation is never the captured import source.
    (installed / "helper.py").write_text("VALUE = 'installed'\n")
    script.write_text("raise RuntimeError('installed endpoint invoked')\n")
    supply = prepare_action_supply(
        program,
        node,
        {"returns": {}},
        "q",
        {"count": 1},
        definition_root=root,
        artifact_root=tmp_path / "outputs",
        runner_root=sdk_root,
    )
    launch = supply["launch_content"]
    assert Path(launch["argv"][0]).is_absolute()
    assert launch["environment"]["PYTHONPATH"].split(":") == [str(root), str(sdk_root)]
    resources = launch["resources"]
    assert resources["definitions"]["files"] == {
        "file": str(root / "file.txt"),
        "helper": str(root / "helper.py"),
    }
    assert resources["run_artifacts"] == {
        "output": str(tmp_path / "outputs/reports/result.json")
    }
    assert not (tmp_path / "outputs").exists()
    capture = collect_process(
        launch["argv"],
        b"{}",
        env=launch["environment"],
        intent_digest="test",
        timeout_seconds=5,
        cwd=installed,
    )
    assert capture.diagnostics["exit_code"] == 0
    from executable_trug.json_codec import loads

    result = loads(capture.stdout.decode())
    assert result == ["captured", str(sdk_root / "executable_trug/__init__.py"), True]
    assert not list(root.rglob("__pycache__"))
    assert sys.executable == launch["argv"][0]


def test_artifact_supply_rejects_symlink_escape(tmp_path):
    program, node = compiled(tmp_path / "capture")
    output = tmp_path / "output"
    output.mkdir()
    (output / "escape").symlink_to(tmp_path)
    surface = node.action.command_surface | {
        "files": [{"run_artifact": "out", "path": "escape/file"}]
    }
    node = replace(node, action=replace(node.action, command_surface=surface))
    with pytest.raises(ValueError, match="escapes") as caught:
        surface_resources(program, node, tmp_path / "capture", output)
    assert caught.value.evidence["declaration"]["command_surface"] == surface
    assert caught.value.evidence["cause"]["message"] == str(caught.value)
    assert len(caught.value.evidence["citations"]) == 2


def test_deep_count_predicate_filters_without_recursion(tmp_path):
    _, node = compiled(tmp_path)
    predicate = {
        "equals": {
            "field": {"source": "runner_evidence", "path": ["return_counts", "act"]},
            "constant": {"value": 0},
        }
    }
    for _ in range(600):
        predicate = {"all": [predicate]}
    case = dict(node.action.gate["cases"][0], predicate=predicate)
    # This tests the pure projection helper; full graph identity admission has
    # its own existing SDK depth limit and is not a PR4 mechanism.
    node = replace(node, action=replace(node.action, gate={"cases": [case]}))
    assert available_routes(node, {"returns": {}}) == {"done"}
    assert available_routes(node, {"returns": {"act": 1}}) == set()


@pytest.mark.parametrize(
    "fault",
    [
        "adapter-name",
        "adapter-type",
        "adapter-nul",
        "adapter-map",
        "artifact-escape",
        "artifact-io",
        "instruction-utf8",
        "instruction-missing",
        "descriptor-utf8",
        "descriptor-json",
        "descriptor-duplicate",
        "descriptor-shape",
        "descriptor-missing",
        "resource-missing",
    ],
)
def test_supply_refusals_carry_declaration_cause_and_citations(
    tmp_path, fault, monkeypatch
):
    kind = "model" if fault.startswith("descriptor-") else "program"
    program, node = compiled(tmp_path / "capture", kind)
    action = node.action
    adapters = None
    output = tmp_path / "output"
    output.mkdir()
    if fault.startswith("adapter-"):
        adapters = {
            "adapter-name": {"API_KEY": "bad"},
            "adapter-type": {"EXECUTABLE_TRUG_AGENT": 3},
            "adapter-nul": {"EXECUTABLE_TRUG_AGENT": "bad\0value"},
            "adapter-map": 3,
        }[fault]
    elif fault.startswith("artifact-"):
        (output / "escape").symlink_to(tmp_path)
        if fault == "artifact-io":

            def unavailable(path, *args, **kwargs):
                raise OSError("artifact root unavailable")

            monkeypatch.setattr(Path, "resolve", unavailable)
        action = replace(
            action,
            command_surface=action.command_surface
            | {"files": [{"run_artifact": "out", "path": "escape/file"}]},
        )
    elif fault.startswith(("instruction-", "descriptor-")):
        identity = action.endpoint if kind == "model" else "skill"
        definitions = dict(action.definitions)
        if fault.endswith("missing"):
            definitions.pop(identity)
        else:
            definitions[identity] = {
                "instruction-utf8": b"\xff",
                "descriptor-utf8": b"\xff",
                "descriptor-json": b"{",
                "descriptor-duplicate": b'{"prompt":1,"prompt":2}',
                "descriptor-shape": b"[]",
            }[fault]
        action = replace(action, definitions=definitions)
    else:
        action = replace(
            action, command_surface=action.command_surface | {"tools": ["missing"]}
        )
    node = replace(node, action=action)
    with pytest.raises(ValueError) as caught:
        prepare_action_supply(
            program,
            node,
            {"returns": {}},
            "q",
            {"count": 1},
            definition_root=tmp_path / "capture",
            artifact_root=output,
            runner_root=tmp_path / "sdk",
            adapter_values=adapters,
        )
    evidence = caught.value.evidence
    assert evidence["declaration"]["action"] == "act"
    assert evidence["declaration"]["endpoint"] == action.endpoint
    assert evidence["declaration"]["command_surface"] == action.command_surface
    assert evidence["cause"]["type"]
    assert evidence["cause"]["message"] == str(caught.value)
    assert evidence["citations"] == [
        "SPEC/SPEC-261005-actions-gates-and-step-protocol.md §§5,8,11",
        "SPEC/SPEC-261002-driver-and-agent-views.md §§3–5",
    ]


def test_captured_readmitted_utf8_instruction_refusal_has_evidence(tmp_path):
    entry, installed, document = action_fixture(tmp_path / "installed")
    (installed / "skill.txt").write_bytes(b"\xff")
    skill = next(n for n in document["nodes"] if n["id"] == "skill")
    skill["properties"]["digest"] = bytes_sha256(b"\xff")
    write_action(entry, document)
    published = snapshot.publish_snapshot(
        snapshot.capture_snapshot(entry, installed, tmp_path / "store", actions_v2=True)
    )
    readmitted = snapshot.readmit_snapshot(
        published.snapshot_store, published.snapshot_id, actions_v2=True
    )
    program = readmitted.programs[readmitted.manifest["entry_rail"]]
    with pytest.raises(ValueError) as caught:
        action_presentations(program, program.nodes["act"], {}, "q", {"count": 1})
    assert caught.value.evidence["declaration"]["definition"] == "skill"
    assert caught.value.evidence["declaration"]["action"] == "act"
    assert caught.value.evidence["cause"] == {
        "type": "UnicodeDecodeError",
        "message": str(caught.value),
        "encoding": "utf-8",
        "start": 0,
        "end": 1,
    }
    assert len(caught.value.evidence["citations"]) == 2
    assert caught.value.__cause__.__class__ is UnicodeDecodeError
