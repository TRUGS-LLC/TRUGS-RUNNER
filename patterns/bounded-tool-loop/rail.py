# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

import sys
from pathlib import Path

from trugs_runner.author import Rail
from trugs_runner.nodes import Binding, File, choose, tool, worker

HERE = Path(__file__).resolve().parent
BOUND = 2
INPUTS = (Binding("request", "run_input"),)
TEXT = {"type": "string"}
WORK = {
    "inputs": INPUTS + (Binding("index", "state", ("proposal_index",)),),
    "output": TEXT,
}
EXITS = {"finish": "FINISH", "end": "END"}


# AGENT developer SHALL IMPLEMENT FUNCTION endpoint.
def endpoint(name):
    path = "endpoints/" + name + ".py"
    return File(name + "-endpoint", path, (HERE / path).read_bytes())


PLAN = worker("plan", endpoint("plan"), choices=("act", "done"), **WORK)
ACT = tool("act", endpoint("act"), inputs=INPUTS, output=TEXT, bound=BOUND)
DECIDE = choose("decide", inputs=INPUTS, choices=EXITS)
ROUTES = {
    ("plan", "act"): "act",
    ("plan", "done"): "finished",
    ("plan", "refused"): "refused",
    ("act", "repeat"): "plan",
    ("act", "limit"): "decide",
    ("act", "invalid"): "refused",
    ("decide", "finish"): "finished",
    ("decide", "end"): "ended",
    ("decide", "refused"): "refused",
}
RAIL = Rail(
    "bounded-tool-loop",
    (PLAN, ACT, DECIDE),
    ROUTES,
    ("finished", "ended", "refused"),
    state={"proposal_index": 0},
    state_rules={"proposal_index": {"schema": {"type": "integer"}, "merge": "replace"}},
)


# AGENT developer SHALL IMPLEMENT FUNCTION sample.
def sample(proposals, routes, cursor, persons=(), stop=None, text="Café"):
    return {
        "input": {"proposals": proposals, "text": text},
        "person_inputs": [{"source": "person", "value": value} for value in persons],
        "expected_routes": routes,
        "expected_cursor": cursor,
        "expected_stop_reason": stop,
    }


CYCLE = ["act", "repeat"] * BOUND + ["act", "limit"]
SAMPLES = [
    sample(["act"], CYCLE + ["finish"], "finished", ["FINISH"]),
    sample(["act"], CYCLE + ["end"], "ended", ["END"]),
    sample(["act"], CYCLE + ["refused"], "refused", ["other"]),
    sample(["act"], CYCLE, "decide", stop="person_input_required"),
    sample(["done"], ["done"], "finished"),
    sample(["act", "done"], ["act", "repeat", "done"], "finished"),
    sample(["undeclared"], ["refused"], "refused"),
    sample(["act"], ["act", "invalid"], "refused", text=None),
    sample([], [], "plan", stop="step_response_incomplete"),
]

if __name__ == "__main__":
    destination = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE
    for name, content in RAIL.render(SAMPLES).items():
        target = destination / ("rail.trug.json" if name == "rail.json" else name)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
