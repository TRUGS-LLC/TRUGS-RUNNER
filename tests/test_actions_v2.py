# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""PR2 declaration/capture acceptance; predicate semantics belong to PR3."""

import json
from pathlib import Path

import pytest

from executable_trug import process, rail, snapshot
from executable_trug.actions import SURFACE_FIELDS
from executable_trug.identity import bytes_sha256
from executable_trug.program import ProgramError, load_program
from executable_trug.record import read_record
from executable_trug.record_schema import RecordError


# AGENT developer SHALL IMPLEMENT FUNCTION action_fixture.
def action_fixture(root, kind="program"):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)

    def node(identity, noun, properties):
        return {
            "id": identity,
            "type": noun,
            "properties": properties,
            "parent_id": "root",
            "contains": [],
            "metric_level": "BASE_" + noun,
            "dimension": "control",
        }

    surface = {
        "model": "offline-model" if kind == "model" else None,
        "harness": None,
        "environment": "host",
        "environment_requirement": "needs",
        "files": ["file"],
        "skills": ["skill"],
        "instruction_files": ["prompt"],
        "memory": [],
        "tools": [],
        "bindings": ["bind-data", "bind-state", "bind-input"],
    }
    nodes = [
        node(
            "root",
            "PIPELINE",
            {
                "entry": "act",
                "actor": "actor",
                "max_steps": 5,
                "state": {"count": 0},
                "state_rules": {
                    "count": {"schema": {"type": "integer"}, "merge": "replace"}
                },
                "step_protocol_version": 2,
            },
        ),
        node("actor", "PARTY", {}),
        node(
            "act",
            "PARTY",
            {
                "kind": "decision" if kind == "person" else "observation",
                "action_kind": kind,
                "gate_id": "gate",
                "command_surface": surface,
            },
        ),
        node("done", "PARTY", {"kind": "terminal"}),
        node(
            "gate",
            "DATA",
            {
                "route_gate": {
                    "cases": [
                        {
                            "id": "case",
                            "outcome": "done",
                            "edge": "route",
                            "predicate": {"otherwise": True},
                        }
                    ]
                }
            },
        ),
        node("input", "RECORD", {}),
        node("state", "RECORD", {}),
    ]
    nodes[0]["parent_id"] = None
    raw = (
        json.dumps({"action_id": "act", "action_kind": kind}).encode()
        if kind in {"model", "person"}
        else b'print("invoked")\n'
    )
    for identity, data, noun in [
        ("endpoint", raw, "ENDPOINT"),
        ("file", b'{"value":7}', "DATA"),
        ("skill", b"skill instructions", "DATA"),
        ("prompt", b"prompt instructions", "DATA"),
    ]:
        path = identity + (
            ".json"
            if identity == "endpoint" and kind in {"model", "person"}
            else ".txt"
        )
        (root / path).write_bytes(data)
        nodes.append(node(identity, noun, {"path": path, "digest": bytes_sha256(data)}))
    nodes[0]["contains"] = [n["id"] for n in nodes[1:]]
    edges = [
        {"from_id": "actor", "to_id": "endpoint", "relation": "MAY"},
        {"from_id": "act", "to_id": "endpoint", "relation": "TO"},
        {
            "id": "route",
            "from_id": "act",
            "to_id": "done",
            "relation": "ROUTES",
            "properties": {"on": "done"},
        },
    ]
    for identity, source, category, path in [
        ("bind-data", "file", "data", ["value"]),
        ("bind-state", "state", "state", ["count"]),
        ("bind-input", "input", "run_input", []),
    ]:
        edges.append(
            {
                "id": identity,
                "from_id": source,
                "to_id": "act",
                "relation": "BINDS",
                "properties": {"name": category, "source": category, "path": path},
            }
        )
    document = {
        "name": "v2-fixture",
        "version": "1.0.0",
        "type": "PROJECT",
        "dimension": "control",
        "dimensions": {"control": {"description": "fixture"}},
        "nodes": nodes,
        "edges": edges,
    }
    if kind == "model":
        # PR10: this shared declaration fixture must be an admissible model.
        # Check the whole result and every possible state write independently.
        nodes[4]["properties"]["route_gate"]["cases"][0]["predicate"] = {
            "all": [
                {
                    "field_equals": {
                        "left": {"source": "result", "path": []},
                        "right": {"source": "input", "path": ["data"]},
                    }
                },
                {
                    "field_equals": {
                        "left": {"source": "post_state", "path": []},
                        "right": {"source": "pre_state", "path": []},
                    }
                },
            ]
        }
    entry = root / "rail.json"
    write_action(entry, document)
    return entry, root, document


def write_action(path, document):
    path.write_text(json.dumps(document), encoding="utf-8")


def action_properties(document):
    return next(n["properties"] for n in document["nodes"] if n["id"] == "act")


# AGENT SHALL VALIDATE RECORD test_one_action_gate_endpoint_and_closed_surface.
@pytest.mark.parametrize(
    "fault",
    [
        None,
        "missing-gate",
        "duplicate-gate",
        "terminal-action",
        "unknown-field",
        *["missing-" + f for f in sorted(SURFACE_FIELDS)],
        "null-endpoint",
        "duplicate-endpoint",
        "missing-action",
        "duplicate-case",
        "wrong-edge",
        "unclaimed-binding",
    ],
)
def test_one_action_gate_endpoint_and_closed_surface(tmp_path, fault):
    entry, root, document = action_fixture(tmp_path)
    p = action_properties(document)
    if fault == "missing-gate":
        p.pop("gate_id")
    elif fault == "duplicate-gate":
        extra = json.loads(
            json.dumps(next(n for n in document["nodes"] if n["id"] == "act"))
        )
        extra["id"] = "extra"
        extra["properties"]["command_surface"]["bindings"] = []
        document["nodes"].append(extra)
        document["nodes"][0]["contains"].append("extra")
        next(e for e in document["edges"] if e.get("id") == "route")["to_id"] = "extra"
        document["edges"].extend(
            [
                {"from_id": "extra", "to_id": "endpoint", "relation": "TO"},
                {
                    "id": "route",
                    "from_id": "extra",
                    "to_id": "done",
                    "relation": "ROUTES",
                    "properties": {"on": "done"},
                },
            ]
        )
    elif fault == "terminal-action":
        next(n for n in document["nodes"] if n["id"] == "done")["properties"][
            "action_kind"
        ] = "program"
    elif fault == "unknown-field":
        p["command_surface"]["implicit"] = True
    elif fault and fault.startswith("missing-") and fault != "missing-action":
        p["command_surface"].pop(fault.removeprefix("missing-"))
    elif fault == "null-endpoint":
        document["edges"] = [e for e in document["edges"] if e["relation"] != "TO"]
    elif fault == "duplicate-endpoint":
        document["edges"].append(
            {"from_id": "act", "to_id": "endpoint", "relation": "TO"}
        )
    elif fault == "missing-action":
        p.pop("action_kind")
    elif fault == "duplicate-case":
        gate = next(n for n in document["nodes"] if n["id"] == "gate")["properties"][
            "route_gate"
        ]
        gate["cases"].append(dict(gate["cases"][0]))
    elif fault == "wrong-edge":
        next(n for n in document["nodes"] if n["id"] == "gate")["properties"][
            "route_gate"
        ]["cases"][0]["edge"] = "absent"
    elif fault == "unclaimed-binding":
        p["command_surface"]["bindings"] = []
    write_action(entry, document)
    if fault:
        with pytest.raises(ProgramError) as caught:
            load_program(entry, root, actions_v2=True)
        assert caught.value.evidence is not None
        assert caught.value.evidence.check.startswith(("action_", "unsupported_"))
        assert caught.value.evidence.expected is not None
    else:
        compiled = load_program(entry, root, actions_v2=True)
        action = compiled.nodes["act"].action
        assert compiled.step_protocol_version == 2
        assert action.endpoint == compiled.nodes["act"].capability == "endpoint"
        assert action.gate_id == "gate"
        assert action.gate["cases"][0]["edge"] == "route"
        assert action.command_surface == p["command_surface"]
        assert [b["id"] for b in action.bindings] == p["command_surface"]["bindings"]
        assert action.definitions["endpoint"] == (root / "endpoint.txt").read_bytes()


# AGENT SHALL VALIDATE RECORD test_model_person_descriptor_matches_captured_bytes.
@pytest.mark.parametrize("kind", ["model", "person"])
@pytest.mark.parametrize(
    "fault",
    [
        None,
        "id",
        "kind",
        "bad-pin",
        "missing",
        "executable",
        "not-json",
        "duplicate-key",
    ],
)
def test_model_person_descriptor_matches_captured_bytes(tmp_path, kind, fault):
    entry, root, document = action_fixture(tmp_path, kind)
    endpoint = next(n for n in document["nodes"] if n["id"] == "endpoint")["properties"]
    path = root / endpoint["path"]
    original = path.read_bytes()
    if fault in {"id", "kind"}:
        value = json.loads(original)
        value["action_" + fault] = "wrong"
        path.write_text(json.dumps(value))
    elif fault == "bad-pin":
        path.write_bytes(original + b" ")
    elif fault == "missing":
        path.unlink()
    elif fault == "executable":
        path.chmod(0o755)
    elif fault == "not-json":
        path.write_bytes(b"no JSON")
    elif fault == "duplicate-key":
        path.write_bytes(b'{"action_id":"wrong",' + original[1:])
    if fault not in {"bad-pin", "missing"}:
        endpoint["digest"] = bytes_sha256(path.read_bytes())
    write_action(entry, document)
    if fault:
        with pytest.raises(ProgramError) as caught:
            load_program(entry, root, actions_v2=True)
        assert caught.value.evidence is not None
        assert caught.value.evidence.check in {
            "action_descriptor",
            "dependency_pin",
            "dependency_type",
            "dependency_read",
        }
    else:
        candidate = snapshot.capture_snapshot(
            entry, root, root / "store", actions_v2=True
        )
        published = snapshot.publish_snapshot(candidate)
        compiled = snapshot.readmit_snapshot(
            published.snapshot_store, published.snapshot_id, actions_v2=True
        ).programs["rail.json"]
        action = compiled.nodes["act"].action
        assert action.command_surface["harness"] is None
        assert action.definitions["endpoint"] == original
        assert compiled.capabilities["endpoint"].digest == bytes_sha256(original)
        assert not (published.tree / endpoint["path"]).stat().st_mode & 0o111
        assert compiled.nodes["act"].is_decision() == (kind == "person")


# AGENT SHALL VALIDATE RECORD test_surface_definition_closure_is_captured.
def test_surface_definition_closure_is_captured(tmp_path, monkeypatch):
    entry, root, document = action_fixture(tmp_path)
    selected = {
        n["id"]: (root / n["properties"]["path"]).read_bytes()
        for n in document["nodes"]
        if "path" in n["properties"]
    }
    read = snapshot._read_source

    def edit_after_read(base, relative):
        value = read(base, relative)
        (base / relative).write_bytes(b"edited installation")
        return value

    monkeypatch.setattr(snapshot, "_read_source", edit_after_read)
    candidate = snapshot.capture_snapshot(entry, root, root / "store", actions_v2=True)
    published = snapshot.publish_snapshot(candidate)
    expected_paths = {
        "rail.json",
        "endpoint.txt",
        "file.txt",
        "skill.txt",
        "prompt.txt",
    }
    assert {f["path"] for f in published.manifest["files"]} == expected_paths
    action = published.programs["rail.json"].nodes["act"].action
    assert dict(action.definitions) == selected
    assert (
        snapshot.readmit_snapshot(
            published.snapshot_store, published.snapshot_id, actions_v2=True
        )
        .programs["rail.json"]
        .nodes["act"]
        .action
        == action
    )
    assert all(
        (root / path).read_bytes() == b"edited installation" for path in expected_paths
    )


# AGENT SHALL VALIDATE RECORD test_later_stage_actions_refused_before_intent.
@pytest.mark.parametrize("kind", ["child", "fan_out", "agent_program"])
@pytest.mark.parametrize("alias", [False, True])
def test_later_stage_actions_refused_before_intent(tmp_path, monkeypatch, kind, alias):
    entry, root, document = action_fixture(tmp_path)
    if alias:
        next(n for n in document["nodes"] if n["id"] == "endpoint")["properties"][
            "runner_operation"
        ] = kind
    else:
        action_properties(document)["action_kind"] = kind
    write_action(entry, document)
    with pytest.raises(ProgramError) as caught:
        load_program(entry, root, actions_v2=True)
    assert caught.value.evidence.check == "unsupported_feature"
    # Select only declaration compilation through the internal fixture. Failed
    # start must cite this later-stage refusal, rather than blanket v1 rejection.
    from functools import partial

    monkeypatch.setattr(
        snapshot,
        "capture_snapshot",
        partial(snapshot.capture_snapshot, actions_v2=True),
    )
    calls = []
    monkeypatch.setattr(process, "collect_process", lambda *a, **kw: calls.append(True))
    run = root / "run"
    with pytest.raises(RecordError) as failed:
        rail.start(entry, root, "", run, snapshot_store=root / "store")
    assert failed.value.reason == "snapshot_start_refused"
    view = read_record(run)
    assert len(view.entries) == 1
    assert view.entries[0]["kind"] == "failed_start"
    assert view.entries[0]["data"]["detail_ref"]["codec"] == "json-utf8-v1"
    detail = failed.value.evidence["detail"]
    assert detail["check"] == "unsupported_feature"
    assert detail["relative_path"].endswith(
        "/runner_operation" if alias else "/action_kind"
    )
    assert detail["expected"] is not None
    assert not calls


# AGENT developer SHALL IMPLEMENT FUNCTION run_pr2_mutations.
def run_pr2_mutations():
    """Executable mutation evidence: python tests/test_actions_v2.py --mutations.

    Copies source/tests (excluding unused archived fixtures) into disposable directories. Each positive control must
    pass before its paired mechanism is disabled. A killed mutation must report
    an assertion failure, rather than an import/collection/syntax error. The
    checked-out candidate is never modified. Logs remain under the reported root.
    """
    import os
    import shutil
    import subprocess
    import sys
    import tempfile

    repo = Path(__file__).resolve().parents[1]
    scratch = Path(tempfile.mkdtemp(prefix="pr2-mutations-"))
    declaration = "test_one_action_gate_endpoint_and_closed_surface"
    descriptor = "test_model_person_descriptor_matches_captured_bytes"
    later = "test_later_stage_actions_refused_before_intent"
    mutations = [
        (
            "missing-gate-default",
            declaration,
            [
                (
                    "actions.py",
                    'gate_id = p.get("gate_id")',
                    'gate_id = p.get("gate_id", "gate")',
                )
            ],
        ),
        (
            "duplicate-endpoint",
            declaration,
            [("actions.py", "if len(endpoints) != 1:", "if not endpoints:")],
        ),
        (
            "terminal-action",
            declaration,
            [
                (
                    "actions.py",
                    'if action_fields & p.keys() or continuations_of(node["id"], edges):',
                    'if continuations_of(node["id"], edges):',
                )
            ],
        ),
        (
            "unknown-surface-field",
            declaration,
            [
                (
                    "actions.py",
                    "set(surface) != SURFACE_FIELDS",
                    "not SURFACE_FIELDS <= set(surface)",
                )
            ],
        ),
        (
            "descriptor-id",
            descriptor,
            [("actions.py", 'descriptor.get("action_id") != node["id"]', "False")],
        ),
        (
            "descriptor-kind",
            descriptor,
            [("actions.py", 'descriptor.get("action_kind") != kind', "False")],
        ),
        (
            "synthetic-endpoint-digest",
            descriptor,
            [
                (
                    "program.py",
                    'digest=str(properties["digest"]),',
                    "digest=bytes_sha256(node_id.encode()),",
                )
            ],
        ),
        (
            "installed-definition-substitution",
            "test_surface_definition_closure_is_captured",
            [
                (
                    "snapshot.py",
                    '                    tree,\n                    **({"actions_v2": True} if actions_v2 else {}),',
                    '                    root,\n                    **({"actions_v2": True} if actions_v2 else {}),',
                )
            ],
        ),
        (
            "native-program-alias",
            later,
            [("admission.py", '        "runner_operation",\n', "")],
        ),
    ]
    # Admit each later kind on the ordinary v2 program path, disabling both
    # stage screening and the compiler's supported-kind check for that kind.
    for kind in ("child", "fan_out", "agent_program"):
        mutations.append(
            (
                "admit-" + kind,
                later,
                [
                    (
                        "actions.py",
                        'frozenset({"tool", "program", "model", "person"})',
                        'frozenset({"tool", "program", "model", "person", "'
                        + kind
                        + '"})',
                    ),
                    (
                        "admission.py",
                        '{"tool", "program", "model", "person"}',
                        '{"tool", "program", "model", "person", "' + kind + '"}',
                    ),
                ],
            )
        )
    mutations.extend(
        [
            (
                "binding-id-collision",
                "test_repair_binding_collision",
                [
                    ("actions.py", ") != len(edge_ids):", ") > len(edge_ids):"),
                    (
                        "actions.py",
                        "used_bindings.add(id(e))",
                        "used_bindings.add(binding_id)",
                    ),
                    (
                        "actions.py",
                        "id(e) not in used_bindings",
                        'e.get("id") not in used_bindings',
                    ),
                ],
            ),
            (
                "predicate-grammar",
                "test_repair_predicate_refusal",
                [
                    (
                        "actions.py",
                        '    """Validate serialization only; captured references are pinned below."""',
                        '    """Validate serialization only; captured references are pinned below."""\n    return',
                    )
                ],
            ),
            (
                "writable-artifact-declaration",
                "test_repair_run_artifact_files",
                [
                    (
                        "actions.py",
                        'elif isinstance(member, dict) and set(member) == {"run_artifact", "path"}:',
                        "elif False:",
                    )
                ],
            ),
            (
                "captured-descriptor-mode",
                "test_repair_capture_executable_descriptor",
                [
                    (
                        "snapshot.py",
                        '(tree / path).chmod(0o700 if metadata["executable"] else 0o600)',
                        "(tree / path).chmod(0o600)",
                    )
                ],
            ),
            (
                "refusal-citation-translation",
                "test_repair_stored_refusal_citations",
                [
                    (
                        "snapshot.py",
                        "citations=evidence.citations if evidence is not None else (),",
                        "citations=(),",
                    )
                ],
            ),
        ]
    )
    mutations.extend(
        [
            (
                "v2-dependency-citations",
                "test_repair_pinned_definition_refusal_citations",
                [
                    (
                        "admission.py",
                        "if isinstance(violation, AdmissionViolation) and not violation.citations:",
                        "if False:",
                    ),
                    (
                        "program.py",
                        "            if actions_v2:",
                        "            if False:",
                    ),
                ],
            ),
            (
                "v2-capture-citations",
                "test_repair_pinned_definition_refusal_citations",
                [
                    (
                        "snapshot.py",
                        "if actions_v2 and not exc.citations:",
                        "if False:",
                    ),
                    (
                        "snapshot.py",
                        "        if actions_v2:\n            exc.citations = tuple(dict.fromkeys(exc.citations + V2_CITATIONS))\n        exc.candidate = known",
                        "        exc.candidate = known",
                    ),
                ],
            ),
        ]
    )
    mutations.extend(
        [
            (
                "entry-root-model-default",
                "test_cycle2_model_root",
                [
                    (
                        "actions.py",
                        'default = roots[0]["properties"].get("default_model")',
                        'default = next(n for n in nodes if n.get("parent_id") is None)["properties"].get("default_model")',
                    ),
                ],
            ),
            (
                "publication-boundary-citations",
                "test_cycle2_refusal_citations or test_cycle2_stored_refusal",
                [
                    (
                        "snapshot.py",
                        "        if candidate.actions_v2:\n            exc.citations = tuple(dict.fromkeys(exc.citations + V2_CITATIONS))",
                        "        if False:\n            exc.citations = ()",
                    ),
                ],
            ),
            (
                "readmission-boundary-citations",
                "test_cycle2_refusal_citations",
                [
                    (
                        "snapshot.py",
                        "        if actions_v2:\n            exc.citations = tuple(dict.fromkeys(exc.citations + V2_CITATIONS))\n        raise exc.with_context(",
                        "        raise exc.with_context(",
                    ),
                ],
            ),
            (
                "fallback-evidence-preservation",
                "test_cycle2_refusal_citations",
                [
                    (
                        "snapshot.py",
                        'evidence = getattr(exc, "evidence", None) if actions_v2 else None',
                        "evidence = None",
                    ),
                ],
            ),
            (
                "program-boundary-citations",
                "test_cycle2_refusal_citations",
                [
                    (
                        "program.py",
                        "citations=V2_CITATIONS if actions_v2 else (),",
                        "citations=(),",
                    ),
                ],
            ),
        ]
    )
    results = []
    for name, test, edits in mutations:
        copy = scratch / name
        copy.mkdir()
        for directory in ("src", "tests", "examples", ".github"):
            shutil.copytree(
                repo / directory,
                copy / directory,
                ignore=shutil.ignore_patterns(
                    "__pycache__", ".pytest_cache", "fixtures"
                ),
            )
        for file in ("pyproject.toml", "Makefile"):
            shutil.copyfile(repo / file, copy / file)
        env = dict(
            os.environ, PYTHONPATH=str(copy / "src"), PYTHONDONTWRITEBYTECODE="1"
        )
        command = [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "tests/test_actions_v2.py",
            "-k",
            test,
            "--basetemp=" + str(copy / "temp"),
        ]
        control = subprocess.run(
            command, cwd=copy, env=env, capture_output=True, text=True, check=False
        )
        (scratch / (name + ".control.log")).write_text(control.stdout + control.stderr)
        if control.returncode != 0:
            raise RuntimeError(f"positive control failed: {name}; {scratch}")
        for file, before, after in edits:
            path = copy / "src/executable_trug" / file
            text = path.read_text()
            if text.count(before) != 1:
                raise RuntimeError(
                    f"mutation target not unique: {name}/{file}; {scratch}"
                )
            path.write_text(text.replace(before, after))
        mutant = subprocess.run(
            command, cwd=copy, env=env, capture_output=True, text=True, check=False
        )
        output = mutant.stdout + mutant.stderr
        (scratch / (name + ".mutant.log")).write_text(output)
        killed = (
            mutant.returncode == 1
            and "FAILED tests/test_actions_v2.py::" in output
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
    (scratch / "report.json").write_text(
        json.dumps({"logs": str(scratch), "results": results}, indent=2)
    )
    print("Mutation logs: " + str(scratch), flush=True)
    return 0 if all(r["killed"] for r in results) else 1


# AGENT SHALL VALIDATE RECORD surface SUBJECT_TO INTERFACE definition_closure.
@pytest.mark.parametrize(
    "field", ["files", "skills", "instruction_files", "tools", "harness"]
)
def test_all_surface_definitions_require_real_pins(tmp_path, field):
    entry, root, document = action_fixture(tmp_path)
    surface = action_properties(document)["command_surface"]
    surface[field] = "skill" if field == "harness" else ["skill"]
    write_action(entry, document)
    admitted = load_program(entry, root, actions_v2=True)
    assert admitted.nodes["act"].action.definitions["skill"] == b"skill instructions"
    surface[field] = "absent" if field == "harness" else ["absent"]
    write_action(entry, document)
    with pytest.raises(ProgramError) as caught:
        load_program(entry, root, actions_v2=True)
    assert caught.value.evidence.check == "action_surface"
    assert caught.value.evidence.observed == "absent"


# AGENT SHALL VALIDATE RECORD bindings SUBJECT_TO INTERFACE closed_declarations.
@pytest.mark.parametrize(
    "fault",
    [
        None,
        "empty",
        "unknown-source",
        "duplicate-name",
        "negative-path",
        "missing-edge",
        "unbound-data",
        "missing-version",
    ],
)
def test_bindings_and_protocol_are_explicit_declarations(tmp_path, fault):
    entry, root, document = action_fixture(tmp_path)
    binding = next(e for e in document["edges"] if e.get("id") == "bind-state")
    if fault == "empty":
        action_properties(document)["command_surface"]["bindings"] = []
        document["edges"] = [e for e in document["edges"] if e["relation"] != "BINDS"]
    elif fault == "unknown-source":
        binding["properties"]["source"] = "live_evidence"
    elif fault == "duplicate-name":
        binding["properties"]["name"] = "data"
    elif fault == "negative-path":
        binding["properties"]["path"] = [-1]
    elif fault == "missing-edge":
        action_properties(document)["command_surface"]["bindings"].append("absent")
    elif fault == "unbound-data":
        next(e for e in document["edges"] if e.get("id") == "bind-data")["from_id"] = (
            "gate"
        )
    elif fault == "missing-version":
        document["nodes"][0]["properties"].pop("step_protocol_version")
    write_action(entry, document)
    if fault not in {None, "empty"}:
        with pytest.raises(ProgramError) as caught:
            load_program(entry, root, actions_v2=True)
        assert caught.value.evidence.check in {
            "action_binding",
            "action_surface",
            "action_version",
        }
        assert caught.value.evidence.expected is not None
    else:
        action = load_program(entry, root, actions_v2=True).nodes["act"].action
        assert len(action.bindings) == (0 if fault == "empty" else 3)


# AGENT SHALL VALIDATE RECORD model SUBJECT_TO INTERFACE declared_selection.
def test_model_default_is_explicit_and_other_actions_have_no_model(tmp_path):
    entry, root, document = action_fixture(tmp_path, "model")
    surface = action_properties(document)["command_surface"]
    surface["model"] = None
    document["nodes"][0]["properties"]["default_model"] = "declared-default"
    write_action(entry, document)
    assert (
        load_program(entry, root, actions_v2=True)
        .nodes["act"]
        .action.command_surface["model"]
        == "declared-default"
    )
    document["nodes"][0]["properties"].pop("default_model")
    write_action(entry, document)
    with pytest.raises(ProgramError) as caught:
        load_program(entry, root, actions_v2=True)
    assert caught.value.evidence.check == "action_surface"
    entry, root, document = action_fixture(tmp_path / "program", "program")
    action_properties(document)["command_surface"]["model"] = "undeclared-call"
    write_action(entry, document)
    with pytest.raises(ProgramError) as caught:
        load_program(entry, root, actions_v2=True)
    assert caught.value.evidence.check == "action_surface"


# AGENT developer SHALL VALIDATE RECORD binding_collision.
@pytest.mark.parametrize("relation", ["BINDS", "MAY"])
def test_repair_binding_collision(tmp_path, relation):
    entry, root, document = action_fixture(tmp_path)
    edge = dict(next(e for e in document["edges"] if e.get("id") == "bind-data"))
    edge.update(to_id="done", relation=relation, properties={"unknown": True})
    document["edges"].append(edge)
    write_action(entry, document)
    with pytest.raises(ProgramError) as caught:
        load_program(entry, root, actions_v2=True)
    assert caught.value.evidence.check == "action_binding"


SOURCES = [
    "result",
    "pre_state",
    "post_state",
    "input",
    "person_input",
    "runner_evidence",
]


def predicate_fixture(document, predicate):
    next(n for n in document["nodes"] if n["id"] == "gate")["properties"]["route_gate"][
        "cases"
    ][0]["predicate"] = predicate


# AGENT developer SHALL VALIDATE RECORD predicate_serialization.
@pytest.mark.parametrize("source", SOURCES)
@pytest.mark.parametrize(
    "form", ["equals", "field_equals", "in", "present", "schema_valid", "all"]
)
@pytest.mark.parametrize("reference", [False, True])
def test_repair_predicate_roundtrip(tmp_path, source, form, reference):
    entry, root, document = action_fixture(
        tmp_path, "person" if source == "person_input" else "program"
    )
    # PR3 resolves declarations: preserve all forms/sources, but name actual
    # state, bound-input and runner fields instead of PR2's opaque placeholder.
    path = {
        "pre_state": ["count"],
        "post_state": ["count"],
        "input": ["data"],
        "runner_evidence": ["completed_rounds"],
    }.get(source, ["field", 0])
    field = {"source": source, "path": path}
    literal = {"equals": 7, "in": [], "schema_valid": {"type": "integer"}}
    if form == "present":
        predicate = {form: field}
    elif form == "field_equals":
        predicate = {form: {"left": field, "right": {"source": "input", "path": []}}}
    elif form == "all":
        predicate = {
            form: [
                {"present": field},
                {"equals": {"field": field, "constant": {"value": 7}}},
            ]
        }
    else:
        key = {"equals": "constant", "in": "set", "schema_valid": "schema"}[form]
        value = (
            {"definition": "file", "path": ["value"]}
            if reference
            else {"value": literal[form]}
        )
        predicate = {form: {"field": field, key: value}}
    if reference and form in literal:
        raw = json.dumps({"payload": [literal[form]]}).encode()
        (root / "predicate-value.json").write_bytes(raw)
        definition = dict(next(n for n in document["nodes"] if n["id"] == "file"))
        definition.update(
            id="predicate-value",
            properties={"path": "predicate-value.json", "digest": bytes_sha256(raw)},
        )
        document["nodes"].append(definition)
        document["nodes"][0]["contains"].append("predicate-value")
        predicate[form][key] = {"definition": "predicate-value", "path": ["payload", 0]}
    predicate_fixture(document, predicate)
    write_action(entry, document)
    candidate = snapshot.capture_snapshot(entry, root, root / "store", actions_v2=True)
    published = snapshot.publish_snapshot(candidate)
    action = (
        snapshot.readmit_snapshot(
            published.snapshot_store, published.snapshot_id, actions_v2=True
        )
        .programs["rail.json"]
        .nodes["act"]
        .action
    )
    assert action.gate["cases"][0]["predicate"] == predicate
    assert action.definitions["file"] == b'{"value":7}'


BAD_PREDICATES = [
    {},
    {"fetch_network": {"url": "https://example.invalid"}},
    {"otherwise": False},
    {"otherwise": 1},
    {"present": {"source": "clock", "path": []}},
    {"present": {"source": "result", "path": [], "extra": 1}},
    {"present": {"source": "result", "path": [-1]}},
    {"present": {"source": "result", "path": [True]}},
    {"present": {"source": "result", "path": [""]}},
    {"present": {"source": "result"}},
    {"all": []},
    {"all": [{"otherwise": True}]},
    {"field_equals": {"left": {"source": "result", "path": []}}},
    {
        "equals": {
            "field": {"source": "result", "path": []},
            "constant": {"value": 7, "extra": 1},
        }
    },
    {
        "equals": {
            "field": {"source": "result", "path": []},
            "constant": {"definition": "absent", "path": []},
        }
    },
    {"in": {"field": {"source": "result", "path": []}, "set": {"value": 7}}},
    {
        "schema_valid": {
            "field": {"source": "result", "path": []},
            "schema": {"value": 7},
        }
    },
]


# AGENT developer SHALL VALIDATE RECORD unknown_predicate_refusal.
@pytest.mark.parametrize("predicate", BAD_PREDICATES)
def test_repair_predicate_refusal(tmp_path, predicate):
    entry, root, document = action_fixture(tmp_path)
    predicate_fixture(document, predicate)
    write_action(entry, document)
    with pytest.raises(ProgramError) as caught:
        load_program(entry, root, actions_v2=True)
    assert caught.value.evidence.check == "action_gate"


# AGENT developer SHALL VALIDATE RECORD run_artifact_declaration.
@pytest.mark.parametrize(
    "fault",
    [
        None,
        "parent",
        "absolute",
        "unknown",
        "collision",
        "duplicate",
        "path-duplicate",
        "dot",
        "backslash",
    ],
)
def test_repair_run_artifact_files(tmp_path, fault):
    entry, root, document = action_fixture(tmp_path)
    artifact = {"run_artifact": "report", "path": "reports/result.json"}
    files = action_properties(document)["command_surface"]["files"]
    files.append(artifact)
    if fault == "parent":
        artifact["path"] = "../outside"
    elif fault == "absolute":
        artifact["path"] = "/outside"
    elif fault == "dot":
        artifact["path"] = "reports/./result.json"
    elif fault == "backslash":
        artifact["path"] = "reports\\result.json"
    elif fault == "unknown":
        artifact["extra"] = True
    elif fault == "collision":
        artifact["run_artifact"] = "file"
    elif fault == "duplicate":
        files.append(dict(artifact, path="other.json"))
    elif fault == "path-duplicate":
        files.append(dict(artifact, run_artifact="other"))
    write_action(entry, document)
    if fault:
        with pytest.raises(ProgramError) as caught:
            load_program(entry, root, actions_v2=True)
        assert caught.value.evidence.check == "action_surface"
    else:
        published = snapshot.publish_snapshot(
            snapshot.capture_snapshot(entry, root, root / "store", actions_v2=True)
        )
        action = (
            snapshot.readmit_snapshot(
                published.snapshot_store, published.snapshot_id, actions_v2=True
            )
            .programs["rail.json"]
            .nodes["act"]
            .action
        )
        assert action.command_surface["files"] == files
        assert "report" not in action.definitions
        assert not (published.tree / artifact["path"]).exists()


# AGENT developer SHALL VALIDATE RECORD executable_descriptor_capture.
@pytest.mark.parametrize("kind", ["model", "person"])
def test_repair_capture_executable_descriptor(tmp_path, kind):
    entry, root, _document = action_fixture(tmp_path, kind)
    (root / "endpoint.json").chmod(0o755)
    with pytest.raises(snapshot.SnapshotError) as caught:
        snapshot.capture_snapshot(entry, root, root / "store", actions_v2=True)
    assert caught.value.check == "action_descriptor"
    assert caught.value.citations


# AGENT developer SHALL VALIDATE RECORD refusal_citations.
@pytest.mark.parametrize("kind", ["child", "fan_out", "agent_program"])
@pytest.mark.parametrize("alias", [False, True])
def test_repair_stored_refusal_citations(tmp_path, monkeypatch, kind, alias):
    from functools import partial

    from executable_trug.content import read_object

    entry, root, document = action_fixture(tmp_path)
    if alias:
        next(n for n in document["nodes"] if n["id"] == "endpoint")["properties"][
            "runner_operation"
        ] = kind
    else:
        action_properties(document)["action_kind"] = kind
    write_action(entry, document)
    with pytest.raises(ProgramError) as caught:
        load_program(entry, root, actions_v2=True)
    assert any("SPEC/" in c for c in caught.value.evidence.citations)
    assert any(
        "Only tool, program, model and person actions are supported" in c
        for c in caught.value.evidence.citations
    )
    monkeypatch.setattr(
        snapshot,
        "capture_snapshot",
        partial(snapshot.capture_snapshot, actions_v2=True),
    )
    calls = []
    monkeypatch.setattr(process, "collect_process", lambda *a, **kw: calls.append(True))
    run = root / "run"
    with pytest.raises(RecordError):
        rail.start(entry, root, "", run, snapshot_store=root / "store")
    view = read_record(run)
    assert [e["kind"] for e in view.entries] == ["failed_start"]
    detail = json.loads(read_object(run, view.entries[0]["data"]["detail_ref"]))
    assert any("SPEC/" in c for c in detail["citations"])
    assert any(
        "Only tool, program, model and person actions are supported" in c
        for c in detail["citations"]
    )
    if alias:
        assert "protocol 2" in detail["expected"]
    assert not calls


# AGENT developer SHALL VALIDATE RECORD pinned_refusal_citations.
@pytest.mark.parametrize("capture", [False, True])
@pytest.mark.parametrize("fault", ["bad-pin", "missing"])
def test_repair_pinned_definition_refusal_citations(tmp_path, capture, fault):
    entry, root, _document = action_fixture(tmp_path, "model")
    path = root / "endpoint.json"
    if fault == "bad-pin":
        path.write_bytes(path.read_bytes() + b" ")
    else:
        path.unlink()
    if capture:
        with pytest.raises(snapshot.SnapshotError) as caught:
            snapshot.capture_snapshot(entry, root, root / "store", actions_v2=True)
        citations = caught.value.citations
    else:
        with pytest.raises(ProgramError) as caught:
            load_program(entry, root, actions_v2=True)
        citations = caught.value.evidence.citations
    assert any("SPEC/" in citation for citation in citations)


# AGENT developer SHALL VALIDATE RECORD compiler_scope_citations.
@pytest.mark.parametrize("kind", ["child", "fan_out", "agent_program"])
def test_repair_compiler_scope_citations(tmp_path, kind):
    from executable_trug.actions import compile_actions
    from executable_trug.admission import AdmissionError

    _entry, _root, document = action_fixture(tmp_path)
    action_properties(document)["action_kind"] = kind
    with pytest.raises(AdmissionError) as caught:
        compile_actions(document)
    assert any("SPEC/" in c for c in caught.value.evidence.citations)
    assert any(
        "Only tool, program, model and person actions are supported" in c
        for c in caught.value.evidence.citations
    )


# AGENT developer SHALL VALIDATE RECORD entry_root_defaults.
@pytest.mark.parametrize("position", [0, -1])
@pytest.mark.parametrize("other_default", [None, "other-model"])
@pytest.mark.parametrize("rail_default", [None, "rail-model"])
@pytest.mark.parametrize("explicit", [None, "explicit-model"])
def test_cycle2_model_root(tmp_path, position, other_default, rail_default, explicit):
    entry, root, document = action_fixture(tmp_path, "model")
    action_properties(document)["command_surface"]["model"] = explicit
    if rail_default is not None:
        document["nodes"][0]["properties"]["default_model"] = rail_default
    unrelated = {
        "id": "unrelated",
        "type": "PARTY",
        "properties": {},
        "parent_id": None,
        "contains": [],
        "metric_level": "BASE_PARTY",
        "dimension": "control",
    }
    if other_default is not None:
        unrelated["properties"]["default_model"] = other_default
    document["nodes"].insert(position, unrelated)
    write_action(entry, document)
    expected = explicit or rail_default
    if expected is None:
        with pytest.raises(ProgramError) as caught:
            load_program(entry, root, actions_v2=True)
        assert caught.value.evidence.check == "action_surface"
        with pytest.raises(snapshot.SnapshotError):
            snapshot.capture_snapshot(entry, root, root / "store", actions_v2=True)
        return
    assert (
        load_program(entry, root, actions_v2=True)
        .nodes["act"]
        .action.command_surface["model"]
        == expected
    )
    candidate = snapshot.capture_snapshot(entry, root, root / "store", actions_v2=True)
    assert (
        candidate.programs["rail.json"].nodes["act"].action.command_surface["model"]
        == expected
    )
    published = snapshot.publish_snapshot(candidate)
    assert (
        published.programs["rail.json"].nodes["act"].action.command_surface["model"]
        == expected
    )
    readmitted = snapshot.readmit_snapshot(
        published.snapshot_store, published.snapshot_id, actions_v2=True
    )
    assert (
        readmitted.programs["rail.json"].nodes["act"].action.command_surface["model"]
        == expected
    )


# AGENT developer SHALL VALIDATE RECORD ambiguous_entry_roots.
def test_cycle2_ambiguous_root(tmp_path):
    from copy import deepcopy

    from executable_trug.actions import compile_actions
    from executable_trug.admission import AdmissionError

    _, _, document = action_fixture(tmp_path, "model")
    duplicate = deepcopy(document["nodes"][0])
    duplicate["id"] = "other-rail"
    document["nodes"].insert(0, duplicate)
    with pytest.raises(AdmissionError) as caught:
        compile_actions(document)
    assert caught.value.evidence.check == "action_version"
    assert caught.value.evidence.citations


# AGENT developer SHALL VALIDATE RECORD v2_boundary_evidence.
@pytest.mark.parametrize(
    "operation",
    [
        "publication",
        "readmission",
        "missing-pin",
        "late-compile",
        "source-read",
        "outside-source",
        "gated-path",
        "parse",
        "locator",
        "publication-fallback",
        "readmission-fallback",
        "capture-fallback",
        "deep-gate",
    ],
)
def test_cycle2_refusal_citations(tmp_path, monkeypatch, operation):
    from executable_trug import program
    from executable_trug.admission import AdmissionError, AdmissionViolation

    entry, root, document = action_fixture(tmp_path, "model")
    expected_check = None
    original_evidence = None
    if operation.endswith("fallback"):
        original_evidence = AdmissionViolation(
            "late declaration refusal",
            check="action_descriptor",
            relative_path="endpoint.json",
            expected="declaration",
            observed="changed",
            missing_or_unreadable="probe",
            citations=("Only tool, program, model and person actions are supported",),
        )

        def refuse(*args, **kwargs):
            raise AdmissionError("late declaration refusal", evidence=original_evidence)

        if operation == "capture-fallback":
            monkeypatch.setattr(snapshot, "_read_source", refuse)
        else:
            monkeypatch.setattr(snapshot, "_verify_path", refuse)
    if operation in {
        "publication",
        "readmission",
        "publication-fallback",
        "readmission-fallback",
    }:
        candidate = snapshot.capture_snapshot(
            entry, root, root / "store", actions_v2=True
        )
        if operation == "readmission":
            published = snapshot.publish_snapshot(candidate)
            target = published.tree / "endpoint.json"
        else:
            target = candidate.tree / "endpoint.json"
        if not operation.endswith("fallback"):
            target.chmod(0o600)
            target.write_bytes(target.read_bytes() + b" ")
            if operation == "readmission":
                target.chmod(0o444)
            expected_check = "file_size"
        with pytest.raises(snapshot.SnapshotError) as caught:
            if operation.startswith("publication"):
                snapshot.publish_snapshot(candidate)
            else:
                snapshot.readmit_snapshot(
                    root / "store",
                    published.snapshot_id
                    if operation == "readmission"
                    else "tci1-sha256-" + "0" * 64,
                    actions_v2=True,
                )
        evidence = caught.value
        if expected_check:
            assert evidence.relative_path == "tree/endpoint.json"
            assert evidence.observed == evidence.expected + 1
    elif operation in {"locator", "capture-fallback"}:
        with pytest.raises(snapshot.SnapshotError) as caught:
            if operation == "locator":
                snapshot.readmit_snapshot(root / "store", "bad", actions_v2=True)
            else:
                snapshot.capture_snapshot(entry, root, root / "store", actions_v2=True)
        evidence = caught.value
    else:
        if operation == "missing-pin":
            next(n for n in document["nodes"] if n["id"] == "endpoint")[
                "properties"
            ].pop("digest")
            write_action(entry, document)
        elif operation == "late-compile":
            original = program.compile_program

            def delete(*args, **kwargs):
                (root / "endpoint.json").unlink()
                return original(*args, **kwargs)

            monkeypatch.setattr(program, "compile_program", delete)
            expected_check = "rail_compile"
        elif operation == "source-read":
            entry.unlink()
            expected_check = "rail_read"
        elif operation == "outside-source":
            entry = root.parent / (root.name + "-missing.json")
            expected_check = "rail_read"
        elif operation == "gated-path":
            monkeypatch.setattr(
                program,
                "gates_of",
                lambda node_id, *a: (
                    ({"to_id": "file", "relation": "SUBJECT_TO"},)
                    if node_id == "act"
                    else ()
                ),
            )

            def refuse_path(*a, **kw):
                raise AdmissionError("late DATA path refusal")

            monkeypatch.setattr(program, "resolve_within", refuse_path)
            expected_check = "gated_data_path"
        elif operation == "parse":
            entry.write_bytes(b"{")
            expected_check = "rail_parse"
        elif operation == "deep-gate":
            # Stay under the JSON parser's limit while exceeding recursive grammar validation.
            from executable_trug.actions import compile_actions

            predicate = {"otherwise": True}
            for _ in range(1100):
                predicate = {"all": [predicate]}
            next(n for n in document["nodes"] if n["id"] == "gate")["properties"][
                "route_gate"
            ]["cases"][0]["predicate"] = predicate
            monkeypatch.setattr(
                program, "check_admission", lambda *a, **kw: compile_actions(document)
            )
            expected_check = "rail_admission"
        with pytest.raises(ProgramError) as caught:
            load_program(entry, root, actions_v2=True)
        evidence = caught.value.evidence
    assert evidence is not None
    if expected_check:
        assert evidence.check == expected_check
    if original_evidence is not None:
        for field in ("check", "expected", "observed", "missing_or_unreadable"):
            assert getattr(evidence, field) == getattr(original_evidence, field)
        assert "endpoint.json" in evidence.relative_path
        assert original_evidence.citations[0] in evidence.citations
    assert any("SPEC-261005" in c for c in evidence.citations)
    assert any("SPEC-261003-snapshot" in c for c in evidence.citations)


# AGENT developer SHALL VALIDATE RECORD stored_boundary_evidence.
@pytest.mark.parametrize("operation", ["publication", "missing-pin", "late-compile"])
def test_cycle2_stored_refusal(tmp_path, monkeypatch, operation):
    from functools import partial

    from executable_trug import program
    from executable_trug.content import read_object

    entry, root, document = action_fixture(tmp_path, "model")
    if operation == "missing-pin":
        next(n for n in document["nodes"] if n["id"] == "endpoint")["properties"].pop(
            "digest"
        )
        write_action(entry, document)
    elif operation == "late-compile":
        original = program.compile_program

        def delete(*args, **kwargs):
            (kwargs["definition_root"] / "endpoint.json").unlink()
            return original(*args, **kwargs)

        monkeypatch.setattr(program, "compile_program", delete)
    else:
        original = snapshot.publish_snapshot

        def edit(candidate):
            path = candidate.tree / "endpoint.json"
            path.write_bytes(path.read_bytes() + b" ")
            return original(candidate)

        monkeypatch.setattr(snapshot, "publish_snapshot", edit)
    monkeypatch.setattr(
        snapshot,
        "capture_snapshot",
        partial(snapshot.capture_snapshot, actions_v2=True),
    )
    run = root / "run"
    with pytest.raises(RecordError):
        rail.start(entry, root, "", run, snapshot_store=root / "store")
    view = read_record(run)
    assert [e["kind"] for e in view.entries] == ["failed_start"]
    detail = json.loads(read_object(run, view.entries[0]["data"]["detail_ref"]))
    assert (
        detail["check"]
        == {
            "publication": "file_size",
            "missing-pin": "rail_capture",
            "late-compile": "rail_compile",
        }[operation]
    )
    assert any("SPEC-261005" in c for c in detail["citations"])
    assert any("SPEC-261003-snapshot" in c for c in detail["citations"])


if __name__ == "__main__":
    import sys

    if sys.argv[1:] != ["--mutations"]:
        raise SystemExit("usage: python tests/test_actions_v2.py --mutations")
    raise SystemExit(run_pr2_mutations())
