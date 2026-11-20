# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""PR5 closed transport and complete state-candidate boundary (Actions §9/J §2)."""

import pytest
from test_state_rules import compiled, rule

from executable_trug.content import content_reference, json_bytes
from executable_trug.json_codec import clone, loads
from executable_trug.record_schema import RecordError
from executable_trug.state import StateError
from executable_trug.step_protocol import (
    candidate_state,
    decode_response,
    validate_request,
    validate_response,
)

TOKEN = "invocation-under-test"


def request():
    return {
        "step_protocol_version": 2,
        "action_id": "action",
        "action_kind": "program",
        "input": {"selected": "任务"},
        "pre_state": {"x": 1},
        "surface": {"files": ["declared"]},
        "environment": "host",
        "response_contract": None,
        "evidence_workspace_ref": {
            "evidence_dir": "/run/evidence",
            "tickets_dir": "/run/evidence/tickets",
        },
        "invocation_token": TOKEN,
    }


def response(**fields):
    return {
        "step_protocol_version": 2,
        "invocation_token": TOKEN,
        "result": {"answer": "任务"},
        "evidence_refs": {},
    } | fields


# AGENT developer SHALL IMPLEMENT FUNCTION test_closed_request_response_version_and_token.
def test_closed_request_response_version_and_token():
    for factory, validator in (
        (request, validate_request),
        (response, validate_response),
    ):
        good = factory()
        assert validator(good, TOKEN) == good
        for field in good:
            bad = clone(good)
            del bad[field]
            with pytest.raises(RecordError):
                validator(bad, TOKEN)
        for field in (
            "outcome",
            "route",
            "allowed_outcomes",
            "state",
            "word",
            "programme_state",
            "unexpected",
        ):
            with pytest.raises(RecordError) as caught:
                validator(good | {field: "unbound-secret"}, TOKEN)
            assert caught.value.reason == "step_response_invalid"
            assert caught.value.evidence["spec"]
        for version in (1, 3, "2", True, 2.0, None):
            with pytest.raises(RecordError) as caught:
                validator(good | {"step_protocol_version": version}, TOKEN)
            assert caught.value.reason == "unsupported_step_protocol"
        for token in ("other", "", None, False, []):
            with pytest.raises(RecordError):
                validator(good | {"invocation_token": token}, TOKEN)
    assert (
        validate_request(request() | {"input": {}, "pre_state": {}}, TOKEN)["input"]
        == {}
    )
    for field in ("input", "pre_state", "surface"):
        with pytest.raises(RecordError):
            validate_request(request() | {field: None}, TOKEN)
    for field, value in (
        ("action_id", ""),
        ("action_kind", []),
        ("action_kind", "agent_program"),
        ("environment", None),
        ("response_contract", []),
        ("evidence_workspace_ref", {}),
    ):
        with pytest.raises(RecordError):
            validate_request(request() | {field: value}, TOKEN)
    ref = content_reference(b"evidence")
    assert validate_response(response(evidence_refs={"ticket": ref}), TOKEN)[
        "evidence_refs"
    ] == {"ticket": ref}
    for bad in (
        {"ticket": None},
        {"ticket": ref | {"extra": True}},
        {"ticket": ref | {"byte_length": -1}},
        [],
        {"": ref},
    ):
        with pytest.raises(RecordError):
            validate_response(response(evidence_refs=bad), TOKEN)
    for result in (float("nan"), float("inf"), {1: "bad"}, (1,)):
        with pytest.raises(RecordError):
            validate_response(response(result=result), TOKEN)


# AGENT developer SHALL IMPLEMENT FUNCTION test_invalid_patch_never_accepts_partial_state.
def test_invalid_patch_never_accepts_partial_state(tmp_path):
    initial = {"x": 1, "log": [2]}
    program = compiled(
        initial,
        {
            "x": rule({"type": "integer"}),
            "log": rule(
                {"type": "array", "items": {"type": "integer"}, "maxItems": 2}, "append"
            ),
        },
    )
    node = program.nodes[program.entry]

    def candidate(final):
        return candidate_state(program, node, initial, final, tmp_path, token=TOKEN)

    assert candidate(response()) == initial
    assert candidate(response(state_patch={})) == initial
    assert candidate(response(state_patch={"x": 7, "log": [3]})) == {
        "x": 7,
        "log": [2, 3],
    }
    for patch in (False, 0, None, [], ""):
        with pytest.raises(RecordError):
            candidate(response(state_patch=patch))
        assert initial == {"x": 1, "log": [2]}
    for patch in (
        {"x": 7, "log": [False]},
        {"x": 7, "log": [3, 4]},
        {"x": 7, "unknown": 2},
        {"log": [3], "x": False},
    ):
        with pytest.raises(StateError) as caught:
            candidate(response(state_patch=patch))
        assert caught.value.reason == "state_result_invalid"
        assert caught.value.detail["schema_location"]
        assert initial == {"x": 1, "log": [2]}
    nullable = compiled({"x": "old"}, {"x": rule({"type": ["string", "null"]})})
    assert candidate_state(
        nullable,
        nullable.nodes[nullable.entry],
        {"x": "old"},
        response(state_patch={"x": None}),
        tmp_path,
        token=TOKEN,
    ) == {"x": None}


# AGENT developer SHALL IMPLEMENT FUNCTION test_v2_transport_preserves_deep_json_unicode_and_raw_bytes.
def test_v2_transport_preserves_deep_json_unicode_and_raw_bytes():
    from test_step_streams import frame, wire

    from executable_trug.step_protocol import StepStream

    deep = loads('{"任务":' * 1600 + '"é\\u0000🦊"' + "}" * 1600)
    selected = request() | {"input": {"deep": deep}, "pre_state": {"deep": deep}}
    assert json_bytes(validate_request(selected, TOKEN)) == json_bytes(selected)
    final = response(result=deep, state_patch={"deep": deep})
    assert json_bytes(validate_response(final, TOKEN)) == json_bytes(final)
    assert json_bytes(decode_response(json_bytes(final), TOKEN)) == json_bytes(final)
    stream = StepStream(TOKEN)
    import base64

    raw = b"\xff\x00\r\n\x80"
    data = wire(
        frame("content", 0, content=deep),
        frame("diagnostic", 1, diagnostic_base64=base64.b64encode(raw).decode()),
        frame("final", 2, response=final),
    )
    for index in range(0, len(data), 7):
        stream.feed(data[index : index + 7])
    assert json_bytes(stream.finish()) == json_bytes(final)
    assert json_bytes(stream.chunks) == json_bytes([deep])
    assert bytes(stream.diagnostics) == raw


# AGENT developer SHALL IMPLEMENT FUNCTION run_pr5_mutations.
def run_pr5_mutations():
    """python tests/test_step_protocol_v2.py --mutations; controls and runtime failures.

    Every copy lives under TMPDIR. Remove each copy after retaining its logs;
    do not leave recursive source copies for the repository compliance scanner.
    """
    import json
    import os
    import shutil
    import subprocess
    import sys
    import tempfile
    from pathlib import Path

    repo = Path(__file__).resolve().parents[1]
    scratch = Path(tempfile.mkdtemp(prefix="pr5-mutations-"))
    protocol = "test_closed_request_response_version_and_token"
    streams = "test_stream_order_identity_single_final_and_eof"
    provisional = "test_chunks_are_provisional_and_diagnostics_retained"
    patch = "test_invalid_patch_never_accepts_partial_state"
    deep = "test_v2_transport_preserves_deep_json_unicode_and_raw_bytes"
    mutations = [
        (
            "version-ignored",
            protocol,
            "step_protocol.py",
            '        raise invalid("unsupported step protocol", "unsupported_step_protocol")',
            "        pass",
        ),
        (
            "token-ignored",
            protocol,
            "step_protocol.py",
            '        raise invalid("invocation token mismatch")',
            "        pass",
        ),
        (
            "unknown-controls-whole-state",
            protocol,
            "step_protocol.py",
            "        or set(value) - required - optional",
            "        or False",
        ),
        (
            "sequence-ignored",
            streams,
            "step_protocol.py",
            '            raise invalid("nonmonotone frame sequence")',
            "            pass",
        ),
        (
            "frame-token-ignored",
            streams,
            "step_protocol.py",
            "        identity(frame, self.token)",
            "        pass",
        ),
        (
            "trailing-final-accepted",
            streams,
            "step_protocol.py",
            '            raise invalid("frame after final")',
            "            pass",
        ),
        (
            "eof-accepted-without-final",
            streams,
            "step_protocol.py",
            '            raise invalid("EOF without final", "step_response_incomplete")',
            "            return {}",
        ),
        (
            "chunk-accepted",
            provisional,
            "step_protocol.py",
            '            self.chunks.append(clone(frame["content"]))',
            '            self.chunks.append(clone(frame["content"]))\n            self._final = frame["content"]',
        ),
        (
            "diagnostics-discarded-on-refusal",
            provisional,
            "content.py",
            "bytes(capture.stream.diagnostics)",
            'b""',
        ),
        (
            "patch-first-key-only",
            patch,
            "step_protocol.py",
            '    patch = final.get("state_patch", {})',
            '    patch = dict(list(final.get("state_patch", {}).items())[:1])',
        ),
        (
            "false-zero-null-patch-coerced",
            patch,
            "step_protocol.py",
            '        raise invalid("state_patch must be an object")',
            '        value = value | {"state_patch": {}}',
        ),
        (
            "recursive-metadata-domain-encoding",
            deep,
            "step_protocol.py",
            "from .content import json_bytes",
            "from .record_schema import canonical_bytes as json_bytes",
        ),
        (
            "diagnostic-bytes-normalized",
            deep,
            "step_protocol.py",
            "            self.diagnostic_bytes_seen += len(raw)",
            '            raw = raw.decode("utf-8", errors="replace").encode("utf-8")\n            self.diagnostic_bytes_seen += len(raw)',
        ),
        (
            "incremental-drain-disabled",
            "test_incremental_consumer_receives_chunks_before_process_eof",
            "process.py",
            "while chunk := pipe.read1(65536):",
            "while chunk := pipe.read(65536):",
        ),
        (
            "timeout-final-accepted",
            "test_stream_diagnostic_cap_and_timeout_retains_refusal",
            "process.py",
            '            raise RecordError("missing_capture", spec="SPEC-261003-run-record §6")',
            "            pass",
        ),
    ]
    results = []
    try:
        for name, test, file, before, after in mutations:
            copy = scratch / name
            shutil.copytree(
                repo / "src", copy / "src", ignore=shutil.ignore_patterns("__pycache__")
            )
            graph = "examples/letter-classification/letter-classification.trug.json"
            (copy / graph).parent.mkdir(parents=True)
            shutil.copyfile(repo / graph, copy / graph)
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
                "tests/test_step_protocol_v2.py",
                "tests/test_step_streams.py",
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
                raise RuntimeError(f"positive control failed: {name}; {scratch}")
            path = copy / "src/executable_trug" / file
            source = path.read_text()
            if source.count(before) != 1:
                raise RuntimeError(f"mutation target not unique: {name}; {scratch}")
            path.write_text(source.replace(before, after))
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
            # Published test snapshots are immutable; restore directory write
            # permission only inside this disposable copy before removing it.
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
        raise SystemExit("usage: python tests/test_step_protocol_v2.py --mutations")
    raise SystemExit(run_pr5_mutations())
