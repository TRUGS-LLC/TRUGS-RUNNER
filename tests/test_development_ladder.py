"""Rung-three exits, fixed fixtures and user commands."""

import json
import subprocess

import pytest
from ladder_v2 import EXAMPLE, advance, drive, install, module, record, response, start

from executable_trug.program import load_program
from executable_trug.record_schema import RecordError


# AGENT developer SHALL IMPLEMENT FUNCTION exit_runs.
@pytest.fixture(scope="module")
def exit_runs(tmp_path_factory):
    completed = {}

    # AGENT developer SHALL IMPLEMENT FUNCTION run_scenario.
    def run_scenario(schedule):
        if schedule not in completed:
            # F3: every shipped scenario runs with the development builder disabled.
            def disable_builder(document, root):
                (root / "tools/build_rail.py").write_text(
                    "raise AssertionError('builder invoked during run')\n"
                )

            run, view, root = start(
                tmp_path_factory.mktemp(schedule), schedule, edit=disable_builder
            )
            final = drive(run, view)
            completed[schedule] = run, final, root
        return completed[schedule]

    return run_scenario


# AGENT SHALL VALIDATE RECORD test_person_exits.
def test_person_exits(exit_runs, tmp_path):
    import shutil

    from executable_trug import rail
    from executable_trug.gates import json_equal

    run, pause, root = exit_runs("human")
    verified = module("verify", root).verify(run)
    assert verified["phase"] == "running" and verified["terminal"] == "human"
    assert verified["human"]["input_recorded"] is False
    shown = dict(pause["pending_person"])
    shown.pop("head")
    assert json_equal(verified["human"]["shown"], shown)
    for index, (answer, terminal) in enumerate(
        [("DISCUSS", "discussion_requested"), ("STOP", "stopped"), (None, "denied")]
    ):
        branch = tmp_path / str(index)
        shutil.copytree(run, branch)
        final = rail.continue_run(
            branch, pause["head"], person_input={"source": "person", "value": answer}
        )
        checked = module("verify", root).verify(branch)
        assert final["position"]["cursor"] == checked["terminal"] == terminal
        assert checked["phase"] == "terminal" and checked["feasibility_steps"] == 1
        assert len(checked["audits"]) == 6
        assert json_equal(checked["human"]["shown"], shown)
        assert checked["human"]["input_recorded"] is True
        assert json_equal(checked["human"]["input"], answer)
        assert checked["human"]["exit"] == checked["human"]["terminal"] == terminal


@pytest.mark.parametrize(
    "schedule,terminal,audits",
    [
        ("first", "accepted", 1),
        ("later", "accepted", 2),
        ("third", "accepted", 3),
        ("after-feasibility", "accepted", 4),
        ("sixth", "accepted", 6),
        ("human", "human", 6),
    ],
)
# AGENT SHALL VALIDATE RECORD test_record_only_scenarios.
def test_record_only_scenarios(exit_runs, schedule, terminal, audits):
    run, final, root = exit_runs(schedule)
    assert final["position"]["cursor"] == terminal
    assert final["position"]["steps"] == 2 * audits + (audits > 3)
    verified = module("verify", root).verify(run)
    assert verified["terminal"] == terminal
    assert verified["feasibility_steps"] == (1 if audits > 3 else 0)
    assert [audit["node"] for audit in verified["audits"]] == [
        f"audit{number}" for number in range(1, audits + 1)
    ]


# AGENT SHALL VALIDATE RECORD test_code_gate_invalid.
def test_code_gate_invalid(tmp_path):
    # Supply one invalid result before the installation is captured.
    def invalid_result(document, root):
        path = root / "code.py"
        source = path.read_text()
        path.write_text(
            source.replace(
                "    emit(request, result,",
                "    result = dict(result, cycle=99)\n    emit(request, result,",
            )
        )

    run, view, root = start(tmp_path, edit=invalid_result)
    final = drive(run, view)
    assert final["position"]["cursor"] == "invalid"
    assert final["position"]["steps"] == 1
    verified = module("verify", root).verify(run)
    assert verified["terminal"] == "invalid"
    assert verified["feasibility_steps"] == 0


# AGENT SHALL VALIDATE RECORD test_feasibility_gate_invalid.
def test_feasibility_gate_invalid(tmp_path):
    def invalid_result(document, root):
        path = root / "feasibility.py"
        path.write_text(
            path.read_text().replace(
                "    emit(request, result,",
                "    result['findings']['audit1']['failed_tests'] = []\n    emit(request, result,",
            )
        )

    run, view, root = start(tmp_path, edit=invalid_result)
    final = drive(run, view)
    assert final["position"]["cursor"] == "invalid"
    assert final["position"]["steps"] == 7
    verified = module("verify", root).verify(run)
    assert verified["terminal"] == "invalid"
    assert verified["feasibility_steps"] == 1


# AGENT SHALL VALIDATE RECORD test_unmatched_report_stops.
def test_unmatched_report_stops(tmp_path):
    def unmatched_report(document, root):
        path = root / "audit.py"
        source = path.read_text()
        path.write_text(
            source.replace(
                "    emit(request, result,",
                "    result['report']['test_ids'][0] = 'unmatched.test'\n    emit(request, result,",
            )
        )

    run, view, root = start(tmp_path, edit=unmatched_report)
    view = advance(run, view)
    with pytest.raises(RecordError, match="gate_result_invalid"):
        advance(run, view)
    rec = record(run)
    offered = response(rec, "audit1")["result"]["report"]
    rows = [
        row
        for name in ("reports.json", "failing-reports.json")
        for row in json.loads((root / name).read_text())["measurements"]
    ]
    verified = module("verify", root).verify(run)
    assert verified["phase"] == "halted"
    assert verified["halt_reason"] == "gate_result_invalid"
    assert verified["feasibility_steps"] == 0
    assert offered not in rows
    assert rec.position["phase"] == "halted"
    assert rec.position["cursor"] == "audit1"
    assert rec.position["halt_reason"] == "gate_result_invalid"
    assert not any(
        e["kind"] == "transition" and e["data"]["from"] == "audit1" for e in rec.entries
    )


# AGENT SHALL VALIDATE RECORD test_builder_is_development_only.
def test_builder_is_development_only(exit_runs):
    from executable_trug.snapshot import readmit_snapshot

    fence(EXAMPLE, EXAMPLE.parents[1] / "src")
    for name in ("first", "later", "human", "after-feasibility", "sixth"):
        run, final, _ = exit_runs(name)
        assert final["position"]["cursor"] in {"accepted", "human"}
    rec = record(run)
    binding = rec.entries[0]["data"]["program"]
    captured = readmit_snapshot(
        binding["snapshot_store"], binding["snapshot_id"], actions_v2=True
    )
    assert all("build_rail" not in item["path"] for item in captured.manifest["files"])


# AGENT SHALL VALIDATE RECORD test_candidate_checks.
def test_candidate_checks(tmp_path):
    _, root = install(tmp_path)
    protocol = module("protocol", root)
    pack, catalogue = protocol.check_sources(root)
    for name in ("P", "T", "N"):
        measured = module("audit", root).measure(
            catalogue["entries"][name], pack, tmp_path / name, 60
        )
        assert measured["summary"] == catalogue["summaries"][name]
        assert len(measured["test_ids"]) == 18
        assert measured["stdout"] and measured["stderr"] is not None


# AGENT SHALL VALIDATE RECORD test_builder_matches_committed_rail.
def test_builder_matches_committed_rail(tmp_path):
    graph, _ = install(tmp_path, rebuild=True)
    assert graph.read_bytes() == (EXAMPLE / "ladder.trug.json").read_bytes()
    for name in (
        "candidates.json",
        "cycle-data.json",
        "reports.json",
        "failing-reports.json",
        "fixture-pack.json",
        "limits.json",
        "human.json",
    ):
        assert (graph.parent / name).read_bytes() == (EXAMPLE / name).read_bytes()


# AGENT SHALL VALIDATE RECORD test_builder_earlier_rungs.
@pytest.mark.parametrize("rung,steps,audits", [(1, 6, 3), (2, 13, 6)])
def test_builder_earlier_rungs(tmp_path, rung, steps, audits):
    from executable_trug import rail

    graph, root = install(tmp_path, rebuild=True, rung=rung)
    run = tmp_path / "run"
    view = rail.start(
        graph,
        root,
        {"schedule": "human"},
        run,
        snapshot_store=tmp_path / "store",
        actions_v2=True,
    )
    final = drive(run, view)
    assert final["position"]["cursor"] == "exhausted"
    assert final["position"]["steps"] == steps
    verified = module("verify", root).verify(run)
    assert verified["terminal"] == "exhausted"
    assert len(verified["audits"]) == audits
    assert verified["feasibility_steps"] == (rung == 2)


# AGENT SHALL VALIDATE RECORD test_readme_commands.
def test_readme_commands(tmp_path, exit_runs):
    import os
    import re
    import shutil

    root = tmp_path / "repository"
    shutil.copytree(EXAMPLE, root / "examples/development-ladder")
    blocks = re.findall(
        r"```sh\n(.*?)```", (EXAMPLE / "README.md").read_text(), re.DOTALL
    )
    env = {"PATH": os.environ["PATH"], "PYTHONPATH": str(EXAMPLE.parents[1] / "src")}
    completed = subprocess.run(
        ["/bin/sh", "-c", blocks[0]],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr + completed.stdout
    views = [json.loads(line) for line in completed.stdout.splitlines()]
    assert len(views) == 4
    for view, cursor in zip(views[:3], ("code1", "audit1", "accepted")):
        assert view["position"]["cursor"] == cursor
    assert views[3]["terminal"] == "accepted"
    run, pause, _ = exit_runs("human")
    scratch = tmp_path / "human-demo"
    scratch.mkdir()
    shutil.copytree(run, scratch / "ladder-demo")
    (scratch / "ladder-head.json").write_text(json.dumps(pause["head"]))
    env["LADDER_SCRATCH"] = str(scratch)
    for block, expected in [(blocks[1], "human"), (blocks[2], "discussion_requested")]:
        result = subprocess.run(
            ["/bin/sh", "-c", block],
            cwd=root,
            env=env,
            check=True,
            capture_output=True,
            text=True,
        )
        view = json.loads(result.stdout)
        assert view["position"]["cursor"] == expected
        if expected == "human":
            assert view["head"] == pause["head"]
            assert view["pending_person"] == pause["pending_person"]
            assert "programme_state" not in view
    subprocess.run(["/bin/sh", "-c", blocks[3].strip()], cwd=root, env=env, check=True)
    assert (root / "examples/development-ladder/ladder.trug.json").read_bytes() == (
        EXAMPLE / "ladder.trug.json"
    ).read_bytes()


# AGENT developer SHALL IMPLEMENT FUNCTION fence.
def fence(root, source_root):
    import ast
    from pathlib import Path

    doc = json.loads((root / "ladder.trug.json").read_text())

    # AGENT developer SHALL IMPLEMENT FUNCTION mentions.
    def mentions(value):
        return "build_rail" in json.dumps(value) or "builder" in json.dumps(value)

    # F1: the authored rail offers the listed actions without the builder.
    for node in doc["nodes"]:
        props = node["properties"]
        if node["type"] == "ENDPOINT":
            assert not mentions(props), "builder capability fence"
        if "command_surface" in props:
            assert not mentions(props["command_surface"]), (
                "builder command surface fence"
            )
        if "path" in props:
            assert not mentions(props["path"]), "builder captured file fence"
            text = (root / props["path"]).read_text()
            if props["path"].endswith(".json"):
                assert not mentions(json.loads(text)), "builder descriptor fence"
    for edge in doc["edges"]:
        if edge["relation"] == "BINDS":
            assert not mentions(edge), "builder binding fence"
    # F2: inspect the committed run code and its local import dependencies.
    captured = {
        (root / n["properties"]["path"]).resolve()
        for n in doc["nodes"]
        if n["properties"].get("path", "").endswith(".py")
    }
    engine = (source_root / "executable_trug").resolve()
    pending = [(p, p.read_text()) for p in sorted(captured | {root / "driver.py"})]
    pending += [(p, p.read_text()) for p in engine.rglob("*.py")]
    visited = set()

    # AGENT developer SHALL IMPLEMENT FUNCTION scan.
    def scan(tree, path):
        for expression in ast.walk(tree):
            if isinstance(
                expression,
                (ast.Import, ast.ImportFrom, ast.Call, ast.Assign, ast.AnnAssign),
            ):
                authored = (
                    ast.unparse(expression)
                    .replace(str(root.resolve()), "")
                    .replace(str(source_root.parent.resolve()), "")
                )
                assert not mentions(authored), "builder name fence"
            if isinstance(expression, (ast.Import, ast.ImportFrom)):
                modules = (
                    [a.name for a in expression.names]
                    if isinstance(expression, ast.Import)
                    else [expression.module or ""]
                )
                bases = [path.parent, root, root / "fixtures", source_root]
                if isinstance(expression, ast.ImportFrom) and expression.level:
                    base = path.parent
                    for _ in range(expression.level - 1):
                        base = base.parent
                    bases = [base]
                for imported in modules:
                    relative = Path(*imported.split(".")) if imported else Path()
                    for base in bases:
                        dependencies = [
                            base / relative.with_suffix(".py")
                            if imported
                            else base / "__init__.py",
                            base / relative / "__init__.py",
                        ]
                        if isinstance(expression, ast.ImportFrom):
                            dependencies += [
                                base / relative / (alias.name + ".py")
                                for alias in expression.names
                            ]
                        for dependency in dependencies:
                            if dependency.is_file():
                                pending.append((dependency, dependency.read_text()))

    while pending:
        path, text = pending.pop()
        path = path.resolve()
        if path in visited:
            continue
        visited.add(path)
        tree = ast.parse(text)
        scan(tree, path)
        if path == (root / "audit.py").resolve():
            wrapper = next(
                n.value.value
                for n in tree.body
                if isinstance(n, ast.Assign)
                and any(
                    isinstance(t, ast.Name) and t.id == "WRAPPER" for t in n.targets
                )
            )
            scan(ast.parse(wrapper), path)
    # F4: the development builder uses command-line parameters and calls no model.
    tree = ast.parse((root / "tools/build_rail.py").read_text())
    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    assert not names.intersection({"run_input", "request", "model", "gateway"}), (
        "builder argument or model fence"
    )
    calls = [ast.unparse(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)]
    assert not any(
        any(
            word in c
            for word in (
                "model",
                "gateway",
                "start",
                "continue",
                "subprocess",
                "system",
            )
        )
        for c in calls
    ), "builder model or run fence"
    main = next(
        n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main"
    )
    assert "build(args.root, args.rung, args.pairs_per_block)" in ast.unparse(main), (
        "builder command line fence"
    )


# AGENT SHALL VALIDATE RECORD fixture_interpreter.
def test_fixture_interpreter_substitution(tmp_path):
    import platform
    import sys

    _, root = install(tmp_path)
    pack, catalogue = module("protocol", root).check_sources(root)
    audit = module("audit", root)
    audit.WRAPPER = (
        """import subprocess
original_popen = subprocess.Popen
class NoAbsolutePython(original_popen):
    def __init__(self, args, *positional, **options):
        assert args[0] != '/usr/bin/python3', 'absolute interpreter launch'
        super().__init__(args, *positional, **options)
subprocess.Popen = NoAbsolutePython
"""
        + audit.WRAPPER
    )
    for name in ("P", "T", "N"):
        measured = audit.measure(catalogue["entries"][name], pack, tmp_path / name, 60)
        assert measured["summary"] == catalogue["summaries"][name], (
            "interpreter substitution summary"
        )
        checks = measured["interpreter"]
        assert checks["version"] == platform.python_version()
        assert checks["executable"] == sys.executable
        # The unchanged checks invoke run_cli eight times, including both TT-16 cases.
        assert checks["substituted_launches"] == len(checks["launches"]) == 8
        assert all(argv[0] == sys.executable for argv in checks["launches"])


# AGENT SHALL VALIDATE RECORD gate_capture_size.
def test_gate_captures_are_small_and_data_is_compact(tmp_path):
    from executable_trug.gates import resolve_captured

    graph, root = install(tmp_path)
    for name in (
        "ladder.trug.json",
        "candidates.json",
        "cycle-data.json",
        "reports.json",
        "failing-reports.json",
        "fixture-pack.json",
        "limits.json",
        "human.json",
    ):
        path = root / name
        assert (
            path.read_text()
            == json.dumps(json.loads(path.read_text()), separators=(",", ":")) + "\n"
        ), "compact generated data"
    program = load_program(graph, root, actions_v2=True)
    for node in program.nodes.values():
        if not node.action:
            continue
        pending = [node.action.gate]
        while pending:
            value = pending.pop()
            if isinstance(value, dict):
                if "definition" in value:
                    raw = node.action.definitions[value["definition"]]
                    assert len(raw) < 8192, "small gate capture"
                    assert b'"base64"' not in raw and b'"probe"' not in raw, (
                        "small gate capture"
                    )
                    resolve_captured(value, node.action.definitions)
                if value.get("source") == "input":
                    bindings = [e for e in node.action.bindings]
                    for binding in bindings:
                        if binding["properties"]["source"] == "data" and (
                            not value["path"]
                            or value["path"][0] == binding["properties"]["name"]
                        ):
                            raw = node.action.definitions[binding["from_id"]]
                            assert (
                                len(raw) < 8192
                                and b'"base64"' not in raw
                                and b'"probe"' not in raw
                            ), "small gate capture"
                pending.extend(value.values())
            elif isinstance(value, list):
                pending.extend(value)
