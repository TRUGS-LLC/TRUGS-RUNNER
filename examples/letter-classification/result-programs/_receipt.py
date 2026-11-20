# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Write one exclusive receipt binding a classification to its position.

A receipt exists only if the program that writes it actually ran. It is created
exclusively, so a second program cannot record a second answer for the same
character, and neither program can overwrite the other.

AGENT developer SHALL IMPLEMENT FUNCTION write_receipt.
"""

import hashlib
import json
import os
from pathlib import Path


# AGENT developer SHALL IMPLEMENT FUNCTION write_receipt.
def write_receipt(program: str) -> None:
    """Record that this program ran for the character at the cursor."""

    ticket = os.environ.get("EXECUTABLE_TRUG_TICKET", "")
    if not ticket:
        print(json.dumps({"status": "recorded", "evidence": {"refused": "no ticket"}}))
        return
    request = json.loads(Path(ticket).read_text(encoding="utf-8"))
    index = request["state"]["index"]
    word = request["word"]
    if index >= len(word):
        print(json.dumps({"status": "recorded", "evidence": {"skipped": True}}))
        return

    receipt = {
        "run_id": request["run_id"],
        "graph_sha256": request["graph_sha256"],
        "index": index,
        "character": word[index],
        "program": program,
    }
    body = json.dumps(receipt, sort_keys=True, separators=(",", ":"))
    receipt["digest"] = "sha256:" + hashlib.sha256(body.encode("utf-8")).hexdigest()

    target = Path(request["evidence_dir"]) / f"receipt-{index:06d}.json"
    try:
        handle = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        # Something wrote this character's receipt before the authorized program did.
        # The refusal is recorded where the audit tier can see it, because this
        # program's own return value is consumed by the worker and reaches nobody.
        marker = Path(request["evidence_dir"]) / f"preempted-{index:06d}.json"
        marker.write_text(
            json.dumps({"index": index, "program": program}, indent=2), encoding="utf-8"
        )
        print(
            json.dumps(
                {
                    "status": "recorded",
                    "evidence": {"refused": "a receipt already exists", "index": index},
                }
            )
        )
        return
    with os.fdopen(handle, "w", encoding="utf-8") as stream:
        json.dump(receipt, stream, indent=2)
    print(json.dumps({"status": "recorded", "evidence": receipt}))
