# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Return a deterministic proposal; the gate checks the captured choices."""

import json
import sys

request = json.load(sys.stdin)
value = request["input"]["request"]
if not isinstance(value, dict) or "route" not in value:
    sys.exit("Instruct with an object containing route and text.")
response = {
    "step_protocol_version": 2,
    "invocation_token": request["invocation_token"],
    "result": value["route"],
    "evidence_refs": {},
}
print(
    json.dumps(
        {
            "step_protocol_version": 2,
            "invocation_token": request["invocation_token"],
            "sequence": 0,
            "kind": "final",
            "response": response,
        }
    )
)
