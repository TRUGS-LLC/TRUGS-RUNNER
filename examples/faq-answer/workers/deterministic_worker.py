# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""A worker that is not an agent.

It reads the bound question and captured FAQ id/question projection from its prompt and names the entry whose
question matches, by comparison rather than judgment. It runs nothing and reads no
file. Two flags make it misbehave on purpose:

  --off-faq  names an id that is not in the FAQ TRUG; the rail's gate refuses it
  --wrong    names a real entry that does not answer the question; the gate admits
             it, and the oracle fails the run

AGENT developer SHALL IMPLEMENT FUNCTION deterministic_worker.
"""

import json
import re
import sys

prompt = sys.stdin.read()
match = re.search(r"QUESTION\s*(\".*?\")\s*FAQ\s*(\[.*\])", prompt, re.DOTALL)
if match is None:
    raise SystemExit("the prompt carried no question and FAQ")
question = json.loads(match.group(1))
entries = json.loads(match.group(2))


def _normal(text: str) -> str:
    return " ".join(text.casefold().split())


matching = [
    entry["id"] for entry in entries if _normal(entry["question"]) == _normal(question)
]
others = [entry["id"] for entry in entries if entry["id"] not in matching]

if "--off-faq" in sys.argv:
    print("CHOICE: not_in_the_faq")
elif "--wrong" in sys.argv:
    print(f"CHOICE: {others[0]}")
elif matching:
    print(f"CHOICE: {matching[0]}")
