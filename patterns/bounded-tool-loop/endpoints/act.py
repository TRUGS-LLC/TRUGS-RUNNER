# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Uppercase the bound text; the tool gate checks the result and return count."""

import json
import sys

request = json.load(sys.stdin)
text = request["input"]["request"].get("text")
response = {
    "step_protocol_version": 2,
    "invocation_token": request["invocation_token"],
    "result": text.upper() if isinstance(text, str) else None,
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
