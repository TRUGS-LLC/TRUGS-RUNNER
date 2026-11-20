# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Produce the application text and retain it for review and recording."""

import json
import sys

request = json.load(sys.stdin)
text = request["input"]["text"]
response = {
    "step_protocol_version": 2,
    "invocation_token": request["invocation_token"],
    "result": text,
    "state_patch": {"text": text},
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
