"""Describe the failed checks in the bound first-block reports."""

import json
import sys

from protocol import emit, feasibility_guard, feasibility_report


# AGENT developer SHALL IMPLEMENT FUNCTION run.
def run(request):
    result = feasibility_report(request["input"])
    feasibility_guard(result)
    emit(request, result, {"feasibility_report": result})


if __name__ == "__main__":
    run(json.load(sys.stdin))
