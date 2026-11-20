"""Driver projections of retained calls and the unchanged selected model task."""

import json

import pytest
from test_actions_v2 import action_fixture, action_properties, write_action
from test_gateway_records import FIXTURES, gateway_record
from test_model_v2 import retained

from executable_trug import rail, runner
from executable_trug.captured import load_captured_program
from executable_trug.program import load_program
from executable_trug.record import read_record
from executable_trug.views import action_presentations


@pytest.fixture(scope="module")
# AGENT developer SHALL IMPLEMENT FUNCTION gateway_records.
def gateway_records(tmp_path_factory):
    rows = json.loads(FIXTURES.read_text())
    selected = {name: rows[name] for name in ("reported", "absent", "timeout")}
    selected["missing"] = {"failure": "missing", "reason": "gateway_unreachable"}
    root = tmp_path_factory.mktemp("gateway-views")
    return {
        name: (row, gateway_record(root / name, row)) for name, row in selected.items()
    }


@pytest.mark.parametrize("case", ["reported", "absent", "timeout", "missing"])
# AGENT SHALL VALIDATE RECORD test_driver_shows_retained_gateway_call_and_absence.
def test_driver_shows_retained_gateway_call_and_absence(gateway_records, case):
    row, (run, result, record, entry, evidence) = gateway_records[case]
    driver = result if row["reason"] is None else result["driver"]
    assert driver["head"] == record.head
    assert driver["position"] == record.position
    assert driver["status"] == ("terminal" if row["reason"] is None else "halted")
    summary = driver["model_call_summary"]
    assert summary["entry_digest"] == record.entries[-1]["digest"]
    assert summary["provenance"] == "model-gateway"
    assert summary["gateway"] == evidence["gateway"]
    assert (
        summary["model_calls_ref"]
        == entry["extensions"]["org.trugs.actions-gates-v2"]["model_calls_ref"]
    )
    assert summary["stop_reason"] == row["reason"]
    call = summary["calls"][0]
    saved = evidence["calls"][0]
    for field in (
        "action_id",
        "intent_digest",
        "attempt",
        "provider_id",
        "requested_model",
        "attempted_model",
        "reported_model",
        "token_usage",
        "status",
        "provider_status",
        "fallback_cause",
        "request_ref",
        "provider_request_ref",
        "raw_response_ref",
        "provider_capture_ref",
        "transport",
        "final_response_ref",
        "execution_ref",
    ):
        assert call[field] == saved[field]
    assert call["action_id"] == "act" and call["attempt"] == 1
    assert call["requested_model"] == call["attempted_model"] == "offline-model"
    assert call["reported_model_absent"] is (case != "reported")
    assert call["token_usage_absent"] is (case in {"absent", "missing"})
    assert (
        call["token_components_absent"]
        == {
            "reported": ["total"],
            "absent": ["input", "output", "total"],
            "timeout": ["input", "total"],
            "missing": ["input", "output", "total"],
        }[case]
    )
    assert call["stop_reason"] == row["reason"]
    assert call["fallback_models"] == {"declared": [], "status": "inactive"}
    if row["reason"] is not None:
        assert summary["diagnostics_ref"] == entry["data"]["detail_ref"]
        assert (
            retained(record, summary["diagnostics_ref"])["model_calls_ref"]
            == summary["model_calls_ref"]
        )
        assert driver["model"] == "offline-model"  # Still a declaration.
        # An ordinary stopped-position read retains the same summary and head.
        stopped = rail.continue_run(run, record.head)
        assert stopped["model_call_summary"] == summary
        assert stopped["head"] == record.head
    else:
        assert driver["model"] is None  # The cursor is now the terminal.
        assert summary["diagnostics_ref"] == entry["data"]["diagnostics_ref"]
        assert retained(record, summary["diagnostics_ref"]) == {}
        assert call["status"] == "ok"
        assert retained(record, call["final_response_ref"])["result"] == 7
        assert record.entries[-1]["data"]["outcome"] == "done"
    inline = json.dumps(summary)
    for raw in (
        "skill instructions",
        "prompt instructions",
        "reviewed λ",
        "fixture-event",
        "partial λ",
    ):
        assert raw not in inline
    # Assemble directly from the retained prefix; presentation appends nothing.
    program = load_captured_program(
        record.entries[0]["data"]["program"], actions_v2=True
    )
    assert runner._v2_driver_view(record, program)["model_call_summary"] == summary
    assert record.head == driver["head"]


# AGENT SHALL VALIDATE RECORD test_gateway_agent_task_preserves_selected_view.
def test_gateway_agent_task_preserves_selected_view(tmp_path, gateway_records):
    _, (_, _, record, _, evidence) = gateway_records["reported"]
    entry, root, document = action_fixture(tmp_path, "model")
    document["nodes"][0]["properties"]["fallback_models"] = ["unused-root"]
    write_action(entry, document)
    program = load_program(entry, root, actions_v2=True)
    root_view = action_presentations(
        program, program.nodes["act"], record.position, "reviewed λ", {"count": 0}
    )
    assert root_view["driver"]["fallback_models"] == {
        "declared": ["unused-root"],
        "status": "inactive",
    }
    action_properties(document)["fallback_models"] = ["unused-action"]
    write_action(entry, document)
    program = load_program(entry, root, actions_v2=True)
    driver = {
        "head": record.head,
        "model_call_summary": evidence,
        "invocation_token": "outer-token",
        "operator_configuration": "/private/login",
    }
    presentations = action_presentations(
        program,
        program.nodes["act"],
        record.position,
        "reviewed λ",
        {"count": 0, "unbound": "private-state"},
        driver=driver,
    )
    expected = {
        "step": {"id": "act", "operation": None},
        "program": "endpoint",
        "input": {"data": 7, "state": 0, "run_input": "reviewed λ"},
        "instructions": {
            "skills": {"skill": "skill instructions"},
            "instruction_files": {"prompt": "prompt instructions"},
        },
        "prompt": None,
        "response_contract": None,
    }
    assert presentations["agent"] == presentations["program"] == expected
    assert retained(record, evidence["calls"][0]["request_ref"]) == expected
    assert presentations["driver"]["fallback_models"] == {
        "declared": ["unused-action"],
        "status": "inactive",
    }
    start = rail.start(
        entry, root, "reviewed λ", tmp_path / "run", snapshot_store=tmp_path / "store"
    )
    assert start["model_call_summary"] is None
    assert start["fallback_models"] == presentations["driver"]["fallback_models"]
    assert start["model"] == "offline-model"
    # Read the run's captured declarations after an ordinary installed edit.
    action_properties(document)["fallback_models"] = ["new-installation"]
    write_action(entry, document)
    captured = load_captured_program(
        read_record(tmp_path / "run").entries[0]["data"]["program"],
        actions_v2=True,
    )
    assert runner._v2_driver_view(read_record(tmp_path / "run"), captured)[
        "fallback_models"
    ] == {"declared": ["unused-action"], "status": "inactive"}
