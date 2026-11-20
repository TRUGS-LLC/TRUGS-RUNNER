# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Generate the approve-and-record rail and its captured files."""

import sys
from dataclasses import replace
from pathlib import Path

from trugs_runner.author import Rail
from trugs_runner.nodes import Binding, Case, File, Node, approve, worker
from trugs_runner.nodes.interface import schema_valid

HERE = Path(__file__).resolve().parent
TEXT = {"type": "string"}


# AGENT developer SHALL IMPLEMENT FUNCTION endpoint.
def endpoint(name):
    path = "endpoints/" + name + ".py"
    return File(name + "-endpoint", path, (HERE / path).read_bytes())


DRAFT_INPUTS = (Binding("text", "run_input"),)
DRAFT_CASES = (Case("review", schema_valid("result", TEXT)),)
DRAFT = Node("draft", "program", endpoint("draft"), DRAFT_INPUTS, TEXT, DRAFT_CASES)
INPUTS = (Binding("text", "state", ("text",)),)
APPROVE = approve("approve", inputs=INPUTS, denials=2)
RECORD = worker(
    "record",
    endpoint("record"),
    inputs=INPUTS,
    output={"const": "recorded"},
    choices=("recorded",),
    surface={"files": [{"run_artifact": "ledger", "path": "ledger.txt"}]},
)
# The recording worker exits only on its checked success receipt; other results halt.
RECORD = replace(RECORD, cases=RECORD.cases[:1])
RAIL = Rail(
    "approve-and-record",
    (DRAFT, APPROVE, RECORD),
    {
        ("draft", "review"): "approve",
        ("approve", "accept"): "record",
        ("approve", "deny"): "draft",
        ("approve", "limit"): "refused",
        ("record", "recorded"): "recorded",
    },
    ("recorded", "refused"),
    state={"text": ""},
    state_rules={"text": {"schema": TEXT, "merge": "replace"}},
)


# AGENT developer SHALL IMPLEMENT FUNCTION sample.
def sample(persons, routes, cursor, stop=None):
    return {
        "input": "A decision to retain.",
        "person_inputs": [{"source": "person", "value": p} for p in persons],
        "expected_routes": routes,
        "expected_cursor": cursor,
        "expected_stop_reason": stop,
    }


RETRY = ["review", "deny", "review"]
SAMPLES = [
    sample([], ["review"], "approve", "person_input_required"),
    sample(["ACCEPT"], ["review", "accept", "recorded"], "recorded"),
    sample(["deny"], ["review", "deny", "review"], "approve", "person_input_required"),
    sample(["accept", "ACCEPT"], RETRY + ["accept", "recorded"], "recorded"),
    sample(["DENY", None], ["review", "deny", "review", "limit"], "refused"),
]

if __name__ == "__main__":
    destination = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE
    for name, content in RAIL.render(SAMPLES).items():
        target = destination / ("rail.trug.json" if name == "rail.json" else name)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
