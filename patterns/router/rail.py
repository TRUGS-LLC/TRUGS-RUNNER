# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Generate a checked worker proposal and its two declared tool routes."""

import sys
from pathlib import Path

from trugs_runner.author import Rail
from trugs_runner.nodes import Binding, File, tool, worker

HERE = Path(__file__).resolve().parent
CHOICES = ("uppercase", "reverse")
INPUTS = (Binding("request", "run_input"),)
TEXT = {"type": "string"}


# AGENT developer SHALL IMPLEMENT FUNCTION endpoint.
def endpoint(name):
    path = "endpoints/" + name + ".py"
    return File(name + "-endpoint", path, (HERE / path).read_bytes())


PROPOSE = worker(
    "propose", endpoint("propose"), inputs=INPUTS, output=TEXT, choices=CHOICES
)
TOOLS = tuple(
    tool(name, endpoint(name), inputs=INPUTS, output=TEXT) for name in CHOICES
)
ROUTES = {("propose", name): name for name in CHOICES}
ROUTES[("propose", "refused")] = "refused"
for name in CHOICES:
    ROUTES[(name, "valid")] = "routed"
    ROUTES[(name, "invalid")] = "refused"
RAIL = Rail("router", (PROPOSE, *TOOLS), ROUTES, ("routed", "refused"))


# AGENT developer SHALL IMPLEMENT FUNCTION sample.
def sample(value, routes, cursor, stop=None):
    return {
        "input": value,
        "person_inputs": [],
        "expected_routes": routes,
        "expected_cursor": cursor,
        "expected_stop_reason": stop,
    }


SAMPLES = (
    [
        sample({"route": name, "text": "Café"}, [name, "valid"], "routed")
        for name in CHOICES
    ]
    + [
        sample({"route": name, "text": None}, [name, "invalid"], "refused")
        for name in CHOICES
    ]
    + [
        sample({"route": "undeclared", "text": "Café"}, ["refused"], "refused"),
        sample({}, [], "propose", "step_response_incomplete"),
    ]
)

if __name__ == "__main__":
    destination = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE
    for name, content in RAIL.render(SAMPLES).items():
        target = destination / ("rail.trug.json" if name == "rail.json" else name)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
