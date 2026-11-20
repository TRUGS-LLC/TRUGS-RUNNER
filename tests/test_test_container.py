# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0
"""Wrapper contracts with a recording Docker double; real probes run in CI images."""

import hashlib
import importlib.machinery
import importlib.util
import json
import os
import re
import resource
import shlex
import shutil
import socket
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
IMAGE = "sha256:" + hashlib.sha256(b"test-only local image").hexdigest()


# AGENT developer SHALL IMPLEMENT FUNCTION sha.
def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


# AGENT developer SHALL IMPLEMENT FUNCTION wrapper.
def wrapper(path=ROOT / "scripts/test-container"):
    loader = importlib.machinery.SourceFileLoader("container_wrapper", str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


@pytest.fixture
# AGENT developer SHALL IMPLEMENT FUNCTION locked.
def locked(tmp_path, monkeypatch):
    module = wrapper()
    config = tmp_path / "tests/container"
    shutil.copytree(ROOT / "tests/container", config)
    (tmp_path / "scripts").mkdir()
    shutil.copy2(ROOT / "scripts/test-container", tmp_path / "scripts/test-container")
    module.ROOT, module.CONFIG, module.STATE = (
        tmp_path,
        config,
        tmp_path / ".test-container",
    )
    manifest = config / "manifests/test-platform.json"
    manifest.parent.mkdir(exist_ok=True)
    manifest.write_text(
        json.dumps(
            {
                "mediaType": "application/vnd.oci.image.manifest.v1+json",
                "config": {},
                "layers": [],
            }
        )
    )
    prerequisites = module.STATE / "3.11/prerequisites"
    wheels = prerequisites / "wheels"
    wheels.mkdir(parents=True)
    wheel = wheels / "test_dependency-1.0-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        archive.writestr(
            "test_dependency-1.0.dist-info/METADATA",
            "Name: test-dependency\nVersion: 1.0\n",
        )
    (config / "requirements.lock").write_text(
        "test-dependency==1.0 --hash=sha256:" + sha(wheel) + "\n"
    )
    (config / "artifacts.sha256").write_text(sha(wheel) + "  test-dependency==1.0\n")
    shutil.copyfile(config / "requirements.lock", prerequisites / "requirements.lock")
    shutil.copyfile(config / "artifacts.sha256", prerequisites / "artifacts.sha256")
    os_dir = prerequisites / "os"
    os_dir.mkdir()
    deb = os_dir / "make.deb"
    deb.write_bytes(b"test-only OS artifact")
    row = {
        "base_image": "python@sha256:" + sha(manifest),
        "manifest_file": "manifests/test-platform.json",
        "unresolved": [],
        "os_artifacts": [
            {
                "file": "make.deb",
                "sha256": sha(deb),
                "version": "test-only",
                "url": "https://example.invalid/make.deb",
            }
        ],
    }
    lock = {
        "platform": "linux/amd64",
        "python": {"3.11": row, "3.13": row.copy(), "3.14": row},
    }
    (config / "images.lock.json").write_text(json.dumps(lock))
    commands = []

    def execute(args, **kwargs):
        commands.append(args)
        if args[:2] == ["docker", "build"]:
            Path(args[args.index("--iidfile") + 1]).write_text(IMAGE)
        return subprocess.CompletedProcess(
            args, 0, stdout=IMAGE if "inspect" in args else "test-volume", stderr=""
        )

    monkeypatch.setattr(module, "execute", execute)
    # run() intentionally propagates the actual test command's status.
    monkeypatch.setattr(
        module.subprocess,
        "run",
        lambda args, **kwargs: (
            commands.append(args) or subprocess.CompletedProcess(args, 0)
        ),
    )
    return module, lock, row, prerequisites, commands


# AGENT SHALL VALIDATE PROCESS wheel_metadata SUBJECT_TO DATA top_level_distribution.
def test_container_wheel_metadata_excludes_vendored_distributions(locked):
    module, _, row, directory, _ = locked
    wheel = next((directory / "wheels").iterdir())
    with zipfile.ZipFile(wheel, "a") as archive:
        archive.writestr(
            "test_dependency/_vendor/other-9.0.dist-info/METADATA",
            "Name: other\nVersion: 9.0\n",
        )
    # Hash the actual test artifact: nested metadata must not replace its identity.
    packages = {"test-dependency": ("1.0", [sha(wheel)])}
    module.verify_artifacts(directory, row, packages)
    with zipfile.ZipFile(wheel, "a") as archive:
        archive.writestr("extra-2.0.dist-info/METADATA", "Name: extra\nVersion: 2.0\n")
    packages = {"test-dependency": ("1.0", [sha(wheel)])}
    with pytest.raises(ValueError, match="ambiguous wheel metadata"):
        module.verify_artifacts(directory, row, packages)


# AGENT SHALL VALIDATE PROCESS pin_resolution SUBJECT_TO DATA top_level_distribution.
def test_resolver_wheel_metadata_excludes_vendored_distributions(tmp_path):
    resolver = wrapper(ROOT / "tests/container/resolve_pins.py")
    wheel = tmp_path / "test_dependency-1.0-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        archive.writestr(
            "test_dependency-1.0.dist-info/METADATA",
            "Name: test-dependency\nVersion: 1.0\n",
        )
        archive.writestr("test_dependency-1.0.dist-info/WHEEL", "Tag: py3-none-any\n")
        archive.writestr(
            "test_dependency/_vendor/other-9.0.dist-info/METADATA",
            "Name: other\nVersion: 9.0\n",
        )
    metadata, tags = resolver.wheel_metadata(wheel)
    assert metadata["Name"] == "test-dependency"
    assert metadata["Version"] == "1.0"
    assert tags == ["py3-none-any"]
    with zipfile.ZipFile(wheel, "a") as archive:
        archive.writestr("extra-2.0.dist-info/METADATA", "Name: extra\nVersion: 2.0\n")
    with pytest.raises(ValueError, match="ambiguous wheel metadata"):
        resolver.wheel_metadata(wheel)


# AGENT SHALL VALIDATE PROCESS container_build SUBJECT_TO DATA locked_inputs.
def test_container_build_rejects_unlocked_base_and_artifact(locked):
    module, lock, row, directory, commands = locked
    _, _, packages = module.read_lock("3.11")
    module.build("3.11", lock, row, packages)
    assert any(c[:2] == ["docker", "build"] for c in commands), (
        "positive build did not run"
    )
    row["base_image"] = "python:3.11-slim"
    (module.CONFIG / "images.lock.json").write_text(json.dumps(lock))
    with pytest.raises(ValueError, match="UNRESOLVED"):
        module.read_lock("3.11")
    wheel = next((directory / "wheels").iterdir())
    # Keep a syntactically valid wheel and only change unrelated bytes.
    with zipfile.ZipFile(wheel, "a") as archive:
        archive.writestr("tampered", b"dependency changed")
    commands.clear()
    with pytest.raises(ValueError, match="hash/version mismatch"):
        module.build("3.11", lock, row, packages)
    assert not commands, "unverified artifact reached Docker"


# AGENT SHALL VALIDATE PROCESS container_check SUBJECT_TO DATA offline_closure.
def test_container_checks_work_without_network_or_host_packages(locked):
    module, lock, row, _, commands = locked
    _, _, packages = module.read_lock("3.11")
    module.build("3.11", lock, row, packages)
    assert module.run("3.11", lock, row, ["make", "check"]) == 0
    build = next(c for c in commands if c[:2] == ["docker", "build"])
    launch = next(c for c in commands if c[:2] == ["docker", "run"])
    assert "--network=none" in build and "--network=none" in launch
    assert "--pull=false" in build and "--pull=never" in launch
    assert "--read-only" in launch and "--cap-drop=ALL" in launch
    assert launch[launch.index("--user") + 1] == "65532:65532"
    assert "--security-opt=no-new-privileges" in launch
    mounts = [launch[i + 1] for i, value in enumerate(launch) if value == "--mount"]
    assert mounts == ["type=volume,src=test-volume,dst=/work"]
    assert launch[-3:] == [IMAGE, "make", "check"]
    dockerfile = (module.CONFIG / "Dockerfile").read_text()
    assert "ARG BASE_IMAGE\nFROM ${BASE_IMAGE}" in dockerfile
    assert "--require-hashes" in dockerfile and "--no-index" in dockerfile
    assert "--no-build-isolation --no-deps" in dockerfile
    assert "apt" not in "\n".join(
        line for line in dockerfile.splitlines() if not line.startswith("#")
    )


# AGENT SHALL VALIDATE PROCESS container_launch SUBJECT_TO DATA fresh_image_id.
def test_container_launch_rechecks_local_image_id(locked, monkeypatch):
    module, lock, row, _, commands = locked
    _, _, packages = module.read_lock("3.11")
    module.build("3.11", lock, row, packages)
    assert module.run("3.11", lock, row, ["python", "-V"]) == 0
    original = module.output
    monkeypatch.setattr(
        module,
        "output",
        lambda args: (
            "sha256:" + hashlib.sha256(b"changed tag").hexdigest()
            if "inspect" in args
            else original(args)
        ),
    )
    commands.clear()
    with pytest.raises(ValueError, match="local image ID changed"):
        module.run("3.11", lock, row, ["python", "-V"])
    assert not any(c[:2] == ["docker", "run"] for c in commands)


# AGENT SHALL VALIDATE PROCESS container_command SUBJECT_TO INTERFACE documented_commands.
def test_documented_container_commands(locked, monkeypatch):
    module, _lock, _row, directory, _commands = locked
    prepared = []
    monkeypatch.setattr(module, "prepare", lambda *args: prepared.append(args))
    for version in ("3.11", "3.13", "3.14"):
        # Both matrix variants exercise the exact README interface; synthetic pins are test-only.
        if version != "3.11":
            shutil.copytree(directory, module.STATE / version / "prerequisites")
        monkeypatch.setattr(
            sys, "argv", ["test-container", "prepare", "--python", version]
        )
        assert module.main() == 0
        monkeypatch.setattr(
            sys, "argv", ["test-container", "build", "--python", version]
        )
        assert module.main() == 0
        for command in (
            ["make", "check"],
            ["python", "-m", "pytest", "-q", "tests/test_test_container.py"],
        ):
            monkeypatch.setattr(
                sys,
                "argv",
                ["test-container", "run", "--python", version, "--", *command],
            )
            assert module.main() == 0
    assert len(prepared) == 3
    monkeypatch.setattr(
        module.subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(args[0], 21),
    )
    monkeypatch.setattr(
        sys,
        "argv",
        ["test-container", "run", "--python", "3.11", "--", "sh", "-c", "exit 21"],
    )
    assert module.main() == 21
    monkeypatch.setattr(sys, "argv", ["test-container", "run", "--python", "3.11"])
    with pytest.raises(SystemExit) as error:
        module.main()
    assert error.value.code == 2
    for name in ("check.yml", "run.yml"):
        workflow = (ROOT / ".github/workflows" / name).read_text()
        for operation in ("prepare", "build", "run"):
            assert "scripts/test-container " + operation in workflow
        assert "pip install" not in workflow
    assert 'test "$code" -eq 21' in (ROOT / ".github/workflows/run.yml").read_text()
    documented = []
    for block in re.findall(
        r"```sh\n(.*?)```", (ROOT / "tests/container/README.md").read_text(), re.DOTALL
    ):
        for line in block.splitlines():
            if line.startswith("scripts/test-container "):
                command = shlex.split(line)
                documented.append(command)
                if "--" in command:
                    args = command[command.index("--") + 1 :]
                    for argument in args:
                        if argument.startswith("tests/"):
                            assert (ROOT / argument).is_file(), argument
                monkeypatch.setattr(sys, "argv", command)
                assert module.main() == (21 if command[1] == "run" else 0)
    assert len(documented) == 12
    assert {command[command.index("--python") + 1] for command in documented} == {
        "3.11",
        "3.13",
        "3.14",
    }


# AGENT SHALL VALIDATE PROCESS container_build SUBJECT_TO DATA rechecked_input_identity.
def test_container_build_rejects_identity_changes_across_copy(locked, monkeypatch):
    module, lock, row, directory, commands = locked
    _, _, packages = module.read_lock("3.11")
    original = module.shutil.copytree

    def copytree(source, destination, *args, **kwargs):
        result = original(source, destination, *args, **kwargs)
        if source == directory:
            path = next((destination / "wheels").iterdir())
            with zipfile.ZipFile(path, "a") as archive:
                archive.writestr("copy-gap-change", b"changed after verification")
        return result

    monkeypatch.setattr(module.shutil, "copytree", copytree)
    with pytest.raises(ValueError, match="hash/version mismatch"):
        module.build("3.11", lock, row, packages)
    assert not commands


@pytest.mark.parametrize(
    ("workflow_name", "version"),
    [
        ("check.yml", "3.11"),
        ("check.yml", "3.13"),
        ("check.yml", "3.14"),
        ("run.yml", "3.11"),
    ],
)
# AGENT SHALL VALIDATE PROCESS workflow_logging SUBJECT_TO DATA stable_checkout_identity.
def test_workflow_logging_preserves_checkout_identity(
    locked, monkeypatch, workflow_name, version
):
    module, _, _, prerequisites, _ = locked
    # Execute the actual shell pipelines, including tee opening its destination
    # before the wrapper starts. Only preparation and Docker are doubled.
    monkeypatch.undo()
    if version != "3.11":
        shutil.copytree(prerequisites, module.STATE / version / "prerequisites")
    script = module.ROOT / "scripts/test-container"
    script.rename(script.with_name("container_wrapper.py"))
    script.write_text(
        "#!/usr/bin/env python3\n"
        "import runpy, subprocess, sys\n"
        "from pathlib import Path\n"
        "namespace = runpy.run_path(str(Path(__file__).with_name('container_wrapper.py')))\n"
        "main = namespace['main']\n"
        "main.__globals__['prepare'] = lambda *args: print('prepared pinned fixtures')\n"
        "try:\n"
        "    raise SystemExit(main())\n"
        "except (ValueError, OSError, subprocess.CalledProcessError) as error:\n"
        "    print('test-container refused: ' + str(error), file=sys.stderr)\n"
        "    raise SystemExit(2)\n"
    )
    doubles = module.STATE / "doubles"
    doubles.mkdir()
    docker = doubles / "docker"
    docker.write_text(
        "#!/usr/bin/env python3\n"
        "import sys\n"
        "from pathlib import Path\n"
        "args = sys.argv[1:]\n"
        f"image = {IMAGE!r}\n"
        "if args[0] == 'build':\n"
        "    Path(args[args.index('--iidfile') + 1]).write_text(image)\n"
        "    print('building pinned image\\n' * 32768, flush=True)\n"
        "elif args[:2] == ['image', 'inspect']:\n"
        "    print(image)\n"
        "elif args[:2] == ['volume', 'create']:\n"
        "    print('test-volume')\n"
        "elif args[0] == 'run':\n"
        "    print('offline command launched', flush=True)\n"
    )
    git = doubles / "git"
    git.write_text("#!/bin/sh\nprintf 'test-head\\n'\n")
    for executable in (script, docker, git):
        executable.chmod(0o755)
    environment = os.environ | {"PATH": str(doubles) + os.pathsep + os.environ["PATH"]}
    retained = module.ROOT / "committed-input.log"
    retained.write_text("committed log input\n")
    workflow = (ROOT / ".github/workflows" / workflow_name).read_text()
    workflow = workflow.replace("${{ matrix.python }}", version)
    steps = re.findall(
        r"^        run: (.*?)(?=^      - |\Z)", workflow, re.MULTILINE | re.DOTALL
    )
    assert len(steps) == 3
    for step in steps:
        command = step.strip()
        if command.startswith("|\n"):
            command = "\n".join(line[10:] for line in step.splitlines()[1:])
        result = subprocess.run(
            ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", command],
            cwd=module.ROOT,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, (command, result.stdout, result.stderr)
    assert "offline command launched" in result.stdout
    artifact_paths = re.search(
        r"          path: \|\n(.*?)          if-no-files-found:", workflow, re.DOTALL
    )[1]
    artifacts = {
        path
        for pattern in artifact_paths.splitlines()
        for path in module.ROOT.glob(pattern.strip())
    }
    logs = {path for path in artifacts if path.suffix == ".log"}
    assert {path.name for path in logs} == {
        "prepare.log",
        "build.log",
        "check.log" if workflow_name == "check.yml" else "run.log",
    }
    assert all(path.stat().st_size > 0 for path in logs)
    evidence = json.loads((module.STATE / version / "build.json").read_text())
    inventory = {record["path"] for record in evidence["source_inventory"]}
    assert "committed-input.log" in inventory
    assert all(str(path.relative_to(module.ROOT)) not in inventory for path in logs)
    # The fix must preserve the guard for ordinary checkout inputs, including logs.
    retained.write_text("changed committed log input\n")
    result = subprocess.run(
        [str(script), "run", "--python", version, "--", "make", "check"],
        cwd=module.ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 2
    assert "checkout/locks changed: rebuild image" in result.stderr
    assert "offline command launched" not in result.stdout


@pytest.mark.skipif(
    os.environ.get("TRUGS_CONTAINER_CHECK") != "1",
    reason="real probe requires the offline clean image; host execution is not container evidence",
)
# AGENT SHALL VALIDATE PROCESS container_probe SUBJECT_TO DATA network_denial.
def test_container_real_network_denial_and_installed_package():
    assert os.getuid() == 65532
    assert Path(sys.prefix) == Path("/opt/test-env")
    with socket.socket() as probe:
        probe.settimeout(2)
        with pytest.raises(OSError):
            probe.connect(("1.1.1.1", 443))
    # Positive control is a real subprocess using the installed wheel with no PYTHONPATH.
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            "import executable_trug,pytest,jsonschema; print(executable_trug.__file__)",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "/opt/test-env/" in result.stdout
    with pytest.raises(OSError):
        Path("/opt/root-write-probe").write_bytes(b"root filesystem must be readonly")
    assert not Path("/var/run/docker.sock").exists()


@pytest.mark.parametrize(
    ("name", "old", "new"),
    [
        (
            "test_container_wheel_metadata_excludes_vendored_distributions",
            " and n.count('/') == 1",
            "",
        ),
        (
            "test_resolver_wheel_metadata_excludes_vendored_distributions",
            ' and n.count("/") == 1',
            "",
        ),
        (
            "test_container_build_rejects_unlocked_base_and_artifact",
            "if meta['Version'] != version or digest(path) not in hashes:",
            "if False:",
        ),
        (
            "test_container_checks_work_without_network_or_host_packages",
            "'--network=none'",
            "'--network=default'",
        ),
        (
            "test_container_checks_work_without_network_or_host_packages",
            "'type=volume,src='+volume+',dst=/work'",
            "'type=bind,src=/usr/lib/python3,dst=/host-packages'",
        ),
        (
            "test_container_launch_rechecks_local_image_id",
            "if output(['docker', 'image', 'inspect', '--format', '{{.Id}}', image]) != image:",
            "if False:",
        ),
        ("test_documented_container_commands", "return result.returncode", "return 0"),
        (
            "test_container_build_rejects_unlocked_base_and_artifact",
            "__accept_unlocked_base__",
            "",
        ),
    ],
)
# AGENT SHALL VALIDATE RECORD mutation SUBJECT_TO DATA guard_disabled.
def test_container_mutation_obligations(tmp_path, name, old, new):
    # Fresh subprocess imports the mutated wrapper; no committed or live sabotage.
    for directory in ("scripts", "tests/container", ".github/workflows"):
        shutil.copytree(
            ROOT / directory,
            tmp_path / directory,
            ignore=shutil.ignore_patterns("__pycache__"),
        )
    test = Path(__file__)
    shutil.copy2(test, tmp_path / "tests" / test.name)
    script = tmp_path / (
        "tests/container/resolve_pins.py"
        if name.startswith("test_resolver_")
        else "scripts/test-container"
    )
    source = script.read_text()
    if old == "__accept_unlocked_base__":
        start = source.index("    match = BASE.fullmatch")
        end = source.index("    requirements =", start)
        mutated = source[:start] + source[end:]
    else:
        assert old in source
        mutated = source.replace(old, new)
    script.write_text(mutated)
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            str(tmp_path / "tests" / test.name) + "::" + name,
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1, (result.stdout, result.stderr)
    assert "1 failed" in result.stdout, (result.stdout, result.stderr)


@pytest.mark.parametrize("workflow_name", ["check.yml", "run.yml"])
# AGENT SHALL VALIDATE RECORD mutation SUBJECT_TO DATA workflow_log_isolation_disabled.
def test_workflow_logging_mutation_obligations(tmp_path, workflow_name):
    for directory in ("scripts", "tests/container", ".github/workflows"):
        shutil.copytree(
            ROOT / directory,
            tmp_path / directory,
            ignore=shutil.ignore_patterns("__pycache__"),
        )
    test = Path(__file__)
    shutil.copy2(test, tmp_path / "tests" / test.name)
    workflow = tmp_path / ".github/workflows" / workflow_name
    source = workflow.read_text()
    assert "tee .test-container/logs/" in source
    workflow.write_text(source.replace("tee .test-container/logs/", "tee "))
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "--basetemp",
            str(tmp_path / "pytest"),
            str(tmp_path / "tests" / test.name)
            + "::test_workflow_logging_preserves_checkout_identity",
            "-k",
            workflow_name,
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1, (result.stdout, result.stderr)
    assert "checkout/config changed across image build" in result.stdout
    assert ("3 failed" if workflow_name == "check.yml" else "1 failed") in result.stdout


# AGENT developer SHALL IMPLEMENT FUNCTION additive_author.
def additive_author(tmp_path, monkeypatch, fault=None):
    resolver = wrapper(ROOT / "tests/container/resolve_pins.py")
    resolver.CONFIG = tmp_path / "tests/container"
    resolver.STATE = tmp_path / ".test-container/pin-authoring"
    shutil.copytree(ROOT / "tests/container", resolver.CONFIG)
    lock_path = resolver.CONFIG / "images.lock.json"
    lock = json.loads(lock_path.read_text())
    # Reset Python 3.13 pin inputs to unresolved even when measured pins exist.
    row = lock["python"]["3.13"]
    row["base_image"], row["unresolved"] = None, ["test-only unresolved inputs"]
    lock["artifacts"] = [a for a in lock["artifacts"] if a["python"] != "3.13"]
    for key in ("manifest_file", "requirements_file", "inventory_file"):
        (resolver.CONFIG / row[key]).unlink(missing_ok=True)
    lock_path.write_text(json.dumps(lock, indent=2) + "\n")
    versions = dict(
        line.split()[0].split("==")
        for line in (resolver.CONFIG / "requirements.lock").read_text().splitlines()
        if line and not line.startswith("#")
    )
    manifest = json.dumps(
        {
            "mediaType": "application/vnd.oci.image.manifest.v1+json",
            "config": {
                "digest": "sha256:" + hashlib.sha256(b"config fixture").hexdigest()
            },
            "layers": [],
        }
    ).encode()
    manifest_digest = "sha256:" + hashlib.sha256(manifest).hexdigest()
    calls = []

    def fetch(url, headers=None):
        calls.append(url)
        if url.startswith("https://auth.docker.io/token?"):
            return b'{"token":"fixture-token"}'
        assert headers["Authorization"] == "Bearer fixture-token"
        if url.endswith("/3.13-slim-bookworm"):
            return json.dumps(
                {
                    "manifests": [
                        {
                            "platform": {"os": "linux", "architecture": "amd64"},
                            "digest": manifest_digest,
                        }
                    ]
                }
            ).encode()
        assert url.endswith("/" + manifest_digest)
        return manifest

    def docker(args, **kwargs):
        calls.append(args)
        if args[-2:] == ["cat", "/etc/os-release"]:
            release = "trixie" if fault == "os" else "bookworm"
            return subprocess.CompletedProcess(
                args, 0, stdout=f'ID=debian\nVERSION_CODENAME="{release}"\n'
            )
        if "download" in args:
            pinned = args[args.index("--only-binary=:all:") + 1]
            name, version = pinned.split("==")
            if fault == "unavailable" and name == "rpds-py":
                raise subprocess.CalledProcessError(1, args)
            if fault in {
                "missing-rpds-py",
                "missing-trugs-tools",
            } and name == fault.removeprefix("missing-"):
                return subprocess.CompletedProcess(args, 0)
            tag = {
                "rpds-py": "cp313-cp313-manylinux_2_17_x86_64",
                "pydantic-core": "cp39-abi3-manylinux_2_17_x86_64",
                "ruff": "py3-none-manylinux_2_17_x86_64",
            }.get(name, "py3-none-any")
            if name == "rpds-py":
                if fault == "tag":
                    tag = "cp311-cp311-manylinux_2_17_x86_64"
                if fault == "version":
                    version = "0.0"
                if fault == "name":
                    name = "unrequested-package"
            wheel = (
                resolver.STATE
                / "3.13/wheels"
                / f"{name.replace('-', '_')}-{version}-{tag}.whl"
            )
            dist = f"{name.replace('-', '_')}-{version}.dist-info/"
            with zipfile.ZipFile(wheel, "w") as archive:
                archive.writestr(
                    dist + "METADATA", f"Name: {name}\nVersion: {version}\n"
                )
                archive.writestr(dist + "WHEEL", f"Tag: {tag}\n")
                archive.writestr(
                    "vendored/other.dist-info/METADATA", "Name: other\nVersion: 9\n"
                )
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(resolver, "fetch", fetch)
    monkeypatch.setattr(resolver, "run_docker", docker)
    return resolver, lock, versions, manifest, calls


# AGENT SHALL VALIDATE PROCESS python313_closure SUBJECT_TO DATA additive_hash_complete.
def test_python313_closure_is_additive_and_hash_complete(tmp_path, monkeypatch, capsys):
    resolver, original, versions, manifest, calls = additive_author(
        tmp_path / "success", monkeypatch
    )
    before = {
        p.relative_to(resolver.CONFIG): p.read_bytes()
        for p in resolver.CONFIG.rglob("*")
        if p.is_file()
    }
    resolver.main(["add", "--python", "3.13"])
    result = json.loads((resolver.CONFIG / "images.lock.json").read_text())
    assert (
        result["python"]["3.13"]["base_image"]
        == "python@sha256:" + hashlib.sha256(manifest).hexdigest()
    )
    assert result["python"]["3.13"]["unresolved"] == []
    assert (
        result["python"]["3.13"]["os_artifacts"]
        == original["python"]["3.11"]["os_artifacts"]
    )
    for name, raw in before.items():
        if name != Path("images.lock.json"):
            assert (resolver.CONFIG / name).read_bytes() == raw, name
    old_result = result | {
        "python": {v: r for v, r in result["python"].items() if v != "3.13"},
        "artifacts": result["artifacts"][: len(original["artifacts"])],
    }
    old_original = original | {
        "python": {v: r for v, r in original["python"].items() if v != "3.13"}
    }
    assert old_result == old_original
    assert (resolver.CONFIG / "manifests/python-3.13.json").read_bytes() == manifest
    artifacts = result["artifacts"][len(original["artifacts"]) :]
    assert {a["package"]: a["version"] for a in artifacts} == versions
    assert all(a["python"] == "3.13" for a in artifacts)
    expected_requirements, expected_inventory = [], []
    for a in artifacts:
        wheel = resolver.STATE / "3.13/wheels" / a["filename"]
        assert a["sha256"] == sha(wheel)
        expected_tag = {
            "rpds-py": "cp313-cp313-manylinux_2_17_x86_64",
            "pydantic-core": "cp39-abi3-manylinux_2_17_x86_64",
            "ruff": "py3-none-manylinux_2_17_x86_64",
        }.get(a["package"], "py3-none-any")
        assert a["wheel_tags"] == [expected_tag]
        expected_requirements.append(
            f"{a['package']}=={versions[a['package']]} --hash=sha256:{sha(wheel)}"
        )
        expected_inventory.append(
            f"{sha(wheel)}  {a['package']}=={versions[a['package']]}"
        )
    assert (resolver.CONFIG / "requirements-3.13.lock").read_text().splitlines()[
        1:
    ] == expected_requirements
    assert (
        resolver.CONFIG / "artifacts-3.13.sha256"
    ).read_text().splitlines() == expected_inventory
    downloads = [c for c in calls if isinstance(c, list) and "download" in c]
    assert len(downloads) == len(versions)
    for c in downloads:
        assert "--no-deps" in c and "--only-binary=:all:" in c and "--pull=never" in c
        assert result["python"]["3.13"]["base_image"] in c
    offline = next(c for c in calls if isinstance(c, list) and "--network=none" in c)
    assert (
        "--no-index" in offline[-1]
        and "--require-hashes" in offline[-1]
        and "pip check" in offline[-1]
    )
    assert "review the additive diff before prepare" in capsys.readouterr().out
    for fault, message in (
        (
            "missing-rpds-py",
            rf"missing pinned wheel: rpds-py=={versions['rpds-py']} for Python 3.13",
        ),
        (
            "missing-trugs-tools",
            rf"missing pinned wheel: trugs-tools=={versions['trugs-tools']} for Python 3.13",
        ),
        (
            "unavailable",
            rf"unavailable pinned wheel: rpds-py=={versions['rpds-py']} for Python 3.13",
        ),
        ("tag", "incompatible wheel tags: rpds-py"),
        ("version", "wheel name/version mismatch: rpds-py"),
        ("name", "wheel name/version mismatch: unrequested-package"),
        ("os", "missing OS prerequisite.*bookworm"),
        ("resolved", "row must exist and be unresolved"),
        ("absent", "row must exist and be unresolved"),
        ("other-unresolved", "every other Python row must be resolved"),
        ("manifest_file", "output already exists"),
        ("requirements_file", "output already exists"),
        ("inventory_file", "output already exists"),
        ("occupied", "pin-authoring directory occupied"),
    ):
        author, lock, _, _, recorded = additive_author(
            tmp_path / fault, monkeypatch, fault
        )
        if fault == "resolved":
            lock["python"]["3.13"]["unresolved"] = []
        if fault == "absent":
            del lock["python"]["3.13"]
        if fault == "other-unresolved":
            lock["python"]["3.14"]["unresolved"] = ["not measured"]
        if fault in {"manifest_file", "requirements_file", "inventory_file"}:
            (author.CONFIG / lock["python"]["3.13"][fault]).write_bytes(
                b"existing output"
            )
        if fault == "occupied":
            (author.STATE / "3.13").mkdir(parents=True)
        (author.CONFIG / "images.lock.json").write_text(json.dumps(lock))
        saved = {
            p.relative_to(author.CONFIG): p.read_bytes()
            for p in author.CONFIG.rglob("*")
            if p.is_file()
        }
        with pytest.raises(ValueError, match=message):
            author.main(["add", "--python", "3.13"])
        assert saved == {
            p.relative_to(author.CONFIG): p.read_bytes()
            for p in author.CONFIG.rglob("*")
            if p.is_file()
        }
        if fault in {
            "resolved",
            "absent",
            "other-unresolved",
            "manifest_file",
            "requirements_file",
            "inventory_file",
            "occupied",
        }:
            assert recorded == []
    # Original all-unresolved guard remains active; the no-argument parser reaches it.
    with pytest.raises(ValueError, match="pins already resolved"):
        resolver.main([])


# AGENT SHALL VALIDATE RECORD python313_committed_closure SUBJECT_TO DATA hash_complete.
def test_python313_committed_closure_is_hash_complete():
    config = ROOT / "tests/container"
    lock = json.loads((config / "images.lock.json").read_text())
    row = lock["python"]["3.13"]
    assert not row["unresolved"] and row["base_image"], (
        "UNRESOLVED prerequisites for Python 3.13: " + repr(row["unresolved"])
    )
    versions = dict(
        line.split()[0].split("==")
        for line in (config / "requirements.lock").read_text().splitlines()
        if line and not line.startswith("#")
    )
    artifacts = [a for a in lock["artifacts"] if a["python"] == "3.13"]
    assert len(artifacts) == len(versions)
    assert {a["package"]: a["version"] for a in artifacts} == versions
    for a in artifacts:
        assert re.fullmatch(r"[0-9a-f]{64}", a["sha256"])
        assert a["wheel_tags"]
        for tag in a["wheel_tags"]:
            interpreter, abi, platform = tag.split("-")
            if platform == "any":
                assert (interpreter, abi) == ("py3", "none")
            else:
                assert platform.endswith("x86_64") and platform.startswith(
                    ("linux_", "manylinux")
                )
                assert (interpreter, abi) in {("cp313", "cp313"), ("py3", "none")} or (
                    abi == "abi3" and re.fullmatch(r"cp3([2-9]|1[0-3])", interpreter)
                )
    expected_requirements = {
        f"{a['package']}=={a['version']} --hash=sha256:{a['sha256']}" for a in artifacts
    }
    assert {
        line
        for line in (config / row["requirements_file"]).read_text().splitlines()
        if line and not line.startswith("#")
    } == expected_requirements
    assert set((config / row["inventory_file"]).read_text().splitlines()) == {
        f"{a['sha256']}  {a['package']}=={a['version']}" for a in artifacts
    }
    assert row["base_image"] == "python@sha256:" + sha(config / row["manifest_file"])
    for name, expected in {
        "manifests/python-3.11.json": "8a00ecb83ed9d0864dfd102a1bdb2067fda907ceb30bb86d09da9ee558b19590",
        "manifests/python-3.14.json": "a66d3a463d0be3cc537c269b0d3418746dda512417a975559a0eaa8a6406baaf",
        "requirements.lock": "ba2ba9b3f32eba748b28bca9a4ab75238c8106a607f33f900ff35ed540d6f7e4",
        "artifacts.sha256": "7488d80053a0eb18888842245ad863cfa85ef4fbe5bfdf179fc772c1f28d70d9",
    }.items():
        assert sha(config / name) == expected


# AGENT SHALL VALIDATE PROCESS python313_commands SUBJECT_TO DATA selected_lock.
def test_python313_prepare_build_run_use_selected_lock(locked, monkeypatch):
    import io

    module, lock, _old_row, directory, commands = locked
    original_wheel = next((directory / "wheels").iterdir()).read_bytes()
    deb = (directory / "os/make.deb").read_bytes()
    # Different measured bytes and version make a common-lock substitution observable.
    wheel313 = module.STATE / "fixture-2.0-py3-none-any.whl"
    with zipfile.ZipFile(wheel313, "w") as archive:
        archive.writestr(
            "test_dependency-2.0.dist-info/METADATA",
            "Name: test-dependency\nVersion: 2.0\n",
        )
    row = lock["python"]["3.13"]
    row.update(
        requirements_file="requirements-3.13.lock",
        inventory_file="artifacts-3.13.sha256",
    )
    (module.CONFIG / row["requirements_file"]).write_text(
        "test-dependency==2.0 --hash=sha256:" + sha(wheel313) + "\n"
    )
    (module.CONFIG / row["inventory_file"]).write_text(
        sha(wheel313) + "  test-dependency==2.0\n"
    )
    (module.CONFIG / "images.lock.json").write_text(json.dumps(lock))
    original_execute = module.execute
    selected = {}

    def execute(args, **kwargs):
        if "download" in args:
            (selected["directory"] / "wheels/dependency.whl").write_bytes(
                selected["wheel"]
            )
        if args[:2] == ["docker", "build"]:
            context = Path(args[-1]) / "prerequisites"
            assert (context / "requirements.lock").read_bytes() == selected[
                "requirements"
            ]
            assert (context / "artifacts.sha256").read_bytes() == selected["inventory"]
        return original_execute(args, **kwargs)

    monkeypatch.setattr(module, "execute", execute)
    monkeypatch.setattr(
        module.urllib.request, "urlopen", lambda *a, **kw: io.BytesIO(deb)
    )
    for version in ("3.13", "3.11", "3.14"):
        chosen = lock["python"][version]
        requirement_name = (
            "requirements-3.13.lock" if version == "3.13" else "requirements.lock"
        )
        inventory_name = (
            "artifacts-3.13.sha256" if version == "3.13" else "artifacts.sha256"
        )
        selected.update(
            directory=module.STATE / version / "prerequisites",
            wheel=wheel313.read_bytes() if version == "3.13" else original_wheel,
            requirements=(module.CONFIG / requirement_name).read_bytes(),
            inventory=(module.CONFIG / inventory_name).read_bytes(),
        )
        commands.clear()
        for operation in ("prepare", "build", "run"):
            argv = ["test-container", operation, "--python", version]
            if operation == "run":
                argv += [
                    "--",
                    "bash",
                    "-c",
                    "ulimit -v 16777216; exec make check PYTHON=python3",
                ]
            monkeypatch.setattr(sys, "argv", argv)
            assert module.main() == 0
        assert (selected["directory"] / "requirements.lock").read_bytes() == selected[
            "requirements"
        ]
        assert (selected["directory"] / "artifacts.sha256").read_bytes() == selected[
            "inventory"
        ]
        assert module.read_lock(version)[2]["test-dependency"][0] == (
            "2.0" if version == "3.13" else "1.0"
        )
        download = next(c for c in commands if "download" in c)
        assert (
            "--require-hashes" in download
            and "--only-binary=:all:" in download
            and "--pull=never" in download
        )
        build = next(c for c in commands if c[:2] == ["docker", "build"])
        launch = next(
            c for c in commands if c[:2] == ["docker", "run"] and "download" not in c
        )
        assert "--network=none" in build and "--pull=false" in build
        assert "--network=none" in launch and "--pull=never" in launch
        assert chosen["base_image"] in download


# AGENT SHALL VALIDATE PROCESS container_command SUBJECT_TO DATA inherited_address_limit.
def test_container_commands_inherit_16gib_address_limit():
    documented = (ROOT / "tests/container/README.md").read_text()
    command = "ulimit -v 16777216; exec make check PYTHON=python3"
    for version in ("3.11", "3.13", "3.14"):
        assert (
            f"scripts/test-container run --python {version} -- bash -c '{command}'"
            in documented
        )
    probe = shlex.join(
        [
            sys.executable,
            "-c",
            "import resource; print(resource.getrlimit(resource.RLIMIT_AS)[0])",
        ]
    )

    def starting_limit():
        # Both children start at 8 GiB, even when pytest already inherits 16 GiB.
        resource.setrlimit(
            resource.RLIMIT_AS, (8589934592, resource.getrlimit(resource.RLIMIT_AS)[1])
        )

    limited = subprocess.check_output(
        ["bash", "-c", "ulimit -v 16777216; exec " + probe],
        text=True,
        preexec_fn=starting_limit,
    )
    baseline = subprocess.check_output(
        ["bash", "-c", "exec " + probe], text=True, preexec_fn=starting_limit
    )
    assert int(limited) == 17179869184
    assert int(baseline) == 8589934592
