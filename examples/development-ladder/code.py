"""Return one prepared candidate for the bound cycle. No rail motion."""

import json
import sys
from pathlib import Path

from protocol import (
    check_sources,
    cycle,
    emit,
    equal,
    feasibility_guard,
    packet,
    previous_guard,
)


# AGENT developer SHALL IMPLEMENT FUNCTION run.
def run(request):
    supplied = request["input"]
    _, catalogue = check_sources(Path(__file__).parent)
    if not equal(catalogue, supplied["catalogue"]):
        raise ValueError("captured catalogue mismatch")
    number = cycle(supplied["cycle"])
    if number > 1:
        previous_guard(supplied["previous"], number, catalogue, supplied["schedule"])
    if "feasibility" in supplied:
        feasibility_guard(supplied["feasibility"])
    result = packet(catalogue, supplied["schedule"], number)
    emit(request, result, {f"candidate_{number}": result})


if __name__ == "__main__":
    run(json.load(sys.stdin))
