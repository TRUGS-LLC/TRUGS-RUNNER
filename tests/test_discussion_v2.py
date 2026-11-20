# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""PR12 real captured discussion rails and offline scripted model evidence."""

import json
import shutil
from pathlib import Path

import pytest
from test_actions_v2 import write_action
from test_model_admission import props, refused
from test_person_v2 import REFERENCE_SHAPED_VALUES

from executable_trug import rail
from executable_trug.actions_record import NAMESPACE
from executable_trug.identity import bytes_sha256
from executable_trug.maintenance import inspect_record
from executable_trug.person import retained_person_value
from executable_trug.record import OperationWriter, read_record
from executable_trug.record_schema import RecordError

FIXTURES = Path(__file__).parent / "fixtures/actions-v2/discussion"


def retained(view, ref):
    return retained_person_value(view.values, ref)


# AGENT developer SHALL IMPLEMENT FUNCTION discussion_fixture.
def discussion_fixture(
    tmp_path,
    variant="declared",
    *,
    budget=100,
    final="DENY",
    prefix=False,
    reviewed="DENY",
    model_value=None,
):
    manifest = json.loads((FIXTURES / "manifest.json").read_text())
    for name, digest in manifest.items():
        assert bytes_sha256((FIXTURES / name).read_bytes()) == digest
    root = tmp_path / "install"
    shutil.copytree(FIXTURES, root)
    entry = root / (variant + ".json")
    doc = json.loads(entry.read_text())
    if prefix:
        from test_action_cycles import count_case
        from test_model_admission import add_action, routes

        add_action(root, doc, "prior")
        ids = {
            e["id"]
            for e in doc["edges"]
            if e.get("relation") == "BINDS" and e["to_id"] == "prior"
        }
        doc["edges"] = [e for e in doc["edges"] if e.get("id") not in ids]
        props(doc, "prior")["command_surface"]["bindings"] = []
        raw = b"""import json,sys
r=json.load(sys.stdin)
response={"step_protocol_version":2,"invocation_token":r["invocation_token"],"result":None,"evidence_refs":{}}
print(json.dumps({"step_protocol_version":2,"invocation_token":r["invocation_token"],"sequence":0,"kind":"final","response":response}))
"""
        (root / "prior.py").write_bytes(raw)
        endpoint = next(n for n in doc["nodes"] if n["id"] == "prior-endpoint")
        endpoint["properties"] = {"path": "prior.py", "digest": bytes_sha256(raw)}
        props(doc, "prior")["bound"] = 1
        props(doc, "root")["entry"] = "prior"
        routes(
            doc,
            "prior",
            [
                ("prior", count_case("prior", [0]), True),
                ("act", count_case("prior", [1]), False),
            ],
        )
    props(doc, "root")["max_steps"] = budget
    if final != "DENY":
        script_node = next(n for n in doc["nodes"] if n["id"] == "summary-script")
        path = root / script_node["properties"]["path"]
        script = json.loads(path.read_text())
        script["rows"][0]["request"]["input"]["discussion"][-1]["person_input"] = final
        path.write_text(json.dumps(script))
        script_node["properties"]["digest"] = bytes_sha256(path.read_bytes())
    if reviewed != "DENY":
        script_node = next(n for n in doc["nodes"] if n["id"] == "turn-script")
        path = root / script_node["properties"]["path"]
        script = json.loads(path.read_text())
        script["rows"][1]["request"]["input"]["discussion"]["person_input"] = reviewed
        path.write_text(json.dumps(script))
        script_node["properties"]["digest"] = bytes_sha256(path.read_bytes())
    if model_value is not None:
        for identity in ("turn-script", "summary-script"):
            script_node = next(n for n in doc["nodes"] if n["id"] == identity)
            path = root / script_node["properties"]["path"]
            script = json.loads(path.read_text())
            for row in script["rows"]:
                response = json.loads(row["raw"])
                response["result"] = model_value
                row["raw"] = json.dumps(response)
                discussion = row["request"]["input"]["discussion"]
                for pair in (
                    discussion if isinstance(discussion, list) else [discussion]
                ):
                    pair["content"] = model_value
            path.write_text(json.dumps(script))
            script_node["properties"]["digest"] = bytes_sha256(path.read_bytes())
    write_action(entry, doc)
    from support.scripted_model import ScriptedModel

    class DiscussionStub:
        def __init__(self):
            self.turn = ScriptedModel(script="turn-script")
            self.summary = ScriptedModel(script="summary-script")

        @property
        def row(self):
            return self.turn.row + self.summary.row

        def __call__(self, requested, request, token, action):
            adapter = self.summary if action.id == "summary" else self.turn
            return adapter(requested, request, token, action)

    stub = DiscussionStub()
    run = tmp_path / "run"
    result = rail.start(
        entry,
        root,
        "reviewed λ",
        run,
        actions_v2=True,
        snapshot_store=tmp_path / "store",
    )
    return run, result["head"], stub, doc, entry, root


def advance(run, stub, person=None):
    return rail.continue_run(
        run,
        read_record(run).head,
        _model_adapter=stub,
        **(
            {"person_input": {"source": "person", "value": person}}
            if person is not None
            else {}
        ),
    )


def rounds(run, stub, limit, *, final="DENY"):
    for i in range(limit):
        advance(run, stub)
        advance(run, stub, final if i == limit - 1 else "DENY")


# AGENT SHALL VALIDATE RECORD opaque_discussion_transport.
@pytest.mark.parametrize("target", ["act", "summary"])
@pytest.mark.parametrize(
    "payload",
    REFERENCE_SHAPED_VALUES,
    ids=[
        "exact",
        "extra",
        "nested",
        "spoof",
        "valid-json-ref",
        "submitted-media-spoof",
    ],
)
def test_discussion_retained_person_values_stay_opaque(tmp_path, target, payload):
    run, _, stub, _, _, _ = discussion_fixture(
        tmp_path,
        final=payload if target == "summary" else "DENY",
        reviewed=payload if target == "act" else "DENY",
    )
    if target == "summary":
        advance(run, stub)
        advance(run, stub, "DENY")
    advance(run, stub)
    advance(run, stub, payload)
    before = read_record(run)
    observation = before.entries[-2]
    assert (
        retained(before, observation["extensions"][NAMESPACE]["output_ref"]) == payload
    )
    assert retained(before, observation["data"]["response_ref"])["result"] == payload
    assert before.position["cursor"] == target
    advance(run, stub)
    view = read_record(run)
    intent = next(e for e in reversed(view.entries) if e["kind"] == "step_intent")
    request = retained(view, intent["data"]["request_ref"])
    bound = request["invocation_request"]["input"]["discussion"]
    assert (
        bound["person_input"] if target == "act" else bound[-1]["person_input"]
    ) == payload
    assert view.position["cursor"] == ("review" if target == "act" else "pause")
    assert inspect_record(run, view.head)["content_status"] == "available"


# AGENT SHALL VALIDATE RECORD opaque_model_discussion_transport.
@pytest.mark.parametrize(
    "payload",
    REFERENCE_SHAPED_VALUES,
    ids=[
        "exact",
        "extra",
        "nested",
        "spoof",
        "valid-json-ref",
        "submitted-media-spoof",
    ],
)
def test_discussion_model_values_stay_opaque_through_review_summary_pause(
    tmp_path, payload
):
    run, _, stub, _, _, _ = discussion_fixture(tmp_path, model_value=payload)
    for _ in range(2):
        advance(run, stub)
        pending = advance(run, stub)
        assert pending["pending_person"]["input"]["discussion"] == payload
        advance(run, stub, "DENY")
    advance(run, stub)
    pending = advance(run, stub)
    assert pending["pending_person"]["input"]["discussion"] == payload
    advance(run, stub, "ACCEPT")
    view = read_record(run)
    assert view.position["phase"] == "terminal" and stub.row == 3
    for entry in view.entries:
        if entry["kind"] == "observation" and entry["data"]["node"] in {
            "act",
            "summary",
        }:
            assert (
                retained(view, entry["extensions"][NAMESPACE]["output_ref"]) == payload
            )
            assert retained(view, entry["data"]["response_ref"])["result"] == payload


# AGENT SHALL VALIDATE RECORD genuine_discussion_links.
@pytest.mark.parametrize("location", ["response", "calls"])
def test_discussion_genuine_references_remain_validated(
    tmp_path, monkeypatch, location
):
    from executable_trug.person import retain_person_value

    run, _, stub, _, _, _ = discussion_fixture(tmp_path)
    append = OperationWriter.append
    target = None

    def attach(writer, kind, data, extensions=None):
        nonlocal target
        if kind == "observation":
            if location == "response":
                target = writer.object(b"genuine attachment")
                response = {
                    "result": REFERENCE_SHAPED_VALUES[0],
                    "evidence_refs": {"attachment": target},
                }
                # Recorder §2 supplies the optional link; Actions §9 defines
                # evidence_refs in the engine-authored person-response media type.
                extensions["org.trugs.secure-runner"] = {
                    "version": 1,
                    "metadata": {},
                    "content_refs": {
                        "response": retain_person_value(writer, response, "response")
                    },
                    "head_evidence": [],
                }
            else:
                ref = extensions[NAMESPACE]["model_calls_ref"]
                from executable_trug.content import decode_content, read_object

                calls = decode_content(read_object(writer.run, ref), ref["codec"])
                target = calls["calls"][0]["request_ref"]
        return append(writer, kind, data, extensions)

    monkeypatch.setattr(OperationWriter, "append", attach)
    advance(run, stub)
    assert read_record(run).content_status == "available"
    blob = run / "content/objects" / (target["object_id"] + ".blob")
    blob.chmod(0o600)
    blob.write_bytes(b"corrupt genuine link")
    with pytest.raises(RecordError, match="covering_digest_mismatch"):
        read_record(run)


# AGENT SHALL VALIDATE RECORD prospective_discussion_count.
@pytest.mark.parametrize(
    "variant,limit", [("default", 12), ("declared", 2), ("one", 1)]
)
def test_default_and_declared_round_limits_use_pending_count_plus_one(
    tmp_path, variant, limit
):
    run, _, stub, _, _, _ = discussion_fixture(tmp_path, variant)
    start_digest = read_record(run).entries[0]["digest"]
    for i in range(limit):
        immediate = advance(run, stub)
        before = read_record(run)
        pending = advance(run, stub)
        assert pending["discussion"] == {
            "limit": limit,
            "completed_rounds": i,
            "loop_id": start_digest,
        }
        choices = set(pending["pending_person"]["input_contract"]["available_routes"])
        assert set(immediate["available_routes"]) == choices
        assert choices == (
            {"review-outcome-0", "review-outcome-1"}
            if i + 1 < limit
            else {"review-outcome-2", "review-outcome-3"}
        )
        assert read_record(run).head == before.head
        advance(run, stub, "DENY")
        assert stub.row == i + 1
    view = read_record(run)
    assert view.position["cursor"] == "summary"
    assert view.position["returns"].get("review", 0) == limit - 1


# AGENT SHALL VALIDATE RECORD summary_limit_paths.
@pytest.mark.parametrize("final", ["DENY", "ACCEPT", "", 0, False, {"unknown": True}])
def test_both_limit_dispositions_reach_summary_then_pause(tmp_path, final):
    run, _, stub, doc, entry, root = discussion_fixture(tmp_path, final=final)
    rounds(run, stub, 2, final=final)
    transition = read_record(run).entries[-1]
    assert transition["extensions"][NAMESPACE]["matched_case"] == (
        "c2" if final == "ACCEPT" else "c3"
    )
    assert transition["data"]["to"] == "summary"
    advance(run, stub)
    pending = advance(run, stub)
    assert pending["cursor"] == "pause" and stub.row == 3
    assert pending["pending_person"]["input"]["discussion"] == {"text": "summary"}
    # Removing the whole-result binding is a real admission refusal at both boundaries.
    for identity in ("review", "pause"):
        broken = json.loads(json.dumps(doc))
        props(broken, identity)["command_surface"]["bindings"].remove(
            identity + "-recorded"
        )
        broken["edges"] = [
            e for e in broken["edges"] if e.get("id") != identity + "-recorded"
        ]
        refused(entry, root, broken, "model_provenance_invalid")
        from executable_trug import snapshot

        with pytest.raises(snapshot.SnapshotError):
            snapshot.capture_snapshot(
                entry, root, tmp_path / (identity + "-refused-store"), actions_v2=True
            )
    # The authored summary pause must exist, and both final dispositions reach it.
    broken = json.loads(json.dumps(doc))
    next(e for e in broken["edges"] if e.get("id") == "summary-edge-0")["to_id"] = (
        "done"
    )
    refused(entry, root, broken, "discussion_invalid")


# AGENT SHALL VALIDATE RECORD reviewed_summary_inputs.
def test_summary_binds_reviewed_values_only_and_is_outside_round_count(tmp_path):
    run, _, stub, _, _, _ = discussion_fixture(tmp_path)
    advance(run, stub)
    pending = advance(run, stub)
    assert pending["pending_person"]["input"]["discussion"] == {"text": "turn 1"}
    view = read_record(run)
    assert not any(
        e["kind"] == "step_intent" and e["data"]["node"] == "summary"
        for e in view.entries
    )
    advance(run, stub, "DENY")
    advance(run, stub)
    advance(run, stub, "DENY")
    advance(run, stub)
    view = read_record(run)
    summary = next(
        e
        for e in view.entries
        if e["kind"] == "observation" and e["data"]["node"] == "summary"
    )
    assert retained(view, summary["extensions"][NAMESPACE]["input_ref"])[
        "discussion"
    ] == [
        {"person_input": "DENY", "content": {"text": "turn 1"}},
        {"person_input": "DENY", "content": {"text": "turn 2"}},
    ]
    assert (
        retained(view, summary["extensions"][NAMESPACE]["runner_evidence_ref"])[
            "completed_rounds"
        ]
        == 2
    )
    advance(run, stub, "ACCEPT")
    view = read_record(run)
    pause = view.entries[-2]
    assert (
        retained(view, pause["extensions"][NAMESPACE]["runner_evidence_ref"])[
            "completed_rounds"
        ]
        == 2
    )
    assert view.position["phase"] == "terminal"


# AGENT SHALL VALIDATE RECORD explicit_restart_identity.
@pytest.mark.parametrize("choice", ["DISCUSS", "ACCEPT", "DENY", "discuss", False])
def test_restart_requires_person_command_and_transition_digest_loop_id(
    tmp_path, choice
):
    run, _, stub, _, _, _ = discussion_fixture(tmp_path)
    rounds(run, stub, 2)
    advance(run, stub)
    pending = advance(run, stub)
    head = read_record(run).head
    with pytest.raises(RecordError) as caught:
        rail.continue_run(
            run,
            head,
            person_input={"source": "model", "value": "DISCUSS"},
            _model_adapter=stub,
        )
    assert caught.value.reason == "person_input_invalid"
    assert read_record(run).head == head
    advance(run, stub, choice)
    view = read_record(run)
    if choice != "DISCUSS":
        assert view.position["phase"] == "terminal" and stub.row == 3
        return
    restart_digest = view.entries[-1]["digest"]
    assert restart_digest != pending["discussion"]["loop_id"]
    advance(run, stub)
    pending = advance(run, stub)
    assert pending["discussion"] == {
        "limit": 2,
        "completed_rounds": 0,
        "loop_id": restart_digest,
    }
    observation = read_record(run).entries[-2]
    assert retained(
        read_record(run), observation["extensions"][NAMESPACE]["input_ref"]
    )["discussion"] == {"person_input": "DISCUSS", "content": {"text": "summary"}}


# AGENT SHALL VALIDATE RECORD restart_budget_and_bounds.
def test_restart_preserves_work_budget_and_other_bounds(tmp_path):
    run, _, stub, _, _, _ = discussion_fixture(tmp_path, budget=9, prefix=True)
    advance(run, stub)
    advance(run, stub)
    rounds(run, stub, 2)
    advance(run, stub)
    advance(run, stub, "DISCUSS")
    view = read_record(run)
    assert view.position["returns"] == {"prior": 1, "review": 1, "pause": 1}
    advance(run, stub)
    view = read_record(run)
    assert view.position["returns"] == {"prior": 1, "review": 1, "pause": 1}
    assert sum(e["kind"] == "step_intent" for e in view.entries) == 9
    with pytest.raises(RecordError) as caught:
        advance(run, stub, "DENY")
    assert caught.value.reason == "step_budget_exceeded"
    assert stub.row == 4


# AGENT SHALL VALIDATE RECORD replay_discussion_evidence.
@pytest.mark.parametrize("fault", [None, "completed_rounds", "loop_id"])
def test_discussion_crash_replay_and_counter_tamper_refusal(
    tmp_path, monkeypatch, fault
):
    from executable_trug.content import json_bytes, publish_object
    from executable_trug.record_schema import canonical_bytes, entry_digest

    run, _, stub, _, _, _ = discussion_fixture(tmp_path)
    advance(run, stub)
    append = OperationWriter.append

    def crash(writer, kind, data, extensions=None):
        result = append(writer, kind, data, extensions)
        if kind == "observation":
            raise RuntimeError("durable observation")
        return result

    monkeypatch.setattr(OperationWriter, "append", crash)
    with pytest.raises(RuntimeError, match="durable observation"):
        advance(run, stub, "DENY")
    monkeypatch.setattr(OperationWriter, "append", append)
    view = read_record(run)
    if fault:
        entry = json.loads(json.dumps(view.entries[-1]))
        member = entry["extensions"][NAMESPACE]
        evidence = retained(view, member["runner_evidence_ref"])
        evidence[fault] = 0 if fault == "completed_rounds" else "sha256:" + "0" * 64
        member["runner_evidence_ref"] = publish_object(
            run, json_bytes(evidence), "json-utf8-v1", "application/json"
        )
        entry["digest"] = entry_digest(entry)
        path = run / "record/entries" / f"{entry['seq']:020d}.json"
        path.chmod(0o600)
        path.write_bytes(canonical_bytes(entry))
        with pytest.raises(RecordError) as caught:
            read_record(run)
        assert caught.value.reason == "invalid_record_schema"
    else:
        advance(run, stub)
        assert stub.row == 1
        assert read_record(run).position["cursor"] == "act"
        # Model observation replay also cannot call the stub a second time.
        monkeypatch.setattr(OperationWriter, "append", crash)
        with pytest.raises(RuntimeError):
            advance(run, stub)
        monkeypatch.setattr(OperationWriter, "append", append)
        advance(run, stub)
        assert stub.row == 2 and read_record(run).position["cursor"] == "review"


# AGENT SHALL VALIDATE RECORD discussion_budget_stops.
@pytest.mark.parametrize("budget,target,calls", [(4, "summary", 2), (5, "pause", 3)])
def test_budget_can_stop_before_summary_or_pause(tmp_path, budget, target, calls):
    run, _, stub, _, _, _ = discussion_fixture(tmp_path, budget=budget)
    rounds(run, stub, 2)
    if target == "pause":
        advance(run, stub)
    assert read_record(run).position["cursor"] == target
    with pytest.raises(RecordError) as caught:
        advance(run, stub)
    assert caught.value.reason == "step_budget_exceeded"
    assert stub.row == calls
    view = read_record(run)
    assert sum(e["kind"] == "step_intent" for e in view.entries) == budget
    assert not any(
        e["kind"] == "step_intent" and e["data"]["node"] == target for e in view.entries
    )


@pytest.mark.parametrize("limit", [False, True, 0, -1, None, "2"])
def test_discussion_limits_and_closed_extensions_refuse(tmp_path, limit):
    _, _, _, doc, entry, root = discussion_fixture(tmp_path)
    props(doc, "root")["discussion_limit"] = limit
    refused(entry, root, doc)


@pytest.mark.parametrize(
    "fault",
    [
        "key",
        "selector",
        "path",
        "raw-summary",
        "restart",
        "limit-return",
        "missing-role",
    ],
)
def test_discussion_extension_cannot_loosen_provenance_or_paths(tmp_path, fault):
    _, _, _, doc, entry, root = discussion_fixture(tmp_path)
    d = props(doc, "root")["discussion"]
    edge = next(e for e in doc["edges"] if e.get("id") == "summary-recorded")
    if fault == "key":
        d["extra"] = True
    elif fault == "selector":
        edge["properties"]["selector"] = "raw_turns"
    elif fault == "path":
        edge["properties"]["path"] = ["text"]
    elif fault == "raw-summary":
        edge["properties"]["selector"] = "latest_result"
    elif fault == "restart":
        d["restart"] = "review-edge-1"
    elif fault == "missing-role":
        d["person"] = "absent"
    else:
        next(e for e in doc["edges"] if e.get("id") == "review-edge-2")["to_id"] = "act"
    refused(entry, root, doc)


# AGENT developer SHALL IMPLEMENT FUNCTION run_pr12_mutations.
def run_pr12_mutations():
    """Each disposable mutant follows a passing control of its named test."""
    import os
    import subprocess
    import sys
    import tempfile

    repo = Path(__file__).resolve().parents[1]
    source = "src/executable_trug/"
    prospective_test = (
        "test_default_and_declared_round_limits_use_pending_count_plus_one"
    )
    summary_test = "test_summary_binds_reviewed_values_only_and_is_outside_round_count"
    restart_test = "test_restart_requires_person_command_and_transition_digest_loop_id"
    replay_test = "test_discussion_crash_replay_and_counter_tamper_refusal"
    mutations = [
        (
            "prospective-round",
            prospective_test + " and declared-2",
            [
                (
                    source + "discussion.py",
                    'int(role(action) == "person" and position.get("pending_observation") is None)',
                    "0",
                )
            ],
        ),
        (
            "default-limit",
            prospective_test + " and default-12",
            [
                (
                    source + "discussion.py",
                    'properties.get("discussion_limit", 12)',
                    'properties.get("discussion_limit", 2)',
                )
            ],
        ),
        (
            "omit-pause-admission",
            "test_both_limit_dispositions_reach_summary_then_pause and DENY",
            [(source + "discussion.py", 'refuse(r + "/continuation", es)', "pass")],
        ),
        (
            "unreviewed-summary",
            summary_test,
            [
                (
                    source + "discussion.py",
                    '"reviewed_rounds": pairs,',
                    '"reviewed_rounds": clone(latest_result),',
                )
            ],
        ),
        (
            "count-summary-pause",
            summary_test,
            [
                (
                    source + "discussion.py",
                    'role(action) == "person" and position.get("pending_observation") is None',
                    'role(action) in {"person", "summary", "pause"} and position.get("pending_observation") is None',
                )
            ],
        ),
        (
            "wrong-loop-identity",
            restart_test + " and DISCUSS",
            [
                (
                    source + "discussion.py",
                    'loop_id = e["digest"]',
                    'loop_id = entries[0]["digest"]',
                )
            ],
        ),
        (
            "reset-other-bounds",
            "test_restart_preserves_work_budget_and_other_bounds",
            [
                (
                    source + "runner.py",
                    "outcome = selected.route_outcome\n    target = node.routes[outcome]",
                    'outcome = selected.route_outcome\n    target = node.routes[outcome]\n    if node.action.discussion and selected.selected_edge == node.action.discussion["restart"]:\n        position["returns"] = {}',
                )
            ],
        ),
        (
            "replenish-budget",
            "test_restart_preserves_work_budget_and_other_bounds",
            [
                (
                    source + "runner.py",
                    'return sum(entry["kind"] == "step_intent" for entry in view.entries)',
                    "return 0",
                )
            ],
        ),
        (
            "reinvoke-replay",
            replay_test + " and None",
            [
                (
                    source + "runner.py",
                    "def _route_observation(writer, binding, program, node):",
                    'def _route_observation(writer, binding, program, node):\n    if node.action.discussion and node.action.kind == "model":\n        raise RuntimeError("requires another model call")',
                )
            ],
        ),
        (
            "trust-counters",
            replay_test + " and completed_rounds",
            [
                (
                    source + "actions_record.py",
                    'check(\n                        json_equal(evidence, expected_evidence),\n                        "discussion.counter_identity",\n                    )',
                    'check(True, "discussion.counter_identity")',
                )
            ],
        ),
        (
            "overrun-summary",
            "test_budget_can_stop_before_summary_or_pause and summary",
            [(source + "runner.py", "if work >= program.max_steps:", "if False:")],
        ),
        (
            "no-whole-result-delivery",
            "test_both_limit_dispositions_reach_summary_then_pause and DENY",
            [
                (
                    source + "bindings.py",
                    'value = recorded[binding["selector"]]',
                    "value = None",
                )
            ],
        ),
        (
            "admit-without-transport",
            "test_both_limit_dispositions_reach_summary_then_pause and DENY",
            [
                (
                    source + "discussion.py",
                    'refuse(r + "/transport", a.bindings)',
                    "pass",
                ),
                (
                    source + "model_admission.py",
                    "if unchecked_result and not whole_transport(action, expected_origin):",
                    "if False:",
                ),
            ],
        ),
    ]
    opacity_test = "test_discussion_retained_person_values_stay_opaque"
    for payload in ("exact", "extra", "nested", "spoof", "valid-json-ref"):
        for target in ("act", "summary"):
            mutations.append(
                (
                    "opaque-person-" + payload + "-" + target,
                    opacity_test + " and " + payload + "-" + target,
                    [
                        (
                            source + "runner.py",
                            'retain_person_value(writer, request["input"], "output")',
                            '_object(writer, request["input"])',
                        )
                    ],
                )
            )
    for name, selected, relative, before, after in (
        (
            "opaque-intent-request",
            opacity_test,
            "runner.py",
            'if node.action.discussion\n        else retain_person_value(writer, request_content, "request")',
            'if False\n        else retain_person_value(writer, request_content, "request")',
        ),
        (
            "opaque-call-request",
            opacity_test,
            "model.py",
            'retain_person_value(writer, model_request, "discussion-call-request")',
            'writer.object(json_bytes(model_request), "json-utf8-v1", "application/json")',
        ),
        (
            "opaque-model-response",
            "test_discussion_model_values_stay_opaque",
            "model.py",
            "if node.action.discussion\n                else writer.object(",
            "if False\n                else writer.object(",
        ),
        (
            "opaque-model-output",
            "test_discussion_model_values_stay_opaque",
            "runner.py",
            'retain_person_value(writer, response["result"], "output")\n            if node.action.discussion',
            '_object(writer, response["result"])\n            if node.action.discussion',
        ),
    ):
        mutations.append((name, selected, [(source + relative, before, after)]))
    evidence = repo / ".test-container/scanner-fix-pr12-mutations"
    evidence.mkdir(parents=True, exist_ok=True)
    results = []
    with tempfile.TemporaryDirectory(
        prefix="pr12-mutations-", dir=os.environ.get("TMPDIR", repo / ".test-container")
    ) as directory:
        scratch = Path(directory)
        for name, selected, edits in mutations:
            copy = scratch / name
            shutil.copytree(
                repo / "src", copy / "src", ignore=shutil.ignore_patterns("__pycache__")
            )
            (copy / "tests").mkdir()
            for path in (repo / "tests").glob("*.py"):
                shutil.copyfile(path, copy / "tests" / path.name)
            shutil.copytree(
                repo / "tests/support",
                copy / "tests/support",
                ignore=shutil.ignore_patterns("__pycache__"),
            )
            shutil.copytree(FIXTURES, copy / "tests/fixtures/actions-v2/discussion")
            shutil.copyfile(repo / "pyproject.toml", copy / "pyproject.toml")
            env = dict(
                os.environ,
                PYTHONPATH=str(copy / "src"),
                TMPDIR=str(copy),
                PYTHONDONTWRITEBYTECODE="1",
            )
            env.pop("PYTEST_ADDOPTS", None)
            command = [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "tests/test_discussion_v2.py",
                "-k",
                selected,
                "--basetemp=" + str(copy / "pytest"),
            ]
            control = subprocess.run(
                command, cwd=copy, env=env, capture_output=True, text=True, check=False
            )
            assert control.returncode == 0, (name, control.stdout, control.stderr)
            for relative, before, after in edits:
                path = copy / relative
                text = path.read_text()
                assert text.count(before) == 1, (name, relative, text.count(before))
                path.write_text(text.replace(before, after))
            if name.startswith("opaque-"):
                # Encoding and position scanning independently preserve opacity.
                # This retains the historical guard against the legacy scanner.
                from test_reference_positions import restore_shape_scanner

                restore_shape_scanner(
                    copy / "src/executable_trug/reference_positions.py"
                )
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
            (evidence / (name + ".control.log")).write_text(
                control.stdout + control.stderr
            )
            (evidence / (name + ".mutant.log")).write_text(output)
            for parent, _, _ in os.walk(copy):
                Path(parent).chmod(0o700)
            shutil.rmtree(copy)
    (evidence / "mutations.json").write_text(json.dumps(results, indent=2) + "\n")
    return 0 if all(row["killed"] for row in results) else 1


if __name__ == "__main__":
    import sys

    if sys.argv[1:] != ["--mutations"]:
        raise SystemExit("usage: python tests/test_discussion_v2.py --mutations")
    raise SystemExit(run_pr12_mutations())
