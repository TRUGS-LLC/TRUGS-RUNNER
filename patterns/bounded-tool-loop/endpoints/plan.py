# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Propose the next scripted value; the gate checks the captured tool set."""

import json
import sys

request = json.load(sys.stdin)
value = request["input"]["request"]
index = request["input"]["index"]
proposals = value.get("proposals") if isinstance(value, dict) else None
if not isinstance(proposals, list) or not proposals:
    sys.exit("Instruct with a nonempty proposals list and text.")
response = {
    "step_protocol_version": 2,
    "invocation_token": request["invocation_token"],
    "result": proposals[min(index, len(proposals) - 1)],
    "state_patch": {"proposal_index": index + 1},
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
