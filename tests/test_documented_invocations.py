# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Execute the shipped offline launch instructions against the public backend."""

import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from test_test_container import locked  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
RUN_PROCESS = subprocess.run


def _workspace(tmp_path):
    # Pin and run only a disposable copy; repository fixtures stay byte-identical.
    for directory in ("src", "examples"):
        shutil.copytree(ROOT / directory, tmp_path / directory)
    shutil.copyfile(ROOT / "Makefile", tmp_path / "Makefile")
    (tmp_path / "runs").mkdir()
    env = dict(os.environ, XDG_DATA_HOME=str(tmp_path / "data"))
    env.pop("EXECUTABLE_TRUG_AGENT", None)
    return env


def _run(command, root, env, expected):
    result = subprocess.run(
        ["bash", "-c", command],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == expected, (command, result.stdout, result.stderr)


@pytest.mark.parametrize(
    ("document", "expected"),
    [
        ("README.md", [0, 0, 21, 0, 0]),  # pin, run, wrong worker, recover, continue
        ("examples/faq-answer/README.md", [0, 0, 0, 2, 21]),
        ("examples/letter-classification/README.md", [0, 0]),
        ("examples/development-orchestration/README.md", [0, 0, 3, 0]),
    ],
)
# AGENT SHALL VALIDATE RECORD documented_offline_launches.
def test_readme_offline_invocations(tmp_path, document, expected):
    env = _workspace(tmp_path)
    setup = []
    commands = []
    for block in re.findall(
        r"```sh\n(.*?)```", (ROOT / document).read_text(), re.DOTALL
    ):
        for line in block.replace("\\\n", "").splitlines():
            line = line.strip()
            # Use the dispatched environment; installing tools is not a launch.
            if not line or line.startswith(
                (
                    "python3 -m venv",
                    "python3 -m pip",
                    "export PATH=",
                    "make check",
                    "scripts/test-container ",
                )
            ):
                continue
            if line.startswith(("export ", "G=", "W=", "RUN_ROOT=")):
                if line.startswith("RUN_ROOT="):
                    line = 'RUN_ROOT="$PWD/runs"'
                setup.append(line)
                continue
            line = line.replace("--run-dir /tmp/", f"--run-dir {tmp_path}/runs/")
            commands.append("\n".join([*setup, line]))
    assert len(commands) == len(expected), commands
    for command, code in zip(commands, expected, strict=True):
        _run(command, tmp_path, env, code)


# AGENT SHALL VALIDATE RECORD make_run_invocation.
def test_make_run(tmp_path):
    env = _workspace(tmp_path)
    _run('make run RUN_DIR="$PWD/run"', tmp_path, env, 0)
    _run("make command-check", tmp_path, env, 0)


# AGENT SHALL VALIDATE RECORD documented_ci_launches.
def test_ci_offline_invocations(tmp_path):
    env = _workspace(tmp_path)
    env.update(
        PYTHONPATH="src",
        GITHUB_WORKSPACE=str(tmp_path),
        GRAPH="examples/letter-classification/letter-classification.trug.json",
        WORKER="examples/letter-classification/workers/deterministic_worker.py",
        RUNNER_TEMP=str(tmp_path / "runs"),
    )
    workflow = (ROOT / ".github/workflows/run.yml").read_text()
    commands = re.findall(
        r"(python3 examples/letter-classification/driver.py[^\n]+)",
        workflow,
        re.DOTALL,
    )
    assert len(commands) == 2
    for command, code in zip(commands, [0, 21], strict=True):
        _run(command, tmp_path, env, code)
    assert "python3 -m executable_trug --help" in workflow
    _run("python3 -m executable_trug --help", tmp_path, env, 0)


# AGENT SHALL VALIDATE RECORD test_all_documented_commands_use_pinned_offline_checks.
def test_all_documented_commands_use_pinned_offline_checks(locked, monkeypatch):  # noqa: F811
    module, _lock, _row, directory, calls = locked
    prepared = []
    monkeypatch.setattr(module, "prepare", lambda *args: prepared.append(args))
    shutil.copytree(directory, module.STATE / "3.14/prerequisites")
    readme = (ROOT / "README.md").read_text()
    commands = [
        line
        for line in readme.splitlines()
        if line.startswith("scripts/test-container ")
    ]
    assert len(commands) == 6
    for line in commands:
        monkeypatch.setattr(sys, "argv", shlex.split(line))
        assert module.main() == 0
    assert len(prepared) == 2
    assert any("--network=none" in args for args in calls)
    makefile = (ROOT / "Makefile").read_text()
    for operation in ("prepare", "build", "run"):
        assert (
            f"scripts/test-container {operation} --python $(CONTAINER_PYTHON)"
            in makefile
        )
    shutil.copyfile(ROOT / "Makefile", module.ROOT / "Makefile")
    script = module.ROOT / "scripts/test-container"
    script.write_text('#!/bin/sh\nprintf \'%s\\n\' "$*" >> "$COMMAND_LOG"\n')
    script.chmod(0o755)
    log = module.ROOT / "make-commands.log"
    for version in ("3.11", "3.14"):
        result = RUN_PROCESS(
            [
                "make",
                "container-prepare",
                "container-build",
                "container-check",
                f"CONTAINER_PYTHON={version}",
            ],
            cwd=module.ROOT,
            env=os.environ | {"COMMAND_LOG": str(log)},
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stderr
    assert log.read_text().splitlines() == [
        f"{operation} --python {version}"
        + (" -- make check" if operation == "run" else "")
        for version in ("3.11", "3.14")
        for operation in ("prepare", "build", "run")
    ]
    for document in [
        ROOT / "README.md",
        *sorted((ROOT / "examples").glob("*/README.md")),
    ]:
        text = document.read_text()
        assert "--actions-v2" not in text
        if document != ROOT / "README.md":
            assert "pip install" not in text
    for name in ("check.yml", "run.yml"):
        text = (ROOT / ".github/workflows" / name).read_text()
        assert "pip install" not in text
        for operation in ("prepare", "build", "run"):
            assert f"scripts/test-container {operation} --python" in text
    # Literal README/example launches, Makefile targets, workflow launch programs
    # and ladder blocks run in this module and test_development_ladder.


# AGENT SHALL VALIDATE RECORD documented_snapshot_conversion.
def test_snapshot_spec_offline_invocation(tmp_path):
    env = _workspace(tmp_path)
    # The frozen stage-1 spec's historical command uses its retained v1 input.
    from conftest import legacy_development_graph, legacy_letter_graph

    shutil.rmtree(tmp_path / "examples/letter-classification")
    shutil.copytree(
        legacy_letter_graph().parent, tmp_path / "examples/letter-classification"
    )
    shutil.rmtree(tmp_path / "examples/development-orchestration")
    shutil.copytree(
        legacy_development_graph().parent,
        tmp_path / "examples/development-orchestration",
    )
    document = (ROOT / "SPEC/SPEC-261003-snapshot-identity-pinning.md").read_text()
    commands = re.findall(r"```sh\n(.*?)```", document, re.DOTALL)
    assert len(commands) == 1
    _run(commands[0], tmp_path, env, 0)
