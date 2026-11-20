"""Isolated ladder installations and public record operations."""

import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

from executable_trug import rail
from executable_trug.pin import pin_graph
from executable_trug.record import read_record

EXAMPLE = Path(__file__).resolve().parents[1] / "examples/development-ladder"
EDGES = [
    ("code1", "audit1"),
    ("audit1", "code2"),
    ("code2", "audit2"),
    ("audit2", "code3"),
    ("code3", "audit3"),
    ("audit3", "feasibility"),
    ("feasibility", "code4"),
    ("code4", "audit4"),
    ("audit4", "code5"),
    ("code5", "audit5"),
    ("audit5", "code6"),
    ("code6", "audit6"),
    ("audit6", "human"),
]


# AGENT developer SHALL IMPLEMENT FUNCTION module.
def module(name, root=EXAMPLE):
    spec = importlib.util.spec_from_file_location(
        "ladder_" + name, root / (name + ".py")
    )
    result = importlib.util.module_from_spec(spec)
    prior = sys.modules.get("protocol")
    if name != "protocol":
        sys.modules["protocol"] = module("protocol", root)
    try:
        spec.loader.exec_module(result)
    finally:
        if prior is None:
            sys.modules.pop("protocol", None)
        else:
            sys.modules["protocol"] = prior
    return result


# AGENT developer SHALL IMPLEMENT FUNCTION install.
def install(tmp_path, edit=None, *, rebuild=False, rung=3):
    root = tmp_path / "installation"
    shutil.copytree(EXAMPLE, root)
    graph = root / "ladder.trug.json"
    if rebuild:
        subprocess.run(
            [
                sys.executable,
                str(root / "tools/build_rail.py"),
                "--rung",
                str(rung),
                "--pairs-per-block",
                "3",
                "--root",
                str(root),
            ],
            check=True,
        )
    if edit:
        doc = json.loads(graph.read_text())
        edit(doc, root)
        graph.write_text(json.dumps(doc))
        pin_graph(graph, root)
    return graph, root


# AGENT developer SHALL IMPLEMENT FUNCTION start.
def start(tmp_path, schedule="human", edit=None):
    if schedule == "third":
        prior_edit = edit

        # AGENT developer SHALL IMPLEMENT FUNCTION with_last_acceptance.
        def with_last_acceptance(document, installation):
            path = installation / "candidates.json"
            catalogue = json.loads(path.read_text())
            catalogue["schedules"]["third"] = ["T", "N", "P"]
            path.write_text(json.dumps(catalogue, separators=(",", ":")) + "\n")
            if prior_edit:
                prior_edit(document, installation)

        edit = with_last_acceptance
    graph, root = install(tmp_path, edit)
    run = tmp_path / "run"
    view = rail.start(
        graph,
        root,
        {"schedule": schedule, "unbound": {"secret": True}},
        run,
        snapshot_store=tmp_path / "store",
        actions_v2=True,
    )
    return run, view, root


# AGENT developer SHALL IMPLEMENT FUNCTION two_step.
def two_step(document, root, sender, receiver):
    """Keep the committed actions, gates and resources; prepare the sender's input."""
    assert (sender, receiver) in EDGES
    original = json.loads((EXAMPLE / "ladder.trug.json").read_text())
    actions = {n["id"] for n in original["nodes"] if "action_kind" in n["properties"]}
    removed = actions - {sender, receiver}
    removed |= {name + "-gate" for name in removed}
    document["nodes"] = [n for n in document["nodes"] if n["id"] not in removed]
    edges = []
    for edge in document["edges"]:
        if edge["from_id"] in removed:
            continue
        if edge["relation"] == "ROUTES" and edge["to_id"] in removed:
            edge["to_id"] = "accepted"
        if edge["to_id"] not in removed:
            edges.append(edge)
    document["edges"] = edges
    targets = {edge["to_id"] for edge in edges if edge["relation"] == "ROUTES"}
    document["nodes"] = [
        n
        for n in document["nodes"]
        if n["properties"].get("kind") != "terminal" or n["id"] in targets
    ]
    programme = document["nodes"][0]
    programme["contains"] = [n["id"] for n in document["nodes"][1:]]
    programme["properties"].update(entry=sender, max_steps=2)
    catalogue = json.loads((root / "candidates.json").read_text())
    protocol = module("protocol", root)
    reports = json.loads((root / "failing-reports.json").read_text())
    prepared = {}
    for cycle in range(1, 7):
        candidate = protocol.packet(catalogue, "human", cycle)
        report = next(
            row for row in reports["measurements"] if row["name"] == candidate["name"]
        )
        prepared[f"candidate_{cycle}"] = candidate
        prepared[f"audit_{cycle}"] = {
            "cycle": cycle,
            "candidate": candidate,
            "report": report,
        }
    prepared["feasibility_report"] = protocol.feasibility_report(
        {f"audit{i}": prepared[f"audit_{i}"] for i in range(1, 4)}
    )
    # Seed every retained binding whose producer was removed, including the
    # receiver's other inputs (audit1/2 at feasibility, audit3 at code4).
    produced = {
        "feasibility_report"
        if name == "feasibility"
        else name.replace("code", "candidate_").replace("audit", "audit_")
        for name in (sender, receiver)
    }
    for edge in edges:
        props = edge.get("properties", {})
        if edge["to_id"] not in {sender, receiver} or props.get("source") != "state":
            continue
        slot = props["path"][0]
        if slot not in produced:
            programme["properties"]["state"][slot] = prepared[slot]

    # Tie the pair to the real rail, including every binding and route predicate.
    kept = {sender, receiver, sender + "-gate", receiver + "-gate"}
    assert [n for n in document["nodes"] if n["id"] in kept] == [
        n for n in original["nodes"] if n["id"] in kept
    ]
    original_edges = {e["id"]: e for e in original["edges"] if "id" in e}
    for edge in edges:
        if edge.get("id") not in original_edges:
            continue
        expected = dict(original_edges[edge["id"]])
        if expected["relation"] == "ROUTES" and expected["to_id"] in removed:
            expected["to_id"] = "accepted"
        assert edge == expected


# AGENT developer SHALL IMPLEMENT FUNCTION start_pair.
def start_pair(tmp_path, sender, receiver, edit=None):
    def prepare(document, root):
        two_step(document, root, sender, receiver)
        if edit:
            edit(document, root)

    return start(tmp_path, edit=prepare)


# AGENT developer SHALL IMPLEMENT FUNCTION advance.
def advance(run, view):
    return rail.continue_run(run, view["head"])


# AGENT developer SHALL IMPLEMENT FUNCTION drive.
def drive(run, view, stop=None):
    for _ in range(15):
        if (
            view["position"]["phase"] != "running"
            or view["position"]["cursor"] == stop
            or view.get("pending_person") is not None
        ):
            return view
        view = advance(run, view)
    raise AssertionError("ladder did not finish")


# AGENT developer SHALL IMPLEMENT FUNCTION value.
def value(record, ref):
    from executable_trug.person import retained_person_value

    return retained_person_value(record.values, ref)


# AGENT developer SHALL IMPLEMENT FUNCTION entry.
def entry(record, kind, node):
    return next(
        e for e in record.entries if e["kind"] == kind and e["data"]["node"] == node
    )


# AGENT developer SHALL IMPLEMENT FUNCTION request.
def request(record, node):
    return value(record, entry(record, "step_intent", node)["data"]["request_ref"])


# AGENT developer SHALL IMPLEMENT FUNCTION response.
def response(record, node):
    return value(record, entry(record, "observation", node)["data"]["response_ref"])


# AGENT developer SHALL IMPLEMENT FUNCTION record.
def record(run):
    return read_record(run)
