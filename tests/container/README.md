# Offline clean test checks

These local disposable images are testing infrastructure.
They are never published and make no rail-environment or secure-runner claim.
The wrapper uses Python's standard library and Docker from a fresh checkout;
no host virtualenv or installed package tree supplies the test image.

## Resolved prerequisites

`images.lock.json` contains measured official Python 3.11/3.14
slim-bookworm linux/amd64 platform digests, exact retained manifests, the
hash-checked Debian make artifact and the measured wheel inventory.
`requirements.lock` and `artifacts.sha256` retain their exact dependency closure.
An added Python 3.13 row starts unresolved until its official base and wheel
identities are pinned. Its row selects `requirements-3.13.lock` through
`requirements_file` and `artifacts-3.13.sha256` through `inventory_file`. Rows
without these members use `requirements.lock` and `artifacts.sha256`. Preparation
copies the selected files as `requirements.lock` and `artifacts.sha256`; build
checks both copies and verifies all downloaded bytes before the offline build.
Host/double tests do not establish real-container behavior; all three versions
require the commands below after their pins are resolved.

The one-time pin authoring tool is `python3 tests/container/resolve_pins.py`.
Its original mode requires every row to be unresolved and regenerates the whole
lock. The additive mode resolves only the named unresolved row; it refuses to
re-pin a resolved row. Review either mode's output before preparation.
It resolves official platform manifests, verifies their descriptor digests,
downloads exact-version wheels in the pinned bases, and hashes the bytes.
Only top-level wheel metadata identifies a distribution; vendored dist-info
is excluded and ambiguous top-level metadata is refused.

To author the additional Python 3.13 closure on a networked Docker host:

```sh
python3 tests/container/resolve_pins.py add --python 3.13
```

Additive mode requires the 3.13 row to exist and be unresolved, every other row
to be resolved, and its manifest, requirements and inventory files to be absent.
It refuses an occupied `.test-container/pin-authoring/3.13/`, missing/unavailable
exact-version wheels, mismatched names/versions or incompatible WHEEL tags.
Each error names the missing package/version/Python when a wheel is unavailable.
It reads the pinned base's `/etc/os-release` and reuses the measured make artifact
only for Debian bookworm; another base needs a separately measured OS prerequisite.
It checks the measured wheels with an offline install and `pip check` in 3.13.
It writes `manifests/python-3.13.json`, `requirements-3.13.lock`,
`artifacts-3.13.sha256` and only the 3.13 row/artifact additions in `images.lock.json`.
Existing rows, records, manifests, common locks and the Debian index stay unchanged.
Review that additive diff before running `prepare`.

The retained `debian-packages.xz` is the exact index used to select make.
Keep it alongside its measured URL/hash in the lock: that URL is mutable,
and a hash alone cannot supply the historical package record for offline
provenance review. This index is provenance material, not a build dependency;
preparation downloads only the locked make artifact and verifies its hash.
No pin resolution happens at test time. The offline image build's `dpkg` and
`pip check` must establish the OS/Python closure; failure is never a pass.

## Commands from the checkout

After the pins are reviewed, preparation obtains only the pinned base and
hash-checked artifacts. Build and run are separate offline operations:

```sh
scripts/test-container prepare --python 3.11
scripts/test-container build --python 3.11
scripts/test-container run --python 3.11 -- bash -c 'ulimit -v 16777216; exec make check PYTHON=python3'
scripts/test-container run --python 3.11 -- bash -c 'ulimit -v 16777216; exec python3 -m pytest -q -rs tests/test_test_container.py'
scripts/test-container prepare --python 3.13
scripts/test-container build --python 3.13
scripts/test-container run --python 3.13 -- bash -c 'ulimit -v 16777216; exec make check PYTHON=python3'
scripts/test-container run --python 3.13 -- bash -c 'ulimit -v 16777216; exec python3 -m pytest -q -rs tests/test_test_container.py'
scripts/test-container prepare --python 3.14
scripts/test-container build --python 3.14
scripts/test-container run --python 3.14 -- bash -c 'ulimit -v 16777216; exec make check PYTHON=python3'
scripts/test-container run --python 3.14 -- bash -c 'ulimit -v 16777216; exec python3 -m pytest -q -rs tests/test_test_container.py'
```

Run every test command under the inherited 16 GiB address-space limit shown
above. The full `make check` executes the container sentinel with its required
nodes; the focused invocation is additional evidence.
Equivalent Makefile targets are `container-prepare`, `container-build`, and
`container-check`, with `CONTAINER_PYTHON=3.11`, `3.13` or `3.14`; apply the same limit
to the invoked command when using these targets.
`run` requires an explicit command and returns its exit status (including 21).
A changed checkout, lock or image ID requires a rebuild; it never refreshes a
stale identity silently. `build.json` retains HEAD, exact byte/mode inventory
and candidate digest, configuration hashes, platform, base and local config ID.
The inventory includes uncommitted changes and does not depend on git history.
CI retains this evidence and command logs for Python 3.11, 3.13 and 3.14.

Build uses `--network=none`, locked wheels, `pip --no-index --require-hashes`,
and local installation with `--no-deps --no-build-isolation`. No ranged install,
apt update or host dependency mount occurs. Before each launch, the wrapper
compares a fresh image inspect against the recorded local config digest and
launches that immutable ID with `--pull=never --network=none`.

Each run uses a fresh Docker volume for `/work`, a read-only root, numeric
UID 65532, dropped capabilities, no-new-privileges and bounded `/tmp` tmpfs.
The image checkout is copied into the disposable volume; no host home, package
directory, credential, Docker socket or gateway socket is mounted. Tests put
record/store and temporary directories on the volume's actual filesystem.
The entrypoint qualifies no-replace rename and directory fsync there, while
existing crash/durability tests provide the broader storage evidence. This
qualification does not certify power-loss persistence. The retained suite runs under numeric UID 65532.
The real probe requires network denial and an installed-package subprocess
positive control; it is explicitly skipped on the host, and runs in the image.

## Mutation checks

`test_test_container.py` subprocess-runs the named tests with disposable
mechanism-disabling mutations. Clean-image results remain mandatory.
