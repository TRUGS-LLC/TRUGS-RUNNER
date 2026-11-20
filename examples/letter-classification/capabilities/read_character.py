# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Expose the character at the cursor, or report the input exhausted.

AGENT developer SHALL IMPLEMENT FUNCTION read_character.
"""

import json
import sys

from protocol import emit, task

wire = json.load(sys.stdin)
request = task(wire)
index = request["state"]["index"]
word = request["word"]

if index < len(word):
    reply = {
        "status": "character_received",
        "evidence": {"index": index, "character": word[index]},
    }
else:
    reply = {"status": "input_exhausted", "evidence": {"length": len(word)}}

emit(wire, reply)
