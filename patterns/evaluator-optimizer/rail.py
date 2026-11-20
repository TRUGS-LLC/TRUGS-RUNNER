# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

import sys
from pathlib import Path

from trugs_runner import nodes as n
from trugs_runner.author import Rail

HERE = Path(__file__).resolve().parent
LIMIT = 3
CONTENT = {"type": "object", "required": ["text"]}
OFFLINE = tuple(
    n.File(p.stem, "offline/" + p.name, p.read_bytes())
    for p in sorted((HERE / "offline").iterdir())
    if p.is_file()
)
DRAFT = n.discussion_model(
    "draft",
    inputs=(
        n.Binding("task", "run_input"),
        n.Binding("review", "recorded", selector="reviewed_input"),
    ),
    output=CONTENT,
    model="offline-model",
    files=OFFLINE,
)
EVALUATE = n.discussion_person(
    "evaluate",
    inputs=(n.Binding("draft", "recorded", selector="latest_result"),),
    limit=LIMIT,
)
SUMMARY = n.discussion_summary(
    "summary",
    inputs=(n.Binding("rounds", "recorded", selector="reviewed_rounds"),),
    output=CONTENT,
    model="offline-model",
    files=OFFLINE,
)
PAUSE = n.discussion_pause(
    "pause", inputs=(n.Binding("summary", "recorded", selector="latest_result"),)
)
RAIL = Rail(
    "evaluator-optimizer",
    (DRAFT, EVALUATE, SUMMARY, PAUSE),
    {
        ("draft", "review"): "evaluate",
        ("evaluate", "accept"): "accepted",
        ("evaluate", "deny"): "draft",
        ("evaluate", "accept_limit"): "summary",
        ("evaluate", "deny_limit"): "summary",
        ("summary", "review"): "pause",
        ("pause", "accept"): "accepted",
        ("pause", "restart"): "draft",
        ("pause", "refuse"): "ended",
    },
    ("accepted", "ended"),
    discussion_limit=LIMIT,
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
    import json

    samples = json.loads((HERE / "offline/scenarios.json").read_text())["samples"]
    destination = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE
    for name, content in RAIL.render(samples).items():
        target = destination / ("rail.trug.json" if name == "rail.json" else name)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
