# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""PR17 comparison behavior, using engine originals and retained references."""

import base64
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from record_compare import (
    V1_STEP_V2_CLASSES,
    ComparisonOriginal,
    compare_v2,
    read_v2_class_table,
    stage2_document,
    v2_compare_originals,
)
from test_parity_baseline import ROOT, exercise_v2

from executable_trug.json_codec import clone
from executable_trug.record import read_record
from executable_trug.record_schema import RecordError, entry_digest


@pytest.fixture(scope="module")
# AGENT developer SHALL IMPLEMENT FUNCTION ordinary.
def ordinary(tmp_path_factory):
    case = tmp_path_factory.mktemp("comparison-v2")
    produced = exercise_v2("letter", "correct-R", case)
    originals = [
        ComparisonOriginal(case, run, head) for run, head in produced["originals"]
    ]
    return (
        case,
        produced,
        originals,
        stage2_document("letter-correct-R", case, produced),
    )


# AGENT SHALL VALIDATE RECORD stage2_mapping_inventory.
def test_v1_step_v2_domain_class_mapping_covers_every_retained_case(tmp_path):
    cases = {
        family + "-" + name
        for family, row in V1_STEP_V2_CLASSES.items()
        for name in row["names"]
    }
    ledger = json.loads((ROOT / "tests/baseline/v2-review.json").read_text())
    assert set(ledger["cases"]) == cases
    table = read_v2_class_table()
    assert [
        {k: row[k] for k in ("source", "line", "sha256")} for row in table["assertions"]
    ] == ledger["assertions"]
    assert table["families"] == json.loads(json.dumps(V1_STEP_V2_CLASSES))
    assert all(
        row["result"] and row["input"] and row["person"]
        for row in V1_STEP_V2_CLASSES.values()
    )
    # Import the table alone from a directory containing no candidate baselines.
    shutil.copyfile(
        Path(__file__).with_name("record_compare.py"), tmp_path / "record_compare.py"
    )
    (tmp_path / "baseline").mkdir()
    shutil.copyfile(
        ROOT / "tests/baseline/v2-classes.json", tmp_path / "baseline/v2-classes.json"
    )
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            'import json; from record_compare import read_v2_class_table; rows=read_v2_class_table()["families"]; print(json.dumps(sorted(f+"-"+n for f,r in rows.items() for n in r["names"])))',
        ],
        cwd=tmp_path,
        env={
            "PYTHONPATH": os.pathsep.join((str(tmp_path), str(ROOT / "src"))),
            "PATH": "",
            "PYTHONDONTWRITEBYTECODE": "1",
        },
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )
    assert result.returncode == 0, result.stderr
    assert set(json.loads(result.stdout)) == cases


# AGENT SHALL VALIDATE RECORD original_verification_precedes_mapping.
def test_v2_comparator_verifies_originals_before_mapping(ordinary, monkeypatch):
    case, produced, originals, expected = ordinary
    import record_compare

    from executable_trug import actions_record

    events = []
    read, snapshot, payloads = (
        record_compare.read_record,
        record_compare.readmit_binding,
        actions_record.validate_payloads,
    )

    def read_checked(*args, **kwargs):
        result = read(*args, **kwargs)
        events.append("canonical-chain-core-content-head")
        return result

    def snapshot_checked(*args, **kwargs):
        result = snapshot(*args, **kwargs)
        events.append("snapshot-descriptors")
        return result

    def payloads_checked(*args, **kwargs):
        result = payloads(*args, **kwargs)
        events.append("known-v2-schema-links-operands")
        return result

    monkeypatch.setattr(record_compare, "read_record", read_checked)
    monkeypatch.setattr(record_compare, "readmit_binding", snapshot_checked)
    monkeypatch.setattr(actions_record, "validate_payloads", payloads_checked)
    result = v2_compare_originals("letter-correct-R", originals, originals)
    assert result["verification"] == []
    assert (
        events
        == [
            "canonical-chain-core-content-head",
            "snapshot-descriptors",
            "known-v2-schema-links-operands",
        ]
        * 2
    )
    assert result["comparison"]["differences"] == []
    assert result["comparison"]["left"]["runs"] == expected["runs"]
    # A genuine earlier head of this same run is an ordinary stale caller input.
    earlier = produced["returned_heads"][0]
    assert earlier != originals[0].head
    stale = ComparisonOriginal(case, originals[0].run, earlier)
    for left, right in (([stale], originals), (originals, [stale])):
        result = v2_compare_originals("letter-correct-R", left, right)
        assert result["verification"][0]["reason"] == "comparison_head_differs"
        assert result["comparison"] is None


# AGENT SHALL VALIDATE RECORD material_comparison_differences.
def test_v2_comparator_rejects_unknown_class_and_material_difference(
    ordinary, tmp_path
):
    _, _, _, document = ordinary
    with pytest.raises(RecordError, match="comparison_unknown_class"):
        compare_v2("unreviewed-case", document, document)
    # Comparison candidates are ordinary input values, separate from runnable
    # originals. Change actual retained positions, and inspect the reported paths.
    from executable_trug.actions_record import NAMESPACE
    from executable_trug.content import json_bytes

    entries = document["runs"]["run"]["entries"]
    intent = next(e for e in entries if e["kind"] == "step_intent")
    observation = next(e for e in entries if e["kind"] == "observation")
    transition = next(e for e in entries if e["kind"] == "transition")
    targets = {
        "transient_state": (
            observation["data"]["position"]["state_ref"],
            ("index",),
            99,
        ),
        "model_view": (
            intent["data"]["request_ref"],
            ("surface", "model"),
            "different-model",
        ),
        "diagnostic": (
            observation["data"]["diagnostics_ref"],
            ("stderr_base64",),
            "/wANCg==",
        ),
        "result": (
            observation["extensions"][NAMESPACE]["output_ref"],
            ("evidence", "character"),
            "Z",
        ),
        "check_operand": (
            transition["extensions"][NAMESPACE]["output_ref"],
            ("status",),
            "input_exhausted",
        ),
    }
    projected_fields = {
        "transient_state": "state",
        "model_view": "model_view",
        "diagnostic": "stderr_base64",
        "result": "evidence",
        "check_operand": "check_operand",
    }
    for kind, (ref, path, new_value) in targets.items():
        candidate = clone(document)
        oid = ref["object_id"]
        decoded = json.loads(
            base64.b64decode(candidate["objects"][oid]["bytes_base64"])
        )
        parent = decoded
        for key in path[:-1]:
            parent = parent[key]
        parent[path[-1]] = new_value
        candidate["objects"][oid]["bytes_base64"] = base64.b64encode(
            json_bytes(decoded)
        ).decode()
        differences = compare_v2("letter-correct-R", document, candidate)
        assert differences and differences[0]["path"] == [
            "objects",
            oid,
            "bytes_base64",
        ]
        projected = compare_v2(
            "letter-correct-R", document, candidate, cross_protocol=True
        )
        assert any(projected_fields[kind] in d["path"] for d in projected), (
            kind,
            projected,
        )
    candidate = clone(document)
    index = entries.index(transition)
    candidate["runs"]["run"]["entries"][index]["data"]["outcome"] = "input_exhausted"
    assert any(
        d["path"][-1] == "outcome"
        for d in compare_v2("letter-correct-R", document, candidate)
    )
    assert any(
        d["path"][-1] == "outcome"
        for d in compare_v2(
            "letter-correct-R", document, candidate, cross_protocol=True
        )
    )
    stopped = json.loads(
        (ROOT / "tests/baseline/v2/letter-bad-outcome.json").read_text()
    )
    candidate = clone(stopped)
    candidate["runs"]["run"]["entries"][-1]["data"]["reason_code"] = (
        "state_result_invalid"
    )
    assert any(
        d["path"][-1] == "class"
        for d in compare_v2(
            "letter-bad-outcome", stopped, candidate, cross_protocol=True
        )
    )
    candidate["runs"]["run"]["entries"][-1]["data"]["reason_code"] = "unmapped-stop"
    with pytest.raises(RecordError, match="comparison_unknown_stop_class"):
        compare_v2("letter-bad-outcome", stopped, candidate, cross_protocol=True)
    person = json.loads(
        (ROOT / "tests/baseline/v2/letter-unconfigured.json").read_text()
    )
    candidate = clone(person)
    person_entry = next(
        e
        for e in person["runs"]["run"]["entries"]
        if e["kind"] == "observation" and e["data"]["node"] == "decide_recovery"
    )
    oid = person_entry["extensions"][NAMESPACE]["output_ref"]["object_id"]
    candidate["objects"][oid]["bytes_base64"] = base64.b64encode(
        json_bytes(json.dumps("retry"))
    ).decode()
    assert compare_v2("letter-unconfigured", person, candidate)
    assert any(
        "person_value" in d["path"]
        for d in compare_v2(
            "letter-unconfigured", person, candidate, cross_protocol=True
        )
    )

    # Ordinary engine-produced refusals exercise the same cross-protocol path as
    # retained parity. Equal tasks isolate stderr; different tasks expose both
    # the initial task and the selected input of an unobserved attempt.
    from letter_v2 import advance, start

    refused = []
    for label, task, stderr in (
        ("a", "R", "first error"),
        ("b", "R", "second error"),
        ("c", "X", "first error"),
    ):
        case = tmp_path / label
        case.mkdir()

        def emit_invalid(_document, installed, stderr=stderr):
            (installed / "capabilities/read_character.py").write_text(
                "import sys\nsys.stderr.write("
                + repr(stderr)
                + ")\nprint('not JSON')\n"
            )

        run, output, adapter, _ = start(case, task, edit=emit_invalid)
        with pytest.raises(RecordError, match="step_response_invalid"):
            advance(run, output, adapter)
        view = read_record(run)
        refused.append([ComparisonOriginal(case, run, view.head)])
    for right, fields in (
        (refused[1], {"stderr_base64"}),
        (refused[2], {"task", "input"}),
    ):
        result = v2_compare_originals(
            "letter-bad-outcome", refused[0], right, cross_protocol=True
        )
        assert result["verification"] == []
        differences = result["comparison"]["differences"]
        assert all(any(field in d["path"] for d in differences) for field in fields)
        left = result["comparison"]["domain_left"]["run"]
        assert left["task"] == "R" and left["intents"][0]["input"] == {
            "word": "R",
            "index": 0,
        }
        assert left["observations"] == []
        assert left["stops"][0]["detail"]["response_ref"] == {
            "raw_base64": base64.b64encode(b"not JSON\n").decode()
        }


# AGENT SHALL VALIDATE RECORD cross_protocol_extension_evidence.
def test_v2_cross_protocol_comparison_retains_extension_evidence(
    ordinary, tmp_path, monkeypatch
):
    from record_compare import comparison_domain

    from executable_trug.actions_record import NAMESPACE
    from executable_trug.record import OperationWriter

    _, _, plain, document = ordinary
    append = OperationWriter.append
    kinds = {"start", "step_intent", "observation", "transition"}
    evidence = {"value": "first", "literal": "<TOKEN:run:1>"}

    def append_evidence(writer, kind, data, extensions=None):
        extensions = clone(extensions or {})
        if kind in kinds:
            extensions["org.example.domain"] = clone(evidence)
        return append(writer, kind, data, extensions)

    originals, documents = [], []
    with monkeypatch.context() as patch:
        patch.setattr(OperationWriter, "append", append_evidence)
        for label in ("first", "second"):
            evidence["value"] = label
            case = tmp_path / label
            case.mkdir()
            produced = exercise_v2("letter", "correct-R", case)
            originals.append(
                [
                    ComparisonOriginal(case, run, head)
                    for run, head in produced["originals"]
                ]
            )
            documents.append(stage2_document("letter-correct-R", case, produced))
    # Added ordinary evidence is material even across the protocol change.
    for left in (plain,):
        result = v2_compare_originals(
            "letter-correct-R", left, originals[0], cross_protocol=True
        )
        assert result["verification"] == []
        assert result["comparison"]["differences"]
    # Values align by kind, producing node and occurrence, independent of
    # transport sequences; every namespace member remains literal.
    result = v2_compare_originals("letter-correct-R", *originals, cross_protocol=True)
    assert result["verification"] == []
    differences = result["comparison"]["differences"]
    assert {d["path"][2] for d in differences} == kinds
    assert all(d["path"][-2:] == ["org.example.domain", "value"] for d in differences)
    assert all(d["left"] == "first" and d["right"] == "second" for d in differences)
    extensions = result["comparison"]["domain_left"]["run"]["extensions"]
    assert all(
        row["org.example.domain"] == {"value": "first", "literal": "<TOKEN:run:1>"}
        for nodes in extensions.values()
        for occurrences in nodes.values()
        for row in occurrences.values()
    )
    assert (
        compare_v2("letter-correct-R", *documents, cross_protocol=True) == differences
    )
    assert (
        compare_v2("letter-correct-R", documents[0], documents[0], cross_protocol=True)
        == []
    )
    # The comparison-document path also retains additional members of a
    # known namespace; only its explicitly reviewed fields are mapped.
    candidate = clone(document)
    observation = next(
        e for e in candidate["runs"]["run"]["entries"] if e["kind"] == "observation"
    )
    observation["extensions"][NAMESPACE]["application_evidence"] = evidence
    assert compare_v2("letter-correct-R", document, candidate, cross_protocol=True)
    residual = comparison_domain("letter-correct-R", candidate)["run"]["extensions"]
    assert residual["observation"][observation["data"]["node"]]["0"] == {
        NAMESPACE: {"application_evidence": evidence}
    }


# AGENT SHALL VALIDATE RECORD comparison_payloads_and_links.
def test_v2_comparator_preserves_reference_links_and_raw_payloads(ordinary, tmp_path):
    from letter_v2 import advance, start
    from record_compare import verify_original

    user = "2026-10-08T00:00:00Z 650066ee-f419-4881-a168-224da53c0f04 <CASE> <TOKEN:run:1> /a/runtime/locator"
    case = tmp_path / "payload"
    case.mkdir()
    task_bytes = b"\xff\x00\r\n" + user.encode() + str(case).encode()

    def emit_raw_task(_document, root):
        target = root / "capabilities/read_character.py"
        helper = root / "capabilities/protocol.py"
        helper.write_text(
            "from executable_trug.json_codec import dumps as stack_dumps\n"
            + helper.read_text().replace("json.dumps(", "stack_dumps(")
        )
        source = target.read_text()
        assert "emit(wire, reply)" in source
        source = source.replace(
            "emit(wire, reply)",
            "payload = 'λ😀'\nfor _ in range(1200): payload = [payload]\nreply['payload'] = payload\nemit(wire, reply)",
        )
        target.write_text(
            "import sys\nsys.stderr.buffer.write(" + repr(task_bytes) + ")\n" + source
        )

    run, output, adapter, _ = start(case, user, edit=emit_raw_task)
    output = advance(run, output, adapter)
    original = ComparisonOriginal(case, run, output["head"])
    view = verify_original(original)
    doc = stage2_document(
        "letter-correct-R",
        case,
        {"originals": [(run, output["head"])], "operations": []},
    )
    entries = doc["runs"]["run"]["entries"]
    ref = entries[0]["data"]["input_ref"]
    raw = base64.b64decode(doc["objects"][ref["object_id"]]["bytes_base64"])
    assert raw == json.dumps(user, separators=(",", ":"), ensure_ascii=False).encode()
    for i, entry in enumerate(entries):
        assert entry["digest"] == entry_digest(entry)
        assert entry["previous"] == (entries[i - 1]["digest"] if i else None)
    assert doc["runs"]["run"]["head"]["entry_digest"] == entries[-1]["digest"]
    assert entries[2]["data"]["intent_digest"] == entries[1]["digest"]
    # All opaque raw content in the verified closure reaches comparison unchanged.
    originals = {raw for key, raw in view.sources.items() if key[1] == "raw-bytes-v1"}
    raw_objects = {base64.b64decode(o["bytes_base64"]) for o in doc["objects"].values()}
    assert b"" in originals and b"" in raw_objects
    diagnostic_ref = entries[2]["data"]["diagnostics_ref"]
    diagnostics = json.loads(
        base64.b64decode(doc["objects"][diagnostic_ref["object_id"]]["bytes_base64"])
    )
    assert base64.b64decode(diagnostics["stderr_base64"]) == task_bytes
    from executable_trug.json_codec import loads

    output_ref = entries[2]["extensions"]["org.trugs.actions-gates-v2"]["output_ref"]
    payload = loads(
        base64.b64decode(
            doc["objects"][output_ref["object_id"]]["bytes_base64"]
        ).decode()
    )["payload"]
    for _ in range(1200):
        payload = payload[0]
    assert payload == "λ😀"
    assert read_record(run).input == user
    projected = v2_compare_originals(
        "letter-correct-R", [original], [original], cross_protocol=True
    )
    assert projected["verification"] == []
    assert projected["comparison"]["differences"] == []
    domain = projected["comparison"]["domain_left"]["run"]
    assert domain["task"] == user
    assert domain["intents"][0]["input"]["word"] == user
    assert base64.b64decode(domain["observations"][0]["stderr_base64"]) == task_bytes


# AGENT SHALL VALIDATE RECORD offline_checkout_comparison.
def test_parity_does_not_use_git_history_or_live_models(tmp_path):
    # A standalone source copy without git or provider configuration.
    import tempfile

    # Normal pytest roots are outside git. A caller with repository-local TMPDIR
    # can provide a separate writable root for this one standalone-copy check.
    outside = os.environ.get("PR17_STANDALONE_ROOT")
    external = (
        tempfile.TemporaryDirectory(prefix="pr17-standalone-", dir=outside)
        if outside
        else None
    )
    target = Path(external.name) if external else tmp_path / "standalone"
    target.mkdir(exist_ok=True)
    for name in ("src", "tests", "examples"):
        shutil.copytree(
            ROOT / name,
            target / name,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
    script = """
import json, shutil
from pathlib import Path
from record_compare import compare_v2, read_v2_class_table
assert shutil.which("git") is None
root = Path.cwd()
assert not (root / ".git").exists()
# Repository-local TMPDIR may have a worktree ancestor; this copied project
# carries no git metadata and runs with no git executable or provider setup.
table = read_v2_class_table()
for family, row in table["families"].items():
    for name in row["names"]:
        case = family + "-" + name
        document = json.loads((root / "tests/baseline/v2" / (case + ".json")).read_text())
        assert compare_v2(case, document, document) == []
"""
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=target,
        env={
            "PATH": "",
            "PYTHONPATH": os.pathsep.join((str(target / "src"), str(target / "tests"))),
            "TMPDIR": str(tmp_path),
            "PYTHONDONTWRITEBYTECODE": "1",
        },
        text=True,
        capture_output=True,
        timeout=60,
        check=False,
    )
    if external:
        external.cleanup()
    assert result.returncode == 0, result.stdout + result.stderr
