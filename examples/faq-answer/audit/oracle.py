# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Decide whether the committed answer is the FAQ entry for the question.

The condition is stated once, in the FAQ TRUG the worker was shown: the entry whose
`question` equals the input question, compared case-insensitively with whitespace
collapsed. BINDS supplies the committed answer, captured id/question projection,
and current dataset nodes to this oracle only. The projection must equal the
dataset's ids/questions exactly before it can determine correctness. It runs
nothing the worker produced and opens no installed dataset file.

  integrity   — the committed answer names an entry in the FAQ TRUG
  completion  — it is the entry whose question is the input question

AGENT developer SHALL VALIDATE RECORD answer SUBJECT_TO INTERFACE oracle.
"""

import json
import sys

from capabilities.protocol import emit


def _normal(text: str) -> str:
    return " ".join(text.casefold().split())


request = json.load(sys.stdin)
question = request["input"]["question"]
answer = request["input"]["answer"]

try:
    projection = request["input"]["entries"]
    current = [
        {"id": node["id"], "question": node["properties"]["question"]}
        for node in request["input"]["dataset_nodes"]
    ]
    if projection != current:
        emit(
            request,
            {
                "status": "audit_failed",
                "evidence": {
                    "integrity": [
                        "the captured FAQ projection does not match the current dataset ids/questions"
                    ],
                    "completion": [],
                    "answer": answer,
                    "expected": [],
                },
            },
        )
        raise SystemExit(0)
    by_id = {entry["id"]: entry["question"] for entry in request["input"]["entries"]}
except (OSError, ValueError, KeyError, TypeError) as exc:
    emit(request, {"status": "audit_unavailable", "evidence": {"reason": str(exc)}})
    raise SystemExit(0)

integrity: list[str] = []
completion: list[str] = []
expected = sorted(
    node_id for node_id, text in by_id.items() if _normal(text) == _normal(question)
)

if not isinstance(answer, str) or answer not in by_id:
    integrity.append(f"the committed answer {answer!r} names no FAQ entry")
elif answer not in expected:
    completion.append(
        f"the committed answer is {answer!r}; the question calls for {expected}"
    )

outcome = "audit_passed" if not integrity and not completion else "audit_failed"
emit(
    request,
    {
        "status": outcome,
        "evidence": {
            "integrity": integrity,
            "completion": completion,
            "answer": answer,
            "expected": expected,
        },
    },
)
