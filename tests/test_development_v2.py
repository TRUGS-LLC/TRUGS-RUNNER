# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""PR16 public v2 development lifecycle and independent application subruns."""

import importlib.util
import json
import shutil
import sys
from pathlib import Path

import pytest

from executable_trug import rail
from executable_trug.record import read_record

EXAMPLE = Path(__file__).resolve().parents[1] / "examples/development-orchestration"


ROLE_SPEC = importlib.util.spec_from_file_location(
    "development_role_domain", EXAMPLE / "capabilities/role_runtime.py"
)
ROLE_RUNTIME = importlib.util.module_from_spec(ROLE_SPEC)
ROLE_SPEC.loader.exec_module(ROLE_RUNTIME)


# AGENT developer SHALL IMPLEMENT FUNCTION runtime.
def runtime(root):
    sys.path.insert(0, str(root))
    spec = importlib.util.spec_from_file_location(
        "development_v2_runtime", root / "capabilities/orchestration_runtime.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.EXAMPLE_ROOT = root
    return module


# AGENT developer SHALL IMPLEMENT FUNCTION setup.
def setup(tmp_path):
    root = tmp_path / "example"
    shutil.copytree(EXAMPLE, root)
    run = tmp_path / "run"
    start = rail.start(
        root / "development-orchestration.trug.json",
        root,
        {
            "document": (root / "fixtures/project-valid.json").read_text(),
            "application_root": str(run),
        },
        run,
        snapshot_store=tmp_path / "store",
        actions_v2=True,
    )
    return root, run, start


# AGENT developer SHALL IMPLEMENT FUNCTION drive.
def drive(run, view):
    while view["position"]["phase"] == "running":
        view = rail.continue_run(run, view["head"])
        if view.get("pending_person"):
            break
    return view


@pytest.fixture(scope="module")
# AGENT developer SHALL IMPLEMENT FUNCTION composed.
def composed(tmp_path_factory):
    root, run, view = setup(tmp_path_factory.mktemp("composed"))
    return root, run, drive(run, view)


# AGENT developer SHALL IMPLEMENT FUNCTION test_development_v2_preserves_standalone_composed_domain_responses.
def test_development_v2_preserves_standalone_composed_domain_responses(
    tmp_path, composed
):
    root, run, view = composed
    state = read_record(run).state
    adapter = runtime(root)
    assert [x["role"] for x in state["workflow"]["trace"]] == list(adapter.ROLES)
    run_role, validate_response = ROLE_RUNTIME.run_role, ROLE_RUNTIME.validate_response

    workflow = adapter.initial_workflow(
        json.loads((root / "fixtures/project-valid.json").read_text())
    )
    for role in adapter.ROLES:
        request = adapter.make_role_request(role, workflow)
        expected = run_role(request, role)
        assert state["workflow"]["responses"][role] == expected
        validate_response(expected, request)
        workflow["responses"][role] = expected
    assert view["position"]["cursor"] == "owner_after_accept"
    # Exercise the migrated domain validation boundary with deep JSON and a
    # decoded surrogate, rather than only trusting matching good responses.
    from executable_trug.json_codec import clone, dumps

    spec = importlib.util.spec_from_file_location(
        "development_role_v2", root / "capabilities/role_runtime.py"
    )
    role_module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(role_module)
    request = json.loads((root / "fixtures/requests/discussion.json").read_text())
    nested = "λ😀"
    for _ in range(1100):
        nested = [nested]
    request["context"] = [{"id": "deep", "kind": "json", "value": nested}]
    loaded = role_module._rail_main(
        {
            "action_id": "load_request",
            "input": {"document": dumps(request), "expected_role": "discussion"},
        }
    )
    assert loaded["outcome"] == "request_loaded"
    bad = clone(
        expected
        if role == "discussion"
        else state["workflow"]["responses"]["discussion"]
    )
    bad["result"]["message"] = "\ud800"
    rejected = role_module._rail_main(
        {
            "action_id": "validate_response",
            "input": {"request": request, "response": bad},
        }
    )
    assert rejected["outcome"] == "response_invalid"
    assert rejected["state"]["error"]["kind"] == "response_invalid"

    for role in adapter.ROLES:
        standalone = tmp_path / ("standalone-" + role)
        encoded = (root / "fixtures/unicode" / (role + ".json")).read_text()
        started = rail.start(
            root / ("role-" + role + ".trug.json"),
            root,
            encoded,
            standalone,
            snapshot_store=tmp_path / "store",
            actions_v2=True,
        )
        drive(standalone, started)
        assert read_record(standalone).state["response"] == run_role(
            json.loads(encoded), role
        )


# AGENT developer SHALL IMPLEMENT FUNCTION test_development_owner_choices_are_exact_person_observations.
def test_development_owner_choices_are_exact_person_observations(tmp_path, composed):
    _root, original, view = composed
    run = tmp_path / "person"
    shutil.copytree(original, run)
    from executable_trug.actions_record import NAMESPACE
    from executable_trug.person import retained_person_value

    # The person supplies the exact authored value; case and whitespace matter.
    for supplied, terminal in (
        ("ACCEPT", "stopped"),
        ("accept ", "stopped"),
        ("accept", "accepted"),
    ):
        target = tmp_path / terminal / str(len(supplied))
        shutil.copytree(run, target)
        result = rail.continue_run(
            target, view["head"], person_input={"source": "person", "value": supplied}
        )
        record = read_record(target)
        assert result["position"]["cursor"] == terminal
        observation = next(
            e for e in reversed(record.entries) if e["kind"] == "observation"
        )
        assert (
            retained_person_value(
                record.values, observation["extensions"][NAMESPACE]["output_ref"]
            )
            == supplied
        )
        intent = next(e for e in reversed(record.entries) if e["kind"] == "step_intent")
        assert retained_person_value(record.values, intent["data"]["request_ref"])[
            "person_submission"
        ] == {
            "source": "person",
            "value": supplied,
        }


# AGENT developer SHALL IMPLEMENT FUNCTION test_development_subrun_reuse_reverifies_binding_input_and_head.
def test_development_subrun_reuse_reverifies_binding_input_and_head(
    composed, monkeypatch
):
    root, run, _view = composed
    adapter = runtime(root)
    workflow = read_record(run).state["workflow"]
    from executable_trug import runner
    from executable_trug.json_codec import clone
    from executable_trug.record import head_of

    reads, snapshots = [], []
    original_read = adapter._child_state
    original_binding = runner.readmit_binding

    def observe_read(locator, expected=adapter._UNSUPPLIED_HEAD):
        result = original_read(locator, expected)
        reads.append((locator, expected, result))
        return result

    def observe_binding(binding, **options):
        snapshots.append(binding)
        return original_binding(binding, **options)

    monkeypatch.setattr(adapter, "_child_state", observe_read)
    monkeypatch.setattr(runner, "readmit_binding", observe_binding)
    adapter.verify_workflow(workflow, run)
    assert len(reads) == len(snapshots) == 7
    for entry, (locator, expected, state), binding in zip(
        workflow["trace"], reads, snapshots
    ):
        source = read_record(locator)
        assert expected == entry["child_head"] == source.head
        assert binding == source.entries[0]["data"]["program"]
        assert state["word"] == source.input
        assert state["state"]["response"] == workflow["responses"][entry["role"]]

    # Repeating the same application request reuses the terminal role run.
    prefix = adapter.initial_workflow(workflow["project"])
    child = run / "roles/01-discussion"
    before = read_record(child)
    _, reused, _ = adapter.run_child_role("discussion", prefix, run)
    assert reused["responses"]["discussion"] == before.state["response"]
    assert read_record(child).head == before.head
    prefix["project"]["objective"] += " revised"
    with pytest.raises(ValueError, match="different request"):
        adapter.run_child_role("discussion", prefix, run)

    # A saved earlier head is distinct from the current terminal head.
    with pytest.raises(ValueError, match="head differs from current head"):
        adapter._child_state(child, head_of(before.entries[0]))

    # The projection comparison retains scalar types, including bool versus int.
    typed = clone(workflow)
    typed["responses"]["recommend"]["result"]["confidence_percent"] = 92.0
    with pytest.raises(ValueError, match="projection differs"):
        adapter.verify_workflow(typed, run)
    assert adapter._canonical(True) != adapter._canonical(1)
    assert adapter._canonical(1) != adapter._canonical(1.0)


# AGENT developer SHALL IMPLEMENT FUNCTION test_development_v2_next_role_reuses_deep_response.
def test_development_v2_next_role_reuses_deep_response(tmp_path):
    from executable_trug.json_codec import dumps, loads

    adapter = runtime(EXAMPLE)
    project = json.loads((EXAMPLE / "fixtures/project-valid.json").read_text())
    nested = {"leaf": "valid scalar λ😀"}
    for _ in range(1100):
        nested = [nested]
    project["specifications"][0]["check"].update(kind="manual_review", expected=nested)
    workflow = adapter.initial_workflow(project)
    root = tmp_path / "application"
    for role in adapter.ROLES[:5]:
        _, workflow, _ = adapter.run_child_role(role, workflow, root)
    spec = read_record(root / "roles/05-spec")
    assert spec.entries[0]["data"]["step_protocol_version"] == 2
    # Python 3.14 moved some recursion accounting to the C stack. Use the
    # Python 3.11 default too, without raising either runtime's ambient limit.
    original_limit = sys.getrecursionlimit()
    try:
        sys.setrecursionlimit(1000)
        result = adapter._parent_rail_main(
            {
                "action_id": "code",
                "input": {"workflow": workflow, "application_root": str(root)},
            }
        )
    finally:
        sys.setrecursionlimit(original_limit)
    assert result["outcome"] == "unmeasurable_specification"
    code = read_record(root / "roles/06-code")
    assert code.entries[0]["data"]["step_protocol_version"] == 2
    request = loads(code.input)
    consumed = request["input"]["contract"]["items"][0]["check"]["expected"]
    assert dumps(consumed) == dumps(nested)
    for _ in range(1100):
        consumed = consumed[0]
    assert consumed == {"leaf": "valid scalar λ😀"}
    assert read_record(root / "roles/05-spec").head == spec.head


# AGENT developer SHALL IMPLEMENT FUNCTION test_development_bound_context_matches_actual_role_reads.
def test_development_bound_context_matches_actual_role_reads(composed):
    root, run, _view = composed
    adapter = runtime(root)
    workflow = adapter.initial_workflow(read_record(run).state["workflow"]["project"])
    from test_record_start import value

    from executable_trug.json_codec import loads

    for entry in read_record(run).state["workflow"]["trace"]:
        role = entry["role"]
        record = read_record(run / entry["child_run"])
        request = loads(record.input)
        assert request == adapter.make_role_request(role, workflow)
        assert [item["id"] for item in request["context"]] == (
            ["role:discussion"] if role == "recommend" else []
        )
        for intent in (e for e in record.entries if e["kind"] == "step_intent"):
            supplied = value(record, intent["data"]["request_ref"])
            assert (
                set(supplied["input"])
                == {
                    "load_request": {"document", "expected_role"},
                    "execute_role": {"request", "expected_role"},
                    "validate_response": {"request", "response"},
                }[intent["data"]["node"]]
            )
            if "request" in supplied["input"]:
                assert supplied["input"]["request"] == request
        workflow["responses"][role] = record.state["response"]


# AGENT developer SHALL IMPLEMENT FUNCTION test_development_adapter_is_not_native_coordination.
def test_development_adapter_is_not_native_coordination(composed):
    _root, run, _view = composed
    parent = read_record(run)
    assert parent.position["steps"] == 9
    assert not (run / "children").exists()
    ids = {parent.head["run_id"]}
    for entry in parent.state["workflow"]["trace"]:
        record = read_record(run / entry["child_run"])
        created = record.entries[0]["data"]
        assert created["step_protocol_version"] == 2
        assert created["parent"] is None
        assert "parent_intent" not in created
        assert record.head["run_id"] not in ids
        ids.add(record.head["run_id"])
        assert record.position["steps"] == 3
    assert len(ids) == 8
    assert all(e["kind"] != "child" for e in parent.entries)


@pytest.mark.parametrize(
    "role",
    ("discussion", "recommend", "propose", "feasibility", "spec", "code", "audit"),
)
# AGENT developer SHALL IMPLEMENT FUNCTION test_development_documented_role_command.
def test_development_documented_role_command(tmp_path, role):
    import os
    import subprocess

    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "development_orchestration",
            "role",
            role,
            "--input",
            str(EXAMPLE / "fixtures/requests" / (role + ".json")),
            "--run-dir",
            str(tmp_path / "role"),
        ],
        env={
            "PYTHONPATH": os.pathsep.join(
                (str(EXAMPLE.parents[1] / "src"), str(EXAMPLE))
            ),
            "PYTHONDONTWRITEBYTECODE": "1",
        },
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    run_role = ROLE_RUNTIME.run_role

    assert json.loads(result.stdout) == run_role(
        json.loads((EXAMPLE / "fixtures/requests" / (role + ".json")).read_text()), role
    )


# AGENT developer SHALL IMPLEMENT FUNCTION test_development_documented_pause_then_later_accept.
def test_development_documented_pause_then_later_accept(tmp_path):
    import os
    import subprocess

    root = tmp_path / "installed"
    shutil.copytree(EXAMPLE, root)
    command = [
        sys.executable,
        "-m",
        "development_orchestration",
        "orchestrate",
        "--input",
        str(root / "fixtures/project-valid.json"),
        "--run-dir",
        str(tmp_path / "composed"),
    ]
    environment = {
        "PYTHONPATH": os.pathsep.join((str(EXAMPLE.parents[1] / "src"), str(root))),
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    paused = subprocess.run(
        command,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert paused.returncode == 3, paused.stdout + paused.stderr
    head = json.loads(paused.stdout)["head"]
    repeated = subprocess.run(
        command,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert repeated.returncode == 3
    assert json.loads(repeated.stdout)["head"] == head
    continued = subprocess.run(
        command + ["--owner-decision", "accept"],
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert continued.returncode == 0, continued.stdout + continued.stderr
    terminal = json.loads(continued.stdout)
    assert terminal["cursor"] == "accepted"
    assert terminal["steps"] == 10
    assert len(terminal["workflow"]["trace"]) == 7
    again = subprocess.run(
        command,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert again.returncode == 0
    assert json.loads(again.stdout)["head"] == terminal["head"]


@pytest.mark.parametrize(
    "role",
    ("discussion", "recommend", "propose", "feasibility", "spec", "code", "audit"),
)
# AGENT developer SHALL IMPLEMENT FUNCTION test_development_v2_wrong_role_is_typed.
def test_development_v2_wrong_role_is_typed(tmp_path, role):
    other = "code" if role != "code" else "discussion"
    request = (EXAMPLE / "fixtures/requests" / (other + ".json")).read_text()
    run = tmp_path / "run"
    view = rail.start(
        EXAMPLE / ("role-" + role + ".trug.json"),
        EXAMPLE,
        request,
        run,
        snapshot_store=tmp_path / "store",
        actions_v2=True,
    )
    drive(run, view)
    record = read_record(run)
    assert record.position["cursor"] == "invalid_request"
    assert record.state["error"]["kind"] == "invalid_request"


@pytest.mark.parametrize(
    "fixture",
    sorted((EXAMPLE / "fixtures/buildability").glob("*.json")),
    ids=lambda p: p.stem,
)
# AGENT developer SHALL IMPLEMENT FUNCTION test_development_v2_buildability_preserved.
def test_development_v2_buildability_preserved(tmp_path, fixture):
    run_role = ROLE_RUNTIME.run_role

    request = json.loads(fixture.read_text())
    expected = run_role(request, "code")
    run = tmp_path / "run"
    view = rail.start(
        EXAMPLE / "role-code.trug.json",
        EXAMPLE,
        json.dumps(request),
        run,
        snapshot_store=tmp_path / "store",
        actions_v2=True,
    )
    drive(run, view)
    record = read_record(run)
    assert record.state["response"] == expected
    assert record.position["cursor"] == expected["result"]["buildability"].lower()
    assert record.state["response"]["result"]["changes"] == []


@pytest.mark.parametrize(
    "choice,expected",
    [
        ("repair", "repair_requested"),
        ("stop", "stopped"),
        ("replan", "replan_requested"),
    ],
)
# AGENT developer SHALL IMPLEMENT FUNCTION test_development_v2_owner_dispositions_and_skip.
def test_development_v2_owner_dispositions_and_skip(tmp_path, choice, expected):
    import os
    import subprocess

    project = json.loads((EXAMPLE / "fixtures/project-valid.json").read_text())
    project["explore"] = False
    if choice == "replan":
        project["environment"]["authority"] = []
    source = tmp_path / "project.json"
    source.write_text(json.dumps(project))
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "development_orchestration",
            "orchestrate",
            "--input",
            str(source),
            "--run-dir",
            str(tmp_path / "run"),
            "--owner-decision",
            choice,
        ],
        env={
            "PYTHONPATH": os.pathsep.join(
                (str(EXAMPLE.parents[1] / "src"), str(EXAMPLE))
            ),
            "PYTHONDONTWRITEBYTECODE": "1",
        },
        capture_output=True,
        check=False,
        text=True,
        timeout=120,
    )
    assert result.returncode == 21, result.stdout + result.stderr
    output = json.loads(result.stdout)
    assert output["cursor"] == expected
    from executable_trug.actions_record import NAMESPACE
    from executable_trug.person import retained_person_value

    record = read_record(tmp_path / "run")
    observation = next(
        e for e in reversed(record.entries) if e["kind"] == "observation"
    )
    assert (
        retained_person_value(
            record.values, observation["extensions"][NAMESPACE]["output_ref"]
        )
        == choice
    )
    order = [item["role"] for item in output["workflow"]["trace"]]
    assert order == (
        ["propose", "feasibility", "spec", "code"]
        if choice == "replan"
        else ["propose", "feasibility", "spec", "code", "audit"]
    )


@pytest.mark.parametrize("surrogate", (False, True))
# AGENT developer SHALL IMPLEMENT FUNCTION test_development_v2_deep_wire_values.
def test_development_v2_deep_wire_values(tmp_path, surrogate):
    from executable_trug.json_codec import dumps

    request = json.loads((EXAMPLE / "fixtures/requests/discussion.json").read_text())
    nested = "\ud800" if surrogate else "λ😀"
    for _ in range(1100):
        nested = [nested]
    request["context"] = [{"id": "deep", "kind": "json", "value": nested}]
    run = tmp_path / "run"
    view = rail.start(
        EXAMPLE / "role-discussion.trug.json",
        EXAMPLE,
        dumps(request, ensure_ascii=True),
        run,
        snapshot_store=tmp_path / "store",
        actions_v2=True,
    )
    drive(run, view)
    record = read_record(run)
    assert record.position["cursor"] == (
        "invalid_request" if surrogate else "completed"
    )
    if surrogate:
        assert record.state["error"]["kind"] == "invalid_request"
    else:
        value = record.state["request"]["context"][0]["value"]
        for _ in range(1100):
            value = value[0]
        assert value == "λ😀"


# AGENT developer SHALL IMPLEMENT FUNCTION test_development_retained_assertions_are_unchanged.
def test_development_retained_assertions_are_unchanged():
    import ast

    from record_compare import verified_fixture

    tests = EXAMPLE.parents[1] / "tests"
    originals = verified_fixture(tests / "fixtures/pr16-development-v1")
    source = originals["reference/test_development_orchestration.py.txt"].decode()
    original = {
        node.name: ast.dump(node)
        for node in ast.parse(source).body
        if isinstance(node, ast.FunctionDef) and node.name.startswith("test_")
    }
    retained = {
        node.name: ast.dump(node)
        for node in ast.parse(
            (
                tests / "fixtures/pr18-v1-tests/test_development_orchestration.py.txt"
            ).read_text()
        ).body
        if isinstance(node, ast.FunctionDef) and node.name.startswith("test_")
    }
    assert retained == original
    ledger = json.loads((tests / "development-v2-ledger.json").read_text())
    assert ledger["retained_tests"] == list(original)


@pytest.mark.parametrize("invalid_project", (False, True))
# AGENT developer SHALL IMPLEMENT FUNCTION test_development_v2_typed_parent_failures.
def test_development_v2_typed_parent_failures(tmp_path, invalid_project):
    project = json.loads((EXAMPLE / "fixtures/project-valid.json").read_text())
    if invalid_project:
        del project["subject"]
    else:
        project["discussion"] = {}
    run = tmp_path / "run"
    view = rail.start(
        EXAMPLE / "development-orchestration.trug.json",
        EXAMPLE,
        {"document": json.dumps(project), "application_root": str(run)},
        run,
        snapshot_store=tmp_path / "store",
        actions_v2=True,
    )
    drive(run, view)
    record = read_record(run)
    assert record.position["cursor"] == "halted"
    if not invalid_project:
        failure = record.state["child_failure"]
        assert failure["role"] == "discussion"
        assert failure["terminal"] == "role_failed"
        assert failure["error"]["kind"] == "role_failed"
        assert failure["error"]["message"]
    assert record.state["workflow"].get("trace", []) == []


@pytest.mark.parametrize("case", ("invalid-payload", "audit-refused", "audit-wrong"))
# AGENT developer SHALL IMPLEMENT FUNCTION test_development_v2_role_failures_and_audit.
def test_development_v2_role_failures_and_audit(tmp_path, case):
    role = "discussion" if case == "invalid-payload" else "audit"
    request = json.loads((EXAMPLE / "fixtures/requests" / (role + ".json")).read_text())
    if case == "invalid-payload":
        request["input"] = {}
        terminal = "role_failed"
    elif case == "audit-refused":
        request["input"]["independence_asserted"] = False
        terminal = "refused"
    else:
        request["input"]["candidate_changes"] = []
        terminal = "repair_required"
    run = tmp_path / "run"
    view = rail.start(
        EXAMPLE / ("role-" + role + ".trug.json"),
        EXAMPLE,
        json.dumps(request),
        run,
        snapshot_store=tmp_path / "store",
        actions_v2=True,
    )
    drive(run, view)
    record = read_record(run)
    assert record.position["cursor"] == terminal
    if case == "invalid-payload":
        assert record.state["error"]["kind"] == terminal
    else:
        assert record.state["response"] == ROLE_RUNTIME.run_role(request, role)


# AGENT developer SHALL IMPLEMENT FUNCTION test_development_builders_reproduce_shipped_files.
def test_development_builders_reproduce_shipped_files(tmp_path):
    import os
    import subprocess

    root = tmp_path / "example"
    shutil.copytree(EXAMPLE, root)
    for script in ("build_graphs.py", "build_fixtures.py"):
        subprocess.run(
            [sys.executable, str(root / "tools" / script)],
            env={
                "PYTHONPATH": str(EXAMPLE.parents[1] / "src"),
                "PYTHONDONTWRITEBYTECODE": "1",
                "PATH": os.environ.get("PATH", ""),
            },
            check=True,
            capture_output=True,
            text=True,
        )
    names = list(EXAMPLE.glob("*.trug.json")) + [EXAMPLE / "role-registry.json"]
    names += list((EXAMPLE / "descriptors").glob("*.json")) + list(
        (EXAMPLE / "fixtures").rglob("*.json")
    )
    for source in names:
        assert (
            root / source.relative_to(EXAMPLE)
        ).read_bytes() == source.read_bytes(), source


@pytest.mark.parametrize("parent", (False, True))
# AGENT developer SHALL IMPLEMENT FUNCTION test_development_nontext_document_is_typed.
def test_development_nontext_document_is_typed(tmp_path, parent):
    run = tmp_path / "run"
    graph = (
        "development-orchestration.trug.json" if parent else "role-discussion.trug.json"
    )
    value = {"document": {}, "application_root": str(run)} if parent else 123
    view = rail.start(
        EXAMPLE / graph,
        EXAMPLE,
        value,
        run,
        snapshot_store=tmp_path / "store",
        actions_v2=True,
    )
    drive(run, view)
    record = read_record(run)
    assert record.position["cursor"] == ("halted" if parent else "invalid_request")
    if not parent:
        assert record.state["error"]["kind"] == "invalid_request"
