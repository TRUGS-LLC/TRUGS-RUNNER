# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Append the bound text to the run's declared ledger and return its receipt."""

import json
import sys
from pathlib import Path

request = json.load(sys.stdin)
text = request["input"]["text"]
ledger = Path(request["evidence_workspace_ref"]["evidence_dir"]) / "ledger.txt"
with ledger.open("a", encoding="utf-8", newline="") as stream:
    stream.write(text + "\n")
response = {
    "step_protocol_version": 2,
    "invocation_token": request["invocation_token"],
    "result": "recorded",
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
