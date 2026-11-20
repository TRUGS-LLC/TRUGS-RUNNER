# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Ordinary JSON must never select the storage-reference grammar."""

import pytest
from record_builder import RecordBuilder

from executable_trug.content import content_reference, json_bytes
from executable_trug.maintenance import inspect_record
from executable_trug.record import read_record
from executable_trug.record_schema import RecordError, entry_digest

SHAPES = [
    {
        "object_id": "ordinary",
        "codec": "ordinary",
        "byte_length": 2,
        "media_type": "ordinary",
    },
    {
        "object_id": "ordinary",
        "codec": "ordinary",
        "byte_length": 2,
        "media_type": "ordinary",
        "extra": True,
    },
    content_reference(
        json_bytes({"ordinary": True}), "json-utf8-v1", "application/json"
    ),
]
SHAPES.append({"deep": [{"more": [SHAPES[0], SHAPES[1], SHAPES[2]]}]})
SUBMITTED_SCHEMA_SPOOF = {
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
SHAPES.extend(
    [
        pytest.param(SUBMITTED_SCHEMA_SPOOF, id="submitted-media-spoof"),
        pytest.param(
            {"deep": [{"more": [SUBMITTED_SCHEMA_SPOOF]}]},
            id="nested-submitted-media-spoof",
        ),
    ]
)


TARGET_BYTES = json_bytes({"ordinary": True})
TARGET_REF = SHAPES[2]


# AGENT SHALL VALIDATE RECORD reference SUBJECT_TO INTERFACE existing_ordinary_target.
@pytest.fixture(autouse=True)
def present_ordinary_target(monkeypatch):
    """The valid-looking data names real, matching, but unreferenced bytes."""
    from executable_trug.record import OperationWriter

    builder_object = RecordBuilder.object
    writer_object = OperationWriter.object

    def builder_publish(builder, value, raw=False):
        builder_object(builder, {"ordinary": True})
        return builder_object(builder, value, raw)

    def writer_publish(
        writer, source, codec="raw-bytes-v1", media_type="application/octet-stream"
    ):
        writer_object(writer, TARGET_BYTES, "json-utf8-v1", "application/json")
        return writer_object(writer, source, codec, media_type)

    monkeypatch.setattr(RecordBuilder, "object", builder_publish)
    monkeypatch.setattr(OperationWriter, "object", writer_publish)


# AGENT SHALL VALIDATE RECORD record SUBJECT_TO INTERFACE opaque_target.
def assert_opaque(view):
    from executable_trug.content import reference_key

    assert reference_key(TARGET_REF) not in view.sources


# AGENT SHALL VALIDATE RECORD content SUBJECT_TO INTERFACE ordinary_reference_shapes.
@pytest.mark.parametrize("value", SHAPES)
@pytest.mark.parametrize(
    "surface",
    [
        "input",
        "state",
        "request",
        "response",
        "refusal",
        "halt",
        "terminal",
        "extension",
    ],
)
def test_ordinary_reference_shapes_verify_and_inspect(tmp_path, value, surface):
    builder = RecordBuilder(tmp_path / "run")
    entry = builder.start(
        value=value if surface == "input" else None,
        state=value if surface == "state" else None,
        failed=surface == "terminal",
    )
    if surface == "request":
        entry = builder.intent()
        entry["data"]["request_ref"] = builder.object(
            {"input": value, "pre_state": value}
        )
    elif surface == "response":
        builder.intent()
        entry = builder.observation()
        entry["data"]["response_ref"] = builder.object(
            {"outcome": "ok", "result": value, "state_patch": {"value": value}}
        )
    elif surface in {"refusal", "halt", "terminal"}:
        entry = (
            builder.refusal()
            if surface == "refusal"
            else builder.halt()
            if surface == "halt"
            else builder.terminal()
        )
        entry["data"]["detail_ref"] = builder.object({"failing_value": value})
    elif surface == "extension":
        entry["extensions"] = {
            "test.ordinary": {"value": value},
            "org.trugs.secure-runner": {
                "version": 1,
                "metadata": {},
                "content_refs": {
                    "control": builder.object(b"extension control", raw=True)
                },
                "head_evidence": [],
            },
        }
    entry["digest"] = entry_digest(entry)
    builder.write(entry)
    view = read_record(builder.run)
    assert_opaque(view)
    assert view.head == builder.head
    assert inspect_record(builder.run, builder.head)["content_status"] == "available"
    # The genuine enclosing reference still covers ordinary content bytes.
    ref = (
        entry["data"]["position"]["state_ref"]
        if surface == "state"
        else entry["extensions"]["org.trugs.secure-runner"]["content_refs"]["control"]
        if surface == "extension"
        else entry["data"].get("detail_ref")
        or entry["data"].get("request_ref")
        or entry["data"].get("response_ref")
        or entry["data"].get("input_ref")
    )
    path = builder.run / "content/objects" / (ref["object_id"] + ".blob")
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(RecordError, match="covering_digest_mismatch"):
        read_record(builder.run)
    assert (
        inspect_record(builder.run, builder.head)["content_status"]
        == "covering_digest_mismatch"
    )


# AGENT SHALL VALIDATE RECORD run SUBJECT_TO INTERFACE ordinary_reference_shapes.
@pytest.mark.parametrize("value", SHAPES)
@pytest.mark.parametrize(
    "surface", ["caller", "binds", "program", "output", "state_patch"]
)
def test_live_reference_shapes(tmp_path, value, surface):
    from test_actions_v2 import action_fixture, write_action

    from executable_trug import rail
    from executable_trug.actions_record import NAMESPACE
    from executable_trug.identity import bytes_sha256
    from executable_trug.person import retained_person_value

    entry, root, document = action_fixture(tmp_path / "install")
    if surface == "binds":
        raw = json_bytes({"value": value})
        (root / "file.txt").write_bytes(raw)
        next(n for n in document["nodes"] if n["id"] == "file")["properties"][
            "digest"
        ] = bytes_sha256(raw)
    if surface == "state_patch":
        document["nodes"][0]["properties"]["state"] = {"count": value}
        document["nodes"][0]["properties"]["state_rules"]["count"]["schema"] = {
            "type": "object"
        }
    code = """import json, sys
request = json.load(sys.stdin)
response = {"step_protocol_version": 2, "invocation_token": request["invocation_token"], "result": request["input"], "evidence_refs": {}}
"""
    if surface in {"program", "output"}:
        code += "response['result'] = " + repr(value) + "\n"
    if surface == "state_patch":
        code += "response['state_patch'] = {'count': " + repr(value) + "}\n"
    code += """print(json.dumps({"step_protocol_version": 2, "invocation_token": request["invocation_token"], "sequence": 0, "kind": "final", "response": response}))
"""
    endpoint = next(n for n in document["nodes"] if n["id"] == "endpoint")
    endpoint["properties"]["path"] = "endpoint.py"
    (root / "endpoint.py").write_text(code)
    endpoint["properties"]["digest"] = bytes_sha256(code.encode())
    write_action(entry, document)
    run = tmp_path / "run"
    started = rail.start(
        entry,
        root,
        value if surface == "caller" else "ordinary",
        run,
        snapshot_store=tmp_path / "store",
        actions_v2=True,
    )
    completed = rail.continue_run(run, started["head"])
    assert completed["status"] == "terminal"
    view = read_record(run, completed["head"])
    assert_opaque(view)
    intent, observation = view.entries[1:3]
    request = retained_person_value(view.values, intent["data"]["request_ref"])
    member = observation["extensions"][NAMESPACE]
    assert (
        retained_person_value(view.values, intent["extensions"][NAMESPACE]["input_ref"])
        == request["input"]
    )
    response = retained_person_value(view.values, observation["data"]["response_ref"])
    expected_result = value if surface in {"program", "output"} else request["input"]
    assert response["result"] == expected_result
    assert retained_person_value(view.values, member["output_ref"]) == expected_result
    assert retained_person_value(view.values, member["post_state_ref"]) == view.state
    if surface == "caller":
        assert view.input == value and request["input"]["run_input"] == value
    elif surface == "binds":
        assert request["input"]["data"] == value
    elif surface == "state_patch":
        assert request["pre_state"]["count"] == value and view.state == {"count": value}
        assert response["state_patch"] == {"count": value}
    else:
        assert (
            retained_person_value(view.values, observation["data"]["response_ref"])[
                "result"
            ]
            == value
        )
        assert retained_person_value(view.values, member["output_ref"]) == value
    assert inspect_record(run, completed["head"])["content_status"] == "available"
    ref = (
        (started and view.entries[0]["data"]["input_ref"])
        if surface == "caller"
        else intent["extensions"][NAMESPACE]["input_ref"]
        if surface == "binds"
        else member["post_state_ref"]
        if surface == "state_patch"
        else observation["data"]["response_ref"]
        if surface == "program"
        else member["output_ref"]
    )
    blob = run / "content/objects" / (ref["object_id"] + ".blob")
    blob.chmod(0o600)
    blob.write_bytes(blob.read_bytes() + b" ")
    with pytest.raises(RecordError, match="covering_digest_mismatch"):
        read_record(run, completed["head"])
    assert (
        inspect_record(run, completed["head"])["content_status"]
        == "covering_digest_mismatch"
    )


# AGENT SHALL VALIDATE RECORD record SUBJECT_TO INTERFACE node_id_maps.
def test_reference_named_position_maps(tmp_path):
    names = ["object_id", "codec", "byte_length", "media_type"]
    builder = RecordBuilder(tmp_path / "run")
    start = builder.start()
    start["data"]["position"]["cursor"] = names[0]
    start["digest"] = entry_digest(start)
    builder.write(start)
    for index, name in enumerate(names):
        builder.intent()
        builder.observation()
        position = builder.position
        position["returns"][name] = 1
        position.update(
            cursor=names[index + 1] if index < 3 else "end",
            phase="running" if index < 3 else "terminal",
            steps=index + 1,
            pending_observation=None,
        )
        builder.append(
            "transition",
            {
                "from": name,
                "to": position["cursor"],
                "outcome": "ok",
                "selected": False,
                "observation_digest": builder.entries[-1]["digest"],
                "position": position,
            },
        )
    view = read_record(builder.run, builder.head)
    assert_opaque(view)
    assert view.position["returns"] == dict.fromkeys(names, 1)
    assert view.position["invocations"] == dict.fromkeys(names, 1)
    assert inspect_record(builder.run, builder.head)["content_status"] == "available"
    ref = builder.entries[-1]["data"]["position"]["state_ref"]
    blob = builder.run / "content/objects" / (ref["object_id"] + ".blob")
    blob.write_bytes(blob.read_bytes() + b" ")
    with pytest.raises(RecordError, match="covering_digest_mismatch"):
        read_record(builder.run)


# AGENT SHALL VALIDATE RECORD record SUBJECT_TO INTERFACE person_discussion_reference_maps.
@pytest.mark.parametrize("value", SHAPES)
@pytest.mark.parametrize("surface", ["person", "discussion-act", "discussion-summary"])
def test_person_discussion_reference_maps(tmp_path, monkeypatch, value, surface):
    from test_discussion_v2 import test_discussion_retained_person_values_stay_opaque
    from test_person_v2 import person_fixture, submit

    from executable_trug.content import decode_content, read_object
    from executable_trug.person import retain_person_value, retained_person_value
    from executable_trug.record import OperationWriter

    append = OperationWriter.append
    target = None

    def attach(writer, kind, data, extensions=None):
        nonlocal target
        if kind == "observation" and (
            surface == "person" or data["node"] in {"review", "pause"}
        ):
            ref = data["response_ref"]
            key = tuple(
                ref[k] for k in ("object_id", "codec", "byte_length", "media_type")
            )
            response = retained_person_value(
                {key: decode_content(read_object(writer.run, ref), ref["codec"])}, ref
            )
            target = writer.object(b"genuine named evidence")
            response["evidence_refs"] = dict.fromkeys(
                ("object_id", "codec", "byte_length", "media_type"), target
            )
            data["response_ref"] = retain_person_value(writer, response, "response")
        return append(writer, kind, data, extensions)

    monkeypatch.setattr(OperationWriter, "append", attach)
    if surface == "person":
        run, head, _ = person_fixture(tmp_path, token=value)
        assert submit(run, head, value)["status"] == "terminal"
        view = read_record(run)
        intent, observation = view.entries[1:3]
        assert (
            retained_person_value(view.values, intent["data"]["request_ref"])[
                "person_submission"
            ]["value"]
            == value
        )
        assert (
            retained_person_value(view.values, observation["data"]["response_ref"])[
                "result"
            ]
            == value
        )
    else:
        test_discussion_retained_person_values_stay_opaque(
            tmp_path, surface.split("-")[1], value
        )
        run = tmp_path / "run"
    view = read_record(run)
    assert_opaque(view)
    assert inspect_record(run, view.head)["content_status"] == "available"
    blob = run / "content/objects" / (target["object_id"] + ".blob")
    blob.chmod(0o600)
    blob.write_bytes(b"corrupted genuine evidence")
    with pytest.raises(RecordError, match="covering_digest_mismatch"):
        read_record(run)


# AGENT SHALL VALIDATE RECORD chunks SUBJECT_TO INTERFACE scripted_provisional_content.
@pytest.mark.parametrize("value", SHAPES)
def test_scripted_provisional_reference_shapes(tmp_path, value):
    from pathlib import Path
    from types import SimpleNamespace

    from executable_trug.content import publish_step_content
    from executable_trug.process import StepCapture
    from executable_trug.record import OperationWriter
    from executable_trug.step_protocol import StepStream

    source = (Path(__file__).parent / "support/scripted_model.py").read_bytes()
    namespace = {}
    exec(compile(source, "tracked-scripted-model", "exec"), namespace)  # noqa: S102
    response = {
        "step_protocol_version": 2,
        "invocation_token": "$TOKEN",
        "result": 7,
        "evidence_refs": {},
    }
    frames = [
        {
            "step_protocol_version": 2,
            "invocation_token": "$TOKEN",
            "sequence": 0,
            "kind": "content",
            "content": value,
        },
        {
            "step_protocol_version": 2,
            "invocation_token": "$TOKEN",
            "sequence": 1,
            "kind": "final",
            "response": response,
        },
    ]
    rows = [
        {
            "requested_model": "offline-model",
            "request": {},
            "status": "ok",
            "reported_model": "offline-model",
            "token_usage": {},
            "transport": "frames",
            "raw": "\n".join(json_bytes(f).decode() for f in frames) + "\n",
        }
    ]
    action = SimpleNamespace(
        definitions={"stub-source": source, "stub-script": json_bytes({"rows": rows})}
    )
    reply = namespace["ScriptedModel"]()("offline-model", {}, "token", action)
    stream = StepStream("token")
    stream.feed(reply["raw"])
    final = stream.finish()
    builder = RecordBuilder(tmp_path / "run")
    builder.start(failed=True)
    with OperationWriter(builder.run, builder.head) as writer:
        refs = publish_step_content(writer, StepCapture(None, stream, final, None))
        writer.append(
            "terminal",
            {
                "cause_digest": builder.entries[0]["digest"],
                "node": None,
                "status": "failed_start",
                "detail_ref": writer.object(
                    json_bytes(refs), "json-utf8-v1", "application/json"
                ),
            },
        )
        head = writer.head
    view = read_record(builder.run, head)
    assert_opaque(view)
    key = tuple(
        refs["chunks_ref"][k]
        for k in ("object_id", "codec", "byte_length", "media_type")
    )
    assert view.values[key] == [value]
    assert inspect_record(builder.run, head)["content_status"] == "available"
    ref = refs["chunks_ref"]
    blob = builder.run / "content/objects" / (ref["object_id"] + ".blob")
    blob.chmod(0o600)
    blob.write_bytes(blob.read_bytes() + b" ")
    with pytest.raises(RecordError, match="covering_digest_mismatch"):
        read_record(builder.run, head)


# AGENT SHALL VALIDATE RECORD run SUBJECT_TO INTERFACE runner_stream_capture_integrity.
@pytest.mark.parametrize(
    "fault, reason",
    [("alter", "covering_digest_mismatch"), ("remove", "content_lost")],
)
def test_live_tool_stream_capture_reference_is_checked(tmp_path, fault, reason):
    from test_continue_v2 import continue_fixture, retained_value

    from executable_trug import rail
    from executable_trug.actions_record import NAMESPACE

    run, head, _ = continue_fixture(tmp_path, kind="tool")
    completed = rail.continue_run(run, head)
    assert completed["status"] == "terminal"
    view = read_record(run, completed["head"])
    observation = next(e for e in view.entries if e["kind"] == "observation")
    evidence = retained_value(
        view, observation["extensions"][NAMESPACE]["runner_evidence_ref"]
    )
    ref = evidence["transport"]["stream_capture_ref"]
    blob = run / "content/objects" / (ref["object_id"] + ".blob")
    assert blob.is_file()
    assert inspect_record(run, completed["head"])["content_status"] == "available"
    if fault == "alter":
        blob.chmod(0o600)
        blob.write_bytes(blob.read_bytes() + b" ")
    else:
        blob.unlink()
    if fault == "alter":
        with pytest.raises(RecordError) as caught:
            read_record(run, completed["head"])
        assert caught.value.reason == reason
    else:
        assert read_record(run, completed["head"]).content_status == reason
    assert rail.continue_run(run, completed["head"])["status"] == "terminal"
    inspection = inspect_record(run, completed["head"])
    assert inspection["content_status"] == reason
    assert inspection["chain_integrity"] is True
    assert inspection["head"] == completed["head"]


# AGENT SHALL VALIDATE RECORD run SUBJECT_TO INTERFACE authored_evidence_maps.
def test_live_authored_evidence_reference_named_nodes(tmp_path):
    from test_actions_v2 import action_fixture, write_action

    from executable_trug import rail
    from executable_trug.actions_record import NAMESPACE
    from executable_trug.identity import bytes_sha256
    from executable_trug.json_codec import clone
    from executable_trug.person import retained_person_value

    entry, root, document = action_fixture(tmp_path / "install")
    names = ["object_id", "codec", "byte_length", "media_type"]
    template = clone(next(n for n in document["nodes"] if n["id"] == "act"))
    gate = clone(next(n for n in document["nodes"] if n["id"] == "gate"))
    document["nodes"] = [n for n in document["nodes"] if n["id"] not in {"act", "gate"}]
    document["edges"] = [
        e for e in document["edges"] if e["from_id"] != "act" and e["to_id"] != "act"
    ]
    document["nodes"][0]["properties"].update(entry=names[0], max_steps=20)
    for index, name in enumerate(names):
        action = clone(template)
        action["id"] = name
        action["properties"].update(gate_id=name + "-gate", bound=1)
        action["properties"]["command_surface"]["bindings"] = []
        check = clone(gate)
        check["id"] = name + "-gate"
        check["properties"]["route_gate"]["cases"] = [
            {
                "id": name + "-again",
                "outcome": "again",
                "edge": name + "-return",
                "predicate": {
                    "equals": {
                        "field": {
                            "source": "runner_evidence",
                            "path": ["return_counts", name],
                        },
                        "constant": {"value": 0},
                    }
                },
            },
            {
                "id": name + "-done",
                "outcome": "done",
                "edge": name + "-next",
                "predicate": {"otherwise": True},
            },
        ]
        document["nodes"].extend([action, check])
        document["edges"].extend(
            [
                {"from_id": name, "to_id": "endpoint", "relation": "TO"},
                {
                    "id": name + "-return",
                    "from_id": name,
                    "to_id": name,
                    "relation": "RETURNS_TO",
                    "properties": {"on": "again"},
                },
                {
                    "id": name + "-next",
                    "from_id": name,
                    "to_id": names[index + 1] if index < 3 else "done",
                    "relation": "ROUTES",
                    "properties": {"on": "done"},
                },
            ]
        )
    document["nodes"][0]["contains"] = [n["id"] for n in document["nodes"][1:]]
    code = """import json, sys
request = json.load(sys.stdin)
response = {"step_protocol_version": 2, "invocation_token": request["invocation_token"], "result": 7, "evidence_refs": {}}
print(json.dumps({"step_protocol_version": 2, "invocation_token": request["invocation_token"], "sequence": 0, "kind": "final", "response": response}))
"""
    endpoint = next(n for n in document["nodes"] if n["id"] == "endpoint")
    endpoint["properties"] = {
        "path": "endpoint.py",
        "digest": bytes_sha256(code.encode()),
    }
    (root / "endpoint.py").write_text(code)
    write_action(entry, document)
    run = tmp_path / "run"
    result = rail.start(
        entry, root, None, run, snapshot_store=tmp_path / "store", actions_v2=True
    )
    for _ in range(8):
        result = rail.continue_run(run, result["head"])
    view = read_record(run, result["head"])
    assert_opaque(view)
    assert result["status"] == "terminal" and view.position["returns"] == dict.fromkeys(
        names, 1
    )
    assert view.position["invocations"] == dict.fromkeys(names, 2)
    ref = view.entries[-2]["extensions"][NAMESPACE]["runner_evidence_ref"]
    assert retained_person_value(view.values, ref)["return_counts"] == dict.fromkeys(
        names, 1
    )
    assert inspect_record(run, view.head)["content_status"] == "available"
    blob = run / "content/objects" / (ref["object_id"] + ".blob")
    blob.chmod(0o600)
    blob.write_bytes(blob.read_bytes() + b" ")
    with pytest.raises(RecordError, match="covering_digest_mismatch"):
        read_record(run, result["head"])


# AGENT developer SHALL IMPLEMENT FUNCTION restore_shape_scanner.
def restore_shape_scanner(path):
    """Mutation only: replace the complete position mechanism with the old walk."""
    source = path.read_text()
    start = source.index("def reference_positions(")
    end = source.index(
        "\n\n# AGENT developer SHALL IMPLEMENT FUNCTION verified_content_references.",
        start,
    )
    disabled = """def reference_positions(value, layout="entries", *, media_type=None, codec=None):
    from .record_schema import REF, validate_reference

    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            if REF <= item.keys():
                validate_reference(item)
                yield item, "content"
            else:
                pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
"""
    path.write_text(source[:start] + disabled + source[end:])
