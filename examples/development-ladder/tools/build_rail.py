"""Development only: emit and pin a fixed development rail."""

import argparse
import ast
import base64
import json
from pathlib import Path

from executable_trug.pin import pin_graph


# AGENT developer SHALL IMPLEMENT FUNCTION node.
def node(identity, noun, properties):
    return {
        "id": identity,
        "type": noun,
        "properties": properties,
        "parent_id": "programme",
        "contains": [],
        "metric_level": "BASE_" + noun,
        "dimension": "control",
    }


# AGENT developer SHALL IMPLEMENT FUNCTION field.
def field(source, *path):
    return {"source": source, "path": list(path)}


# AGENT developer SHALL IMPLEMENT FUNCTION same.
def same(a, b):
    return {"field_equals": {"left": a, "right": b}}


# AGENT developer SHALL IMPLEMENT FUNCTION constant.
def constant(a, value):
    return {"equals": {"field": a, "constant": {"value": value}}}


# AGENT developer SHALL IMPLEMENT FUNCTION report_in.
def report_in(definition):
    return {
        "in": {
            "field": field("result", "report"),
            "set": {"definition": definition, "path": ["measurements"]},
        }
    }


# AGENT developer SHALL IMPLEMENT FUNCTION exact_fields.
def exact_fields(operand, fields):
    return {
        "schema_valid": {
            "field": operand,
            "schema": {
                "value": {
                    "type": "object",
                    "required": list(fields),
                    "properties": {
                        name: {"type": kind} for name, kind in fields.items()
                    },
                    "additionalProperties": False,
                }
            },
        }
    }


# AGENT developer SHALL IMPLEMENT FUNCTION build.
def build(root, rung, pairs):
    if rung not in (1, 2, 3) or pairs < 1:
        raise ValueError("rung must be one, two or three, with a positive pair count")
    total = pairs if rung == 1 else 2 * pairs
    catalogue = json.loads((root / "candidates.json").read_text())
    for entry in catalogue["entries"].values():
        entry["length"] = len(base64.b64decode(entry["base64"], validate=True))
    (root / "candidates.json").write_text(
        json.dumps(catalogue, separators=(",", ":")) + "\n"
    )
    for name in ("candidates.json", "fixture-pack.json", "limits.json"):
        path = root / name
        path.write_text(
            json.dumps(json.loads(path.read_text()), separators=(",", ":")) + "\n"
        )
    pack = json.loads((root / "fixture-pack.json").read_text())
    tests = ast.parse(
        base64.b64decode(pack["files"]["tests/test_threetoe.py"]["base64"])
    )
    test_ids = sorted(
        "test_threetoe.ThreeToeAcceptanceTests." + n.name
        for n in ast.walk(tests)
        if isinstance(n, ast.FunctionDef) and n.name[:8] == "test_tt_"
    )
    measurements = [
        dict(
            {key: entry[key] for key in ("name", "sha256", "length")},
            summary=catalogue["summaries"][name],
            test_ids=test_ids,
            outcomes=[
                "FAIL"
                if identity in catalogue["summaries"][name]["failures"]
                else "ERROR"
                if identity in catalogue["summaries"][name]["errors"]
                else "ok"
                for identity in test_ids
            ],
            spec_sha256=pack["files"]["ThreeToe-plan.txt"]["sha256"],
            checks_sha256=pack["files"]["tests/test_threetoe.py"]["sha256"],
        )
        for name, entry in catalogue["entries"].items()
    ]
    for filename, names in (
        ("reports.json", {"P"}),
        ("failing-reports.json", {"T", "N"}),
    ):
        (root / filename).write_text(
            json.dumps(
                {"measurements": [row for row in measurements if row["name"] in names]},
                separators=(",", ":"),
            )
            + "\n"
        )
    cycles = root / "cycle-data.json"
    cycles.write_text(
        json.dumps(
            {
                "cycles": {str(i): i for i in range(1, total + 1)},
                "summaries": catalogue["summaries"],
                "failing_summaries": catalogue["failing_summaries"],
                "packets": {
                    str(i): [
                        dict(
                            {key: entry[key] for key in ("name", "sha256", "length")},
                            cycle=i,
                        )
                        for entry in catalogue["entries"].values()
                    ]
                    for i in range(1, total + 1)
                },
            },
            separators=(",", ":"),
        )
        + "\n"
    )
    slots = {
        f"{kind}_{i}": None
        for i in range(1, total + 1)
        for kind in ("candidate", "audit")
    }
    if rung >= 2:
        slots["feasibility_report"] = None
    nodes = [
        node(
            "programme",
            "PIPELINE",
            {
                "entry": "code1",
                "actor": "operator",
                "max_steps": 2 * total + (rung >= 2) + (rung == 3),
                "state": slots,
                "state_rules": {
                    k: {"schema": {"type": ["null", "object"]}, "merge": "replace"}
                    for k in slots
                },
                "step_protocol_version": 2,
            },
        ),
        node("operator", "PARTY", {}),
        node("input", "RECORD", {}),
        node("state", "RECORD", {}),
    ]
    nodes[0]["parent_id"] = None
    nodes.extend(
        node(t, "STAGE", {"kind": "terminal"})
        for t in (
            ("accepted", "invalid", "discussion_requested", "stopped", "denied")
            if rung == 3
            else ("accepted", "exhausted", "invalid")
        )
    )
    resources = {
        "code-endpoint": ("ENDPOINT", "code.py"),
        "audit-endpoint": ("ENDPOINT", "audit.py"),
        "protocol": ("DATA", "protocol.py"),
        "catalogue": ("DATA", "candidates.json"),
        "fixtures": ("DATA", "fixture-pack.json"),
        "cycles": ("DATA", "cycle-data.json"),
        "reports": ("DATA", "reports.json"),
        "failing-reports": ("DATA", "failing-reports.json"),
        "limits": ("DATA", "limits.json"),
        "manifest": ("DATA", "fixtures/manifest.json"),
        "raw-plan": ("DATA", "fixtures/ThreeToe-plan.txt"),
        "raw-tests": ("DATA", "fixtures/tests/test_threetoe.py"),
        "raw-game": ("DATA", "fixtures/tictactoe.py"),
    }
    if rung >= 2:
        resources["feasibility-endpoint"] = ("ENDPOINT", "feasibility.py")
    nodes.extend(node(k, t, {"path": p}) for k, (t, p) in resources.items())
    edges = [
        {"from_id": "operator", "to_id": k, "relation": "MAY"}
        for k, (kind, _) in resources.items()
        if kind == "ENDPOINT"
    ]
    common_files = [
        "protocol",
        "catalogue",
        "fixtures",
        "cycles",
        "reports",
        "failing-reports",
        "limits",
        "manifest",
        "raw-plan",
        "raw-tests",
        "raw-game",
    ]
    for i in range(1, total + 1):
        kinds = (
            ("feasibility", "code", "audit")
            if rung >= 2 and i == pairs + 1
            else ("code", "audit")
        )
        for kind in kinds:
            action = "feasibility" if kind == "feasibility" else f"{kind}{i}"
            bindings = [
                ("cycle", "cycles", "data", ["cycles", str(i)]),
                ("catalogue", "catalogue", "data", []),
            ]
            if kind == "feasibility":
                names = [f"audit{j}" for j in range(1, pairs + 1)]
                bindings = [
                    (name, "state", "state", [f"audit_{j}"])
                    for j, name in enumerate(names, 1)
                ]
                ready = [
                    exact_fields(
                        field("result"), {"audits": "object", "findings": "object"}
                    ),
                    exact_fields(
                        field("result", "audits"), dict.fromkeys(names, "object")
                    ),
                    exact_fields(
                        field("result", "findings"), dict.fromkeys(names, "object")
                    ),
                    same(field("result"), field("post_state", "feasibility_report")),
                ]
                for j, name in enumerate(names, 1):
                    ready += [
                        same(field("input", name), field("pre_state", f"audit_{j}")),
                        constant(field("input", name, "cycle"), j),
                        constant(field("input", name, "candidate", "cycle"), j),
                        same(field("result", "audits", name), field("input", name)),
                        exact_fields(
                            field("result", "findings", name),
                            {"candidate": "object", "failed_tests": "array"},
                        ),
                        same(
                            field("result", "findings", name, "candidate"),
                            field("input", name, "candidate", "identity"),
                        ),
                        same(
                            field("result", "findings", name, "failed_tests"),
                            field("input", name, "report", "summary", "failures"),
                        ),
                    ]
                cases = [
                    ("done", f"code{i}", {"all": ready}),
                    ("bad", "invalid", {"otherwise": True}),
                ]
            elif kind == "code":
                bindings.append(("schedule", "input", "run_input", ["schedule"]))
                if i > 1:
                    bindings.append(("previous", "state", "state", [f"audit_{i - 1}"]))
                ready = [
                    exact_fields(
                        field("result"),
                        {
                            "name": "string",
                            "base64": "string",
                            "sha256": "string",
                            "probe": "object",
                            "length": "integer",
                            "cycle": "integer",
                            "identity": "object",
                        },
                    ),
                    constant(field("input", "cycle"), i),
                    constant(field("result", "cycle"), i),
                    same(field("result"), field("post_state", f"candidate_{i}")),
                    {
                        "in": {
                            "field": field("result", "identity"),
                            "set": {
                                "definition": "cycles",
                                "path": ["packets", str(i)],
                            },
                        }
                    },
                ]
                ready += [
                    same(field("result", "identity", key), field("result", key))
                    for key in ("name", "sha256", "length", "cycle")
                ]
                if i > 1:
                    ready += [
                        same(
                            field("input", "previous"),
                            field("pre_state", f"audit_{i - 1}"),
                        ),
                        constant(field("input", "previous", "cycle"), i - 1),
                        constant(
                            field("input", "previous", "candidate", "cycle"), i - 1
                        ),
                    ]
                if rung >= 2 and i > pairs:
                    bindings.append(
                        ("feasibility", "state", "state", ["feasibility_report"])
                    )
                    ready.append(
                        same(
                            field("input", "feasibility"),
                            field("pre_state", "feasibility_report"),
                        )
                    )
                cases = [
                    ("ready", f"audit{i}", {"all": ready}),
                    ("bad", "invalid", {"otherwise": True}),
                ]
            else:
                bindings += [
                    ("candidate", "state", "state", [f"candidate_{i}"]),
                    ("fixtures", "fixtures", "data", []),
                    ("limits", "limits", "data", []),
                ]
                guard = [
                    same(
                        field("input", "candidate"),
                        field("pre_state", f"candidate_{i}"),
                    ),
                    constant(field("input", "cycle"), i),
                    constant(field("input", "candidate", "cycle"), i),
                    constant(field("result", "cycle"), i),
                    same(field("result", "candidate"), field("input", "candidate")),
                    same(field("result"), field("post_state", f"audit_{i}")),
                ]
                accept = {
                    "equals": {
                        "field": field("result", "report", "summary"),
                        "constant": {
                            "definition": "cycles",
                            "path": ["summaries", "P"],
                        },
                    }
                }
                reject = {
                    "in": {
                        "field": field("result", "report", "summary"),
                        "set": {
                            "definition": "cycles",
                            "path": ["failing_summaries"],
                        },
                    }
                }
                summary_identity = [
                    same(
                        field("result", "report", key),
                        field("result", "candidate", key),
                    )
                    for key in ("name", "sha256", "length")
                ] + [
                    {
                        "schema_valid": {
                            "field": field("result"),
                            "schema": {
                                "value": {
                                    "type": "object",
                                    "required": ["cycle", "candidate", "report"],
                                    "properties": {
                                        "cycle": {"type": "integer"},
                                        "candidate": {"type": "object"},
                                        "report": {"type": "object"},
                                    },
                                    "additionalProperties": False,
                                }
                            },
                        }
                    },
                ]
                guard.extend(summary_identity)
                cases = [
                    (
                        "accepted",
                        "accepted",
                        {"all": guard + [accept, report_in("reports")]},
                    ),
                    (
                        "not_accepted",
                        "feasibility"
                        if rung >= 2 and i == pairs
                        else f"code{i + 1}"
                        if i < total
                        else "human"
                        if rung == 3
                        else "exhausted",
                        {"all": guard + [reject, report_in("failing-reports")]},
                    ),
                ]
            binding_ids = []
            for name, source, category, path in bindings:
                identity = action + "-" + name
                binding_ids.append(identity)
                edges.append(
                    {
                        "id": identity,
                        "from_id": source,
                        "to_id": action,
                        "relation": "BINDS",
                        "properties": {"name": name, "source": category, "path": path},
                    }
                )
            surface = {
                "model": None,
                "harness": None,
                "environment": "host",
                "environment_requirement": "needs",
                "files": common_files,
                "skills": [],
                "instruction_files": [],
                "memory": [],
                "tools": [],
                "bindings": binding_ids,
            }
            nodes.append(
                node(
                    action,
                    "TRANSFORM",
                    {
                        "kind": "observation",
                        "action_kind": "program",
                        "gate_id": action + "-gate",
                        "safe_to_repeat": False,
                        "command_surface": surface,
                    },
                )
            )
            nodes.append(
                node(
                    action + "-gate",
                    "DATA",
                    {
                        "route_gate": {
                            "cases": [
                                {
                                    "id": action + "-" + outcome + "-case",
                                    "outcome": outcome,
                                    "edge": action + "-" + outcome,
                                    "predicate": predicate,
                                }
                                for outcome, _, predicate in cases
                            ]
                        }
                    },
                )
            )
            edges.append(
                {"from_id": action, "to_id": kind + "-endpoint", "relation": "TO"}
            )
            edges.extend(
                {
                    "id": action + "-" + outcome,
                    "from_id": action,
                    "to_id": target,
                    "relation": "ROUTES",
                    "properties": {"on": outcome},
                }
                for outcome, target, _ in cases
            )
    if rung == 3:
        descriptor = {
            "action_id": "human",
            "action_kind": "person",
            "prompt": "Both blocks are spent after six rejected audits and one feasibility step. Review the six reports, last candidate and feasibility findings. Request discussion or stop.",
            "response_contract": {
                "description": "Submit one whole JSON value. Exact DISCUSS requests discussion; exact STOP stops; every other value takes denied.",
                "choices": ["DISCUSS", "STOP"],
            },
        }
        (root / "human.json").write_text(
            json.dumps(descriptor, separators=(",", ":")) + "\n"
        )
        nodes.append(node("human-endpoint", "ENDPOINT", {"path": "human.json"}))
        nodes.append(node("human-contract", "DATA", {"path": "human.json"}))
        edges.append(
            {"from_id": "operator", "to_id": "human-endpoint", "relation": "MAY"}
        )
        bindings = [
            (f"audit{i}", "state", "state", [f"audit_{i}", "report"])
            for i in range(1, total + 1)
        ] + [
            (f"candidate{total}", "state", "state", [f"candidate_{total}"]),
            ("feasibility", "state", "state", ["feasibility_report", "findings"]),
            (
                "spec_sha256",
                "fixtures",
                "data",
                ["files", "ThreeToe-plan.txt", "sha256"],
            ),
            (
                "checks_sha256",
                "fixtures",
                "data",
                ["files", "tests/test_threetoe.py", "sha256"],
            ),
        ]
        binding_ids = []
        for name, source, category, path in bindings:
            identity = "human-" + name
            binding_ids.append(identity)
            edges.append(
                {
                    "id": identity,
                    "from_id": source,
                    "to_id": "human",
                    "relation": "BINDS",
                    "properties": {"name": name, "source": category, "path": path},
                }
            )
        nodes.append(
            node(
                "human",
                "TRANSFORM",
                {
                    "kind": "decision",
                    "action_kind": "person",
                    "gate_id": "human-gate",
                    "command_surface": {
                        "model": None,
                        "harness": None,
                        "environment": "host",
                        "environment_requirement": "needs",
                        "files": ["fixtures"],
                        "skills": [],
                        "instruction_files": [],
                        "memory": [],
                        "tools": [],
                        "bindings": binding_ids,
                    },
                },
            )
        )
        cases = [
            (
                "discussion_requested",
                {
                    "equals": {
                        "field": field("person_input"),
                        "constant": {
                            "definition": "human-contract",
                            "path": ["response_contract", "choices", 0],
                        },
                    }
                },
            ),
            (
                "stopped",
                {
                    "equals": {
                        "field": field("person_input"),
                        "constant": {
                            "definition": "human-contract",
                            "path": ["response_contract", "choices", 1],
                        },
                    }
                },
            ),
            ("denied", {"otherwise": True}),
        ]
        nodes.append(
            node(
                "human-gate",
                "DATA",
                {
                    "route_gate": {
                        "cases": [
                            {
                                "id": "human-" + outcome + "-case",
                                "outcome": outcome,
                                "edge": "human-" + outcome,
                                "predicate": predicate,
                            }
                            for outcome, predicate in cases
                        ]
                    }
                },
            )
        )
        edges.append({"from_id": "human", "to_id": "human-endpoint", "relation": "TO"})
        edges.extend(
            {
                "id": "human-" + outcome,
                "from_id": "human",
                "to_id": outcome,
                "relation": "ROUTES",
                "properties": {"on": outcome},
            }
            for outcome, _ in cases
        )
    nodes[0]["contains"] = [n["id"] for n in nodes[1:]]
    document = {
        "name": "development_ladder",
        "version": "1.0.0",
        "type": "PROJECT",
        "dimension": "control",
        "dimensions": {"control": {"description": "fixed development ladder"}},
        "nodes": nodes,
        "edges": edges,
    }
    graph = root / "ladder.trug.json"
    graph.write_text(json.dumps(document, indent=2) + "\n")
    pin_graph(graph, root)
    graph.write_text(
        json.dumps(json.loads(graph.read_text()), separators=(",", ":")) + "\n"
    )


# AGENT developer SHALL IMPLEMENT FUNCTION main.
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rung", type=int, required=True)
    parser.add_argument("--pairs-per-block", type=int, required=True)
    parser.add_argument(
        "--root", type=Path, default=Path(__file__).resolve().parents[1]
    )
    args = parser.parse_args()
    build(args.root, args.rung, args.pairs_per_block)


if __name__ == "__main__":
    main()
