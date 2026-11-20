# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""One executable TRUG choosing from a second, data TRUG, gated by the rail."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import LocalOperations, captured_root, legacy_faq_graph
from test_record_start import value

from executable_trug import admission

rail = LocalOperations()
from executable_trug.pin import pin_graph
from executable_trug.program import ProgramError, load_program
from executable_trug.record import OperationWriter, read_record
from executable_trug.record_schema import RecordError

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = legacy_faq_graph().parent
GRAPH = EXAMPLE / "faq-answer.trug.json"
FAQ = EXAMPLE / "faq.trug.json"
WORKER = EXAMPLE / "workers" / "deterministic_worker.py"
ORACLE = EXAMPLE / "audit" / "oracle.py"
QUESTION = "How do I reset my password?"


def _questions():
    faq = json.loads(FAQ.read_text(encoding="utf-8"))
    return [(node["id"], node["properties"]["question"]) for node in faq["nodes"]]


def _copy(tmp_path):
    shutil.copytree(EXAMPLE, tmp_path / "example")
    return tmp_path / "example" / GRAPH.name, tmp_path / "example"


# AGENT SHALL VALIDATE RECORD graph SUBJECT_TO INTERFACE size.
def test_the_example_is_small() -> None:
    """The smallest graph found that shows one choice gated against the FAQ TRUG."""

    document = json.loads(GRAPH.read_text(encoding="utf-8"))
    assert len(document["nodes"]) == 10
    assert len(document["edges"]) == 10
    gates = [edge for edge in document["edges"] if "key" in edge.get("properties", {})]
    assert gates == [
        {
            "from_id": "choose_answer",
            "to_id": "faq",
            "relation": "SUBJECT_TO",
            "properties": {"key": "answer", "requires": "answer", "type": "RECORD"},
        }
    ]


# AGENT SHALL VALIDATE DATA faq SUBJECT_TO INTERFACE digest.
def test_a_changed_faq_trug_fails_admission(tmp_path) -> None:
    """The FAQ TRUG is pinned like a capability: editing it makes the graph inadmissible."""

    graph, root = _copy(tmp_path)
    assert admission.check_admission(json.loads(graph.read_text()), root) == ()
    faq = root / FAQ.name
    document = json.loads(faq.read_text())
    document["nodes"][0]["properties"]["answer"] = "Something else."
    faq.write_text(json.dumps(document, indent=2) + "\n")
    violations = admission.check_admission(json.loads(graph.read_text()), root)
    assert len(violations) == 1
    assert "data 'faq'" in violations[0] and "but the graph pins" in violations[0]
    with pytest.raises(ProgramError, match="but the graph pins"):
        load_program(graph, root)

    pin_graph(graph, root)
    assert load_program(graph, root).data["faq"].digest == admission.file_digest(faq)


# AGENT SHALL VALIDATE DATA faq SUBJECT_TO INTERFACE core.
def test_gated_data_must_be_a_trug(tmp_path) -> None:
    """Pinned data that is not a TRUG cannot gate a choice, even when re-pinned."""

    graph, root = _copy(tmp_path)
    (root / FAQ.name).write_text('{"not": "a trug"}\n')
    pin_graph(graph, root)
    with pytest.raises(ProgramError, match="cannot gate a choice"):
        load_program(graph, root)


# AGENT SHALL VALIDATE ALL RECORD gate.
def test_a_gate_must_leave_an_observation_node_for_pinned_data() -> None:
    """A gate on a terminal, or onto unpinned DATA, is refused at admission."""

    document = json.loads(GRAPH.read_text())
    document["edges"].append(
        {
            "from_id": "passed",
            "to_id": "oracle",
            "relation": "SUBJECT_TO",
            "properties": {"key": "answer"},
        }
    )
    violations = admission.check_gates(document["nodes"], document["edges"])
    assert any("does not leave an observation node" in v for v in violations)
    assert any("does not end at pinned DATA" in v for v in violations)


# AGENT SHALL VALIDATE RECORD state SUBJECT_TO INTERFACE gate.
def test_a_gate_on_an_undeclared_state_key_is_refused(tmp_path) -> None:
    """A gate may only constrain a key the programme declares."""

    graph, root = _copy(tmp_path)
    document = json.loads(graph.read_text())
    for edge in document["edges"]:
        if edge.get("properties", {}).get("key") == "answer":
            edge["properties"]["key"] = "reply"
    graph.write_text(json.dumps(document, indent=2) + "\n")
    with pytest.raises(ProgramError, match="gates 'reply'"):
        load_program(graph, root)


COUNTING_WORKER = """from pathlib import Path
count = Path(__file__).with_name("worker-count.txt")
count.write_text(str(int(count.read_text() if count.exists() else "0") + 1))
print("CHOICE: {choice}")
"""


# AGENT SHALL VALIDATE ALL RECORD gate SUBJECT_TO INTERFACE declaration.
def test_a_gate_must_declare_what_it_admits(tmp_path) -> None:
    """A gate with no `requires`, or whose data holds no admissible node, is refused."""

    graph, root = _copy(tmp_path)
    document = json.loads(graph.read_text())
    for edge in document["edges"]:
        if edge.get("properties", {}).get("key") == "answer":
            del edge["properties"]["requires"]
    violations = admission.check_admission(document, root)
    assert any("properties.requires" in v for v in violations)

    for edge in document["edges"]:
        if edge.get("properties", {}).get("key") == "answer":
            edge["properties"]["requires"] = "no_such_property"
    violations = admission.check_admission(document, root)
    assert violations == (
        "data 'faq' holds no node the gate from 'choose_answer' admits",
    )


def _gate_edge(document):
    return next(
        edge
        for edge in document["edges"]
        if edge["relation"] == "SUBJECT_TO" and edge["to_id"] == "faq"
    )


def _drop_key(document):
    del _gate_edge(document)["properties"]["key"]


def _empty_key(document):
    _gate_edge(document)["properties"]["key"] = ""


def _no_requires(document):
    del _gate_edge(document)["properties"]["requires"]


def _undeclared_key(document):
    _gate_edge(document)["properties"]["key"] = "reply"


def _misspelt_property(document):
    _gate_edge(document)["properties"]["types"] = "RECORD"


def _no_properties(document):
    del _gate_edge(document)["properties"]


def _properties_not_an_object(document):
    _gate_edge(document)["properties"] = ["answer"]


def _empty_type(document):
    _gate_edge(document)["properties"]["type"] = ""


def _second_gate_on_the_key(document):
    document["edges"].append(json.loads(json.dumps(_gate_edge(document))))


def _other_edge_to_data(document):
    document["edges"].append(
        {"from_id": "check_answer", "to_id": "faq", "relation": "DEPENDS_ON"}
    )


def _gate_not_to_data(document):
    edge = json.loads(json.dumps(_gate_edge(document)))
    edge["to_id"] = "oracle"
    document["edges"].append(edge)


def _initial_value_not_admitted(document):
    document["nodes"][0]["properties"]["state"]["answer"] = "not_in_the_faq"


MALFORMED = {
    "keyless": (_drop_key, "names no state key"),
    "empty-key": (_empty_key, "names no state key"),
    "no-requires": (_no_requires, "declares no required property"),
    "undeclared-key": (_undeclared_key, "which the root does not declare"),
    "misspelt-property": (_misspelt_property, "which a gate does not read"),
    "no-properties": (_no_properties, "carries no properties"),
    "properties-not-an-object": (_properties_not_an_object, "carries no properties"),
    "empty-type": (_empty_type, "declares an empty properties.type"),
    "second-gate-on-the-key": (_second_gate_on_the_key, "a second time"),
    "other-edge-to-data": (_other_edge_to_data, "ends at DATA but is not a gate"),
    "gate-not-to-data": (_gate_not_to_data, "does not end at pinned DATA"),
    "initial-value-not-admitted": (
        _initial_value_not_admitted,
        "does not admit",
    ),
}


# AGENT SHALL VALIDATE ALL RECORD gate OR THROW EXCEPTION.
@pytest.mark.parametrize("case", sorted(MALFORMED))
def test_a_malformed_gate_is_refused_at_admission(tmp_path, case) -> None:
    """Every malformed gate, and every other edge to DATA, fails closed at admission.

    Nothing about a gate is silently ignored: a gate missing its key would otherwise
    compile to no gate at all and let any choice through.
    """

    mutate, message = MALFORMED[case]
    graph, root = _copy(tmp_path)
    document = json.loads(graph.read_text())
    mutate(document)
    violations = admission.check_admission(document, root)
    assert any(message in violation for violation in violations), violations
    graph.write_text(json.dumps(document, indent=2) + "\n")
    with pytest.raises(ProgramError):
        load_program(graph, root)


# AGENT SHALL VALIDATE RECORD safe_repeat_budget.
def test_safe_v2_interruption_exhausts_budget_without_replacing_unsafe_case(
    tmp_path, monkeypatch
):
    """J §9 addition; FAQ's dataset/worker v2 migration is ordered in PR15."""
    from test_continue_v2 import effect_path, retained_value
    from test_repetition_v2 import interrupted_run

    from executable_trug import rail

    run, before, _ = interrupted_run(tmp_path, monkeypatch, safe=True, budget=1)
    with pytest.raises(RecordError) as caught:
        rail.continue_run(run, before.head, processes_stopped=True)
    assert caught.value.reason == "step_budget_exceeded"
    halted = read_record(run)
    assert halted.state == before.state and effect_path(run).read_text() == "effect\n"
    detail = retained_value(halted, halted.entries[-1]["data"]["detail_ref"])
    assert detail["work_used"] == detail["max_steps"] == 1 and detail["citations"]
    assert (
        rail.continue_run(run, halted.head, processes_stopped=True)["head"]
        == halted.head
    )
    with pytest.raises(RecordError) as caught:
        rail.continue_run(
            run, halted.head, operator_choice="abandon", processes_stopped=True
        )
    assert caught.value.reason == "operator_abandoned"
    abandoned = read_record(run)
    assert (
        rail.continue_run(
            run, abandoned.head, operator_choice="abandon", processes_stopped=True
        )["head"]
        == abandoned.head
    )
    assert len(abandoned.entries) == len(halted.entries) + 1


# AGENT SHALL VALIDATE RECORD test_faq_v2_domain_membership_and_wrong_authorized_choice.
@pytest.mark.parametrize("case", ["correct", "wrong", "off-faq", "unknown"])
def test_faq_v2_domain_membership_and_wrong_authorized_choice(tmp_path, case):
    from faq_v2 import advance, drive, response, start

    question = QUESTION if case != "unknown" else "What is the meaning of life?"
    run, view, adapter, _ = start(tmp_path, question)
    if case in {"wrong", "off-faq"}:
        adapter["EXECUTABLE_TRUG_AGENT"] += " --" + case
    if case == "off-faq":
        with pytest.raises(RecordError) as caught:
            advance(run, view, adapter)
        assert caught.value.reason == "state_result_invalid"
        record = read_record(run)
        assert record.state == {"answer": None}
        assert record.position["cursor"] == "choose_answer"
        detail = value(record, record.entries[-1]["data"]["detail_ref"])
        assert detail["failing_value"] == "not_in_the_faq" and detail["citations"]
        before = record.head
        assert advance(run, {"head": before}, adapter)["head"] == before
        assert not any(
            e["kind"] == "step_intent" and e["data"]["node"] == "check_answer"
            for e in record.entries
        )
        return
    view = drive(run, view, adapter)
    record = read_record(run)
    assert view["position"]["cursor"] == ("passed" if case == "correct" else "failed")
    assert record.entries[0]["data"]["step_protocol_version"] == 2
    assert all(
        e["data"]["outcome"] == "accepted"
        for e in record.entries
        if e["kind"] == "observation"
    )
    if case != "unknown":
        report = response(record, "check_answer")["result"]
        assert report["evidence"]["integrity"] == []
        assert bool(report["evidence"]["completion"]) == (case == "wrong")
        assert (record.state["answer"] == "reset_password") == (case == "correct")
    else:
        assert record.state == {"answer": None}
        assert (
            response(record, "choose_answer")["result"]["status"] == "dispatch_failed"
        )


# AGENT SHALL VALIDATE RECORD test_faq_request_contains_exact_selected_dataset_fields.
def test_faq_request_contains_exact_selected_dataset_fields(tmp_path):
    from faq_v2 import advance, drive, observation, start, value

    def edit(document, root):
        props = document["nodes"][0]["properties"]
        props["state"]["private"] = "SECRET_STATE"
        props["state_rules"]["private"] = {
            "schema": {"type": "string"},
            "merge": "replace",
        }

    context = tmp_path / "worker-context.json"
    worker = tmp_path / "capture.py"
    worker.write_text(
        "import json,os,sys\nfrom pathlib import Path\n"
        f"Path({str(context)!r}).write_text(json.dumps({{'env':dict(os.environ),'cwd':os.getcwd()}}))\n"
        "sys.stdin.read()\nprint('CHOICE: reset_password')\n"
    )
    run, view, adapter, root = start(
        tmp_path, edit=edit, worker=f"{sys.executable} {worker}"
    )
    # Existing runs must use captured definitions, including the selected projection.
    (root / "faq.trug.json").write_text("broken installed FAQ")
    (root / "faq-choices.json").write_text("broken installed choices")
    view = advance(run, view, adapter)
    view = drive(run, view, adapter)
    record = read_record(run)
    assert view["position"]["cursor"] == "passed"
    worker_context = json.loads(context.read_text())
    assert worker_context["cwd"] == "/"
    for key in ["EXECUTABLE_TRUG_AGENT", "PYTHONPATH", "EXECUTABLE_TRUG_TICKET"]:
        assert key not in worker_context["env"]
    assert str(run) not in json.dumps(worker_context)
    expected = [{"id": i, "question": q} for i, q in _questions()]
    for intent in (e for e in record.entries if e["kind"] == "step_intent"):
        wire = value(record, intent["data"]["request_ref"])
        assert wire["input"] == (
            {"question": QUESTION, "entries": expected}
            | (
                {
                    "answer": "reset_password",
                    "dataset_nodes": json.loads(
                        (ROOT / "examples/faq-answer/faq.trug.json").read_text()
                    )["nodes"],
                }
                if intent["data"]["node"] == "check_answer"
                else {}
            )
        )
        assert wire["pre_state"] == (
            {"answer": "reset_password"}
            if intent["data"]["node"] == "check_answer"
            else {}
        )
        assert "SECRET_STATE" not in json.dumps(wire)
    manifest = value(
        record, observation(record, "choose_answer")["data"]["evidence_manifest_ref"]
    )
    prompt = value(
        record, next(e["object_ref"] for e in manifest if e["path"] == "prompt.txt")
    ).decode()
    for node in json.loads(FAQ.read_text())["nodes"]:
        assert node["properties"]["answer"] not in prompt
    for hidden in [
        "invocation_token",
        "allowed_outcomes",
        str(run),
        "SECRET_STATE",
        "audit/",
        "faq.trug.json",
    ]:
        assert hidden not in prompt


# AGENT SHALL VALIDATE RECORD test_faq_incomplete_worker_response_retains_diagnostics.
@pytest.mark.parametrize(
    "fault", ["no-choice", "nonzero", "timeout", "outer-incomplete"]
)
def test_faq_incomplete_worker_response_retains_diagnostics(tmp_path, fault):
    import base64

    from faq_v2 import advance, observation, response, start, value

    if fault == "outer-incomplete":
        chunk = {
            "result": {"status": "answer_proposed"},
            "state_patch": {"answer": "reset_password"},
        }

        def incomplete(document, root):
            (root / "capabilities/ask_worker.py").write_text(
                "import json,sys\nw=json.load(sys.stdin)\n"
                "sys.stderr.buffer.write(b'NESTED\\xff')\n"
                "print(json.dumps({'step_protocol_version':2,'invocation_token':w['invocation_token'],"
                "'sequence':0,'kind':'content','content':" + repr(chunk) + "}))\n"
            )

        run, view, adapter, _ = start(tmp_path, edit=incomplete)
        with pytest.raises(RecordError) as caught:
            advance(run, view, adapter)
        assert caught.value.reason == "step_response_incomplete"
        record = read_record(run)
        assert (
            record.state == {"answer": None}
            and record.position["cursor"] == "choose_answer"
        )
        assert record.position["pending_intent"] is not None
        assert not any(
            e["kind"] in {"observation", "transition"} for e in record.entries
        )
        detail = value(record, record.entries[-1]["data"]["detail_ref"])
        assert detail["citations"] and detail["final_response_ref"] is None
        assert value(record, detail["chunks_ref"]) == [chunk]
        assert (
            base64.b64decode(value(record, detail["diagnostics_ref"])["stderr_base64"])
            == b"NESTED\xff"
        )
        return

    worker = tmp_path / "broken-worker.py"
    worker.write_text(
        "import sys,time\nsys.stderr.buffer.write(b'NESTED\\xff'); sys.stderr.flush()\n"
        + (
            "print('CHOICE: reset_password'); sys.exit(7)\n"
            if fault == "nonzero"
            else "time.sleep(10)\n"
            if fault == "timeout"
            else "print('unfinished')\n"
        )
    )

    def edit(document, root):
        if fault == "timeout":
            p = root / "capabilities/ask_worker.py"
            p.write_text(p.read_text().replace("TIMEOUT = 120", "TIMEOUT = 0.2"))

    run, view, adapter, _ = start(
        tmp_path, edit=edit, worker=f"{sys.executable} {worker}"
    )
    view = advance(run, view, adapter)
    record = read_record(run)
    assert record.state == {"answer": None} and view["position"]["cursor"] == "failed"
    result = response(record, "choose_answer")["result"]
    assert result["status"] == "dispatch_failed" and result["evidence"]["reason"]
    obs = observation(record, "choose_answer")
    diagnostics = value(record, obs["data"]["diagnostics_ref"])
    assert base64.b64decode(diagnostics["stderr_base64"]) == b"NESTED\xff"
    manifest = value(record, obs["data"]["evidence_manifest_ref"])
    captured = {e["path"]: value(record, e["object_ref"]) for e in manifest}
    assert QUESTION.encode() in captured["prompt.txt"]
    assert b"NESTED\xff" in captured["worker.log"]
    if fault == "nonzero":
        assert b"CHOICE: reset_password" in captured["worker.log"]
        assert result["evidence"]["exit_code"] == 7


# AGENT SHALL VALIDATE RECORD test_faq_budget_and_unresolved_safe_unsafe_branches.
@pytest.mark.parametrize("safe,budget", [(False, 10), (True, 1), (True, 3)])
def test_faq_budget_and_unresolved_safe_unsafe_branches(
    tmp_path, monkeypatch, safe, budget
):
    from faq_v2 import advance, drive, start, value

    from executable_trug.actions_record import invocation_request

    counter = tmp_path / "count"
    worker = tmp_path / "counter.py"
    worker.write_text(
        f"from pathlib import Path\np=Path({str(counter)!r})\np.write_text(p.read_text()+'x' if p.exists() else 'x')\nprint('CHOICE: reset_password')\n"
    )

    def edit(document, root):
        document["nodes"][0]["properties"]["max_steps"] = budget
        node = next(n for n in document["nodes"] if n["id"] == "choose_answer")
        node["properties"]["safe_to_repeat"] = safe

    run, view, adapter, root = start(
        tmp_path, edit=edit, worker=f"{sys.executable} {worker}"
    )
    append = OperationWriter.append

    def crash(writer, kind, data, *args):
        if kind == "observation":
            raise KeyboardInterrupt("before acceptance")
        return append(writer, kind, data, *args)

    with monkeypatch.context() as patch:
        patch.setattr(OperationWriter, "append", crash)
        with pytest.raises(KeyboardInterrupt):
            advance(run, view, adapter)
    before = read_record(run)
    assert before.state == {"answer": None} and counter.read_text() == "x"
    assert before.entries[-1]["kind"] == "step_intent"
    original = value(before, before.entries[-1]["data"]["request_ref"])
    (root / "faq-choices.json").write_text("changed after invocation")
    if not safe or budget == 1:
        with pytest.raises(RecordError) as caught:
            advance(run, {"head": before.head}, adapter, processes_stopped=True)
        assert caught.value.reason == (
            "invocation_unresolved" if not safe else "step_budget_exceeded"
        )
        halted = read_record(run)
        assert counter.read_text() == "x" and halted.state == before.state
        assert halted.position["invocations"] == {"choose_answer": 1}
        detail = value(halted, halted.entries[-1]["data"]["detail_ref"])
        assert detail["citations"]
        assert (
            advance(run, {"head": halted.head}, adapter, processes_stopped=True)["head"]
            == halted.head
        )
        if not safe:
            view = advance(
                run,
                {"head": halted.head},
                adapter,
                processes_stopped=True,
                operator_choice="retry",
            )
            assert counter.read_text() == "xx"
        return
    view = advance(run, {"head": before.head}, adapter, processes_stopped=True)
    view = drive(run, view, adapter)
    after = read_record(run)
    assert view["position"]["cursor"] == "passed" and counter.read_text() == "xx"
    assert after.position["invocations"] == {"choose_answer": 2, "check_answer": 1}
    intents = [e for e in after.entries if e["kind"] == "step_intent"]
    retry = invocation_request(value(after, intents[1]["data"]["request_ref"]))
    assert retry["invocation_token"] != original["invocation_token"]
    assert {k: v for k, v in retry.items() if k != "invocation_token"} == {
        k: v for k, v in original.items() if k != "invocation_token"
    }


# AGENT SHALL VALIDATE RECORD faq_v2_dataset_expansion.
@pytest.mark.parametrize("entry,question", _questions())
def test_faq_v2_every_captured_entry(tmp_path, entry, question):
    from faq_v2 import drive, response, start

    run, view, adapter, root = start(tmp_path, question)
    projection = json.loads((root / "faq-choices.json").read_text())
    assert projection == [{"id": i, "question": q} for i, q in _questions()]
    current = json.loads((root / "faq.trug.json").read_text())
    assert projection == [
        {"id": node["id"], "question": node["properties"]["question"]}
        for node in current["nodes"]
    ]
    view = drive(run, view, adapter)
    record = read_record(run, view["head"])
    assert record.state == {"answer": entry} and view["position"]["cursor"] == "passed"
    assert response(record, "check_answer")["result"]["evidence"] == {
        "integrity": [],
        "completion": [],
        "answer": entry,
        "expected": [entry],
    }
    assert [
        e["data"]["outcome"] for e in record.entries if e["kind"] == "transition"
    ] == ["answer_proposed", "audit_passed"]


# AGENT SHALL VALIDATE RECORD faq_v2_projection_consistency.
@pytest.mark.parametrize("update_projection", [False, True])
def test_faq_v2_captured_projection_matches_current_dataset(
    tmp_path, update_projection
):
    from faq_v2 import drive, response, start

    changed_question = "Changed source dataset question"

    def edit(document, root):
        source = root / "faq.trug.json"
        dataset = json.loads(source.read_text())
        dataset["nodes"][0]["properties"]["question"] = changed_question
        source.write_text(json.dumps(dataset))
        if update_projection:
            projection = root / "faq-choices.json"
            entries = json.loads(projection.read_text())
            entries[0]["question"] = changed_question
            projection.write_text(json.dumps(entries))

    # start re-pins the edited pair before installing/capturing it.
    run, view, adapter, root = start(
        tmp_path, changed_question if update_projection else QUESTION, edit=edit
    )
    # The check must use the captured pair, even after live files change.
    (root / "faq.trug.json").write_text("unreadable live dataset")
    (root / "faq-choices.json").write_text("unreadable live projection")
    view = drive(run, view, adapter)
    record = read_record(run, view["head"])
    result = response(record, "check_answer")["result"]
    assert record.state == {"answer": "reset_password"}
    if update_projection:
        assert view["position"]["cursor"] == "passed"
        assert result["status"] == "audit_passed"
        assert result["evidence"]["integrity"] == []
        assert result["evidence"]["completion"] == []
        assert result["evidence"]["expected"] == ["reset_password"]
    else:
        assert view["position"]["cursor"] == "failed"
        assert result["status"] == "audit_failed"
        assert result["evidence"]["integrity"] == [
            "the captured FAQ projection does not match the current dataset ids/questions"
        ]
        assert result["evidence"]["completion"] == []


# AGENT SHALL VALIDATE RECORD faq_v2_malformed_admission.
@pytest.mark.parametrize("case", sorted(MALFORMED))
def test_faq_v2_malformed_gate_retains_failed_start_and_zero_invocation(tmp_path, case):
    from faq_v2 import start

    mutate, message = MALFORMED[case]

    def edit(document, root):
        mutate(document)

    with pytest.raises(RecordError) as caught:
        start(tmp_path, edit=edit)
    assert caught.value.reason == "snapshot_start_refused"
    record = read_record(tmp_path / "run")
    assert record.status == "failed_start" and record.position is None
    assert [e["kind"] for e in record.entries] == ["failed_start"]
    detail = value(record, record.entries[0]["data"]["detail_ref"])
    assert detail["citations"]
    if case == "initial-value-not-admitted":
        assert detail["check"] == "gate_initial_choice"
        assert detail["observed"] == "not_in_the_faq"
        assert detail["expected"] == sorted(dict(_questions()))
    else:
        assert ("a second time" if case == "gate-not-to-data" else message) in str(
            detail
        )
    assert not list((tmp_path / "run/content/evidence").rglob("*"))


# AGENT SHALL VALIDATE RECORD faq_v2_atomic_schema_and_value_gate.
@pytest.mark.parametrize(
    "case", ["non-string", "missing-property", "wrong-type", "ungated-patch", "atomic"]
)
def test_faq_v2_schema_membership_and_atomic_patch_refusals(tmp_path, case):
    from faq_v2 import advance, start, value

    def edit(document, root):
        faq_path = root / "faq.trug.json"
        faq = json.loads(faq_path.read_text())
        if case == "missing-property":
            del faq["nodes"][0]["properties"]["answer"]
        elif case == "wrong-type":
            faq["nodes"][0]["type"] = "DATA"
        faq_path.write_text(json.dumps(faq))
        if case in {"non-string", "atomic", "ungated-patch"}:
            target = root / (
                "audit/oracle.py"
                if case == "ungated-patch"
                else "capabilities/ask_worker.py"
            )
            patch = (
                {"answer": ["reset_password"]}
                if case == "non-string"
                else {"answer": "not_in_the_faq"}
                if case == "ungated-patch"
                else {"answer": "reset_password", "private": 99}
            )
            if case == "atomic":
                props = document["nodes"][0]["properties"]
                props["state"]["private"] = "original"
                props["state_rules"]["private"] = {
                    "schema": {"type": "string"},
                    "merge": "replace",
                }
            target.write_text(
                'import json,sys\nfrom capabilities.protocol import emit\nw=json.load(sys.stdin)\nemit(w, {"status":"answer_proposed"}, '
                + repr(patch)
                + ")\n"
            )

    run, view, adapter, _ = start(tmp_path, edit=edit)
    if case == "ungated-patch":
        view = advance(run, view, adapter)
        assert read_record(run).state == {"answer": "reset_password"}
    before = read_record(run)
    with pytest.raises(RecordError) as caught:
        advance(run, view, adapter)
    assert caught.value.reason == "state_result_invalid"
    record = read_record(run)
    assert record.state == before.state
    assert record.position["cursor"] == (
        "check_answer" if case == "ungated-patch" else "choose_answer"
    )
    assert record.position["phase"] == "halted"
    detail = value(record, record.entries[-1]["data"]["detail_ref"])
    assert detail["citations"] and detail["diagnostics"]
    assert detail["key"] == ("private" if case == "atomic" else "answer")
    assert not any(
        e["kind"] == "observation" and e["data"]["node"] == record.position["cursor"]
        for e in record.entries
    )


# AGENT SHALL VALIDATE RECORD faq_v2_oracle_unavailable.
def test_faq_v2_oracle_unavailable_retains_domain_outcome(tmp_path):
    from faq_v2 import drive, response, start

    def edit(document, root):
        target = root / "audit/oracle.py"
        target.write_text(
            target.read_text().replace(
                'outcome = "audit_passed" if not integrity and not completion else "audit_failed"',
                'outcome = "audit_unavailable"',
            )
        )

    run, view, adapter, _ = start(tmp_path, edit=edit)
    view = drive(run, view, adapter)
    record = read_record(run)
    assert view["position"]["cursor"] == "failed" and record.state == {
        "answer": "reset_password"
    }
    assert response(record, "check_answer")["result"]["status"] == "audit_unavailable"
    assert record.entries[-1]["data"]["outcome"] == "audit_unavailable"


# AGENT SHALL VALIDATE RECORD faq_v2_budget_marker_control.
@pytest.mark.parametrize("budget", [1, 2])
def test_faq_v2_budget_checks_oracle_before_invocation_with_positive_control(
    tmp_path, budget
):
    from faq_v2 import advance, start, value

    def edit(document, root):
        document["nodes"][0]["properties"]["max_steps"] = budget
        p = root / "audit/oracle.py"
        p.write_text(
            p.read_text().replace(
                'question = request["input"]["question"]',
                'from pathlib import Path\nPath(request["evidence_workspace_ref"]["evidence_dir"], "oracle-ran").write_text("ran")\nquestion = request["input"]["question"]',
            )
        )

    run, view, adapter, _ = start(tmp_path, edit=edit)
    view = advance(run, view, adapter)
    before = read_record(run)
    assert before.position["steps"] == 1 and before.position["invocations"] == {
        "choose_answer": 1
    }
    marker = run / "content/evidence/oracle-ran"
    if budget == 1:
        with pytest.raises(RecordError) as caught:
            advance(run, view, adapter)
        assert caught.value.reason == "step_budget_exceeded"
        record = read_record(run)
        assert not marker.exists() and record.position["steps"] == 1
        assert (
            record.position["pending_intent"]
            is record.position["pending_observation"]
            is None
        )
        assert record.position["invocations"] == before.position["invocations"]
        detail = value(record, record.entries[-1]["data"]["detail_ref"])
        assert detail["work_used"] == detail["max_steps"] == 1 and detail["citations"]
        assert advance(run, {"head": record.head}, adapter)["head"] == record.head
        with pytest.raises(RecordError) as caught:
            advance(
                run,
                {"head": record.head},
                adapter,
                processes_stopped=True,
                operator_choice="abandon",
            )
        assert caught.value.reason == "operator_abandoned"
        closed = read_record(run)
        assert (
            advance(
                run,
                {"head": closed.head},
                adapter,
                processes_stopped=True,
                operator_choice="abandon",
            )["head"]
            == closed.head
        )
    else:
        view = advance(run, view, adapter)
        assert view["position"]["cursor"] == "passed" and marker.read_text() == "ran"
        record = read_record(run)
        manifest = value(
            record,
            next(
                e
                for e in record.entries
                if e["kind"] == "observation" and e["data"]["node"] == "check_answer"
            )["data"]["evidence_manifest_ref"],
        )
        assert any(
            e["path"] == "oracle-ran" and value(record, e["object_ref"]) == b"ran"
            for e in manifest
        )


# AGENT SHALL VALIDATE RECORD faq_v2_captured_definition_refusal.
@pytest.mark.parametrize(
    "target",
    [
        "faq.trug.json",
        "faq-choices.json",
        "capabilities/ask_worker.py",
        "capabilities/protocol.py",
        "faq-answer.trug.json",
    ],
)
def test_faq_v2_captured_edit_refuses_without_work(tmp_path, target):
    from faq_v2 import advance, start

    run, view, adapter, _ = start(tmp_path)
    before = read_record(run)
    p = captured_root(run) / target
    p.chmod(0o600)
    p.write_bytes(p.read_bytes() + b"\n")
    with pytest.raises(RecordError) as caught:
        advance(run, view, adapter)
    assert caught.value.reason == "snapshot_readmission_refused"
    record = read_record(run, validate_actions=False)
    assert record.state == before.state and record.position["invocations"] == {}
    assert not any(e["kind"] == "step_intent" for e in record.entries)


# AGENT SHALL VALIDATE RECORD faq_v2_documented_interruption_recovery.
@pytest.mark.parametrize("resolution", ["retry", "abandon", "safe-oracle"])
def test_faq_v2_driver_recovers_real_interruption_with_exact_head(tmp_path, resolution):
    from faq_v2 import EXAMPLE

    root = tmp_path / "example"
    shutil.copytree(EXAMPLE, root)
    worker = tmp_path / "worker.py"
    counter = tmp_path / "count"
    worker.write_text(
        f"from pathlib import Path\np=Path({str(counter)!r})\np.write_text(p.read_text()+'x' if p.exists() else 'x')\nprint('CHOICE: reset_password')\n"
    )
    command = f"{sys.executable} {worker}"
    run = tmp_path / "run"
    saved = tmp_path / "head.json"
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
    # Abruptly exit the actual driver process at publication, after effect and intent.
    crash_node = "check_answer" if resolution == "safe-oracle" else "choose_answer"
    script = f"""import os, runpy, sys
from executable_trug.record import OperationWriter
append = OperationWriter.append
def crash(writer, kind, data, *args):
    if kind == 'observation' and data['node'] == {crash_node!r}: os._exit(73)
    return append(writer, kind, data, *args)
OperationWriter.append = crash
sys.argv[0] = {str(root / "driver.py")!r}
runpy.run_path(sys.argv[0], run_name='__main__')
"""
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            script,
            "--run-dir",
            str(run),
            "--snapshot-store",
            str(tmp_path / "store"),
            "--worker-command",
            command,
        ],
        env=env,
        capture_output=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 73, result.stderr
    before = read_record(run)
    assert before.entries[-1]["kind"] == "step_intent" and counter.read_text() == "x"
    base = [sys.executable, str(root / "driver.py"), "--run-dir", str(run)]

    def invoke(args, code):
        completed = subprocess.run(
            [*base, *args],
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        assert completed.returncode == code, (completed.stdout, completed.stderr)
        return json.loads(completed.stdout)

    invoke(["--recover-head", "--processes-stopped", "--head-file", str(saved)], 0)
    assert (
        json.loads(saved.read_text()) == before.head
        and read_record(run).head == before.head
    )
    # Exercise stale caller refusal through the documented transport.
    stale = json.loads(saved.read_text())
    stale["sequence"] += 1
    saved.write_text(json.dumps(stale))
    assert (
        invoke(["--expected-head", str(saved), "--worker-command", command], 2)["error"]
        == "stale_head"
    )
    assert read_record(run).head == before.head and counter.read_text() == "x"
    invoke(["--recover-head", "--processes-stopped", "--head-file", str(saved)], 0)
    if resolution == "safe-oracle":
        invoke(
            [
                "--expected-head",
                str(saved),
                "--worker-command",
                command,
                "--processes-stopped",
                "--head-file",
                str(saved),
            ],
            0,
        )
        record = read_record(run)
        assert record.position["cursor"] == "passed" and record.position[
            "invocations"
        ] == {"choose_answer": 1, "check_answer": 2}
        assert (
            counter.read_text() == "x" and json.loads(saved.read_text()) == record.head
        )
        return
    assert (
        invoke(
            [
                "--expected-head",
                str(saved),
                "--worker-command",
                command,
                "--processes-stopped",
            ],
            2,
        )["error"]
        == "invocation_unresolved"
    )
    halted = read_record(run)
    assert counter.read_text() == "x" and halted.state == {"answer": None}
    invoke(["--recover-head", "--processes-stopped", "--head-file", str(saved)], 0)
    expected = 0 if resolution == "retry" else 2
    result = invoke(
        [
            "--expected-head",
            str(saved),
            "--worker-command",
            command,
            "--processes-stopped",
            "--operator-choice",
            resolution,
            "--head-file",
            str(saved),
        ],
        expected,
    )
    record = read_record(run)
    if resolution == "retry":
        assert record.position["cursor"] == "passed" and counter.read_text() == "xx"
        assert record.position["invocations"] == {"choose_answer": 2, "check_answer": 1}
        assert json.loads(saved.read_text()) == record.head
    else:
        assert result["error"] == "operator_abandoned" and counter.read_text() == "x"
        invoke(["--recover-head", "--processes-stopped", "--head-file", str(saved)], 0)
        invoke(
            [
                "--expected-head",
                str(saved),
                "--processes-stopped",
                "--operator-choice",
                resolution,
            ],
            21,
        )
        assert read_record(run).head == record.head


# AGENT SHALL VALIDATE RECORD faq_v2_assertion_inventory.
def test_faq_v2_ledger_preserves_every_original_test_and_case():
    import ast

    from record_compare import verified_fixture

    retained = verified_fixture(ROOT / "tests/fixtures/pr15-faq-v1")
    original = ast.parse(retained["reference/test_faq_answer.py.txt"])
    names = {
        n.name
        for n in original.body
        if isinstance(n, ast.FunctionDef) and n.name.startswith("test_")
    }
    current = {
        n.name
        for n in ast.parse(Path(__file__).read_text()).body
        if isinstance(n, ast.FunctionDef)
    }
    ledger = json.loads((ROOT / "tests/faq-v2-ledger.json").read_text())
    originals = {
        n.name: n
        for n in original.body
        if isinstance(n, ast.FunctionDef) and n.name in names
    }
    archived = ast.parse(
        (ROOT / "tests/fixtures/pr18-v1-tests/test_faq_answer.py.txt").read_text()
    )
    retained = {n.name: n for n in archived.body if isinstance(n, ast.FunctionDef)}
    for name, function in originals.items():
        assert ast.dump(function) == ast.dump(retained[name]), name
    assert names == set(ledger["original_assertions"])
    assert names <= set(retained)
    assert set(ledger["v2_cases"].values()) <= current
    assert len(_questions()) == 4 and len(MALFORMED) == 12
