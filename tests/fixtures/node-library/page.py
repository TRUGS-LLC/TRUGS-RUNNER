# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""A short authoring page with a library worker and an application node."""

import sys

from trugs_runner.author import Rail
from trugs_runner.nodes import Binding, Case, File, Node, worker

BODY = """import json
import sys

r = json.load(sys.stdin)
s = {
    "step_protocol_version": 2,
    "invocation_token": r["invocation_token"],
    "result": r["input"]["task"],
    "evidence_refs": {},
}
print(
    json.dumps(
        {
            "step_protocol_version": 2,
            "invocation_token": r["invocation_token"],
            "sequence": 0,
            "kind": "final",
            "response": s,
        }
    )
)
"""
INPUTS = (Binding("task", "run_input"),)
WORK = worker(
    "work",
    File.text("work-endpoint", "work.py", BODY),
    inputs=INPUTS,
    output={"type": "string"},
    choices=("ok",),
)
CUSTOM = Node(
    "custom",
    "program",
    File.text("custom-endpoint", "custom.py", BODY),
    INPUTS,
    {"type": "string"},
    (Case("finished", {"otherwise": True}),),
)
SAMPLES = [
    {
        "input": "ok",
        "person_inputs": [],
        "expected_routes": ["ok", "finished"],
        "expected_cursor": "finished",
        "expected_stop_reason": None,
    },
    {
        "input": "unknown",
        "person_inputs": [],
        "expected_routes": ["refused"],
        "expected_cursor": "refused",
        "expected_stop_reason": None,
    },
]
Rail(
    "node-composition",
    (WORK, CUSTOM),
    {
        ("work", "ok"): "custom",
        ("work", "refused"): "refused",
        ("custom", "finished"): "finished",
    },
    ("finished", "refused"),
).write(sys.argv[1], samples=SAMPLES)
