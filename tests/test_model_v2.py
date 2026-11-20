# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""PR11 cursor calls and retained evidence (Actions §§4,7,9,11–12)."""

import hashlib
import json
from pathlib import Path

import pytest
from test_actions_v2 import action_fixture, action_properties, write_action

from executable_trug import rail
from executable_trug.actions_record import NAMESPACE
from executable_trug.identity import bytes_sha256
from executable_trug.record import OperationWriter, read_record
from executable_trug.record_schema import RecordError
from executable_trug.views import action_presentations

FIXTURES = Path(__file__).parent / "fixtures/actions-v2"


# AGENT developer SHALL IMPLEMENT FUNCTION retained.
def retained(view, ref):
    return view.values[
        (ref["object_id"], ref["codec"], ref["byte_length"], ref["media_type"])
    ]


# AGENT developer SHALL IMPLEMENT FUNCTION model_fixture.
def model_fixture(
    tmp_path,
    *,
    result=7,
    status="ok",
    reported="offline-model",
    frames=False,
    raw=None,
    script_fault=None,
):
    manifest = json.loads((FIXTURES / "manifest.json").read_text())
    for relative, digest in manifest.items():
        assert (
            hashlib.sha256((Path(__file__).parent / relative).read_bytes()).hexdigest()
            == digest
        )
    entry, root, document = action_fixture(tmp_path / "install", "model")
    # Captured canonical rail fixtures are substantive admission-tested rails.
    canonical = json.loads((FIXTURES / "rails/model.json").read_text())
    assert document == canonical
    from executable_trug.program import load_program

    write_action(entry, document)
    program = load_program(entry, root, actions_v2=True)
    request = action_presentations(
        program, program.nodes["act"], {"returns": {}}, "reviewed λ", {"count": 0}
    )["agent"]
    response = {
        "step_protocol_version": 2,
        "invocation_token": "$TOKEN",
        "result": result,
        "evidence_refs": {},
    }
    custom_raw = raw is not None
    if raw is None:
        raw = json.dumps(response)
        if frames:
            raw = (
                json.dumps(
                    {
                        "step_protocol_version": 2,
                        "invocation_token": "$TOKEN",
                        "sequence": 0,
                        "kind": "final",
                        "response": response,
                    }
                )
                + "\n"
            )
    rows = [
        {
            "requested_model": "offline-model",
            "request": request,
            "status": status,
            "reported_model": reported,
            "token_usage": {"input": 3, "output": 1},
            "transport": "frames" if frames else "final",
            "raw": raw,
        }
    ]
    base = json.loads((FIXTURES / "models/success.json").read_text())
    if (
        result == 7
        and status == "ok"
        and reported == "offline-model"
        and not frames
        and not custom_raw
        and script_fault is None
    ):
        assert rows == base["rows"]
    if script_fault == "exhausted":
        rows = []
    elif script_fault == "mismatch":
        rows[0]["request"] = {}
    resources = {
        "stub-source": Path(__file__).parent / "support/scripted_model.py",
        "stub-script": None,
    }
    for identity, source in resources.items():
        content = source.read_bytes() if source else json.dumps({"rows": rows}).encode()
        (root / (identity + ".txt")).write_bytes(content)
        template = dict(document["nodes"][-1])
        template.update(
            id=identity,
            properties={"path": identity + ".txt", "digest": bytes_sha256(content)},
        )
        document["nodes"].append(template)
        action_properties(document)["command_surface"]["files"].append(identity)
    document["nodes"][0]["contains"] = [n["id"] for n in document["nodes"][1:]]
    write_action(entry, document)
    run = tmp_path / "run"
    start = rail.start(
        entry,
        root,
        "reviewed λ",
        run,
        snapshot_store=tmp_path / "store",
        actions_v2=True,
    )
    # Execute the captured stub source only in the test driver, never the engine.
    from executable_trug.snapshot import readmit_snapshot

    binding = read_record(run).entries[0]["data"]["program"]
    captured = (
        readmit_snapshot(
            binding["snapshot_store"], binding["snapshot_id"], actions_v2=True
        )
        .programs[binding["rail_path"]]
        .nodes["act"]
        .action
    )
    namespace = {}
    exec(  # noqa: S102 — execute only manifest-verified captured test code
        compile(captured.definitions["stub-source"], "captured-test-stub", "exec"),
        namespace,
    )
    return run, start["head"], namespace["ScriptedModel"](), root


# AGENT SHALL VALIDATE RECORD test_scripted_calls_match_captured_requests_and_archive_attempts.
@pytest.mark.parametrize("frames", [False, True])
def test_scripted_calls_match_captured_requests_and_archive_attempts(tmp_path, frames):
    run, head, stub, root = model_fixture(tmp_path, frames=frames)
    (root / "stub-script.txt").write_text('{"rows":[]}')
    result = rail.continue_run(run, head, _model_adapter=stub)
    assert result["status"] == "terminal" and result["work_used"] == 1
    view = read_record(run)
    observation = view.entries[-2]
    member = observation["extensions"][NAMESPACE]
    evidence = retained(view, member["model_calls_ref"])
    assert (
        evidence["provenance"] == "scripted-local-test" and evidence["gateway"] is None
    )
    call = evidence["calls"][0]
    assert len(evidence["calls"]) == stub.row == 1
    assert call["intent_digest"] == view.entries[1]["digest"]
    assert (
        call["reported_model"]
        == call["requested_model"]
        == call["attempted_model"]
        == "offline-model"
    )
    assert call["token_usage"] == {"input": 3, "output": 1}
    assert call["adapter"]["row"] == 0
    assert retained(view, call["raw_response_ref"])
    request = retained(view, call["request_ref"])
    assert set(request) == {
        "step",
        "program",
        "input",
        "instructions",
        "prompt",
        "response_contract",
    }
    assert request["input"] == {"data": 7, "state": 0, "run_input": "reviewed λ"}
    assert call["final_response_ref"] == observation["data"]["response_ref"]
    assert evidence["checks"] == {
        field: member[field]
        for field in ("input_ref", "pre_state_ref", "post_state_ref", "output_ref")
    }
    assert (
        member["model_calls_ref"]
        == view.entries[-1]["extensions"][NAMESPACE]["model_calls_ref"]
    )
    assert view.entries[-1]["data"]["selected"] is False


# AGENT SHALL VALIDATE RECORD test_model_control_output_refused_at_every_structured_depth.
@pytest.mark.parametrize(
    "key",
    ["route", "outcome", "destination", "nextStep", "control_command", "selected_edge"],
)
@pytest.mark.parametrize("depth", [0, 1, 64])
def test_model_control_output_refused_at_every_structured_depth(tmp_path, key, depth):
    value = {key: "done"}
    for _ in range(depth):
        value = {"content": [value]}
    run, head, stub, _ = model_fixture(tmp_path, result=value)
    with pytest.raises(RecordError) as caught:
        rail.continue_run(run, head, _model_adapter=stub)
    assert caught.value.reason == "model_route_disobedience"
    view = read_record(run)
    assert [e["kind"] for e in view.entries] == ["start", "step_intent", "halt"]
    detail = retained(view, view.entries[-1]["data"]["detail_ref"])
    assert detail["citations"] and detail["finding"]["relative_path"]
    call = retained(view, detail["model_calls_ref"])["calls"][0]
    assert key.encode() in retained(view, call["raw_response_ref"])


# AGENT SHALL VALIDATE RECORD test_model_unavailable_stops_without_any_fallback.
@pytest.mark.parametrize("injected", [True, False])
def test_model_unavailable_stops_without_any_fallback(tmp_path, injected):
    run, head, stub, _ = model_fixture(
        tmp_path, status="unavailable", reported=None, raw=""
    )
    with pytest.raises(RecordError) as caught:
        rail.continue_run(run, head, _model_adapter=stub if injected else None)
    assert caught.value.reason == (
        "model_unavailable" if injected else "gateway_unreachable"
    )
    view = read_record(run)
    member = view.entries[-1]["extensions"][NAMESPACE]
    calls = retained(view, member["model_calls_ref"])
    assert len(calls["calls"]) == 1 and stub.row == int(injected)
    assert (calls["gateway"] is None) is injected
    assert calls["provenance"] == (
        "scripted-local-test" if injected else "model-gateway"
    )
    assert calls["calls"][0]["fallback_cause"] is None
    assert calls["calls"][0]["reported_model"] is None
    assert retained(view, view.entries[-1]["data"]["detail_ref"])["citations"]
    rail.continue_run(run, view.head, processes_stopped=True, _model_adapter=stub)
    assert stub.row == int(injected)
    assert len(read_record(run).entries) == 3
    assert not any(e["kind"] in {"observation", "transition"} for e in view.entries)


# AGENT SHALL VALIDATE RECORD test_model_identity_mismatch_retains_attempt_without_observation.
def test_model_identity_mismatch_retains_attempt_without_observation(tmp_path):
    run, head, stub, _ = model_fixture(tmp_path, reported="fallback-model")
    with pytest.raises(RecordError) as caught:
        rail.continue_run(run, head, _model_adapter=stub)
    assert caught.value.reason == "model_identity_mismatch"
    view = read_record(run)
    detail = retained(view, view.entries[-1]["data"]["detail_ref"])
    assert detail["citations"]
    call = retained(view, detail["model_calls_ref"])["calls"][0]
    assert call["reported_model"] == "fallback-model"
    assert retained(view, call["raw_response_ref"])
    assert stub.row == 1 and len(view.entries) == 3 and view.state == {"count": 0}


# AGENT SHALL VALIDATE RECORD test_model_check_uses_retained_independent_operands.
@pytest.mark.parametrize(
    "result,expected", [(7, "terminal"), (8, "gate_result_invalid")]
)
def test_model_check_uses_retained_independent_operands(
    tmp_path, monkeypatch, result, expected
):
    run, head, stub, root = model_fixture(tmp_path, result=result)
    original = OperationWriter.append

    def crash(writer, kind, data, extensions=None):
        appended = original(writer, kind, data, extensions)
        if kind == "observation":
            raise RuntimeError("durable observation")
        return appended

    monkeypatch.setattr(OperationWriter, "append", crash)
    with pytest.raises(RuntimeError, match="durable observation"):
        rail.continue_run(run, head, _model_adapter=stub)
    monkeypatch.setattr(OperationWriter, "append", original)
    (root / "file.txt").write_text('{"value":8}')
    (root / "stub-script.txt").write_text('{"rows":[]}')
    view = read_record(run)
    if expected == "terminal":
        assert (
            rail.continue_run(run, view.head, _model_adapter=stub)["status"]
            == "terminal"
        )
    else:
        with pytest.raises(RecordError) as caught:
            rail.continue_run(run, view.head, _model_adapter=stub)
        assert caught.value.reason == expected
    assert stub.row == 1
    read_record(run)


# AGENT SHALL VALIDATE RECORD test_model_bad_transport_retains_raw_attempt.
@pytest.mark.parametrize(
    "fault",
    [
        "incomplete",
        "token",
        "duplicate",
        "chunk_control",
        "patch_control",
        "patch_invalid",
    ],
)
def test_model_bad_transport_retains_raw_attempt(tmp_path, fault):
    response = {
        "step_protocol_version": 2,
        "invocation_token": "$TOKEN",
        "result": 7,
        "evidence_refs": {},
    }
    frames = fault in {"incomplete", "duplicate", "chunk_control"}
    expected = "step_response_invalid"
    if fault == "token":
        response["invocation_token"] = "wrong"
    elif fault == "patch_control":
        response["state_patch"] = {"count": {"outcome": "done"}}
        expected = "model_route_disobedience"
    elif fault == "patch_invalid":
        response["state_patch"] = {"count": "not an integer"}
        expected = "state_result_invalid"
    raw = json.dumps(response)
    if frames:
        final = {
            "step_protocol_version": 2,
            "invocation_token": "$TOKEN",
            "sequence": 0,
            "kind": "final",
            "response": response,
        }
        raw = json.dumps(final) + "\n"
        if fault == "incomplete":
            raw = ""
            expected = "step_response_incomplete"
        elif fault == "duplicate":
            raw += json.dumps(final) + "\n"
        else:
            final["sequence"] = 1
            raw = (
                json.dumps(
                    {
                        "step_protocol_version": 2,
                        "invocation_token": "$TOKEN",
                        "sequence": 0,
                        "kind": "content",
                        "content": {"outcome": "done"},
                    }
                )
                + "\n"
                + json.dumps(final)
                + "\n"
            )
            expected = "model_route_disobedience"
    run, head, stub, _ = model_fixture(tmp_path, frames=frames, raw=raw)
    with pytest.raises(RecordError) as caught:
        rail.continue_run(run, head, _model_adapter=stub)
    assert caught.value.reason == expected
    view = read_record(run)
    assert len(view.entries) == 3 and view.state == {"count": 0}
    calls = retained(view, view.entries[-1]["extensions"][NAMESPACE]["model_calls_ref"])
    assert (
        retained(view, calls["calls"][0]["raw_response_ref"])
        == raw.replace(
            "$TOKEN",
            retained(view, view.entries[1]["data"]["request_ref"])[
                "invocation_request"
            ]["invocation_token"],
        ).encode()
    )


# AGENT SHALL VALIDATE RECORD test_model_reader_rejects_forged_call_evidence.
@pytest.mark.parametrize(
    "fault", ["reported", "row", "raw", "checks", "null", "optional_ref"]
)
def test_model_reader_rejects_forged_call_evidence(tmp_path, monkeypatch, fault):
    from executable_trug.content import json_bytes, publish_object
    from executable_trug.json_codec import clone
    from executable_trug.record_schema import canonical_bytes, entry_digest

    run, head, stub, _ = model_fixture(tmp_path)
    append = OperationWriter.append

    def crash(writer, kind, data, extensions=None):
        result = append(writer, kind, data, extensions)
        if kind == "observation":
            raise RuntimeError("observation")
        return result

    monkeypatch.setattr(OperationWriter, "append", crash)
    with pytest.raises(RuntimeError):
        rail.continue_run(run, head, _model_adapter=stub)
    view = read_record(run)
    entry = clone(view.entries[-1])
    member = entry["extensions"][NAMESPACE]
    calls = clone(retained(view, member["model_calls_ref"]))
    if fault == "reported":
        calls["calls"][0]["reported_model"] = "fallback-model"
    elif fault == "row":
        calls["calls"][0]["adapter"]["row"] = 1
    elif fault == "raw":
        calls["calls"][0]["raw_response_ref"] = publish_object(run, b"{}")
    elif fault == "checks":
        calls["checks"]["input_ref"] = member["pre_state_ref"]
    elif fault == "optional_ref":
        calls["calls"][0]["adapter"]["source_ref"]["byte_length"] += 1
    if fault == "null":
        member["model_calls_ref"] = None
    else:
        member["model_calls_ref"] = publish_object(
            run, json_bytes(calls), "json-utf8-v1", "application/json"
        )
    entry["digest"] = entry_digest(entry)
    path = run / "record/entries" / f"{entry['seq']:020d}.json"
    path.chmod(0o600)
    path.write_bytes(canonical_bytes(entry))
    with pytest.raises(RecordError) as caught:
        read_record(run)
    assert caught.value.reason in {"invalid_record_schema", "covering_digest_mismatch"}


# AGENT SHALL VALIDATE RECORD test_script_failure_stops_with_archived_attempt.
@pytest.mark.parametrize("fault", ["mismatch", "exhausted"])
def test_script_failure_stops_with_archived_attempt(tmp_path, fault):
    run, head, stub, _ = model_fixture(tmp_path, script_fault=fault)
    with pytest.raises(RecordError) as caught:
        rail.continue_run(run, head, _model_adapter=stub)
    assert caught.value.reason == (
        "scripted_model_request_mismatch"
        if fault == "mismatch"
        else "scripted_model_exhausted"
    )
    view = read_record(run)
    assert len(view.entries) == 3 and view.entries[-1]["kind"] == "halt"
    calls = retained(view, view.entries[-1]["extensions"][NAMESPACE]["model_calls_ref"])
    assert calls["calls"][0]["status"] == caught.value.reason
    assert calls["calls"][0]["adapter"]["row"] == stub.row == 0
    assert retained(view, calls["calls"][0]["raw_response_ref"])
    assert retained(view, view.entries[-1]["data"]["detail_ref"])["citations"]


# AGENT developer SHALL IMPLEMENT FUNCTION run_pr11_mutations.
def run_pr11_mutations():
    """Paired positive controls and disabled mechanisms in disposable offline copies."""
    import os
    import shutil
    import subprocess
    import sys
    import tempfile

    repo = Path(__file__).resolve().parents[1]
    exact = "test_scripted_calls_match_captured_requests_and_archive_attempts"
    controls = "test_model_control_output_refused_at_every_structured_depth"
    mutations = [
        (
            "ignore-request",
            exact,
            "tests/support/scripted_model.py",
            'if row["requested_model"] != requested or not json_equal(\n            row["request"], request\n        ):',
            "if False:",
        ),
        (
            "uncaptured-script",
            exact,
            "tests/support/scripted_model.py",
            "script = action.definitions[self.script]",
            "script = b'{\"rows\":[]}'",
        ),
        (
            "omit-raw",
            exact,
            "src/executable_trug/model.py",
            '"raw_response_ref": raw_ref,',
            '"raw_response_ref": None,',
        ),
        (
            "omit-checks",
            exact,
            "src/executable_trug/runner.py",
            'calls["checks"] = {',
            'calls["unused_checks"] = {',
        ),
        (
            "no-control-scan",
            controls,
            "src/executable_trug/step_protocol.py",
            'scan_model_output(response["result"])',
            "pass",
        ),
        (
            "top-only-scan",
            controls + " and 64",
            "src/executable_trug/step_protocol.py",
            'scan_model_output(response["result"])',
            "scan_model_output({})",
        ),
        (
            "automatic-fallback",
            "test_model_unavailable_stops_without_any_fallback and True",
            "src/executable_trug/model.py",
            'elif reply["status"] == "unavailable":',
            'elif reply["status"] == "unavailable":\n        adapter(requested, clone(model_request), token, node.action)',
        ),
        (
            "ignore-identity",
            "test_model_identity_mismatch_retains_attempt_without_observation",
            "src/executable_trug/model.py",
            'elif reply["reported_model"] != requested:',
            "elif False:",
        ),
        (
            "omit-mismatch-response",
            "test_model_identity_mismatch_retains_attempt_without_observation",
            "src/executable_trug/model.py",
            'raw_ref = writer.object(reply["raw"])',
            'raw_ref = writer.object(b"")',
        ),
        (
            "trust-model-value",
            "test_model_check_uses_retained_independent_operands",
            "src/executable_trug/runner.py",
            '"input": value("input_ref"),',
            '"input": {"data": value("output_ref")},',
        ),
        (
            "reinvoke-on-replay",
            "test_model_check_uses_retained_independent_operands",
            "src/executable_trug/runner.py",
            "def _route_observation(writer, binding, program, node):",
            'def _route_observation(writer, binding, program, node):\n    if node.action.kind == "model":\n        raise RuntimeError("replay requires live model")',
        ),
        (
            "package-test-support",
            "test_scripted_adapter_remains_test_only_in_installed_package",
            "pyproject.toml",
            'where = ["src"]',
            'where = ["src", "tests"]',
        ),
        (
            "ambient-selection",
            "test_scripted_adapter_remains_test_only_in_installed_package",
            "src/executable_trug/model.py",
            '"status": "unavailable",',
            '"status": "ok" if __import__("os").environ.get("EXECUTABLE_TRUG_MODEL_STUB") else "unavailable",',
        ),
        (
            "skip-call-reader",
            "test_model_reader_rejects_forged_call_evidence and checks",
            "src/executable_trug/actions_record.py",
            "validate_calls(entry, history, member, action, value, check)",
            "pass",
        ),
    ]
    results = []
    with tempfile.TemporaryDirectory(
        prefix="tmp-pr11-mutations-",
        dir=os.environ.get("TMPDIR", repo / ".test-container"),
    ) as directory:
        scratch = Path(directory)
        for name, selected, relative, before, after in mutations:
            copy = scratch / name
            shutil.copytree(
                repo / "src", copy / "src", ignore=shutil.ignore_patterns("__pycache__")
            )
            (copy / "tests").mkdir()
            for filename in (
                "test_actions_v2.py",
                "test_model_v2.py",
                "test_scripted_model.py",
            ):
                shutil.copyfile(repo / "tests" / filename, copy / "tests" / filename)
            shutil.copytree(
                repo / "tests/support",
                copy / "tests/support",
                ignore=shutil.ignore_patterns("__pycache__"),
            )
            shutil.copytree(
                repo / "tests/fixtures/actions-v2", copy / "tests/fixtures/actions-v2"
            )
            shutil.copytree(repo / "tests/container", copy / "tests/container")
            shutil.copyfile(repo / "pyproject.toml", copy / "pyproject.toml")
            (copy / ".test-container").mkdir()
            version = f"{sys.version_info.major}.{sys.version_info.minor}"
            prepared = repo / ".test-container" / version / "prerequisites/wheels"
            if os.environ.get("TRUGS_CONTAINER_CHECK") == "1":
                prepared = Path("/prerequisites/wheels")
            if prepared.is_dir():
                destination = (
                    copy / ".test-container" / version / "prerequisites/wheels"
                )
                destination.mkdir(parents=True)
                for tool_name in ("setuptools", "wheel", "packaging"):
                    for tool in prepared.glob(tool_name + "-*.whl"):
                        shutil.copyfile(tool, destination / tool.name)
            env = dict(
                os.environ,
                PYTHONPATH=str(copy / "src"),
                TMPDIR=str(copy),
                PYTHONDONTWRITEBYTECODE="1",
            )
            env.pop("PYTEST_ADDOPTS", None)
            env.pop("TRUGS_CONTAINER_CHECK", None)
            command = [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "-rfs",
                "tests/test_model_v2.py",
                "tests/test_scripted_model.py",
                "-k",
                selected,
                "--basetemp=" + str(copy / "pytest"),
            ]
            control = subprocess.run(
                command, cwd=copy, env=env, capture_output=True, text=True, check=False
            )
            assert control.returncode == 0, (name, control.stdout, control.stderr)
            if "1 skipped" in control.stdout:
                assert (
                    selected
                    == "test_scripted_adapter_remains_test_only_in_installed_package"
                )
                row = {
                    "mutation": name,
                    "test": selected,
                    "skipped": "missing prepared build prerequisite (see control log)",
                    "killed": False,
                }
                results.append(row)
                print(json.dumps(row), flush=True)
                logs = repo / ".test-container/pr11-evidence"
                logs.mkdir(exist_ok=True)
                (logs / (name + ".control.log")).write_text(
                    control.stdout + control.stderr
                )
                shutil.rmtree(copy)
                continue
            path = copy / relative
            source = path.read_text()
            assert source.count(before) == 1, (name, source.count(before))
            path.write_text(source.replace(before, after))
            if relative == "tests/support/scripted_model.py":
                manifest_path = copy / "tests/fixtures/actions-v2/manifest.json"
                manifest = json.loads(manifest_path.read_text())
                manifest["support/scripted_model.py"] = hashlib.sha256(
                    path.read_bytes()
                ).hexdigest()
                manifest_path.write_text(json.dumps(manifest))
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
            if not row["killed"]:
                print(output, flush=True)
            # Retain textual evidence only, then remove this source/test copy.
            logs = repo / ".test-container/pr11-evidence"
            logs.mkdir(exist_ok=True)
            (logs / (name + ".control.log")).write_text(control.stdout + control.stderr)
            (logs / (name + ".mutant.log")).write_text(output)
            for parent, _, _ in os.walk(copy):
                Path(parent).chmod(0o700)
            shutil.rmtree(copy)
    (repo / ".test-container/pr11-evidence/mutations.json").write_text(
        json.dumps(results, indent=2)
    )
    return 0 if all(row["killed"] or row.get("skipped") for row in results) else 1


if __name__ == "__main__":
    import sys

    if sys.argv[1:] != ["--mutations"]:
        raise SystemExit("usage: python tests/test_model_v2.py --mutations")
    raise SystemExit(run_pr11_mutations())
