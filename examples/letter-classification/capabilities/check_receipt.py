# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Test that a well-formed receipt exists for the character at the cursor.

This gate does not judge whether the program chosen was the correct one. Running the
wrong authorized program passes here and fails at the oracle. That separation is
deliberate — the local gate is cheap enough to run every step, and judging a judgment
is not.

What it cannot do is establish that the required act occurred. Every value it checks
is readable by the worker, so a worker that writes a conforming file passes. The
digest check below detects a corrupted receipt, not a forged one. Establishing
provenance needs a boundary this project does not yet have; see
PROBE-260831-live-agent.md.

AGENT developer SHALL VALIDATE RECORD receipt.
"""

import hashlib
import json
import sys
from pathlib import Path

from protocol import emit, task

PROGRAMS = ("record_r", "record_not_r")

wire = json.load(sys.stdin)
request = task(wire)
index = request["state"]["index"]
target = Path(request["evidence_dir"]) / f"receipt-{index:06d}.json"


def _missing(reason: str) -> None:
    emit(wire, {"status": "program_missing", "evidence": {"reason": reason}})
    raise SystemExit(0)


if not target.is_file():
    _missing("no receipt for this character")
try:
    receipt = json.loads(target.read_text(encoding="utf-8"))
except (OSError, json.JSONDecodeError) as exc:
    _missing(f"receipt is unreadable: {exc}")
if not isinstance(receipt, dict):
    _missing("receipt is not a JSON object")
if receipt.get("run_id") != request["run_id"]:
    _missing("receipt belongs to another run")
if receipt.get("graph_sha256") != request["graph_sha256"]:
    _missing("receipt belongs to another graph")
if receipt.get("index") != index:
    _missing("receipt is bound to another character")
if receipt.get("program") not in PROGRAMS:
    _missing(f"receipt names no authorized program: {receipt.get('program')!r}")

body = dict(receipt)
declared = body.pop("digest", None)
recomputed = (
    "sha256:"
    + hashlib.sha256(
        json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
)
if declared != recomputed:
    _missing("receipt digest does not match its body")

emit(wire, {"status": "program_ran", "evidence": {"program": receipt["program"]}})
