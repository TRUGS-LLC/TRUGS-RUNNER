# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Process-crash replay and retained gate operands."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from test_continue_v2 import continue_fixture, effect_path, retained_value

from executable_trug import rail, runner
from executable_trug.actions_record import NAMESPACE, REFS
from executable_trug.record import read_record
from executable_trug.record_schema import RecordError


# AGENT developer SHALL IMPLEMENT FUNCTION leave_observed.
def leave_observed(run, head, monkeypatch):
    def crash(*args):
        raise RuntimeError("after observation")

    with monkeypatch.context() as patch:
        patch.setattr(runner, "_route_observation", crash)
        with pytest.raises(RuntimeError, match="after observation"):
            rail.continue_run(run, head)
    view = read_record(run)
    assert view.entries[-1]["kind"] == "observation"
    return view.head


# AGENT SHALL VALIDATE RECORD test_crash_after_observation_replays_gate_without_action_or_merge.
def test_crash_after_observation_replays_gate_without_action_or_merge(
    tmp_path, monkeypatch
):
    def append_state(document):
        props = document["nodes"][0]["properties"]
        props["state"] = {"count": []}
        props["state_rules"]["count"] = {"schema": {"type": "array"}, "merge": "append"}
        props["max_steps"] = 1

    run, head, _ = continue_fixture(
        tmp_path, edit=append_state, response='response["state_patch"] = {"count": [1]}'
    )
    # Crash the cursor process, rather than merely throwing a mocked exception.
    from executable_trug.json_codec import dumps

    script = """import os, sys
from executable_trug import runner
from executable_trug.json_codec import loads
runner._route_observation = lambda *args: os._exit(73)
runner.continue_run(sys.argv[1], loads(sys.argv[2]))
"""
    proc = subprocess.run(
        [sys.executable, "-c", script, str(run), dumps(head)],
        env=dict(
            os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src")
        ),
        capture_output=True,
        check=False,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 73, proc.stdout + proc.stderr
    observed = read_record(run)
    assert observed.entries[-1]["kind"] == "observation"
    assert observed.state == {"count": [1]}
    assert effect_path(run).read_text() == "effect\n"

    def forbidden(*args, **kwargs):
        pytest.fail("replay invoked the accepted action again")

    monkeypatch.setattr(runner, "_invoke_action", forbidden)
    result = rail.continue_run(run, observed.head)
    assert result["status"] == "terminal"
    assert result["programme_state"] == {"count": [1]}
    assert result["work_used"] == 1
    assert effect_path(run).read_text() == "effect\n"
    after = read_record(run)
    assert after.entries[:-1] == observed.entries
    assert (
        after.entries[-1]["data"]["observation_digest"]
        == observed.entries[-1]["digest"]
    )
    assert (
        after.entries[-1]["extensions"][NAMESPACE]["post_state_ref"]
        == observed.position["state_ref"]
    )


# AGENT SHALL VALIDATE RECORD test_gate_halt_retains_observation_state_and_all_source_refs.
@pytest.mark.parametrize("failure", ["no-match", "interpreter"])
def test_gate_halt_retains_observation_state_and_all_source_refs(
    tmp_path, monkeypatch, failure
):
    def edit(document):
        gate = next(
            n["properties"]["route_gate"]
            for n in document["nodes"]
            if n["id"] == "gate"
        )
        gate["cases"][0]["predicate"] = {
            "equals": {
                "field": {"source": "result", "path": ["answer"]},
                "constant": {"value": "other"},
            }
        }

    run, head, _ = continue_fixture(
        tmp_path, edit=edit if failure == "no-match" else None
    )
    if failure == "interpreter":
        from executable_trug import gates

        def broken(*args):
            raise gates.GateError(
                "gate_evaluation_failed", {"operand": "deliberate test fault"}
            )

        monkeypatch.setattr(gates, "evaluate_gate", broken)
    with pytest.raises(RecordError) as caught:
        rail.continue_run(run, head)
    assert caught.value.reason == (
        "gate_result_invalid" if failure == "no-match" else "gate_evaluation_failed"
    )
    view = read_record(run)
    assert [e["kind"] for e in view.entries] == [
        "start",
        "step_intent",
        "observation",
        "halt",
    ]
    assert view.state == {"count": 1} and view.position["steps"] == 0
    observation, halt = view.entries[-2:]
    assert view.position["pending_observation"] == observation["digest"]
    before, after = (e["extensions"][NAMESPACE] for e in (observation, halt))
    assert all(before[field] == after[field] for field in REFS)
    for field in (
        "input_ref",
        "pre_state_ref",
        "post_state_ref",
        "output_ref",
        "runner_evidence_ref",
        "environment_ref",
    ):
        assert after[field] is not None
        assert retained_value(view, after[field]) is not None
    assert retained_value(view, after["pre_state_ref"]) == {"count": 0}
    assert retained_value(view, after["output_ref"]) == {"answer": "λ"}
    assert after["available_routes"] == ["route"]
    assert all(
        after[f] is None for f in ("matched_case", "route_outcome", "selected_edge")
    )
    assert retained_value(view, halt["data"]["detail_ref"])["citations"]
    assert rail.continue_run(run, view.head)["head"] == view.head
    assert effect_path(run).read_text() == "effect\n"


# AGENT SHALL VALIDATE RECORD test_missing_gate_operand_reports_replay_unavailable.
@pytest.mark.parametrize(
    "field",
    [
        "input_ref",
        "pre_state_ref",
        "post_state_ref",
        "output_ref",
        "runner_evidence_ref",
    ],
)
def test_missing_gate_operand_reports_replay_unavailable(tmp_path, monkeypatch, field):
    run, head, _ = continue_fixture(tmp_path)
    head = leave_observed(run, head, monkeypatch)
    before = read_record(run)
    ref = before.entries[-1]["extensions"][NAMESPACE][field]
    (run / "content/objects" / (ref["object_id"] + ".blob")).unlink()

    def forbidden(*args, **kwargs):
        pytest.fail("missing replay operand triggered a live source or action lookup")

    monkeypatch.setattr(runner, "readmit_binding", forbidden)
    monkeypatch.setattr(runner, "_invoke_action", forbidden)
    with pytest.raises(RecordError) as caught:
        rail.continue_run(run, head)
    assert caught.value.reason == "gate_replay_unavailable"
    assert caught.value.evidence["recorded"] is False
    assert caught.value.evidence["position"] == before.position
    assert caught.value.evidence["head"] == head
    assert caught.value.evidence["citations"]
    after = read_record(run)
    assert after.entries == before.entries and after.position == before.position
    assert effect_path(run).read_text() == "effect\n"


# AGENT SHALL VALIDATE RECORD test_replay_content_corruption_keeps_integrity_reason.
def test_replay_content_corruption_keeps_integrity_reason(tmp_path, monkeypatch):
    run, head, _ = continue_fixture(tmp_path)
    head = leave_observed(run, head, monkeypatch)
    before = read_record(run)
    ref = before.entries[-1]["extensions"][NAMESPACE]["output_ref"]
    (run / "content/objects" / (ref["object_id"] + ".blob")).write_bytes(b"corrupt")
    with pytest.raises(RecordError) as caught:
        rail.continue_run(run, head)
    assert caught.value.reason == "invalid_content_encoding"
    assert read_record(run, verify_payloads=False).entries == before.entries
    assert effect_path(run).read_text() == "effect\n"


# AGENT developer SHALL IMPLEMENT FUNCTION run_pr7_mutations.
def run_pr7_mutations():
    """Executable controls and mechanism-disabling mutants; no history/network.

    Run with TMPDIR inside the ignored worktree scratch directory. Each copy is
    removed, while per-control/per-mutant logs and JSON remain in .test-container.
    Kills require failed tests at runtime, never collection/import failures.
    """
    import json
    import shutil
    import tempfile

    repo = Path(__file__).resolve().parents[1]
    evidence = repo / ".test-container"
    evidence.mkdir(exist_ok=True)
    scratch = Path(tempfile.mkdtemp(prefix="pr7-mutations-"))
    intent = "test_intent_before_effect_observation_before_gate"
    crash = "test_crash_after_observation_replays_gate_without_action_or_merge"
    halt = "test_gate_halt_retains_observation_state_and_all_source_refs"
    budget = "test_intents_charge_work_and_zero_budget_observation_can_transition"
    head = "test_continue_exact_head_on_every_operation_path"
    mutations = [
        ("launch-before-intent", intent, "runner.py", "launch-order", ""),
        (
            "route-before-observation",
            intent,
            "runner.py",
            '    writer.append(\n        "observation",\n        {\n            "intent_digest": intent,',
            '    _route_observation(writer, binding, program, node)\n    writer.append(\n        "observation",\n        {\n            "intent_digest": intent,',
        ),
        (
            "reinvoke-observation",
            crash,
            "runner.py",
            '        if view.position["pending_observation"] is None:',
            "        if True:",
        ),
        ("remerge-observation", crash, "runner.py", "remerge", ""),
        (
            "gate-stop-rollback",
            halt,
            "runner.py",
            "    if writer.actions_v2_operation:\n        detail = {",
            '    if writer.actions_v2_operation:\n        if extensions is not None:\n            writer.view.position["state_ref"] = extensions["org.trugs.actions-gates-v2"]["pre_state_ref"]\n        detail = {',
        ),
        (
            "omit-runner-evidence",
            halt,
            "runner.py",
            'runner_evidence_ref=_object(\n            writer, {"return_counts": counts, "transport": refs}\n        ),',
            "runner_evidence_ref=None,",
        ),
        (
            "missing-operand-live-fallback",
            "test_missing_gate_operand_reports_replay_unavailable",
            "record.py",
            '                        reason = "gate_replay_unavailable"',
            "                        from .runner import _invoke_action\n                        _invoke_action(self, None, None, None, None)",
        ),
        (
            "fresh-action-zero-budget",
            budget,
            "runner.py",
            "    if work >= program.max_steps:",
            "    if False:",
        ),
        (
            "gate-charges-work",
            budget,
            "runner.py",
            "    outcomes = available_routes(node, view.position)",
            '    if _action_work(view) >= program.max_steps:\n        _execution_halt(writer, "step_budget_exceeded", {"work_used": _action_work(view)})\n    outcomes = available_routes(node, view.position)',
        ),
        (
            "digest-only-head",
            head,
            "record.py",
            "and set(expected) == set(observed)\n        and all(\n            type(expected[k]) is type(v) and expected[k] == v\n            for k, v in observed.items()\n        )",
            'and expected.get("entry_digest") == observed["entry_digest"]',
        ),
        (
            "refresh-caller-head",
            head,
            "record.py",
            "            if not same_head(self.expected_head, self.head):",
            "            self.expected_head = clone(self.head)\n            if not same_head(self.expected_head, self.head):",
        ),
    ]
    results = []
    try:
        for name, selection, module, before, after in mutations:
            copy = scratch / name
            shutil.copytree(
                repo / "src", copy / "src", ignore=shutil.ignore_patterns("__pycache__")
            )
            shutil.copytree(
                repo / "examples",
                copy / "examples",
                ignore=shutil.ignore_patterns("__pycache__"),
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
                "tests/test_continue_v2.py",
                "tests/test_gate_replay.py",
                "-k",
                selection,
                "--basetemp=" + str(copy / "temp"),
            ]
            control = subprocess.run(
                command, cwd=copy, env=env, capture_output=True, text=True, check=False
            )
            (evidence / ("pr7-" + name + ".control.log")).write_text(
                control.stdout + control.stderr
            )
            if control.returncode != 0:
                raise RuntimeError("control failed: " + name)
            path = copy / "src/executable_trug" / module
            source = path.read_text()
            if before == "launch-order":
                start = source.index(
                    '    writer.append(\n        "step_intent",',
                    source.index("def _invoke_action"),
                )
                end = source.index("    # Publication and admission", start)
                block = source[start:end]
                source = (
                    source[:start]
                    + '    intent = writer.head["entry_digest"]\n'
                    + source[end:]
                )
                location = source.index(
                    "    try:\n        refs = publish_step_capture(writer, capture)"
                )
                source = source[:location] + block + source[location:]
            elif before == "remerge":
                start = source.index("def _route_observation")
                prior, tail = source[:start], source[start:]
                anchor = "    position = clone(view.position)"
                assert tail.count(anchor) == 1
                tail = tail.replace(
                    anchor,
                    anchor
                    + """
    from .step_protocol import candidate_state
    response = view.values[tuple(observation["data"]["response_ref"][k] for k in ("object_id", "codec", "byte_length", "media_type"))]
    post = candidate_state(program, node, view.state, response,
                           Path(binding["snapshot_store"]) / binding["snapshot_id"] / "tree",
                           token=response["invocation_token"])
    position["state_ref"] = _object(writer, post)
""",
                )
                source = prior + tail
            else:
                if source.count(before) != 1:
                    raise RuntimeError("mutation target not unique: " + name)
                source = source.replace(before, after)
            path.write_text(source)
            mutant = subprocess.run(
                command, cwd=copy, env=env, capture_output=True, text=True, check=False
            )
            output = mutant.stdout + mutant.stderr
            (evidence / ("pr7-" + name + ".mutant.log")).write_text(output)
            killed = (
                mutant.returncode == 1
                and "FAILED tests/" in output
                and "ERROR collecting" not in output
            )
            results.append(
                {
                    "mutation": name,
                    "test": selection,
                    "control_exit": control.returncode,
                    "mutant_exit": mutant.returncode,
                    "killed": killed,
                }
            )
            print(json.dumps(results[-1]), flush=True)
            for directory, _, _ in os.walk(copy):
                Path(directory).chmod(0o700)
            shutil.rmtree(copy)
        (evidence / "pr7-mutations.json").write_text(
            json.dumps({"results": results}, indent=2)
        )
        return 0 if all(row["killed"] for row in results) else 1
    finally:
        for directory, _, _ in os.walk(scratch):
            Path(directory).chmod(0o700)
        shutil.rmtree(scratch)


if __name__ == "__main__":
    if sys.argv[1:] != ["--mutations"]:
        raise SystemExit("usage: python tests/test_gate_replay.py --mutations")
    raise SystemExit(run_pr7_mutations())
