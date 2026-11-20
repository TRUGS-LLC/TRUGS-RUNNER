# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Manifest, scripted request strictness and actual installed-package exclusion."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from support.scripted_model import ScriptedModel
from test_model_v2 import FIXTURES, model_fixture

from executable_trug.record_schema import RecordError

ROOT = Path(__file__).resolve().parents[1]


# AGENT developer SHALL IMPLEMENT FUNCTION prepared_build_wheels.
def prepared_build_wheels():
    version = f"{sys.version_info.major}.{sys.version_info.minor}"
    directory = ROOT / ".test-container" / version / "prerequisites/wheels"
    if os.environ.get("TRUGS_CONTAINER_CHECK") == "1":
        directory = Path("/prerequisites/wheels")
    lock = (ROOT / "tests/container/requirements.lock").read_text().splitlines()
    tools = []
    for name in ("setuptools", "wheel", "packaging"):
        requirement = next(line for line in lock if line.startswith(name + "=="))
        pin, *hashes = requirement.split()
        version = pin.split("==")[1]
        wheel = directory / f"{name}-{version}-py3-none-any.whl"
        if not wheel.is_file():
            report = (
                pytest.fail
                if os.environ.get("TRUGS_CONTAINER_CHECK") == "1"
                else pytest.skip
            )
            report(
                f"missing prepared build prerequisite: {wheel}; "
                "run scripts/test-container prepare for this Python version"
            )
        checksum = hashlib.sha256(wheel.read_bytes()).hexdigest()
        assert "--hash=sha256:" + checksum in hashes, f"wheel hash mismatch: {wheel}"
        tools.append(wheel)
    return tools


# AGENT SHALL VALIDATE RECORD test_scripted_calls_match_captured_requests_and_archive_attempts.
def test_scripted_calls_match_captured_requests_and_archive_attempts(tmp_path):
    from executable_trug.record import read_record
    from executable_trug.snapshot import readmit_snapshot

    run, _, _, _ = model_fixture(tmp_path)
    binding = read_record(run).entries[0]["data"]["program"]
    action = (
        readmit_snapshot(
            binding["snapshot_store"], binding["snapshot_id"], actions_v2=True
        )
        .programs[binding["rail_path"]]
        .nodes["act"]
        .action
    )
    row = json.loads(action.definitions["stub-script"])["rows"][0]
    stub = ScriptedModel()
    for requested, request in [
        ("other-model", row["request"]),
        (row["requested_model"], {}),
    ]:
        with pytest.raises(RecordError, match="scripted_model_request_mismatch"):
            stub(requested, request, "token", action)
        assert stub.row == 0
    stub(row["requested_model"], row["request"], "token", action)
    with pytest.raises(RecordError, match="scripted_model_exhausted"):
        stub(row["requested_model"], row["request"], "token", action)
    assert stub.row == 1


# AGENT SHALL VALIDATE RECORD test_scripted_manifest_exact_inventory.
def test_scripted_manifest_exact_inventory():
    manifest = json.loads((FIXTURES / "manifest.json").read_text())
    inventory = {"support/scripted_model.py"} | {
        str(path.relative_to(ROOT / "tests"))
        for path in FIXTURES.rglob("*")
        if path.is_file() and path.name != "manifest.json"
    }
    assert set(manifest) == inventory
    for relative, digest in manifest.items():
        assert (
            hashlib.sha256((ROOT / "tests" / relative).read_bytes()).hexdigest()
            == digest
        )


# AGENT SHALL VALIDATE RECORD test_scripted_adapter_remains_test_only_in_installed_package.
def test_scripted_adapter_remains_test_only_in_installed_package(tmp_path):
    tools = prepared_build_wheels()
    build_tools = tmp_path / "build-tools"
    # Python 3.11 zipimport cannot discover setuptools's vendored namespace
    # packages without explicit ZIP directory entries. Use the hash-checked
    # wheels as directories so the backend never depends on installed tools.
    for tool in tools:
        with zipfile.ZipFile(tool) as archive:
            archive.extractall(build_tools)
    package = tmp_path / "package"
    package.mkdir()
    shutil.copytree(
        ROOT / "src", package / "src", ignore=shutil.ignore_patterns("__pycache__")
    )
    shutil.copyfile(ROOT / "pyproject.toml", package / "pyproject.toml")
    # Include hostile test support in the build tree to exercise package discovery.
    shutil.copytree(
        ROOT / "tests/support",
        package / "tests/support",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    shutil.copytree(FIXTURES, package / "tests/fixtures/actions-v2")
    wheels = tmp_path / "wheels"
    env = dict(
        os.environ,
        PYTHONPATH=str(build_tools),
        PIP_NO_INDEX="1",
        TMPDIR=str(tmp_path),
    )
    built = subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "wheel",
            "--no-deps",
            "--no-build-isolation",
            "--no-index",
            "--wheel-dir",
            str(wheels),
            str(package),
        ],
        env=env,
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert built.returncode == 0, built.stdout + built.stderr
    wheel = next(wheels.glob("*.whl"))
    with zipfile.ZipFile(wheel) as archive:
        assert not any(
            "scripted_model" in name
            or "scripted_gateway" in name
            or "fixtures/" in name
            or name.startswith(("tests/", "support/"))
            for name in archive.namelist()
        )
    installed = tmp_path / "installed"
    install = subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--no-deps",
            "--no-index",
            "--target",
            str(installed),
            str(wheel),
        ],
        env=env,
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert install.returncode == 0, install.stdout + install.stderr
    env.update(
        PYTHONPATH=str(installed),
        EXECUTABLE_TRUG_MODEL_ADAPTER="support.scripted_model:ScriptedModel",
        EXECUTABLE_TRUG_MODEL_STUB=str(FIXTURES / "models/success.json"),
        EXECUTABLE_TRUG_MODEL="offline-model",
    )
    probe = subprocess.run(
        [
            sys.executable,
            "-c",
            "import importlib.util, executable_trug; from pathlib import Path; assert Path(executable_trug.__file__).is_relative_to(Path("
            + repr(str(installed))
            + ")); assert importlib.util.find_spec('support') is None; assert importlib.util.find_spec('scripted_model') is None",
        ],
        env=env,
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert probe.returncode == 0, probe.stdout + probe.stderr
    # The installed CLI uses production discovery with these environment values.
    run, head, _, _ = model_fixture(tmp_path / "cli-case")
    expected_head = tmp_path / "expected-head.json"
    expected_head.write_text(json.dumps(head))
    cli = subprocess.run(
        [
            sys.executable,
            "-m",
            "executable_trug",
            "continue",
            "--run-dir",
            str(run),
            "--expected-head",
            str(expected_head),
        ],
        env=env,
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert cli.returncode == 2, cli.stdout + cli.stderr
    assert json.loads(cli.stdout)["error"] == "gateway_unreachable"
    from test_model_v2 import retained

    from executable_trug.actions_record import NAMESPACE
    from executable_trug.record import read_record

    view = read_record(run)
    assert [entry["kind"] for entry in view.entries] == ["start", "step_intent", "halt"]
    halt = view.entries[-1]
    assert halt["data"]["reason_code"] == "gateway_unreachable"
    calls = retained(view, halt["extensions"][NAMESPACE]["model_calls_ref"])
    assert calls["provenance"] == "model-gateway"
    assert calls["gateway"]["binding_id"] is None
    assert len(calls["calls"]) == 1
    call = calls["calls"][0]
    assert call["status"] == "gateway_unreachable"
    assert call["raw_response_ref"] is None and call["provider_id"] is None
