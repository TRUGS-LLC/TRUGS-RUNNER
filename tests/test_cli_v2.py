# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""PR13 external heads, documented parser and execution boundary."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from executable_trug import authoring
from executable_trug.cli import main
from executable_trug.record import read_record

REPO = Path(__file__).resolve().parents[1]


# AGENT developer SHALL IMPLEMENT FUNCTION command.
def command(*args):
    env = dict(os.environ, PYTHONPATH=str(REPO / "src"), PYTHONDONTWRITEBYTECODE="1")
    return subprocess.run(
        [sys.executable, "-m", "executable_trug", *map(str, args)],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )


# AGENT SHALL VALIDATE RECORD test_cli_continue_requires_exact_external_head.
def test_cli_continue_requires_exact_external_head(tmp_path, capsys):
    draft = tmp_path / "draft"
    graph = authoring.create(draft)["graph"]
    run = tmp_path / "run"
    head_file = tmp_path / "head.json"
    assert (
        main(
            [
                "start",
                graph,
                "--run-dir",
                str(run),
                "--input-file",
                str(draft / "input.json"),
                "--snapshot-store",
                str(tmp_path / "store"),
            ]
        )
        == 0
    )
    started = json.loads(capsys.readouterr().out)
    head_file.write_text(json.dumps(started["head"]))
    args = [
        "continue",
        "--run-dir",
        str(run),
        "--expected-head",
        str(head_file),
    ]
    assert main(args) == 0
    advanced = json.loads(capsys.readouterr().out)
    before = read_record(run)
    assert main(args) == 2
    refused = json.loads(capsys.readouterr().out)
    assert refused["error"] == "stale_head"
    assert read_record(run).entries == before.entries
    assert advanced["head"] == before.head
    # Every tuple field matters, even on no-input pauses and terminal inspection.
    for field in before.head:
        bad = dict(before.head)
        bad[field] = "wrong" if isinstance(bad[field], str) else bad[field] + 1
        head_file.write_text(json.dumps(bad))
        assert main(args) == 2
        assert json.loads(capsys.readouterr().out)["error"] in {
            "stale_head",
            "invalid_expected_head",
        }
        assert read_record(run).entries == before.entries
    head_file.write_text(json.dumps(before.head))
    assert main(args) == 0
    pause = json.loads(capsys.readouterr().out)
    assert pause["pending_person"]
    assert pause["head"] == before.head
    for flag, value in (
        ("--outcome", "accept"),
        ("--transition", "to-passed"),
        ("--route", "accept"),
        ("--edge", "to-passed"),
    ):
        with pytest.raises(SystemExit) as failure:
            main(
                args + ["--person-input-file", str(draft / "accept.json"), flag, value]
            )
        assert failure.value.code == 2
        assert read_record(run).entries == before.entries
        assert read_record(run).head == before.head
    capsys.readouterr()
    assert main(args + ["--person-input-file", str(draft / "accept.json")]) == 0
    terminal = json.loads(capsys.readouterr().out)
    assert terminal["position"]["cursor"] == "passed"
    closed = read_record(run)
    assert main(args) == 2
    assert json.loads(capsys.readouterr().out)["error"] == "stale_head"
    assert read_record(run).entries == closed.entries
    with pytest.raises(SystemExit) as failure:
        main(["continue", "--run-dir", str(run)])
    assert failure.value.code == 2
    capsys.readouterr()


# AGENT SHALL VALIDATE RECORD test_documented_v2_commands_and_negative_exits.
def test_documented_v2_commands_and_negative_exits(tmp_path):
    readme = (REPO / "README.md").read_text()
    script = readme.split("<!-- authoring commands -->\n```bash\n", 1)[1].split(
        "\n```", 1
    )[0]
    script += (
        "\n"
        + readme.split("<!-- maintenance commands -->\n```bash\n", 1)[1].split(
            "\n```", 1
        )[0]
    )
    env = dict(os.environ, PYTHONPATH=str(REPO / "src"), PYTHONDONTWRITEBYTECODE="1")
    # Execute the literal documented commands from a clean directory.
    result = subprocess.run(
        ["bash", "-eu", "-c", script],
        cwd=tmp_path,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert (
        json.loads((tmp_path / "terminal.json").read_text())["position"]["cursor"]
        == "passed"
    )
    assert json.loads((tmp_path / "pause.json").read_text())["pending_person"]
    assert json.loads((tmp_path / "tests.json").read_text())["passed"]
    assert json.loads((tmp_path / "inspection.json").read_text())["chain_integrity"]
    assert (
        json.loads((tmp_path / "erased.json").read_text())["content_status"]
        == "content_erased"
    )
    graph = tmp_path / "draft/rail.json"
    samples = authoring.read_json(tmp_path / "draft/samples.json")
    samples[0]["expected_routes"] = ["wrong"]
    bad = tmp_path / "bad-samples.json"
    bad.write_text(json.dumps(samples))
    mismatch = command("test", graph, "--samples", bad)
    assert mismatch.returncode == 21
    assert json.loads(mismatch.stdout)["passed"] is False
    (tmp_path / "head.json").write_text(json.dumps(read_record(tmp_path / "run").head))
    bad.write_text('{"source":"model","value":"ACCEPT"}')
    refused = command(
        "continue",
        "--run-dir",
        tmp_path / "run",
        "--expected-head",
        tmp_path / "head.json",
        "--person-input-file",
        bad,
    )
    assert refused.returncode == 2
    assert json.loads(refused.stdout)["error"] == "person_input_invalid"
    before = read_record(tmp_path / "run").entries
    for verb in ("execute", "transition", "resume", "surface"):
        assert command(verb, "--run-dir", tmp_path / "run").returncode == 2
    assert command("continue", "--run-dir", tmp_path / "run").returncode == 2
    assert command("check", tmp_path / "absent.json").returncode == 2
    assert command("create", tmp_path / "draft").returncode == 2
    assert read_record(tmp_path / "run").entries == before


# AGENT SHALL VALIDATE RECORD test_cli_operator_resolution_is_continue_and_preserves_note.
def test_cli_operator_resolution_is_continue_and_preserves_note(tmp_path):
    draft = tmp_path / "draft"
    authoring.create(draft)
    run = tmp_path / "run"
    pause = command(
        "run",
        draft / "rail.json",
        "--input-file",
        draft / "input.json",
        "--run-dir",
        run,
        "--snapshot-store",
        tmp_path / "store",
    )
    assert pause.returncode == 0
    head = tmp_path / "head.json"
    head.write_text(json.dumps(json.loads(pause.stdout)["head"]))
    note = tmp_path / "note.json"
    note.write_text('"operator note λ"')
    abandoned = command(
        "continue",
        "--run-dir",
        run,
        "--expected-head",
        head,
        "--resolution",
        "abandon",
        "--operator-note-file",
        note,
    )
    assert abandoned.returncode == 2
    result = json.loads(abandoned.stdout)
    assert result["error"] == "operator_abandoned"
    record = read_record(run)
    halt = next(e for e in record.entries if e["kind"] == "halt")
    ref = halt["data"]["detail_ref"]
    assert (
        record.values[
            tuple(ref[k] for k in ("object_id", "codec", "byte_length", "media_type"))
        ]["operator_note"]
        == "operator note λ"
    )
    head.write_text(json.dumps(result["evidence"]["head"]))
    assert (
        command("continue", "--run-dir", run, "--expected-head", head).returncode == 21
    )
    assert read_record(run).head == record.head
