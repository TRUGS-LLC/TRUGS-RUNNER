# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Letter application transport; identities come from the explicit outer context."""

import json


# AGENT developer SHALL IMPLEMENT FUNCTION task.
def task(request):
    workspace = request["evidence_workspace_ref"]
    return {
        "word": request["input"].get("word"),
        "state": {"index": request["input"].get("index")},
        "run_id": workspace["run_id"],
        "graph_sha256": workspace["graph_sha256"],
        "evidence_dir": workspace["evidence_dir"],
        "tickets_dir": workspace["tickets_dir"],
    }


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
