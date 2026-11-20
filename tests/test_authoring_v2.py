# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""PR13 authoring contract and mechanism-disabling mutations."""

import builtins
import io
import json
import os
from pathlib import Path

import pytest

from executable_trug import authoring, runner, snapshot
from executable_trug.record import read_record


# AGENT SHALL VALIDATE RECORD test_create_check_roundtrip_and_check_never_starts_action.
def test_create_check_roundtrip_and_check_never_starts_action(tmp_path, monkeypatch):
    draft = tmp_path / "draft"
    result = authoring.create(draft)
    graph = authoring.read_json(result["graph"])
    props = {n["id"]: n["properties"] for n in graph["nodes"]}
    assert props["root"]["step_protocol_version"] == 2
    for action in ("work", "review"):
        assert props[action]["gate_id"] == action + "-gate"
        assert len(props[action]["command_surface"]["bindings"]) == 1
        assert props[action]["command_surface"]["environment"] == "host"
        assert props[action + "-gate"]["route_gate"]["cases"]
        assert props[action + "-endpoint"]["digest"]
    assert authoring.read_json(draft / "review.json")["action_kind"] == "person"
    assert len(authoring.read_json(result["samples"])) == 3
    before = {p.name: p.read_bytes() for p in draft.iterdir()}

    def forbidden(*args, **kwargs):
        pytest.fail("check attempted an execution operation")

    for name in ("start", "continue_run"):
        monkeypatch.setattr(runner, name, forbidden)
    # Watch the entire isolated filesystem, including the default snapshot store.
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "store"))

    def inventory():
        return {
            str(p.relative_to(tmp_path)): (
                p.stat().st_mode,
                p.read_bytes() if p.is_file() else None,
            )
            for p in tmp_path.rglob("*")
        }

    def checked():
        filesystem_before = inventory()
        writes = []
        original_open = builtins.open
        original_io_open = io.open
        original_os_open = os.open
        original_mkdir = os.mkdir

        def opened(original, file, mode="r", *args, **kwargs):
            if any(flag in mode for flag in "wax+"):
                writes.append(("open", str(file), mode))
            return original(file, mode, *args, **kwargs)

        def descriptor_open(path, flags, *args, **kwargs):
            if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC):
                writes.append(("os.open", str(path), flags))
            return original_os_open(path, flags, *args, **kwargs)

        def mkdir(path, *args, **kwargs):
            writes.append(("mkdir", str(path)))
            return original_mkdir(path, *args, **kwargs)

        with monkeypatch.context() as guarded:
            guarded.setattr(
                builtins, "open", lambda *a, **k: opened(original_open, *a, **k)
            )
            guarded.setattr(
                io, "open", lambda *a, **k: opened(original_io_open, *a, **k)
            )
            guarded.setattr(os, "open", descriptor_open)
            guarded.setattr(os, "mkdir", mkdir)
            guarded.setattr(snapshot, "publish_snapshot", forbidden)
            try:
                return authoring.check(result["graph"])
            finally:
                assert inventory() == filesystem_before
                assert writes == [], writes

    assert checked()["valid"] is True
    assert {p.name: p.read_bytes() for p in draft.iterdir()} == before
    with pytest.raises(FileExistsError):
        authoring.create(draft)
    assert {p.name: p.read_bytes() for p in draft.iterdir()} == before
    # A captured pin error must refuse with evidence, without calling an action.
    (draft / "work.py").write_text('raise RuntimeError("must not execute")\n')
    from executable_trug.snapshot import SnapshotError

    with pytest.raises(SnapshotError) as refused:
        checked()
    assert refused.value.citations


# AGENT SHALL VALIDATE RECORD test_authoring_run_uses_start_continue_and_waits_for_person.
def test_authoring_run_uses_start_continue_and_waits_for_person(tmp_path, monkeypatch):
    graph = authoring.create(tmp_path / "draft")["graph"]
    calls = []
    original = runner.continue_run

    def continued(run, head, **kwargs):
        assert head == read_record(run).head
        assert "person_input" not in kwargs
        calls.append(head)
        return original(run, head, **kwargs)

    def forbidden(*args, **kwargs):
        pytest.fail("authoring bypassed start/continue")

    monkeypatch.setattr(runner, "continue_run", continued)
    run = tmp_path / "run"
    view = authoring.run(graph, {"task": "λ"}, run, snapshot_store=tmp_path / "store")
    assert len(calls) == 2
    assert view["pending_person"]["input"] == {"task": {"task": "λ"}}
    record = read_record(run)
    assert record.position["cursor"] == "review"
    assert view["head"] == record.head
    assert [e["kind"] for e in record.entries] == [
        "start",
        "step_intent",
        "observation",
        "transition",
    ]
    assert view["work_used"] == 1
    assert authoring.drive(run, view) == view
    assert read_record(run).head == view["head"]


# AGENT SHALL VALIDATE RECORD test_authoring_test_isolates_records_and_checks_expected_stop_route.
def test_authoring_test_isolates_records_and_checks_expected_stop_route(
    tmp_path, monkeypatch
):
    draft = tmp_path / "draft"
    graph = authoring.create(draft)["graph"]
    samples = authoring.read_json(draft / "samples.json")
    original = runner.start
    starts = []

    def started(graph, root, value, run, **kwargs):
        assert not Path(run).exists()
        result = original(graph, root, value, run, **kwargs)
        starts.append((str(run), result["head"]["run_id"]))
        return result

    monkeypatch.setattr(runner, "start", started)
    result = authoring.test_samples(graph, samples)
    assert result["passed"]
    assert len({path for path, _ in starts}) == 3
    assert len({identity for _, identity in starts}) == 3
    assert all(not Path(path).exists() for path, _ in starts)
    for field, wrong in [
        ("expected_routes", ["invented"]),
        ("expected_stop_reason", "invented"),
        ("expected_cursor", "invented"),
    ]:
        sample = dict(samples[0], **{field: wrong})
        result = authoring.test_samples(graph, [sample])
        assert result["passed"] is False
        assert result["samples"][0]["passed"] is False
    # Stops from actual execution, including no configured gateway, are asserted.
    from test_actions_v2 import action_fixture

    model, _, _ = action_fixture(tmp_path / "model", "model")
    stopped = {
        "input": "x",
        "person_inputs": [],
        "expected_routes": [],
        "expected_cursor": "act",
        "expected_stop_reason": "gateway_unreachable",
    }
    assert authoring.test_samples(model, [stopped])["passed"]
    stopped["expected_stop_reason"] = "invented"
    assert not authoring.test_samples(model, [stopped])["passed"]


# AGENT SHALL VALIDATE RECORD test_authoring_samples_compare_recorded_person_halt.
@pytest.mark.parametrize(
    "mismatch", [None, "expected_stop_reason", "expected_routes", "expected_cursor"]
)
def test_authoring_samples_compare_recorded_person_halt(
    tmp_path, monkeypatch, mismatch
):
    graph = authoring.create(tmp_path / "draft")["graph"]
    value = authoring.read_json(graph)
    value["nodes"][0]["properties"]["max_steps"] = 1
    Path(graph).write_text(json.dumps(value))
    sample = {
        "input": "sample",
        "person_inputs": [{"source": "person", "value": "ACCEPT"}],
        "expected_routes": ["review"],
        "expected_cursor": "review",
        "expected_stop_reason": "step_budget_exceeded",
    }
    if mismatch is not None:
        sample[mismatch] = ["invented"] if mismatch == "expected_routes" else "invented"
    original_read = authoring.read_record
    original_continue = runner.continue_run
    halt_heads = []

    def continued(*args, **kwargs):
        from executable_trug.record_schema import RecordError

        try:
            return original_continue(*args, **kwargs)
        except RecordError as exc:
            halt_heads.append(exc.evidence["head"])
            raise

    def read(run_dir, head=None):
        assert head is not None, "halt must be read at its exact exception head"
        if halt_heads:
            assert head == halt_heads[-1]
        return original_read(run_dir, head)

    monkeypatch.setattr(runner, "continue_run", continued)
    monkeypatch.setattr(authoring, "read_record", read)
    result = authoring.test_samples(graph, [sample])
    assert len(halt_heads) == 1
    assert result == {
        "passed": mismatch is None,
        "samples": [
            {
                "passed": mismatch is None,
                "routes": ["review"],
                "cursor": "review",
                "stop_reason": "step_budget_exceeded",
            }
        ],
    }


# AGENT SHALL VALIDATE RECORD test_authoring_rejects_malformed_samples_and_duplicate_json.
@pytest.mark.parametrize("sample", [None, [], [{}], [{"input": 1}]])
def test_authoring_rejects_malformed_samples_and_duplicate_json(tmp_path, sample):
    from executable_trug.record_schema import RecordError

    with pytest.raises(RecordError, match="authoring_samples_invalid"):
        authoring.test_samples(tmp_path / "absent.json", sample)
    path = tmp_path / "duplicate.json"
    path.write_text('{"value":1,"value":2}')
    with pytest.raises(RecordError, match="authoring_json_invalid") as failure:
        authoring.read_json(path)
    assert failure.value.evidence["citations"]


# AGENT developer SHALL IMPLEMENT FUNCTION run_pr13_mutations.
def run_pr13_mutations():
    """Run passing controls and require runtime assertion failures in disposable copies."""
    import os
    import shutil
    import subprocess
    import sys
    import tempfile

    repo = Path(__file__).resolve().parents[1]
    source = "src/executable_trug/"
    author = source + "authoring.py"
    cli = source + "cli.py"
    create = "test_create_check_roundtrip_and_check_never_starts_action"
    drive = "test_authoring_run_uses_start_continue_and_waits_for_person"
    samples = "test_authoring_test_isolates_records_and_checks_expected_stop_route"
    mutations = [
        (
            "omit-gate",
            create,
            author,
            '"gate_id": "work-gate",',
            '"gate_id": "absent",',
        ),
        ("omit-binding", create, author, '"bindings": [binding],', '"bindings": [],'),
        (
            "omit-surface",
            create,
            author,
            '"environment": "host",',
            '"environment": None,',
        ),
        (
            "check-executes",
            create,
            author,
            "graph = Path(graph)\n    root =",
            'runner.start(graph, Path(graph).parent, None, Path("forbidden-run"), actions_v2=True)\n    graph = Path(graph)\n    root =',
        ),
        (
            "check-temporary-snapshot",
            create,
            author,
            "source, _ = snapshot._read_source(root, relative)",
            "with TemporaryDirectory() as temporary:\n            with snapshot.capture_snapshot(graph, root, temporary, actions_v2=True):\n                pass\n        source, _ = snapshot._read_source(root, relative)",
        ),
        (
            "check-store-write",
            create,
            author,
            "source, _ = snapshot._read_source(root, relative)",
            "snapshot.resolve_snapshot_store().mkdir(parents=True, exist_ok=True)\n        source, _ = snapshot._read_source(root, relative)",
        ),
        (
            "check-publishes-snapshot",
            create,
            author,
            "source, _ = snapshot._read_source(root, relative)",
            "with snapshot.capture_snapshot(graph, root, actions_v2=True) as candidate:\n            snapshot.publish_snapshot(candidate)\n        source, _ = snapshot._read_source(root, relative)",
        ),
        (
            "accept-outcome-selector",
            "test_cli_continue_requires_exact_external_head",
            cli,
            'node.add_argument("--person-input-file", type=Path)',
            'node.add_argument("--person-input-file", type=Path)\n    node.add_argument("--outcome")',
        ),
        (
            "accept-transition-selector",
            "test_cli_continue_requires_exact_external_head",
            cli,
            'node.add_argument("--person-input-file", type=Path)',
            'node.add_argument("--person-input-file", type=Path)\n    node.add_argument("--transition")',
        ),
        (
            "direct-transition",
            drive,
            author,
            'view = runner.continue_run(run_dir, view["head"])',
            'view = runner.transition(run_dir, view["head"], "accept")',
        ),
        (
            "invent-person",
            drive,
            author,
            'view = runner.continue_run(run_dir, view["head"])',
            'view = runner.continue_run(run_dir, view["head"], person_input={"source": "person", "value": "ACCEPT"})',
        ),
        (
            "reuse-record",
            samples,
            author,
            'run_dir = root / "run"',
            'run_dir = Path(__import__("tempfile").gettempdir()) / "reused-run"',
        ),
        (
            "ignore-route",
            samples,
            author,
            'routes == sample["expected_routes"]',
            "True",
        ),
        (
            "ignore-stop",
            samples,
            author,
            'stop == sample["expected_stop_reason"]',
            "True",
        ),
        (
            "ignore-cursor",
            samples,
            author,
            'actual["cursor"] == sample["expected_cursor"]',
            "True",
        ),
        (
            "refresh-head",
            "test_cli_continue_requires_exact_external_head",
            cli,
            "authoring.read_json(args.expected_head),",
            "read_record(args.run_dir).head,",
        ),
        (
            "broken-command",
            "test_documented_v2_commands_and_negative_exits",
            cli,
            'create.add_argument("directory", type=Path)',
            'create.add_argument("--directory", type=Path, required=True)',
        ),
    ]
    mutations.extend(
        (
            "propagate-person-halt-" + expectation,
            "test_authoring_samples_compare_recorded_person_halt[" + expectation + "]",
            author,
            "            except RecordError as exc:\n                if (",
            "            except RecordError as exc:\n                raise\n                if (",
        )
        for expectation in (
            "None",
            "expected_stop_reason",
            "expected_routes",
            "expected_cursor",
        )
    )
    results = []
    with tempfile.TemporaryDirectory(prefix="pr13-mutations-") as directory:
        for name, selected, relative, before, after in mutations:
            copy = Path(directory) / name
            shutil.copytree(
                repo / "src", copy / "src", ignore=shutil.ignore_patterns("__pycache__")
            )
            (copy / "tests").mkdir()
            for path in (repo / "tests").glob("*.py"):
                shutil.copyfile(path, copy / "tests" / path.name)
            shutil.copyfile(repo / "README.md", copy / "README.md")
            env = dict(
                os.environ,
                PYTHONPATH=str(copy / "src"),
                TMPDIR=str(copy),
                PYTHONDONTWRITEBYTECODE="1",
            )
            command = [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "tests/test_authoring_v2.py",
                "tests/test_cli_v2.py",
                "-k",
                selected,
            ]
            control = subprocess.run(
                command, cwd=copy, env=env, capture_output=True, text=True, check=False
            )
            assert control.returncode == 0, (name, control.stdout, control.stderr)
            path = copy / relative
            text = path.read_text()
            occurrences = text.count(before)
            # The check/run graph-root prologue is shared; disable check only.
            assert occurrences == (2 if name == "check-executes" else 1), (
                name,
                occurrences,
            )
            path.write_text(text.replace(before, after, 1))
            mutant = subprocess.run(
                command, cwd=copy, env=env, capture_output=True, text=True, check=False
            )
            output = mutant.stdout + mutant.stderr
            row = {
                "mutation": name,
                "test": selected,
                "control_exit": control.returncode,
                "mutant_exit": mutant.returncode,
                "killed": mutant.returncode == 1
                and "FAILED tests/" in output
                and "ERROR collecting" not in output,
            }
            results.append(row)
            print(json.dumps(row), flush=True)
            evidence = Path(os.environ["TMPDIR"]) / "pr13-evidence"
            evidence.mkdir(exist_ok=True, parents=True)
            (evidence / (name + ".mutant.log")).write_text(output)
            for parent, _, _ in os.walk(copy):
                Path(parent).chmod(0o700)
            shutil.rmtree(copy)
    (Path(os.environ["TMPDIR"]) / "pr13-evidence/mutations.json").write_text(
        json.dumps(results, indent=2) + "\n"
    )
    return 0 if all(r["killed"] for r in results) else 1


if __name__ == "__main__":
    import sys

    if sys.argv[1:] != ["--mutations"]:
        raise SystemExit("usage: python tests/test_authoring_v2.py --mutations")
    raise SystemExit(run_pr13_mutations())
