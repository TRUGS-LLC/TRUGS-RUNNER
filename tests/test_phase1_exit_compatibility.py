# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Retained phase-1 transcripts are reference material after v2 cutover."""

import json
from pathlib import Path

from record_compare import verified_fixture


# AGENT SHALL VALIDATE RECORD phase1_exit SUBJECT_TO DATA retained_reference.
def test_phase1_exit_retained_responses_and_domain_results():
    material = verified_fixture(Path(__file__).parent / "fixtures/phase1-exit")
    comparison = json.loads(material["comparison.json"])
    assert comparison["equal"] and comparison["errors"] == []
    assert comparison["not_compared"]
    for number in range(1, 5):
        old = json.loads(material[f"no-plugin/question-{number}/run.json"])
        assert old["cursor"] == "passed" and old["phase"] == "terminal"
        assert old["events"] and old["state"]["answer"]
        response = material[f"responses/question-{number}.stdout"].decode().strip()
        assert response == "CHOICE: " + old["state"]["answer"]
