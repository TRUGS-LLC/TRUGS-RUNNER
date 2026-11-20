# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""A worker that is not an agent.

It reads the character from its prompt, decides by comparison rather than by
judgment, and states one choice. It runs nothing, reads no file, and is handed no
path: the rail acts on the choice. It stands in for a live agent so a programme can
be exercised at volume, and nothing measured against it says anything about a model.

AGENT developer SHALL IMPLEMENT FUNCTION deterministic_worker.
"""

import json
import re
import sys

TARGET = "r"
WRONG = "--always-record-r"

prompt = sys.stdin.read()
match = re.search(r"CURRENT SURFACE\s*(\{.*?\})", prompt, re.DOTALL)
if match is None:
    raise SystemExit("the prompt carried no current surface")
surface = json.loads(match.group(1))

correct = surface["character"].lower() == TARGET
if WRONG in sys.argv:
    correct = True

print(f"CHOICE: {'record_r' if correct else 'record_not_r'}")
