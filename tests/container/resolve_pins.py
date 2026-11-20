# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0
"""Initial and additive pin authoring; review bytes before prepare/build/run.

This authoring command uses registry/PyPI/Debian network, never a test-time fetch.
It is deliberately separate from the locked test-container interfaces.
"""

import argparse
import email
import hashlib
import json
import lzma
import os
import re
import subprocess
import urllib.request
import zipfile
from pathlib import Path

CONFIG = Path(__file__).resolve().parent
ROOT = CONFIG.parents[1]
STATE = ROOT / ".test-container/pin-authoring"


# AGENT developer SHALL IMPLEMENT FUNCTION fetch.
def fetch(url, headers=None):
    with urllib.request.urlopen(
        urllib.request.Request(url, headers=headers or {}), timeout=60
    ) as response:
        return response.read()


# AGENT developer SHALL IMPLEMENT FUNCTION checksum.
def checksum(raw):
    return hashlib.sha256(raw).hexdigest()


# AGENT developer SHALL IMPLEMENT FUNCTION wheel_metadata.
def wheel_metadata(wheel):
    """Read the wheel's own metadata, excluding vendored distributions."""
    with zipfile.ZipFile(wheel) as archive:
        names = [
            n
            for n in archive.namelist()
            if n.endswith(".dist-info/METADATA") and n.count("/") == 1
        ]
        if len(names) != 1:
            raise ValueError("ambiguous wheel metadata")
        metadata = email.message_from_bytes(archive.read(names[0]))
        tags = email.message_from_bytes(
            archive.read(names[0].replace("METADATA", "WHEEL"))
        ).get_all("Tag")
    return metadata, tags


# AGENT developer SHALL IMPLEMENT FUNCTION resolve_all.
def resolve_all():
    original = json.loads((CONFIG / "images.lock.json").read_bytes())
    if not all(r.get("unresolved") for r in original["python"].values()):
        raise ValueError(
            "pins already resolved; re-pinning requires a separately reviewed change"
        )
    versions = {}
    for line in (CONFIG / "requirements.lock").read_text().splitlines():
        if line and not line.startswith("#"):
            name, version = line.split()[0].split("==")
            versions[name] = version
    token = json.loads(
        fetch(
            "https://auth.docker.io/token?service=registry.docker.io&scope=repository:library/python:pull"
        )
    )["token"]
    headers = {
        "Authorization": "Bearer " + token,
        "Accept": "application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json, application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json",
    }
    STATE.mkdir(parents=True, exist_ok=True)
    locked = original | {"artifacts": []}
    manifests = {}
    hashes = {name: set() for name in versions}
    for version in ("3.11", "3.14"):
        row = original["python"][version].copy()
        tag = row["source_tag"].split(":", 1)[1]
        index = json.loads(
            fetch(
                "https://registry-1.docker.io/v2/library/python/manifests/" + tag,
                headers,
            )
        )
        candidates = [
            m
            for m in index["manifests"]
            if m["platform"].get("os") == "linux"
            and m["platform"].get("architecture") == "amd64"
            and not m["platform"].get("variant")
        ]
        if len(candidates) != 1:
            raise ValueError("ambiguous official linux/amd64 platform manifest")
        expected = candidates[0]["digest"]
        manifest = fetch(
            "https://registry-1.docker.io/v2/library/python/manifests/" + expected,
            headers,
        )
        measured = "sha256:" + checksum(manifest)
        if measured != expected:
            raise ValueError("registry manifest bytes do not match descriptor digest")
        row["base_image"] = "python@" + measured
        manifests[row["manifest_file"]] = manifest
        row["unresolved"] = []
        directory = STATE / version
        wheels = directory / "wheels"
        wheels.mkdir(parents=True, exist_ok=True)
        if list(wheels.iterdir()):
            raise ValueError(
                "pin-authoring wheel directory occupied: remove .test-container/pin-authoring before retry"
            )
        requirements = directory / "versions.txt"
        requirements.write_text(
            "".join(f"{n}=={v}\n" for n, v in sorted(versions.items()))
        )
        subprocess.run(
            ["docker", "pull", "--platform", "linux/amd64", row["base_image"]],
            check=True,
        )
        subprocess.run(
            [
                "docker",
                "run",
                "--rm",
                "--pull=never",
                "--platform",
                "linux/amd64",
                "--user",
                f"{os.getuid()}:{os.getgid()}",
                "--mount",
                f"type=bind,src={directory},dst=/pins",
                row["base_image"],
                "python",
                "-m",
                "pip",
                "download",
                "--no-deps",
                "--only-binary=:all:",
                "-r",
                "/pins/versions.txt",
                "-d",
                "/pins/wheels",
            ],
            check=True,
        )
        observed = set()
        for wheel in sorted(wheels.iterdir()):
            raw = wheel.read_bytes()
            metadata, tags = wheel_metadata(wheel)
            name = re.sub("[-_.]+", "-", metadata["Name"]).lower()
            if name in observed or versions.get(name) != metadata["Version"]:
                raise ValueError("wheel version/inventory mismatch")
            observed.add(name)
            hashes[name].add(checksum(raw))
            locked["artifacts"].append(
                {
                    "package": name,
                    "version": metadata["Version"],
                    "filename": wheel.name,
                    "sha256": checksum(raw),
                    "wheel_tags": tags,
                    "python": version,
                    "source": "Measured PyPI wheel bytes downloaded by official digest-pinned base pip",
                }
            )
        if observed != set(versions):
            raise ValueError("missing locked wheel")
        locked["python"][version] = row
    # Slim base supplies libc/dpkg/shell; add the exact make package, no apt resolution.
    url = "https://deb.debian.org/debian/dists/bookworm/main/binary-amd64/Packages.xz"
    index_raw = fetch(url)
    records = [
        email.message_from_string(block)
        for block in lzma.decompress(index_raw).decode().split("\n\n")
        if block.startswith("Package: make\n")
    ]
    if len(records) != 1:
        raise ValueError("ambiguous Debian make package")
    make = records[0]
    make_url = "https://deb.debian.org/debian/" + make["Filename"]
    raw = fetch(make_url)
    measured = checksum(raw)
    if measured != make["SHA256"]:
        raise ValueError("Debian make bytes/hash mismatch")
    (STATE / "make.deb").write_bytes(raw)
    for row in locked["python"].values():
        row["os_artifacts"] = [
            {
                "file": "make.deb",
                "package": "make",
                "version": make["Version"],
                "sha256": measured,
                "url": make_url,
                "depends": make.get("Depends"),
            }
        ]
    for name, raw in manifests.items():
        path = CONFIG / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
    (CONFIG / "debian-packages.xz").write_bytes(index_raw)
    locked["os_index"] = {
        "url": url,
        "file": "debian-packages.xz",
        "sha256": checksum(index_raw),
    }
    (CONFIG / "requirements.lock").write_text(
        "# Exact Linux amd64 closure; measured wheel bytes for Python 3.11 and 3.14.\n"
        + "".join(
            f"{n}=={v} "
            + " ".join("--hash=sha256:" + h for h in sorted(hashes[n]))
            + "\n"
            for n, v in sorted(versions.items())
        )
    )
    (CONFIG / "artifacts.sha256").write_text(
        "".join(
            f"{h}  {n}=={versions[n]}\n"
            for n in sorted(versions)
            for h in sorted(hashes[n])
        )
    )
    (CONFIG / "images.lock.json").write_text(json.dumps(locked, indent=2) + "\n")
    print(
        "Measured pins written. Review registry manifests, wheel hashes and Debian closure; then run prepare/build/run. No image published."
    )


# AGENT developer SHALL IMPLEMENT FUNCTION run_docker.
def run_docker(args, **kwargs):
    """Single Docker seam for additive authoring; never used by test-time builds."""
    return subprocess.run(["docker", *args], check=True, text=True, **kwargs)


# AGENT developer SHALL IMPLEMENT FUNCTION compatible_313_tag.
def compatible_313_tag(tag):
    """CPython 3.13 on Debian bookworm amd64 (glibc 2.36)."""
    parts = tag.split("-")
    if len(parts) != 3:
        return False
    interpreter, abi, platform = parts
    if platform == "any":
        return interpreter == "py3" and abi == "none"
    manylinux = re.fullmatch(r"manylinux_2_([0-9]+)_x86_64", platform)
    linux = platform in {
        "linux_x86_64",
        "manylinux1_x86_64",
        "manylinux2010_x86_64",
        "manylinux2014_x86_64",
    } or (manylinux is not None and 5 <= int(manylinux[1]) <= 36)
    stable = re.fullmatch(r"cp3([0-9]+)", interpreter)
    # Standalone tools such as ruff use py3-none with a Linux platform tag.
    return bool(
        linux
        and (
            (interpreter == "cp313" and abi == "cp313")
            or (stable and 2 <= int(stable[1]) <= 13 and abi == "abi3")
            or (interpreter == "py3" and abi == "none")
        )
    )


# AGENT developer SHALL IMPLEMENT FUNCTION add.
def add(version):
    """Measure one new closure without regenerating existing pins."""
    original = json.loads((CONFIG / "images.lock.json").read_bytes())
    rows = original["python"]
    if version not in rows or not rows[version].get("unresolved"):
        raise ValueError(f"Python {version} row must exist and be unresolved")
    if any(
        r.get("unresolved")
        or not re.fullmatch(r"python@sha256:[0-9a-f]{64}", r.get("base_image") or "")
        for v, r in rows.items()
        if v != version
    ):
        raise ValueError("every other Python row must be resolved")
    row = rows[version].copy()
    if version != "3.13" or original["platform"] != "linux/amd64":
        raise ValueError("add supports only Python 3.13 on linux/amd64")
    paths = [
        CONFIG / row[key]
        for key in ("manifest_file", "requirements_file", "inventory_file")
    ]
    for path in paths:
        if path.exists():
            raise ValueError(f"Python {version} output already exists: {path}")
    directory = STATE / version
    if directory.exists():
        raise ValueError(f"pin-authoring directory occupied: {directory}")
    if any(a["python"] == version for a in original["artifacts"]):
        raise ValueError(f"Python {version} artifact records already exist")
    versions = {}
    for line in (CONFIG / "requirements.lock").read_text().splitlines():
        if line and not line.startswith("#"):
            name, pinned = line.split()[0].split("==")
            versions[name] = pinned
    token = json.loads(
        fetch(
            "https://auth.docker.io/token?service=registry.docker.io&scope=repository:library/python:pull"
        )
    )["token"]
    headers = {
        "Authorization": "Bearer " + token,
        "Accept": "application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json, application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json",
    }
    if not row["source_tag"].startswith("python:"):
        raise ValueError("expected official python source_tag")
    registry = "https://registry-1.docker.io/v2/library/python/manifests/"
    index = json.loads(fetch(registry + row["source_tag"].split(":", 1)[1], headers))
    candidates = [
        m
        for m in index["manifests"]
        if m["platform"].get("os") == "linux"
        and m["platform"].get("architecture") == "amd64"
        and not m["platform"].get("variant")
    ]
    if len(candidates) != 1:
        raise ValueError("ambiguous official linux/amd64 platform manifest")
    manifest = fetch(registry + candidates[0]["digest"], headers)
    measured = "sha256:" + checksum(manifest)
    if measured != candidates[0]["digest"]:
        raise ValueError("registry manifest bytes do not match descriptor digest")
    metadata = json.loads(manifest)
    if metadata.get("mediaType") not in {
        "application/vnd.oci.image.manifest.v1+json",
        "application/vnd.docker.distribution.manifest.v2+json",
    }:
        raise ValueError("expected a platform manifest")
    row["base_image"] = "python@" + measured
    directory.mkdir(parents=True)
    wheels = directory / "wheels"
    wheels.mkdir()
    run_docker(["pull", "--platform", "linux/amd64", row["base_image"]])
    launch = ["run", "--rm", "--pull=never", "--platform", "linux/amd64"]
    release = run_docker(
        [*launch, row["base_image"], "cat", "/etc/os-release"], capture_output=True
    ).stdout
    release = dict(line.split("=", 1) for line in release.splitlines() if "=" in line)
    if (
        release.get("ID", "").strip('"') != "debian"
        or release.get("VERSION_CODENAME", "").strip('"') != "bookworm"
    ):
        raise ValueError(
            f"missing OS prerequisite: measured make.deb for Python {version} "
            "base; existing make.deb requires Debian bookworm"
        )
    make = [a for a in rows["3.11"]["os_artifacts"] if a["file"] == "make.deb"]
    if len(make) != 1:
        raise ValueError("missing OS prerequisite: existing measured bookworm make.deb")
    row["os_artifacts"] = make
    mounted = [
        *launch,
        "--user",
        f"{os.getuid()}:{os.getgid()}",
        "--mount",
        f"type=bind,src={directory},dst=/pins",
    ]
    for name, pinned in sorted(versions.items()):
        try:
            run_docker(
                [
                    *mounted,
                    row["base_image"],
                    "python",
                    "-m",
                    "pip",
                    "download",
                    "--no-deps",
                    "--only-binary=:all:",
                    f"{name}=={pinned}",
                    "-d",
                    "/pins/wheels",
                ]
            )
        except subprocess.CalledProcessError as error:
            raise ValueError(
                f"unavailable pinned wheel: {name}=={pinned} for Python {version}"
            ) from error
    artifacts = []
    observed = set()
    for wheel in sorted(wheels.iterdir()):
        if wheel.is_symlink() or wheel.suffix != ".whl":
            raise ValueError(f"unexpected wheel artifact: {wheel.name}")
        metadata, tags = wheel_metadata(wheel)
        name = re.sub("[-_.]+", "-", metadata["Name"]).lower()
        if name in observed or versions.get(name) != metadata["Version"]:
            raise ValueError(
                f"wheel name/version mismatch: {name}=={metadata['Version']} for Python {version}"
            )
        if not tags or not all(compatible_313_tag(tag) for tag in tags):
            raise ValueError(
                f"incompatible wheel tags: {name}=={versions[name]} for Python {version}: {tags}"
            )
        observed.add(name)
        artifacts.append(
            {
                "package": name,
                "version": metadata["Version"],
                "filename": wheel.name,
                "sha256": checksum(wheel.read_bytes()),
                "wheel_tags": tags,
                "python": version,
                "source": "Measured PyPI wheel bytes downloaded by official digest-pinned base pip",
            }
        )
    missing = set(versions) - observed
    if missing:
        raise ValueError(
            "missing pinned wheel: "
            + ", ".join(
                f"{n}=={versions[n]} for Python {version}" for n in sorted(missing)
            )
        )
    requirements = (
        "# Exact Linux amd64 closure; measured wheel bytes for Python 3.13.\n"
        + "".join(
            f"{a['package']}=={a['version']} --hash=sha256:{a['sha256']}\n"
            for a in artifacts
        )
    )
    inventory = "".join(
        f"{a['sha256']}  {a['package']}=={a['version']}\n" for a in artifacts
    )
    (directory / "requirements.lock").write_text(requirements)
    # Resolve environment markers and check the installed closure in the target,
    # using only the measured wheels. The offline image repeats this check.
    run_docker(
        [
            *mounted,
            "--network=none",
            row["base_image"],
            "sh",
            "-c",
            (
                "python -m venv /pins/check-env && "
                "/pins/check-env/bin/python -m pip install --no-index "
                "--find-links=/pins/wheels --only-binary=:all: --no-deps --require-hashes "
                "-r /pins/requirements.lock && /pins/check-env/bin/python -m pip check"
            ),
        ]
    )
    row["unresolved"] = []
    rows[version] = row
    original["artifacts"].extend(artifacts)
    for path, raw in zip(paths, (manifest, requirements.encode(), inventory.encode())):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        print(f"Wrote {path}")
    (CONFIG / "images.lock.json").write_text(json.dumps(original, indent=2) + "\n")
    print(
        f"Wrote {CONFIG / 'images.lock.json'}; review the additive diff before prepare."
    )


# AGENT developer SHALL IMPLEMENT FUNCTION main.
def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", nargs="?", choices=("add",))
    parser.add_argument("--python", choices=("3.13",))
    options = parser.parse_args(argv)
    if options.mode == "add":
        if not options.python:
            parser.error("add requires --python 3.13")
        add(options.python)
    else:
        if options.python:
            parser.error("--python requires add")
        resolve_all()


if __name__ == "__main__":
    main()
