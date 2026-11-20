# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""PR4 frozen BINDS selection, including real captured supply."""

from dataclasses import replace

import pytest
from test_actions_v2 import action_fixture

from executable_trug.bindings import BindingError, select_inputs
from executable_trug.json_codec import dumps
from executable_trug.program import load_program
from executable_trug.runner import prepare_action_supply


def compiled(tmp_path, kind="program"):
    entry, root, _ = action_fixture(tmp_path, kind)
    program = load_program(entry, root, actions_v2=True)
    return program, program.nodes["act"]


def test_empty_selected_and_unresolved_bindings(tmp_path):
    program, node = compiled(tmp_path)
    action = node.action
    assert select_inputs(replace(action, bindings=()), "secret", {"count": 8}) == {}
    state = {"count": [None, {"nested": "é"}], "unbound": "private"}
    selected = select_inputs(action, "question", state)
    assert selected == {"data": 7, "state": state["count"], "run_input": "question"}
    selected["state"][1]["nested"] = "changed"
    assert state["count"][1]["nested"] == "é"
    for missing in ({}, {"unbound": "private"}):
        with pytest.raises(BindingError) as caught:
            select_inputs(action, "question", missing)
        assert caught.value.reason == "binding_unresolved"
        assert caught.value.evidence["binding"]["id"] == "bind-state"
        assert caught.value.evidence["cause"]
        assert len(caught.value.evidence["citations"]) == 2
    assert select_inputs(action, None, {"count": None}) == {
        "data": 7,
        "state": None,
        "run_input": None,
    }
    # The cursor supply builder cannot bypass selection or silently launch.
    with pytest.raises(BindingError):
        prepare_action_supply(
            program,
            node,
            {"returns": {}},
            "question",
            {},
            definition_root=tmp_path,
            artifact_root=tmp_path / "out",
            runner_root=tmp_path / "sdk",
        )


@pytest.mark.parametrize(
    "raw", [None, b"invalid", b'{"value":1,"value":2}', b'"scalar"', b"\xff"]
)
def test_invalid_captured_data_refuses_without_installation_fallback(tmp_path, raw):
    _, node = compiled(tmp_path)
    definitions = dict(node.action.definitions)
    if raw is None:
        definitions.pop("file")
    else:
        definitions["file"] = raw
    (tmp_path / "file.txt").write_text('{"value":99}')
    with pytest.raises(BindingError) as caught:
        select_inputs(replace(node.action, definitions=definitions), "q", {"count": 1})
    assert caught.value.evidence["binding"]["from_id"] == "file"


@pytest.mark.parametrize(
    "path", [["values", 1, "name"], [], ["values", 9], ["values", "0"]]
)
def test_captured_field_selection_is_type_exact(tmp_path, path):
    _, node = compiled(tmp_path)
    edge = dict(node.action.bindings[0])
    edge["properties"] = edge["properties"] | {"path": path}
    data = {"values": [{"secret": "hidden"}, {"name": "selected"}]}
    action = replace(
        node.action, bindings=(edge,), definitions={"file": dumps(data).encode()}
    )
    if path in (["values", 9], ["values", "0"]):
        with pytest.raises(BindingError):
            select_inputs(action, "ignored", {})
    else:
        assert select_inputs(action, "ignored", {}) == {
            "data": data if not path else "selected"
        }


def test_deep_binding_selection_retains_stack_independence(tmp_path):
    _, node = compiled(tmp_path)
    data = "é"
    for _ in range(1200):
        data = [data]
    edge = dict(node.action.bindings[0])
    edge["properties"] = edge["properties"] | {"path": [0] * 1200}
    action = replace(
        node.action, bindings=(edge,), definitions={"file": dumps(data).encode()}
    )
    assert select_inputs(action, None, {}) == {"data": "é"}


# AGENT developer SHALL IMPLEMENT FUNCTION run_pr4_mutations.
def run_pr4_mutations():
    """python tests/test_bindings.py --mutations; controls and runtime failures.

    Every copy lives under TMPDIR. Remove each copy after retaining its logs;
    do not leave recursive source copies for the repository compliance scanner.
    """
    import json
    import os
    import shutil
    import subprocess
    import sys
    import tempfile
    from pathlib import Path

    repo = Path(__file__).resolve().parents[1]
    scratch = Path(tempfile.mkdtemp(prefix="pr4-mutations-"))
    selection = "test_empty_selected_and_unresolved_bindings"
    environment = "test_environment_has_only_declared_adapter_values"
    routes = "test_all_presentations_share_available_routes"
    imports = "test_definition_and_runner_import_resources_stay_distinct"
    mutations = [
        (
            "whole-state-fallback",
            selection,
            "bindings.py",
            "    selected = {}",
            "    selected = clone(pre_state) if not action.bindings else {}",
        ),
        (
            "missing-as-null",
            selection,
            "bindings.py",
            '            raise BindingError(edge, "selected field missing or incompatible path")',
            "            value = None",
        ),
        (
            "ambient-environment",
            environment,
            "process.py",
            "    env = {} if adapter_values is None else dict(adapter_values)",
            "    env = dict(os.environ) | ({} if adapter_values is None else dict(adapter_values))",
        ),
        (
            "ambient-with-validation-disabled",
            environment,
            "process.py",
            '    env["PYTHONCOERCECLOCALE"] = "0"',
            '    env = dict(os.environ) | env\n    env["PYTHONCOERCECLOCALE"] = "0"',
        ),
        (
            "driver-forwarded-to-model",
            "test_agent_view_excludes_control_identity_and_unbound_values",
            "views.py",
            '"agent": clone(task) if action.kind != "person" else None,',
            '"agent": clone(driver_view) if action.kind != "person" else None,',
        ),
        (
            "program-raw-routes",
            routes,
            "views.py",
            'else clone(task) | {"allowed_outcomes": routes}',
            'else clone(task) | {"allowed_outcomes": sorted(node.routes)}',
        ),
        (
            "person-raw-routes",
            routes,
            "views.py",
            'clone(task) | {"allowed_outcomes": routes} if action.kind == "person" else None',
            'clone(task) | {"allowed_outcomes": sorted(node.routes)} if action.kind == "person" else None',
        ),
        (
            "unfiltered-route-counts",
            routes,
            "program.py",
            "if node.action is not None:\n        from .gates import evaluate_predicate",
            "if False:\n        from .gates import evaluate_predicate",
        ),
        (
            "unconditional-default-route",
            "test_admitted_default_limit_across_bound_states",
            "program.py",
            "default_possible = not any(match is True for match in matches)",
            "default_possible = True",
        ),
        (
            "missing-runner-import",
            imports,
            "process.py",
            "os.pathsep.join((str(definition_root), str(runner_root)))",
            "str(definition_root)",
        ),
        (
            "installed-definition-lookup",
            imports,
            "process.py",
            "os.pathsep.join((str(definition_root), str(runner_root)))",
            'os.pathsep.join((str(definition_root.parent / "installed"), str(runner_root)))',
        ),
    ]
    for field, before, after in [
        ("declaration", '"declaration": declaration,', '"declaration": {},'),
        (
            "cause",
            '"cause": {"type": type(cause).__name__, "message": str(cause)},',
            '"cause": {},',
        ),
        (
            "citations",
            '"SPEC/SPEC-261005-actions-gates-and-step-protocol.md §§5,8,11",',
            '"unrelated specification",',
        ),
    ]:
        mutations.append(
            (
                "supply-evidence-" + field,
                (
                    "test_supply_refusals_carry_declaration_cause_and_citations or "
                    "test_artifact_supply_rejects_symlink_escape"
                ),
                "bindings.py",
                before,
                after,
            )
        )
    results = []
    try:
        for name, test, file, before, after in mutations:
            copy = scratch / name
            shutil.copytree(
                repo / "src", copy / "src", ignore=shutil.ignore_patterns("__pycache__")
            )
            (copy / "tests").mkdir()
            for source in (repo / "tests").glob("*.py"):
                shutil.copyfile(source, copy / "tests" / source.name)
            env = dict(
                os.environ, PYTHONPATH=str(copy / "src"), PYTHONDONTWRITEBYTECODE="1"
            )
            env.pop("PYTEST_ADDOPTS", None)
            command = [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "tests/test_bindings.py",
                "tests/test_action_views.py",
                "tests/test_process_diagnostics.py",
                "-k",
                test,
                "--basetemp=" + str(copy / "temp"),
            ]
            control = subprocess.run(
                command, cwd=copy, env=env, capture_output=True, text=True, check=False
            )
            (scratch / (name + ".control.log")).write_text(
                control.stdout + control.stderr
            )
            if control.returncode != 0:
                raise RuntimeError(f"positive control failed: {name}; {scratch}")
            path = copy / "src/executable_trug" / file
            source = path.read_text()
            if source.count(before) != 1:
                raise RuntimeError(f"mutation target not unique: {name}; {scratch}")
            path.write_text(source.replace(before, after))
            mutant = subprocess.run(
                command, cwd=copy, env=env, capture_output=True, text=True, check=False
            )
            output = mutant.stdout + mutant.stderr
            (scratch / (name + ".mutant.log")).write_text(output)
            killed = (
                mutant.returncode == 1
                and "FAILED tests/" in output
                and "ERROR collecting" not in output
            )
            results.append(
                {
                    "mutation": name,
                    "test": test,
                    "control_exit": control.returncode,
                    "mutant_exit": mutant.returncode,
                    "killed": killed,
                }
            )
            print(json.dumps(results[-1]), flush=True)
            # Published test snapshots are immutable; restore directory write
            # permission only inside this disposable copy before removing it.
            for directory, _, _ in os.walk(copy):
                Path(directory).chmod(0o700)
            shutil.rmtree(copy)
        (scratch / "report.json").write_text(json.dumps({"results": results}, indent=2))
        print("Mutation logs: " + str(scratch), flush=True)
        return 0 if all(result["killed"] for result in results) else 1
    except BaseException:
        print("Incomplete mutation evidence: " + str(scratch), flush=True)
        raise


if __name__ == "__main__":
    import sys

    if sys.argv[1:] != ["--mutations"]:
        raise SystemExit("usage: python tests/test_bindings.py --mutations")
    raise SystemExit(run_pr4_mutations())


def test_other_binding_supply_errors_retain_declaration_and_cause(tmp_path):
    _, node = compiled(tmp_path)
    edge = dict(node.action.bindings[0])
    edge["properties"] = edge["properties"] | {"source": "unavailable"}
    action = replace(node.action, bindings=(edge,))
    with pytest.raises(ValueError) as caught:
        select_inputs(action, "q", {})
    assert caught.value.evidence["declaration"]["bindings"] == [edge]
    assert caught.value.evidence["cause"] == {
        "type": "KeyError",
        "message": "'unavailable'",
    }
    assert len(caught.value.evidence["citations"]) == 2
