# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0
"""V2 transport, internal pattern from PR15 capabilities/protocol.py at
fd4d1d52eff7308d4a8c8c07c0fd0e3dda5914f4; no external source carry."""

from executable_trug.json_codec import dumps


# AGENT developer SHALL IMPLEMENT FUNCTION emit.
def emit(request, reply):
    response = {
        "step_protocol_version": 2,
        "invocation_token": request["invocation_token"],
        "result": {"status": reply["outcome"], "evidence": reply.get("evidence", {})},
        "evidence_refs": {},
    }
    if "state" in reply:
        response["state_patch"] = reply["state"]
    print(
        dumps(
            {
                "step_protocol_version": 2,
                "invocation_token": request["invocation_token"],
                "sequence": 0,
                "kind": "final",
                "response": response,
            }
        )
    )
