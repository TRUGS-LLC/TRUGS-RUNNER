"""Rung-three transitions on pairs taken from the committed rail."""

import json

import pytest
from ladder_v2 import (
    EDGES,
    advance,
    entry,
    module,
    record,
    request,
    response,
    start_pair,
    value,
)

from executable_trug import rail
from executable_trug.actions_record import NAMESPACE
from executable_trug.gates import json_equal
from executable_trug.record_schema import RecordError


# AGENT SHALL VALIDATE RECORD test_transition.
@pytest.mark.parametrize("sender,receiver", EDGES)
def test_transition(tmp_path, sender, receiver):
    run, view, _ = start_pair(tmp_path, sender, receiver)
    view = advance(run, view)
    assert view["position"]["cursor"] == receiver
    if receiver == "human":
        view = advance(run, view)
        shown = view["pending_person"]["input"]
        rail.continue_run(
            run, view["head"], person_input={"source": "person", "value": "STOP"}
        )
    else:
        advance(run, view)
    rec = record(run)
    field = (
        "candidate"
        if sender.startswith("code")
        else "feasibility"
        if sender == "feasibility"
        else "audit3"
        if receiver == "feasibility"
        else "previous"
    )
    if receiver == "human":
        received = request(rec, receiver)["invocation_request"]["input"]
        assert json_equal(received, shown)
        assert json_equal(received["audit6"], response(rec, sender)["result"]["report"])
    else:
        assert json_equal(
            request(rec, receiver)["input"][field], response(rec, sender)["result"]
        )
    transition = next(
        e
        for e in rec.entries
        if e["kind"] == "transition" and e["data"]["from"] == sender
    )
    outcome = (
        "ready"
        if sender.startswith("code")
        else "done"
        if sender == "feasibility"
        else "not_accepted"
    )
    assert transition["data"]["to"] == receiver
    assert transition["extensions"][NAMESPACE]["selected_edge"] == f"{sender}-{outcome}"
    assert transition["extensions"][NAMESPACE]["route_outcome"] == outcome


# AGENT SHALL VALIDATE RECORD test_declared_inputs.
def test_declared_inputs(tmp_path, monkeypatch):
    monkeypatch.setenv("LADDER_UNBOUND_ENV", "private-environment")

    def unbound_state(document, root):
        props = document["nodes"][0]["properties"]
        props["state"]["unbound_state"] = {"secret": "private-state"}
        props["state_rules"]["unbound_state"] = {
            "schema": {"type": "object"},
            "merge": "replace",
        }

    run, view, _ = start_pair(tmp_path, "code2", "audit2", edit=unbound_state)
    advance(run, advance(run, view))
    rec = record(run)
    supplied = request(rec, "audit2")
    assert set(supplied["input"]) == {
        "cycle",
        "candidate",
        "fixtures",
        "catalogue",
        "limits",
    }
    assert set(supplied["pre_state"]) == {"candidate_2"}
    launch = value(
        rec,
        entry(rec, "step_intent", "audit2")["extensions"][NAMESPACE]["environment_ref"],
    )
    assert "LADDER_UNBOUND_ENV" not in launch["environment"]


# AGENT SHALL VALIDATE RECORD test_earlier_result_refused.
def test_earlier_result_refused(tmp_path):
    def earlier_result(document, root):
        catalogue = json.loads((root / "candidates.json").read_text())
        prior = module("protocol", root).packet(catalogue, "human", 1)
        (root / "earlier.json").write_text(json.dumps(prior))
        template = next(n for n in document["nodes"] if n["id"] == "catalogue")
        document["nodes"].append(
            dict(template, id="earlier", properties={"path": "earlier.json"})
        )
        document["nodes"][0]["contains"].append("earlier")
        binding = next(
            e for e in document["edges"] if e.get("id") == "audit2-candidate"
        )
        binding["from_id"] = "earlier"
        binding["properties"].update(source="data", path=[])

    run, view, _ = start_pair(tmp_path, "code2", "audit2", edit=earlier_result)
    view = advance(run, view)
    assert view["position"]["cursor"] == "audit2"
    with pytest.raises(RecordError, match="step_response_incomplete"):
        advance(run, view)
    rec = record(run)
    supplied = request(rec, "audit2")["input"]
    assert supplied["cycle"] == 2 and supplied["candidate"]["cycle"] == 1
    assert rec.position["phase"] == "halted"
    assert not any(
        e["kind"] == "transition" and e["data"]["from"] == "audit2" for e in rec.entries
    )


# AGENT SHALL VALIDATE RECORD test_resume_without_repeat.
def test_resume_without_repeat(tmp_path):
    run, view, _ = start_pair(tmp_path, "code2", "audit2")
    stopped = advance(run, view)
    assert stopped["position"]["cursor"] == "audit2"
    before = record(run)
    # Resume from the persisted head, with no in-memory driver state.
    rail.continue_run(run, before.head)
    after = record(run)
    assert after.entries[: len(before.entries)] == before.entries
    assert after.position["phase"] == "terminal"
    for kind in ("step_intent", "observation"):
        assert [e["data"]["node"] for e in after.entries if e["kind"] == kind] == [
            "code2",
            "audit2",
        ]


# AGENT SHALL VALIDATE RECORD test_person_exact_input.
def test_person_exact_input(tmp_path):
    for index, (answer, terminal) in enumerate(
        [
            ("DISCUSS", "discussion_requested"),
            ("STOP", "stopped"),
            ("discuss", "denied"),
            ("STOP ", "denied"),
            (True, "denied"),
            ({"choice": "DISCUSS"}, "denied"),
        ]
    ):
        run, view, _ = start_pair(tmp_path / str(index), "audit6", "human")
        pause = advance(run, advance(run, view))
        head = pause["head"]
        waiting = advance(run, pause)
        assert waiting["head"] == head and waiting["recorded"] is False
        assert waiting["pending_person"] == pause["pending_person"]
        assert not any(
            e["kind"] == "step_intent" and e["data"]["node"] == "human"
            for e in record(run).entries
        )
        final = rail.continue_run(
            run, head, person_input={"source": "person", "value": answer}
        )
        rec = record(run)
        assert final["position"]["cursor"] == terminal
        assert rec.position["phase"] == "terminal"
        assert json_equal(request(rec, "human")["person_submission"]["value"], answer)
        assert json_equal(response(rec, "human")["result"], answer)
        assert rec.entries[-1]["extensions"][NAMESPACE]["route_outcome"] == terminal
