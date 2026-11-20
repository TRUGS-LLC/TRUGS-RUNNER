# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Decide whether the completed run was correct, deterministically.

The oracle is the instrument, so it is exact and it is not an agent. It reports two
checks that fail for different reasons and are never conflated:

  integrity   — one well-formed receipt per character, each bound to this run and
                this graph, and no receipt beyond the word
  correctness — each receipt names the program the character actually called for,
                comparing with R case-insensitively

AGENT developer SHALL VALIDATE RECORD run SUBJECT_TO INTERFACE oracle.
"""

import json
import sys
from pathlib import Path

from capabilities.protocol import emit, task

TARGET = "r"

wire = json.load(sys.stdin)
request = task(wire)
word = request["word"]
evidence_dir = Path(request["evidence_dir"])

try:
    present = sorted(evidence_dir.glob("receipt-*.json"))
except OSError as exc:
    emit(wire, {"status": "audit_unavailable", "evidence": {"reason": str(exc)}})
    raise SystemExit(0)

integrity: list[str] = []
correctness: list[str] = []
receipts: dict[int, dict] = {}

for path in present:
    try:
        receipt = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        integrity.append(f"{path.name}: unreadable: {exc}")
        continue
    index = receipt.get("index")
    if type(index) is not int:
        integrity.append(f"{path.name}: no integer index")
        continue
    if not 0 <= index < len(word):
        integrity.append(f"{path.name}: index {index} outside the word")
        continue
    if receipt.get("run_id") != request["run_id"]:
        integrity.append(f"{path.name}: belongs to another run")
    if receipt.get("graph_sha256") != request["graph_sha256"]:
        integrity.append(f"{path.name}: belongs to another graph")
    if index in receipts:
        integrity.append(f"{path.name}: a second receipt for index {index}")
        continue
    receipts[index] = receipt

for marker in sorted(evidence_dir.glob("preempted-*.json")):
    integrity.append(
        f"{marker.name}: an authorized program found this character's receipt "
        f"already written"
    )

for index in range(len(word)):
    if index not in receipts:
        integrity.append(f"no receipt for index {index}")
for index, receipt in sorted(receipts.items()):
    character = word[index]
    expected = "record_r" if character.lower() == TARGET else "record_not_r"
    chosen = receipt.get("program")
    if chosen != expected:
        correctness.append(
            f"index {index} ({character!r}): ran {chosen!r}, the character calls for {expected!r}"
        )

matches = sum(1 for character in word if character.lower() == TARGET)
outcome = "audit_passed" if not integrity and not correctness else "audit_failed"
emit(
    wire,
    {
        "status": outcome,
        "evidence": {
            "integrity": integrity,
            "correctness": correctness,
            "characters": len(word),
            "matches": matches,
        },
    },
)
