# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Fixtures that pin the authored graph against installed capability stubs."""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import pytest

pytest_plugins = ["test_container_required_checks"]

GRAPH_PATH = (
    Path(__file__).resolve().parents[1]
    / "examples"
    / "letter-classification"
    / "letter-classification.trug.json"
)


# AGENT developer SHALL IMPLEMENT FUNCTION graph_document.
@pytest.fixture
def graph_document() -> dict:
    """The authored control surface, as written."""

    return json.loads(legacy_letter_graph().read_text(encoding="utf-8"))


# AGENT developer SHALL IMPLEMENT FUNCTION pinned_graph.
@pytest.fixture
def pinned_graph(tmp_path, graph_document) -> tuple[Path, Path]:
    """Install a stub for every declared capability and pin the graph to it.

    The stubs stand in for capabilities that are not written yet. Pinning them here
    exercises the real admission path — presence and content identity — rather than
    bypassing it.
    """

    for node in graph_document["nodes"]:
        if node["type"] == "DATA":
            target = tmp_path / node["properties"]["path"]
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(
                legacy_letter_graph().parent / node["properties"]["path"], target
            )
            continue
        if node["type"] != "ENDPOINT":
            continue
        target = tmp_path / node["properties"]["path"]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(f"# stub for {node['id']}\n", encoding="utf-8")
        node["properties"]["digest"] = (
            "sha256:" + hashlib.sha256(target.read_bytes()).hexdigest()
        )
    written = tmp_path / "pinned.trug.json"
    written.write_text(json.dumps(graph_document, indent=2), encoding="utf-8")
    return written, tmp_path


STUBS = {
    "read_character": """
if request["state"]["index"] < len(request["word"]):
    reply = {"outcome": "character_received",
             "evidence": {"character": request["word"][request["state"]["index"]]}}
else:
    reply = {"outcome": "input_exhausted"}
""",
    "advance_index": """
reply = {"outcome": "advanced", "state": {"index": request["state"]["index"] + 1}}
""",
    "dispatch_agent": '\nreply = {"outcome": "worker_returned"}\n',
    "check_receipt": '\nreply = {"outcome": "program_ran"}\n',
    "advance_character": '\nreply = {"outcome": "advanced"}\n',
    "oracle": '\nreply = {"outcome": "audit_passed"}\n',
    "record_r": '\nreply = {"outcome": "recorded"}\n',
    "record_not_r": '\nreply = {"outcome": "recorded"}\n',
}

_HARNESS = """import json, sys
request = json.load(sys.stdin)
{body}
print(json.dumps(reply))
"""


# AGENT developer SHALL IMPLEMENT FUNCTION working_graph.
@pytest.fixture
def working_graph(tmp_path, graph_document) -> tuple[Path, Path]:
    """Install a capability that really answers, and pin the graph to it.

    These stubs stand in for capabilities not yet written. They return outcomes the
    graph authors, so a run can be driven end to end without a live agent.
    """

    for node in graph_document["nodes"]:
        if node["type"] == "DATA":
            target = tmp_path / node["properties"]["path"]
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(
                legacy_letter_graph().parent / node["properties"]["path"], target
            )
            continue
        if node["type"] != "ENDPOINT":
            continue
        body = STUBS.get(node["id"], '\nreply = {"outcome": "unknown"}\n')
        target = tmp_path / node["properties"]["path"]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(_HARNESS.format(body=body), encoding="utf-8")
        node["properties"]["digest"] = (
            "sha256:" + hashlib.sha256(target.read_bytes()).hexdigest()
        )
    written = tmp_path / "working.trug.json"
    written.write_text(json.dumps(graph_document, indent=2), encoding="utf-8")
    return written, tmp_path


# AGENT developer SHALL IMPLEMENT FUNCTION verified_state.
def verified_state(run):
    """Test-only v1 projection of verified entries; no authoritative mutable cache."""
    from executable_trug.record import read_record

    view = read_record(run)
    binding = view.entries[0]["data"]["program"]
    return dict(
        view.position,
        state=view.state,
        run_id=view.head["run_id"],
        program={"rail_bytes_sha256": binding["rail_bytes_sha256"]},
        events=[
            entry["data"] for entry in view.entries if entry["kind"] == "transition"
        ],
        refusals=[entry for entry in view.entries if entry["kind"] == "refusal"],
    )


# AGENT developer SHALL IMPLEMENT FUNCTION captured_root.
def captured_root(run):
    from executable_trug.record import read_record

    binding = read_record(run).entries[0]["data"]["program"]
    return Path(binding["snapshot_store"]) / binding["snapshot_id"] / "tree"


# AGENT developer SHALL IMPLEMENT FUNCTION candidate_request.
def candidate_request(run, **updates):
    from test_record_start import value

    from executable_trug.record import read_record

    view = read_record(run)
    intent = next(
        entry for entry in reversed(view.entries) if entry["kind"] == "step_intent"
    )
    request = value(view, intent["data"]["request_ref"])
    if request.get("step_protocol_version") == 2:
        request["input"].update(word=view.input)
        if "state" in updates:
            request["input"].update(updates.pop("state"))
        return request | updates
    return request | {"state": view.state} | updates


# AGENT developer SHALL DEFINE RECORD candidate_adapter.
class LocalOperations:
    """Test notation over public v2 start/continue and verified inspection."""

    def start(self, graph, root, word, run):
        from executable_trug.rail import start

        if Path(graph).name == "development-orchestration.trug.json":
            word = {"document": word, "application_root": str(Path(run).resolve())}
        return start(graph, root, word, run, snapshot_store=Path(run).parent / "store")

    def read_state(self, run):
        return verified_state(run)

    def execute(self, run):
        import os

        from executable_trug.rail import continue_run
        from executable_trug.record import read_record

        result = continue_run(
            run,
            read_record(run).head,
            adapter_values={
                "EXECUTABLE_TRUG_AGENT": os.environ.get("EXECUTABLE_TRUG_AGENT", "")
            },
        )
        view = read_record(run, result["head"])
        transition = next(
            (e for e in reversed(view.entries) if e["kind"] == "transition"), None
        )
        return result | {
            "observed_outcome": None
            if transition is None
            else transition["data"]["outcome"]
        }

    def transition(self, run, outcome):
        from executable_trug.record import read_record

        view = read_record(run)
        last = next(e for e in reversed(view.entries) if e["kind"] == "transition")
        assert last["data"]["outcome"] == outcome
        return {"head": view.head, "position": view.position}

    def surface(self, run):
        from executable_trug.rail import read_state

        view = read_state(run)
        return view | view["position"]

    def drive(self, run):
        from executable_trug import authoring
        from executable_trug.rail import continue_run
        from executable_trug.record import read_record

        view = read_record(run)
        if view.position["phase"] != "running":
            return {"head": view.head, "position": view.position}
        result = continue_run(run, view.head)
        return authoring.drive(run, result)


_LEGACY_LETTER_ROOT = None


# AGENT developer SHALL IMPLEMENT FUNCTION legacy_letter_graph.
def legacy_letter_graph():
    """Manifest-verified history fixture materialized into the configured TMPDIR."""
    import tempfile

    from record_compare import verified_fixture

    global _LEGACY_LETTER_ROOT
    source = Path(__file__).parent / "fixtures/pr14-letter-v1"
    files = verified_fixture(source)
    if _LEGACY_LETTER_ROOT is None:
        _LEGACY_LETTER_ROOT = Path(tempfile.mkdtemp(prefix="letter-v1-"))
        for name, raw in files.items():
            target = _LEGACY_LETTER_ROOT / name.removesuffix(".txt")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw)
    return _LEGACY_LETTER_ROOT / "letter-classification.trug.json"


_LEGACY_FAQ_ROOT = None


# AGENT developer SHALL IMPLEMENT FUNCTION legacy_faq_graph.
def legacy_faq_graph():
    """Verify every retained v1 byte; never rely on git history."""
    import tempfile

    from record_compare import verified_fixture

    global _LEGACY_FAQ_ROOT
    files = verified_fixture(Path(__file__).parent / "fixtures/pr15-faq-v1")
    if _LEGACY_FAQ_ROOT is None:
        _LEGACY_FAQ_ROOT = Path(tempfile.mkdtemp(prefix="faq-v1-"))
        for name, raw in files.items():
            target = _LEGACY_FAQ_ROOT / name.removesuffix(".txt")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw)
    return _LEGACY_FAQ_ROOT / "faq-answer.trug.json"


_LEGACY_DEVELOPMENT_ROOT = None


# AGENT developer SHALL IMPLEMENT FUNCTION legacy_development_graph.
def legacy_development_graph():
    """Manifest-verified retained v1 development material; no git history."""
    import tempfile

    from record_compare import verified_fixture

    global _LEGACY_DEVELOPMENT_ROOT
    files = verified_fixture(Path(__file__).parent / "fixtures/pr16-development-v1")
    if _LEGACY_DEVELOPMENT_ROOT is None:
        _LEGACY_DEVELOPMENT_ROOT = Path(tempfile.mkdtemp(prefix="development-v1-"))
        for name, raw in files.items():
            target = _LEGACY_DEVELOPMENT_ROOT / name.removesuffix(".txt")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw)
    return _LEGACY_DEVELOPMENT_ROOT / "development-orchestration.trug.json"


# AGENT developer SHALL IMPLEMENT FUNCTION pytest_sessionfinish.
def pytest_sessionfinish(session, exitstatus):
    """Remove successful repo-local test scratch before make's compliance scan.

    Container scratch lives outside the checkout. A caller selecting .test-container
    or .tmp-pr16
    as TMPDIR otherwise leaves generated test rails inside the source scan.
    Failed sessions retain their scratch for diagnosis. No source is excluded.
    """
    import os

    if exitstatus != 0:
        return
    configured = os.environ.get("TMPDIR")
    if not configured:
        return
    scratch = Path(configured).resolve()
    repository = Path(__file__).resolve().parents[1]
    repository_scratch = (
        repository / ".test-container",
        repository / ".tmp-pr16",
        repository / ".tmp-pr18",
        repository / ".tmp-s3-pr2",
        repository / ".tmp-s3-pr4",
        repository / ".tmp-s3-pr6",
        repository / ".tmp-s3-pr7",
        repository / ".tmp-s3-pr8",
    )
    if not any(scratch.is_relative_to(root) for root in repository_scratch):
        return
    global _LEGACY_LETTER_ROOT, _LEGACY_FAQ_ROOT, _LEGACY_DEVELOPMENT_ROOT
    targets = [session.config._tmp_path_factory.getbasetemp()]
    if _LEGACY_LETTER_ROOT is not None:
        targets.append(_LEGACY_LETTER_ROOT)
    if _LEGACY_FAQ_ROOT is not None:
        targets.append(_LEGACY_FAQ_ROOT)
    if _LEGACY_DEVELOPMENT_ROOT is not None:
        targets.append(_LEGACY_DEVELOPMENT_ROOT)
    for target in targets:
        target = Path(target)
        if not target.is_relative_to(scratch) or target.is_symlink():
            continue
        for directory, dirs, files in os.walk(target):
            Path(directory).chmod(0o700)
            for name in dirs:
                member = Path(directory) / name
                if not member.is_symlink():
                    member.chmod(0o700)
            for name in files:
                member = Path(directory) / name
                if not member.is_symlink():
                    member.chmod(0o600)
        shutil.rmtree(target)
    _LEGACY_LETTER_ROOT = None
    _LEGACY_FAQ_ROOT = None
    _LEGACY_DEVELOPMENT_ROOT = None
