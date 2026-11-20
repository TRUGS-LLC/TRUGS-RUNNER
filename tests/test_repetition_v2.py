# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""PR8 retained-request repetition and explicit human resolution; J §§6–7."""

import os
import shutil
import subprocess
import sys
from itertools import pairwise
from pathlib import Path

import pytest
from test_continue_v2 import continue_fixture, effect_path, retained_value

from executable_trug import rail, runner
from executable_trug.actions_record import NAMESPACE, invocation_request
from executable_trug.json_codec import clone, dumps
from executable_trug.record import OperationWriter, read_record
from executable_trug.record_schema import RecordError


# AGENT developer SHALL IMPLEMENT FUNCTION interrupted_run.
def interrupted_run(tmp_path, monkeypatch, *, safe=False, budget=4, real_crash=False):
    def edit(document):
        act = next(n for n in document["nodes"] if n["id"] == "act")
        act["properties"]["safe_to_repeat"] = safe
        props = document["nodes"][0]["properties"]
        props["max_steps"] = budget
        props["state"] = {"count": []}
        props["state_rules"]["count"] = {"schema": {"type": "array"}, "merge": "append"}

    run, head, root = continue_fixture(
        tmp_path, edit=edit, response='response["state_patch"] = {"count": [1]}'
    )
    if real_crash:
        script = """import os, sys
from executable_trug import runner
from executable_trug.record import OperationWriter
from executable_trug.json_codec import loads
append = OperationWriter.append
def crash(writer, kind, data, *args):
    if kind == "observation": os._exit(73)
    return append(writer, kind, data, *args)
OperationWriter.append = crash
runner.continue_run(sys.argv[1], loads(sys.argv[2]))
"""
        result = subprocess.run(
            [sys.executable, "-c", script, str(run), dumps(head)],
            env=dict(
                os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src")
            ),
            capture_output=True,
            check=False,
            timeout=30,
        )
        assert result.returncode == 73, result.stderr
    else:
        append = OperationWriter.append

        def crash(writer, kind, data, *args):
            if kind == "observation":
                raise KeyboardInterrupt("before observation")
            return append(writer, kind, data, *args)

        with monkeypatch.context() as patch:
            patch.setattr(OperationWriter, "append", crash)
            with pytest.raises(KeyboardInterrupt):
                rail.continue_run(run, head)
    view = read_record(run)
    assert view.entries[-1]["kind"] == "step_intent"
    assert view.state == {"count": []}
    assert effect_path(run).read_text() == "effect\n"
    return run, view, root


# AGENT SHALL VALIDATE RECORD test_safe_repeat_uses_original_input_state_and_new_counted_intent.
@pytest.mark.parametrize("kind", ["retained", "budget", "repeat_interrupt"])
def test_safe_repeat_uses_original_input_state_and_new_counted_intent(
    tmp_path, monkeypatch, kind
):
    run, before, root = interrupted_run(
        tmp_path,
        monkeypatch,
        safe=True,
        budget=1 if kind == "budget" else 4,
        real_crash=True,
    )
    original = before.entries[-1]
    request = retained_value(before, original["data"]["request_ref"])
    (root / "endpoint.py").write_text("raise RuntimeError('installed edit')")

    def forbidden(*args, **kwargs):
        pytest.fail("repeat resolved bindings or presentations again")

    monkeypatch.setattr(runner, "prepare_action_supply", forbidden)
    if kind == "budget":
        with pytest.raises(RecordError) as caught:
            rail.continue_run(run, before.head, processes_stopped=True)
        assert caught.value.reason == "step_budget_exceeded"
        after = read_record(run)
        assert sum(e["kind"] == "step_intent" for e in after.entries) == 1
        assert effect_path(run).read_text() == "effect\n"
        detail = retained_value(after, after.entries[-1]["data"]["detail_ref"])
        assert detail["work_used"] == detail["max_steps"] == 1 and detail["citations"]
        return
    if kind == "repeat_interrupt":
        append = OperationWriter.append

        def crash(writer, entry_kind, data, *args):
            if entry_kind == "observation":
                raise KeyboardInterrupt()
            return append(writer, entry_kind, data, *args)

        with monkeypatch.context() as patch:
            patch.setattr(OperationWriter, "append", crash)
            with pytest.raises(KeyboardInterrupt):
                rail.continue_run(run, before.head, processes_stopped=True)
        before = read_record(run)
        assert before.position["invocations"] == {"act": 2}
    result = rail.continue_run(run, before.head, processes_stopped=True)
    after = read_record(run)
    intents = [e for e in after.entries if e["kind"] == "step_intent"]
    assert result["status"] == "terminal" and result["head"] == after.head
    assert (
        result["work_used"] == len(intents) == (3 if kind == "repeat_interrupt" else 2)
    )
    assert (
        result["programme_state"] == {"count": [1]} and result["position"]["steps"] == 1
    )
    assert effect_path(run).read_text() == "effect\n" * len(intents)
    tokens = []
    for prior, current in pairwise(intents):
        content = retained_value(after, current["data"]["request_ref"])
        wire = invocation_request(content)
        assert content["retry_of_intent_digest"] == prior["digest"]
        assert content["operator_choice"] is None
        assert current["extensions"][NAMESPACE] == original["extensions"][NAMESPACE]
        assert {k: v for k, v in wire.items() if k != "invocation_token"} == {
            k: v for k, v in request.items() if k != "invocation_token"
        }
    tokens = [
        invocation_request(retained_value(after, e["data"]["request_ref"]))[
            "invocation_token"
        ]
        for e in intents
    ]
    assert len(set(tokens)) == len(tokens)


# AGENT SHALL VALIDATE RECORD test_unsafe_retry_needs_head_quiescence_and_retained_request.
@pytest.mark.parametrize("fault", ["none", "quiescence", "stale", "missing", "corrupt"])
def test_unsafe_retry_needs_head_quiescence_and_retained_request(
    tmp_path, monkeypatch, fault
):
    run, before, _ = interrupted_run(tmp_path, monkeypatch)
    head = clone(before.head)
    if fault == "stale":
        head["sequence"] += 1
    elif fault in {"missing", "corrupt"}:
        ref = before.entries[-1]["data"]["request_ref"]
        path = run / "content/objects" / (ref["object_id"] + ".blob")
        if fault == "missing":
            path.unlink()
        else:
            path.write_bytes(b"corrupt")
    if fault != "none":
        with pytest.raises(RecordError) as caught:
            rail.continue_run(
                run,
                head,
                operator_choice="retry",
                processes_stopped=fault != "quiescence",
            )
        assert (
            caught.value.reason
            == {
                "quiescence": "process_quiescence_unknown",
                "stale": "stale_head",
                "missing": "content_lost",
                "corrupt": "invalid_content_encoding",
            }[fault]
        )
        assert read_record(run, verify_payloads=False).head == before.head
        assert effect_path(run).read_text() == "effect\n"
        return
    with pytest.raises(RecordError) as caught:
        rail.continue_run(run, head, processes_stopped=True)
    assert caught.value.reason == "invocation_unresolved"
    halted = read_record(run)
    detail = retained_value(halted, halted.entries[-1]["data"]["detail_ref"])
    assert (
        detail["accepted_resolutions"] == ["retry", "abandon"] and detail["citations"]
    )
    reported = rail.continue_run(run, halted.head, processes_stopped=True)
    assert reported["head"] == halted.head
    assert reported["accepted_resolutions"] == ["retry", "abandon"]
    assert effect_path(run).read_text() == "effect\n"
    result = rail.continue_run(
        run, halted.head, operator_choice="retry", processes_stopped=True
    )
    after = read_record(run)
    content = retained_value(after, after.entries[-3]["data"]["request_ref"])
    assert content["operator_choice"] == "retry"
    assert content["retry_of_intent_digest"] == before.entries[-1]["digest"]
    assert result["work_used"] == 2 and result["programme_state"] == {"count": [1]}
    assert effect_path(run).read_text() == "effect\neffect\n"


# AGENT SHALL VALIDATE RECORD test_retry_choice_is_durable_only_with_new_intent.
def test_retry_choice_is_durable_only_with_new_intent(tmp_path, monkeypatch):
    run, before, _ = interrupted_run(tmp_path, monkeypatch)
    append = OperationWriter.append

    def crash(writer, kind, data, *args):
        if kind == "step_intent":
            raise KeyboardInterrupt("before retry publication")
        return append(writer, kind, data, *args)

    with monkeypatch.context() as patch:
        patch.setattr(OperationWriter, "append", crash)
        with pytest.raises(KeyboardInterrupt):
            rail.continue_run(
                run, before.head, operator_choice="retry", processes_stopped=True
            )
    assert read_record(run).entries == before.entries
    with pytest.raises(RecordError) as caught:
        rail.continue_run(run, before.head, processes_stopped=True)
    assert caught.value.reason == "invocation_unresolved"
    halted = read_record(run)
    assert effect_path(run).read_text() == "effect\n"

    # Published retry remains unsafe after another interruption.
    def after_intent(writer, kind, data, *args):
        result = append(writer, kind, data, *args)
        if kind == "step_intent":
            raise KeyboardInterrupt("after retry publication")
        return result

    with monkeypatch.context() as patch:
        patch.setattr(OperationWriter, "append", after_intent)
        with pytest.raises(KeyboardInterrupt):
            rail.continue_run(
                run, halted.head, operator_choice="retry", processes_stopped=True
            )
    retry = read_record(run)
    assert retry.entries[-1]["kind"] == "step_intent"
    with pytest.raises(RecordError) as caught:
        rail.continue_run(run, retry.head, processes_stopped=True)
    assert caught.value.reason == "invocation_unresolved"
    assert effect_path(run).read_text() == "effect\n"


# AGENT SHALL VALIDATE RECORD test_invalid_result_and_gate_failure_never_auto_repeat.
@pytest.mark.parametrize("fault", ["response", "state", "gate", "corrupt"])
def test_invalid_result_and_gate_failure_never_auto_repeat(tmp_path, fault):
    def edit(document):
        next(n for n in document["nodes"] if n["id"] == "act")["properties"][
            "safe_to_repeat"
        ] = True
        if fault == "gate":
            next(n for n in document["nodes"] if n["id"] == "gate")["properties"][
                "route_gate"
            ]["cases"][0]["predicate"] = {
                "equals": {
                    "field": {"source": "result", "path": ["answer"]},
                    "constant": {"value": "other"},
                }
            }

    run, head, _ = continue_fixture(
        tmp_path,
        edit=edit,
        response={
            "response": 'response["bad"] = True',
            "state": 'response["state_patch"] = {"unknown": 1}',
        }.get(fault),
    )
    if fault == "corrupt":
        view = read_record(run)
        ref = view.entries[0]["data"]["input_ref"]
        (run / "content/objects" / (ref["object_id"] + ".blob")).write_bytes(b"bad")
    with pytest.raises(RecordError) as caught:
        rail.continue_run(run, head)
    assert (
        caught.value.reason
        == {
            "response": "step_response_invalid",
            "state": "state_result_invalid",
            "gate": "gate_result_invalid",
            "corrupt": "invalid_content_encoding",
        }[fault]
    )
    before = read_record(run, verify_payloads=False)
    if fault == "corrupt":
        with pytest.raises(RecordError):
            rail.continue_run(run, before.head, processes_stopped=True)
    else:
        assert (
            rail.continue_run(run, before.head, processes_stopped=True)["head"]
            == before.head
        )
        with pytest.raises(RecordError) as caught:
            rail.continue_run(
                run, before.head, operator_choice="retry", processes_stopped=True
            )
        assert caught.value.reason == "retry_not_available"
    assert read_record(run, verify_payloads=False).entries == before.entries
    assert (
        effect_path(run).read_text() == "effect\n"
        if fault != "corrupt"
        else not effect_path(run).exists()
    )


# AGENT SHALL VALIDATE RECORD test_abandon_and_terminal_are_idempotent_at_exact_head.
@pytest.mark.parametrize("path", ["unresolved", "budget", "terminal"])
@pytest.mark.parametrize(
    "field", ["run_id", "record_version", "sequence", "entry_digest"]
)
def test_abandon_and_terminal_are_idempotent_at_exact_head(
    tmp_path, monkeypatch, path, field
):
    if path == "terminal":
        run, head, _ = continue_fixture(tmp_path)
        rail.continue_run(run, head)
    else:
        run, before, _ = interrupted_run(tmp_path, monkeypatch, safe=True, budget=1)
        if path == "budget":
            with pytest.raises(RecordError, match="step_budget_exceeded"):
                rail.continue_run(run, before.head, processes_stopped=True)
        before = read_record(run)
        with pytest.raises(RecordError) as caught:
            rail.continue_run(
                run,
                before.head,
                operator_choice="abandon",
                operator_note="stop λ",
                processes_stopped=True,
            )
        assert caught.value.reason == "operator_abandoned"
        after = read_record(run)
        assert len(after.entries) == len(before.entries) + 1
        detail = retained_value(after, after.entries[-1]["data"]["detail_ref"])
        assert detail["operator_note"] == "stop λ" and detail["citations"]
    closed = read_record(run)
    assert (
        rail.continue_run(run, closed.head, processes_stopped=True)[
            "accepted_resolutions"
        ]
        == []
    )
    for choice in (None, "abandon", "retry"):
        assert (
            rail.continue_run(
                run, closed.head, operator_choice=choice, processes_stopped=True
            )["head"]
            == closed.head
        )
    stale = clone(closed.head)
    stale[field] = "wrong" if isinstance(stale[field], str) else stale[field] + 1
    with pytest.raises(RecordError) as caught:
        rail.continue_run(run, stale, operator_choice="abandon", processes_stopped=True)
    assert caught.value.reason == "stale_head"
    assert read_record(run).entries == closed.entries


# AGENT SHALL VALIDATE RECORD test_safe_repeat_declaration_is_closed_and_ordinary_only.
@pytest.mark.parametrize("value", [None, 0, 1, "true", [], {}])
def test_safe_repeat_declaration_is_closed_and_ordinary_only(tmp_path, value):
    def edit(document):
        next(n for n in document["nodes"] if n["id"] == "act")["properties"][
            "safe_to_repeat"
        ] = value

    with pytest.raises(RecordError) as caught:
        continue_fixture(tmp_path, edit=edit)
    assert caught.value.evidence


# AGENT SHALL VALIDATE RECORD test_pr8_mechanism_disabling_mutations.
@pytest.mark.parametrize(
    "mutation",
    [
        "resolve",
        "token",
        "charge",
        "unsafe",
        "quiescence",
        "choice",
        "invalid",
        "abandon",
        "head",
    ],
)
def test_pr8_mechanism_disabling_mutations(tmp_path, mutation):
    """Each plan row has a passing control and a runtime-failing disabled guard."""
    root = Path(__file__).resolve().parents[1]
    candidate = tmp_path / "candidate"
    shutil.copytree(
        root / "src", candidate / "src", ignore=shutil.ignore_patterns("__pycache__")
    )
    (candidate / "tests").mkdir()
    for name in ("test_repetition_v2.py", "test_continue_v2.py", "test_actions_v2.py"):
        shutil.copyfile(root / "tests" / name, candidate / "tests" / name)
    rules = {
        "resolve": (
            "if retry:\n        from .actions_record import invocation_request",
            "if retry:\n        prepare_action_supply(program, node, position, view.input, view.state, definition_root=definition_root, artifact_root=workspace['evidence_dir'], runner_root=Path(__file__).resolve().parents[1])\n        from .actions_record import invocation_request",
            "test_safe_repeat_uses_original_input_state_and_new_counted_intent",
        ),
        "token": (
            'request["invocation_token"] = str(uuid4())',
            'request["invocation_token"] = request["invocation_token"]',
            "test_safe_repeat_uses_original_input_state_and_new_counted_intent",
        ),
        "charge": (
            'return sum(view.position["invocations"].values())',
            'return sum(entry["kind"] == "step_intent" and "invocation_request" not in view.values[(entry["data"]["request_ref"]["object_id"], entry["data"]["request_ref"]["codec"], entry["data"]["request_ref"]["byte_length"], entry["data"]["request_ref"]["media_type"])] for entry in view.entries)',
            "test_safe_repeat_uses_original_input_state_and_new_counted_intent",
        ),
        "unsafe": (
            'if not safe_repeat(program, node) and operator_choice != "retry":',
            'if False and not safe_repeat(program, node) and operator_choice != "retry":',
            "test_unsafe_retry_needs_head_quiescence_and_retained_request",
        ),
        "quiescence": (
            "if processes_stopped is not True:",
            "if False and processes_stopped is not True:",
            "test_unsafe_retry_needs_head_quiescence_and_retained_request",
        ),
        "choice": (
            "if interrupted:\n",
            'if interrupted and operator_choice is None:\n            operator_choice = "retry"\n        if interrupted:\n',
            "test_retry_choice_is_durable_only_with_new_intent",
        ),
        "invalid": (
            'elif view.position["phase"] == "halted":\n            return _v2_result(writer, program)',
            'elif view.position["phase"] == "halted":\n            _invoke_action(writer, binding, program, node, adapter_values)\n            return _v2_result(writer, program)',
            "test_invalid_result_and_gate_failure_never_auto_repeat",
        ),
        "abandon": (
            'or view.position["halt_reason"] == "operator_abandoned"\n        ):',
            "or False\n        ):",
            "test_abandon_and_terminal_are_idempotent_at_exact_head",
        ),
        "head": (
            "from .actions_record import safe_repeat\n",
            "from .actions_record import safe_repeat\n\n    expected_head = read_record(run_dir, verify_payloads=False).head\n",
            "test_abandon_and_terminal_are_idempotent_at_exact_head",
        ),
    }
    old, new, test = rules[mutation]
    source = candidate / "src/executable_trug/runner.py"
    original = source.read_text()
    assert original.count(old) == 1, mutation
    env = dict(os.environ, PYTHONPATH=str(candidate / "src"))
    env.pop("PYTEST_ADDOPTS", None)
    command = [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "tests/test_repetition_v2.py",
        "-k",
        test,
    ]
    control = subprocess.run(
        command,
        cwd=candidate,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert control.returncode == 0, control.stdout + control.stderr
    source.write_text(original.replace(old, new, 1))
    if mutation == "quiescence":
        record = candidate / "src/executable_trug/record.py"
        text = record.read_text()
        guard = "if self._interrupted and self.processes_stopped is not True:"
        assert text.count(guard) == 1
        record.write_text(
            text.replace(
                guard,
                "if False and self._interrupted and self.processes_stopped is not True:",
                1,
            )
        )
    mutant = subprocess.run(
        command,
        cwd=candidate,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert mutant.returncode == 1, mutant.stdout + mutant.stderr
    assert (
        "FAILED tests/test_repetition_v2.py::" in mutant.stdout
        and "ERROR collecting" not in mutant.stdout
    ), mutant.stdout + mutant.stderr
