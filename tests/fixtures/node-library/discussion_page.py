# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""A minimal declared discussion, using captured offline model test data."""

import sys
from pathlib import Path

from trugs_runner import nodes as n
from trugs_runner.author import Rail


# AGENT developer SHALL IMPLEMENT FUNCTION discussion_rail.
def discussion_rail(limit=2, files=None):
    fixture = Path(__file__).parent
    if files is None:
        source_path = fixture.parents[1] / "support/scripted_model.py"
        source = n.File("stub-source", "scripted-model.txt", source_path.read_bytes())
        scripts = {r: fixture / (r + "-script.json") for r in ("draft", "summary")}
        files = {
            r: (source, n.File(r + "-script", p.name, p.read_bytes()))
            for r, p in scripts.items()
        }
    content = {"type": "object", "required": ["text"]}
    task = (n.Binding("task", "run_input"),)
    draft = n.discussion_model(
        "draft",
        inputs=task + (n.Binding("review", "recorded", selector="reviewed_input"),),
        output=content,
        model="offline-model",
        files=files.get("draft", ()),
    )
    person = n.discussion_person(
        "evaluate",
        inputs=(n.Binding("draft", "recorded", selector="latest_result"),),
        limit=limit,
    )
    summary = n.discussion_summary(
        "summary",
        inputs=(n.Binding("rounds", "recorded", selector="reviewed_rounds"),),
        output=content,
        model="offline-model",
        files=files.get("summary", ()),
    )
    pause = n.discussion_pause(
        "pause",
        inputs=(n.Binding("summary", "recorded", selector="latest_result"),),
    )
    return Rail(
        "node-discussion",
        (draft, person, summary, pause),
        {
            ("draft", "review"): "evaluate",
            ("evaluate", "accept"): "accepted",
            ("evaluate", "deny"): "draft",
            ("evaluate", "accept_limit"): "summary",
            ("evaluate", "deny_limit"): "summary",
            ("summary", "review"): "pause",
            ("pause", "accept"): "accepted",
            ("pause", "restart"): "draft",
            ("pause", "refuse"): "refused",
        },
        ("accepted", "refused"),
        discussion_limit=limit,
        discussion={
            "model": "draft",
            "person": "evaluate",
            "summary": "summary",
            "pause": "pause",
            "restart": "pause-route-restart",
            "acceptance": "ACCEPT",
            "command": "DISCUSS",
        },
    )


if __name__ == "__main__":
    discussion_rail().write(sys.argv[1], samples=[])
