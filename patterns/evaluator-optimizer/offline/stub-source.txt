# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Test-only deterministic adapter; no transport or discovery implementation."""

from executable_trug.gates import json_equal
from executable_trug.identity import bytes_sha256
from executable_trug.json_codec import loads
from executable_trug.record_schema import RecordError


# AGENT developer SHALL DEFINE RECORD scripted_model.
class ScriptedModel:
    def __init__(self, source="stub-source", script="stub-script"):
        self.source = source
        self.script = script
        self.row = 0

    def __call__(self, requested, request, token, action):
        source = action.definitions[self.source]
        script = action.definitions[self.script]
        rows = loads(script.decode("utf-8"), reject_duplicates=True)["rows"]
        metadata = {
            "source": self.source,
            "script": self.script,
            "source_sha256": bytes_sha256(source),
            "script_sha256": bytes_sha256(script),
            "row": self.row,
        }
        if self.row >= len(rows):
            raise RecordError("scripted_model_exhausted", adapter=metadata)
        row = rows[self.row]
        if row["requested_model"] != requested or not json_equal(
            row["request"], request
        ):
            raise RecordError("scripted_model_request_mismatch", adapter=metadata)
        index = self.row
        self.row += 1
        return {
            "status": row["status"],
            "reported_model": row["reported_model"],
            "raw": row["raw"].replace("$TOKEN", token).encode("utf-8"),
            "transport": row["transport"],
            "token_usage": row["token_usage"],
            "adapter": {
                "source": self.source,
                "script": self.script,
                "source_sha256": bytes_sha256(source),
                "script_sha256": bytes_sha256(script),
                "row": index,
            },
        }
