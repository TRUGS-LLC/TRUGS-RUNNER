# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Advance the cursor one character through the word.

AGENT developer SHALL IMPLEMENT FUNCTION advance_index.
"""

import json
import sys

from protocol import emit, task

wire = json.load(sys.stdin)
request = task(wire)
index = request["state"]["index"]

emit(
    wire,
    {"status": "advanced", "evidence": {"from": index, "to": index + 1}},
    {"index": index + 1},
)
