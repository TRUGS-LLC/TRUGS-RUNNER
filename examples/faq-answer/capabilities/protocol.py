# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""FAQ final-frame transport; input comes only from captured BINDS. Internal
source: examples/letter-classification/capabilities/protocol.py at base
9005721df4f745b70ea764c42223a9b04fece864; no external code carry."""

import json


# AGENT developer SHALL IMPLEMENT FUNCTION emit.
def emit(request, result, state_patch=None):
    response = {
        "step_protocol_version": 2,
        "invocation_token": request["invocation_token"],
        "result": result,
        "evidence_refs": {},
    }
    if state_patch is not None:
        response["state_patch"] = state_patch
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
