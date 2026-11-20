# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""PR9 real captured person rails; no history or model transport."""

import json

import pytest
from test_actions_v2 import action_fixture, action_properties, write_action

from executable_trug import rail
from executable_trug.actions_record import NAMESPACE
from executable_trug.content import content_reference, json_bytes
from executable_trug.identity import bytes_sha256
from executable_trug.json_codec import clone
from executable_trug.record import OperationWriter, read_record
from executable_trug.record_schema import RecordError


# AGENT developer SHALL IMPLEMENT FUNCTION retained_value.
def retained_value(view, ref):
    from executable_trug.person import retained_person_value

    return retained_person_value(view.values, ref)


# AGENT developer SHALL IMPLEMENT FUNCTION person_fixture.
def person_fixture(
    tmp_path, token="ACCEPT", *, bounded=False, budget=5, choices=None, reference=False
):
    entry, root, document = action_fixture(tmp_path / "install", "person")
    descriptor = {
        "action_id": "act",
        "action_kind": "person",
        "prompt": "Review λ",
        "response_contract": {"description": "Exact value or denial"},
    }
    raw = json.dumps(descriptor).encode()
    endpoint = next(n for n in document["nodes"] if n["id"] == "endpoint")
    (root / endpoint["properties"]["path"]).write_bytes(raw)
    endpoint["properties"]["digest"] = bytes_sha256(raw)
    document["nodes"][0]["properties"]["max_steps"] = budget
    field = {"source": "person_input", "path": []}
    cases = [
        {
            "id": f"accept-{i}",
            "outcome": f"accept-{i}",
            "edge": f"accept-edge-{i}",
            "predicate": {"equals": {"field": field, "constant": {"value": value}}},
        }
        for i, value in enumerate([token] if choices is None else choices)
    ]
    cases.append(
        {
            "id": "deny",
            "outcome": "deny",
            "edge": "deny-edge",
            "predicate": {"otherwise": True},
        }
    )
    if reference:
        cases[0]["predicate"]["equals"]["constant"] = {
            "definition": "file",
            "path": ["value"],
        }
    if bounded:
        action_properties(document)["bound"] = 1
        count = {"source": "runner_evidence", "path": ["return_counts", "act"]}
        denial = {
            "schema_valid": {
                "field": field,
                "schema": {"value": {"not": {"const": token}}},
            }
        }
        cases[-1]["predicate"] = {
            "all": [denial, {"equals": {"field": count, "constant": {"value": 0}}}]
        }
        cases.append(
            {
                "id": "limit",
                "outcome": "limit",
                "edge": "limit-edge",
                "predicate": {
                    "all": [
                        denial,
                        {"equals": {"field": count, "constant": {"value": 1}}},
                    ]
                },
            }
        )
    next(n for n in document["nodes"] if n["id"] == "gate")["properties"]["route_gate"][
        "cases"
    ] = cases
    document["edges"] = [e for e in document["edges"] if e.get("id") != "route"]
    for case in cases:
        returning = bounded and case["id"] == "deny"
        document["edges"].append(
            {
                "id": case["edge"],
                "from_id": "act",
                "to_id": "act" if returning else "done",
                "relation": "RETURNS_TO" if returning else "ROUTES",
                "properties": {"on": case["outcome"]},
            }
        )
    write_action(entry, document)
    run = tmp_path / "run"
    result = rail.start(
        entry,
        root,
        "reviewed input",
        run,
        snapshot_store=tmp_path / "store",
        actions_v2=True,
    )
    return run, result["head"], bytes_sha256(raw)


# AGENT developer SHALL IMPLEMENT FUNCTION submit.
def submit(run, head, value):
    return rail.continue_run(
        run, head, person_input={"source": "person", "value": value}
    )


# AGENT SHALL VALIDATE RECORD test_person_exact_type_value_and_all_other_inputs_denied.
@pytest.mark.parametrize(
    "token,value,accepted",
    [
        ("ACCEPT", "ACCEPT", True),
        ("ACCEPT", "accept", False),
        ("ACCEPT", " ACCEPT ", False),
        ("ACCEPT", "unknown", False),
        ("ACCEPT", None, False),
        ("ACCEPT", False, False),
        ("ACCEPT", 0, False),
        ("ACCEPT", [], False),
        ("ACCEPT", {"outcome": "accept-0"}, False),
        (1, True, False),
        (1, 1.0, False),
        (1, "1", False),
        (1, 1, True),
        (None, None, True),
        ({"a": [1]}, {"a": [True]}, False),
        ({"a": [1]}, {"a": [1]}, True),
        ("λ", "λ", True),
    ],
)
def test_person_exact_type_value_and_all_other_inputs_denied(
    tmp_path, token, value, accepted
):
    run, head, _ = person_fixture(tmp_path, token)
    result = submit(run, head, value)
    view = read_record(run)
    assert result["status"] == "terminal"
    assert view.entries[-1]["data"]["outcome"] == ("accept-0" if accepted else "deny")
    observation = view.entries[-2]
    assert (
        retained_value(view, observation["extensions"][NAMESPACE]["output_ref"])
        == value
    )
    assert observation["data"]["outcome"] == "accepted"
    assert result["programme_state"] == {"count": 0}


# All four keys jointly trigger references(); nested payloads also use each
# engine envelope/link spelling to ensure no submitted dictionary is interpreted.
REFERENCE_SHAPED_VALUES = [
    {
        "object_id": "ordinary user text",
        "codec": "plain",
        "byte_length": 1,
        "media_type": "application/json",
    },
    {
        "object_id": "ordinary user text",
        "codec": "plain",
        "byte_length": 1,
        "media_type": "application/json",
        "comment": "ordinary comment",
    },
    {
        "nested": [
            {
                "object_id": "tci1-sha256-" + "0" * 64,
                "codec": "json-utf8-v1",
                "byte_length": 0,
                "media_type": "application/json",
            }
        ]
    },
    {
        "person_submission": {
            "value": {
                "result": [
                    {
                        "object_id": "ordinary user text",
                        "codec": "plain",
                        "byte_length": 1,
                        "media_type": "application/json",
                        "request_ref": {},
                        "output_ref": {},
                        "evidence_refs": {},
                        "person_submission": {},
                        "invocation_request": {},
                    }
                ]
            }
        }
    },
]


REFERENCE_SHAPED_VALUES.append(
    content_reference(
        json_bytes({"ordinary": True}), "json-utf8-v1", "application/json"
    )
)
REFERENCE_SHAPED_VALUES.append(
    {
        "object_id": "ordinary",
        "codec": "ordinary",
        "byte_length": 2,
        "media_type": "application/vnd.executable-trug.person-response.v1+json",
        "evidence_refs": {
            "ordinary": {
                "object_id": "ordinary",
                "codec": "ordinary",
                "byte_length": 2,
                "media_type": "ordinary",
            }
        },
    }
)


# AGENT SHALL VALIDATE RECORD test_person_reference_shaped_json_is_opaque.
@pytest.mark.parametrize(
    "value",
    REFERENCE_SHAPED_VALUES,
    ids=[
        "audit",
        "comment",
        "nested-link",
        "nested-keys",
        "valid-json-ref",
        "submitted-media-spoof",
    ],
)
@pytest.mark.parametrize("accepted", [False, True], ids=["denial", "exact-acceptance"])
@pytest.mark.parametrize("boundary", [None, "step_intent", "observation"])
def test_person_reference_shaped_json_is_opaque(
    tmp_path, monkeypatch, value, accepted, boundary
):
    from executable_trug.gates import json_equal
    from executable_trug.maintenance import inspect_record

    run, head, _ = person_fixture(tmp_path, value if accepted else "ACCEPT")
    append = OperationWriter.append

    def stop(writer, kind, data, extensions=None):
        result = append(writer, kind, data, extensions)
        if kind == boundary:
            raise RuntimeError("durable boundary")
        return result

    if boundary:
        monkeypatch.setattr(OperationWriter, "append", stop)
        with pytest.raises(RuntimeError, match="durable boundary"):
            submit(run, head, value)
        monkeypatch.setattr(OperationWriter, "append", append)
        head = read_record(run).head
        result = rail.continue_run(run, head, processes_stopped=True)
    else:
        result = submit(run, head, value)
    view = read_record(run)
    assert result["status"] == "terminal"
    assert view.entries[-1]["data"]["outcome"] == ("accept-0" if accepted else "deny")
    intent, observation = view.entries[1:3]
    request = retained_value(view, intent["data"]["request_ref"])
    response = retained_value(view, observation["data"]["response_ref"])
    output = retained_value(view, observation["extensions"][NAMESPACE]["output_ref"])
    assert json_equal(request["person_submission"]["value"], value)
    assert json_equal(response["result"], value)
    assert json_equal(output, value)
    assert inspect_record(run)["content_status"] == "available"
    assert [entry["kind"] for entry in view.entries].count("step_intent") == 1


# AGENT SHALL VALIDATE RECORD test_person_opaque_payload_keeps_real_links_verified.
@pytest.mark.parametrize(
    "link", ["required-output", "response-evidence", "optional-extension"]
)
def test_person_opaque_payload_keeps_real_links_verified(tmp_path, monkeypatch, link):
    from executable_trug.content import json_bytes
    from executable_trug.person import retain_person_value

    run, head, _ = person_fixture(tmp_path)
    append = OperationWriter.append
    target = None

    def attach(writer, kind, data, extensions=None):
        nonlocal target
        if kind == "observation":
            if link == "required-output":
                target = extensions[NAMESPACE]["output_ref"]
            else:
                target = writer.object(b"genuine linked bytes")
                if link == "response-evidence":
                    # Newly published response is not yet in writer.view.
                    from executable_trug.content import decode_content, read_object
                    from executable_trug.person import retained_person_value

                    ref = data["response_ref"]
                    stored = decode_content(read_object(writer.run, ref), ref["codec"])
                    key = tuple(
                        ref[k]
                        for k in ("object_id", "codec", "byte_length", "media_type")
                    )
                    response = retained_person_value({key: stored}, ref)
                    response["evidence_refs"] = {"attachment": target}
                    data["response_ref"] = retain_person_value(
                        writer, response, "response"
                    )
                else:
                    outer = writer.object(
                        json_bytes(
                            [
                                {
                                    "path": "attachment",
                                    "object_ref": target,
                                    "executable": False,
                                }
                            ]
                        ),
                        "evidence-manifest-v1",
                        "application/json",
                    )
                    # Recorder §2 and R §7 supply the optional link positions.
                    extensions["org.trugs.secure-runner"] = {
                        "version": 1,
                        "metadata": {},
                        "content_refs": {"attachment": outer},
                        "head_evidence": [],
                    }
        return append(writer, kind, data, extensions)

    monkeypatch.setattr(OperationWriter, "append", attach)
    submit(run, head, REFERENCE_SHAPED_VALUES[0])
    assert read_record(run).content_status == "available"
    blob = run / "content/objects" / (target["object_id"] + ".blob")
    blob.chmod(0o600)
    blob.write_bytes(b"corrupt genuine linked content")
    with pytest.raises(RecordError, match="covering_digest_mismatch"):
        read_record(run)


# AGENT SHALL VALIDATE RECORD test_person_no_input_waits_and_submission_charges_once.
def test_person_no_input_waits_and_submission_charges_once(tmp_path):
    run, head, _ = person_fixture(tmp_path, budget=1)
    before = read_record(run)
    for _ in range(3):
        paused = rail.continue_run(run, head)
        assert paused["head"] == head and paused["recorded"] is False
        assert paused["work_used"] == 0 and paused["work_remaining"] == 1
        person = paused["pending_person"]
        assert person["head"] == head and person["prompt"] == "Review λ"
        assert person["input_contract"]["cases"][0]["predicate"]["equals"][
            "constant"
        ] == {"value": "ACCEPT"}
        assert (
            person["input_contract"]["available_routes"] == paused["available_routes"]
        )
        assert "deny" in person["allowed_outcomes"]
        assert read_record(run).entries == before.entries
    result = submit(run, head, "ACCEPT")
    assert result["work_used"] == 1 and result["work_remaining"] == 0
    assert result["sequence_interval"] == [1, 3]
    assert [e["kind"] for e in read_record(run).entries] == [
        "start",
        "step_intent",
        "observation",
        "transition",
    ]
    assert rail.continue_run(run, result["head"])["head"] == result["head"]


# AGENT SHALL VALIDATE RECORD test_person_denial_return_and_limit_exit_are_distinct.
@pytest.mark.parametrize("final", ["ACCEPT", "still denied"])
def test_person_denial_return_and_limit_exit_are_distinct(tmp_path, final):
    run, head, _ = person_fixture(tmp_path, bounded=True)
    assert set(rail.continue_run(run, head)["available_routes"]) == {"accept-0", "deny"}
    result = submit(run, head, "denied")
    assert result["position"]["cursor"] == "act" and result["position"]["returns"] == {
        "act": 1
    }
    assert set(rail.continue_run(run, result["head"])["available_routes"]) == {
        "accept-0",
        "limit",
    }
    result = submit(run, result["head"], final)
    view = read_record(run)
    assert result["status"] == "terminal" and result["work_used"] == 2
    member = view.entries[-1]["extensions"][NAMESPACE]
    assert member["route_outcome"] == ("accept-0" if final == "ACCEPT" else "limit")
    assert member["selected_edge"] != "deny-edge"
    assert set(member["available_routes"]) == {"accept-edge-0", "limit-edge"}


# AGENT SHALL VALIDATE RECORD test_person_stale_or_malformed_transport_is_not_denial.
@pytest.mark.parametrize(
    "fault",
    [
        "missing",
        "extra",
        "model",
        "bare",
        "nan",
        "bad-key",
        "run_id",
        "sequence",
        "record_version",
        "entry_digest",
        "float_sequence",
    ],
)
def test_person_stale_or_malformed_transport_is_not_denial(tmp_path, fault):
    run, head, _ = person_fixture(tmp_path)
    before = read_record(run)
    envelope = {"source": "person", "value": "no"}
    expected = clone(head)
    if fault == "missing":
        envelope.pop("value")
    elif fault == "extra":
        envelope["outcome"] = "accept-0"
    elif fault == "model":
        envelope["source"] = "model"
    elif fault == "bare":
        envelope = None
    elif fault == "nan":
        envelope["value"] = float("nan")
    elif fault == "bad-key":
        envelope["value"] = {1: "invalid"}
    elif fault == "float_sequence":
        expected["sequence"] = float(expected["sequence"])
    elif fault == "entry_digest":
        expected[fault] = "tg1:" + "0" * 64
    elif fault == "run_id":
        expected[fault] = "00000000-0000-0000-0000-000000000000"
    else:
        expected[fault] += 1
    with pytest.raises(RecordError) as caught:
        rail.continue_run(run, expected, person_input=envelope)
    assert caught.value.reason == (
        "stale_head"
        if fault in head or fault == "float_sequence"
        else "person_input_invalid"
    )
    assert caught.value.evidence["recorded"] is False
    if caught.value.reason == "person_input_invalid":
        assert caught.value.evidence["head"] == head
        assert caught.value.evidence["last_verified_head"] == head
        assert caught.value.evidence["citations"]
    assert read_record(run).entries == before.entries


# AGENT SHALL VALIDATE RECORD test_person_observation_capability_and_selected_link.
def test_person_observation_capability_and_selected_link(tmp_path, monkeypatch):
    run, head, digest = person_fixture(tmp_path)
    append = OperationWriter.append
    order = []

    def track(writer, kind, data, extensions=None):
        if kind == "transition":
            assert writer.view.entries[-1]["kind"] == "observation"
            assert data["selected"] is True
            assert data["observation_digest"] == writer.view.entries[-1]["digest"]
        if kind in {"step_intent", "observation"}:
            assert data["capability"] == "endpoint"
        order.append(kind)
        return append(writer, kind, data, extensions)

    monkeypatch.setattr(OperationWriter, "append", track)
    submit(run, head, "ACCEPT")
    view = read_record(run)
    assert order == ["step_intent", "observation", "transition"]
    intent, observation = view.entries[1:3]
    request = retained_value(view, intent["data"]["request_ref"])
    assert request["person_submission"] == {"source": "person", "value": "ACCEPT"}
    assert intent["data"]["capability_bytes_sha256"] == digest
    assert observation["data"]["intent_digest"] == intent["digest"]
    response = retained_value(view, observation["data"]["response_ref"])
    assert response["result"] == "ACCEPT" and response["evidence_refs"] == {}
    assert (
        response["invocation_token"]
        == request["invocation_request"]["invocation_token"]
    )
    assert observation["extensions"][NAMESPACE]["model_calls_ref"] is None


# AGENT SHALL VALIDATE RECORD test_person_crash_replay_never_repeats_submission.
@pytest.mark.parametrize("boundary", ["step_intent", "observation"])
def test_person_crash_replay_never_repeats_submission(tmp_path, monkeypatch, boundary):
    run, head, _ = person_fixture(tmp_path, budget=1)
    append = OperationWriter.append

    def crash(writer, kind, data, extensions=None):
        result = append(writer, kind, data, extensions)
        if kind == boundary:
            raise RuntimeError("simulated crash after durable " + boundary)
        return result

    monkeypatch.setattr(OperationWriter, "append", crash)
    with pytest.raises(RuntimeError):
        submit(run, head, "ACCEPT")
    monkeypatch.setattr(OperationWriter, "append", append)
    view = read_record(run)
    resumed = rail.continue_run(run, view.head, processes_stopped=True)
    assert resumed["status"] == "terminal" and resumed["work_used"] == 1
    view = read_record(run)
    assert [e["kind"] for e in view.entries] == [
        "start",
        "step_intent",
        "observation",
        "transition",
    ]
    assert view.entries[-1]["data"]["outcome"] == "accept-0"


# AGENT SHALL VALIDATE RECORD test_person_general_finite_map_and_denial.
@pytest.mark.parametrize(
    "value,outcome", [("repair", "accept-0"), ("stop", "accept-1"), ("STOP", "deny")]
)
def test_person_general_finite_map_and_denial(tmp_path, value, outcome):
    run, head, _ = person_fixture(tmp_path, choices=["repair", "stop"])
    submit(run, head, value)
    assert read_record(run).entries[-1]["data"]["outcome"] == outcome


# AGENT SHALL VALIDATE RECORD test_person_retained_submission_and_response_agree.
@pytest.mark.parametrize("fault", ["result", "state_patch"])
def test_person_retained_submission_and_response_agree(tmp_path, monkeypatch, fault):
    from executable_trug.content import json_bytes, publish_object
    from executable_trug.record_schema import canonical_bytes, entry_digest

    run, head, _ = person_fixture(tmp_path)
    append = OperationWriter.append

    def stop(writer, kind, data, extensions=None):
        result = append(writer, kind, data, extensions)
        if kind == "observation":
            raise RuntimeError("durable observation")
        return result

    monkeypatch.setattr(OperationWriter, "append", stop)
    with pytest.raises(RuntimeError):
        submit(run, head, "ACCEPT")
    view = read_record(run)
    observation = clone(view.entries[-1])
    response = clone(retained_value(view, observation["data"]["response_ref"]))
    if fault == "result":
        response["result"] = "forged denial"
    else:
        response["state_patch"] = {}
    observation["data"]["response_ref"] = publish_object(
        run, json_bytes(response), "json-utf8-v1", "application/json"
    )
    observation["extensions"][NAMESPACE]["output_ref"] = publish_object(
        run, json_bytes(response["result"]), "json-utf8-v1", "application/json"
    )
    observation["digest"] = entry_digest(observation)
    path = run / "record/entries" / f"{observation['seq']:020d}.json"
    path.chmod(0o600)
    path.write_bytes(canonical_bytes(observation))
    with pytest.raises(RecordError) as caught:
        read_record(run)
    assert caught.value.reason == "invalid_record_schema"
    assert caught.value.evidence["field"] == "actions_v2.person.exact_result"


# AGENT SHALL VALIDATE RECORD test_person_pause_resolves_captured_acceptance_token.
@pytest.mark.parametrize("value,outcome", [(7, "accept-0"), (7.0, "deny")])
def test_person_pause_resolves_captured_acceptance_token(tmp_path, value, outcome):
    run, head, _ = person_fixture(tmp_path, reference=True)
    (tmp_path / "install/file.txt").write_text('{"value":99}')
    pause = rail.continue_run(run, head)
    constant = pause["pending_person"]["input_contract"]["cases"][0]["predicate"][
        "equals"
    ]["constant"]
    assert constant == {"value": 7}
    submit(run, head, value)
    assert read_record(run).entries[-1]["data"]["outcome"] == outcome


# AGENT developer SHALL IMPLEMENT FUNCTION run_pr9_mutations.
def run_pr9_mutations():
    """Run paired passing controls and mechanism-disabled source copies offline."""
    import os
    import shutil
    import subprocess
    import sys
    import tempfile
    from pathlib import Path

    repo = Path(__file__).resolve().parents[1]
    scratch = Path(tempfile.mkdtemp(prefix="pr9-mutations-"))
    exact = "test_person_exact_type_value_and_all_other_inputs_denied"
    polls = "test_person_no_input_waits_and_submission_charges_once"
    transport = "test_person_stale_or_malformed_transport_is_not_denial"
    links = "test_person_observation_capability_and_selected_link"
    mutations = [
        (
            "normalized-input",
            exact,
            "gates.py",
            "elif a != b:",
            "elif (a.strip().casefold() if isinstance(a, str) else a) != (b.strip().casefold() if isinstance(b, str) else b):",
        ),
        ("coerced-type", exact, "gates.py", "if type(a) is not type(b):", "if False:"),
        (
            "unknown-as-error",
            exact,
            "person.py",
            "return clone(envelope)",
            'if envelope["value"] == "unknown":\n        raise RecordError("person_input_invalid", recorded=False)\n    return clone(envelope)',
        ),
        (
            "poll-intent",
            polls,
            "runner.py",
            'if writer.view.position["pending_observation"] is None:',
            'if writer.view.position["pending_observation"] is None:\n            if node.action.kind == "person" and person_input is ABSENT:\n                person_input = {"source": "person", "value": None}',
        ),
        (
            "double-work-charge",
            polls,
            "runner.py",
            'return sum(entry["kind"] == "step_intent" for entry in view.entries)',
            'return sum(entry["kind"] in {"step_intent", "observation"} for entry in view.entries)',
        ),
        (
            "limit-redirect",
            "test_person_denial_return_and_limit_exit_are_distinct",
            "runner.py",
            "outcome = selected.route_outcome",
            'outcome = "deny" if node.action.kind == "person" and selected.route_outcome == "limit" else selected.route_outcome',
        ),
        (
            "malformed-as-denial",
            transport + " and extra",
            "person.py",
            'or set(envelope) != {"source", "value"}',
            "or False",
        ),
        (
            "skip-head",
            transport + " and sequence",
            "record.py",
            "if not same_head(self.expected_head, self.head):",
            "if False:",
        ),
        (
            "null-capability",
            links,
            "runner.py",
            '"capability": node.action.endpoint,\n            "outcome": "accepted",\n            "response_ref": response_ref,',
            '"capability": None,\n            "outcome": "accepted",\n            "response_ref": response_ref,',
        ),
        (
            "legacy-selected",
            links,
            "runner.py",
            '"selected": node.action.kind == "person",',
            '"selected": False,',
        ),
        (
            "legacy-null-link",
            links,
            "runner.py",
            '"observation_digest": observation["digest"],',
            '"observation_digest": None,',
        ),
        (
            "skip-person-replay-check",
            "test_person_retained_submission_and_response_agree",
            "actions_record.py",
            'if action.kind == "person":\n                    check(\n                        json_equal(',
            "if False:\n                    check(\n                        json_equal(",
        ),
        (
            "optional-person-envelope",
            "test_person_missing_submission_cannot_forge_acceptance",
            "actions_record.py",
            'if action.kind == "person":\n                    check(\n                        isinstance(content, dict)',
            'if action.kind == "person" and "person_submission" in content:\n                    check(\n                        isinstance(content, dict)',
        ),
    ]
    mutations.append(
        (
            "captured-token-display",
            "test_person_pause_resolves_captured_acceptance_token",
            "person.py",
            "resolve_captured(argument[key], action.definitions)",
            "argument[key]",
        )
    )
    mutations.append(
        (
            "person-error-head",
            transport + " and extra",
            "runner.py",
            "last_verified_head=clone(writer.head)",
            "last_verified_head=None",
        )
    )
    mutations.append(
        (
            "scan-person-data-as-links",
            "test_person_reference_shaped_json_is_opaque",
            "person.py",
            "stored = clone(value)",
            'return writer.object(json_bytes(value), "json-utf8-v1", "application/json")',
        )
    )
    results = []
    try:
        for name, test, file, before, after in mutations:
            copy = scratch / name
            shutil.copytree(
                repo / "src", copy / "src", ignore=shutil.ignore_patterns("__pycache__")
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
                "tests/test_person_v2.py",
                "-k",
                test,
                "--basetemp=" + str(copy / "temp"),
            ]
            control = subprocess.run(
                command, cwd=copy, env=env, capture_output=True, text=True, check=False
            )
            (scratch / (name + ".control.log")).write_text(
                control.stdout + control.stderr
            )
            if control.returncode != 0:
                raise RuntimeError(f"control failed: {name}; {scratch}")
            path = copy / "src/executable_trug" / file
            source = path.read_text()
            if source.count(before) != 1:
                raise RuntimeError(f"mutation target not unique: {name}; {scratch}")
            path.write_text(source.replace(before, after))
            if name == "scan-person-data-as-links":
                # Encoding is now redundant with the position scanner. Preserve
                # this historical encoding guard against the legacy scanner.
                from test_reference_positions import restore_shape_scanner

                restore_shape_scanner(
                    copy / "src/executable_trug/reference_positions.py"
                )
            mutant = subprocess.run(
                command, cwd=copy, env=env, capture_output=True, text=True, check=False
            )
            output = mutant.stdout + mutant.stderr
            (scratch / (name + ".mutant.log")).write_text(output)
            killed = (
                mutant.returncode == 1
                and "FAILED tests/" in output
                and "ERROR collecting" not in output
            )
            if name == "scan-person-data-as-links":
                # Every parametrized denial/acceptance/replay case must fail.
                killed = (
                    killed
                    and f"{len(REFERENCE_SHAPED_VALUES) * 6} failed" in output
                    and " passed" not in output
                )
            results.append(
                {
                    "mutation": name,
                    "test": test,
                    "control_exit": control.returncode,
                    "mutant_exit": mutant.returncode,
                    "killed": killed,
                }
            )
            print(json.dumps(results[-1]), flush=True)
            for directory, _, _ in os.walk(copy):
                Path(directory).chmod(0o700)
            shutil.rmtree(copy)
        (scratch / "report.json").write_text(json.dumps({"results": results}, indent=2))
        print("Mutation logs: " + str(scratch), flush=True)
        return 0 if all(result["killed"] for result in results) else 1
    except BaseException:
        print("Incomplete mutation evidence: " + str(scratch), flush=True)
        raise


if __name__ == "__main__":
    import sys

    if sys.argv[1:] != ["--mutations"]:
        raise SystemExit("usage: python tests/test_person_v2.py --mutations")
    raise SystemExit(run_pr9_mutations())


# AGENT SHALL VALIDATE RECORD explicit_person_submission_check.
@pytest.mark.parametrize("boundary", ["step_intent", "observation"])
def test_person_missing_submission_cannot_forge_acceptance(
    tmp_path, monkeypatch, boundary
):
    from executable_trug.content import json_bytes, publish_object
    from executable_trug.record_schema import canonical_bytes, entry_digest

    run, head, _ = person_fixture(tmp_path)
    append = OperationWriter.append

    def stop(writer, kind, data, extensions=None):
        result = append(writer, kind, data, extensions)
        if kind == boundary:
            raise RuntimeError("durable submission")
        return result

    monkeypatch.setattr(OperationWriter, "append", stop)
    with pytest.raises(RuntimeError):
        submit(run, head, "denied")
    monkeypatch.setattr(OperationWriter, "append", append)
    view = read_record(run)
    replacements = {}
    for original in view.entries[1:]:
        encoded = json.dumps(original)
        for old, new in replacements.items():
            encoded = encoded.replace(old, new)
        entry = json.loads(encoded)
        if entry["kind"] == "step_intent":
            content = retained_value(view, entry["data"]["request_ref"])
            entry["data"]["request_ref"] = publish_object(
                run,
                json_bytes(content["invocation_request"]),
                "json-utf8-v1",
                "application/json",
            )
        else:
            response = clone(retained_value(view, entry["data"]["response_ref"]))
            response["result"] = "ACCEPT"
            entry["data"]["response_ref"] = publish_object(
                run, json_bytes(response), "json-utf8-v1", "application/json"
            )
            entry["extensions"][NAMESPACE]["output_ref"] = publish_object(
                run, json_bytes("ACCEPT"), "json-utf8-v1", "application/json"
            )
        entry["digest"] = entry_digest(entry)
        replacements[original["digest"]] = entry["digest"]
        path = run / "record/entries" / f"{entry['seq']:020d}.json"
        path.chmod(0o600)
        path.write_bytes(canonical_bytes(entry))
    with pytest.raises(RecordError) as caught:
        read_record(run)
    assert caught.value.reason == "invalid_record_schema"
    assert caught.value.evidence["field"] == "actions_v2.person.fields"
