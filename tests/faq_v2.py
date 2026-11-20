# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""FAQ exercises using public start/continue and verified retained operands."""

import json
import shutil
import sys
from pathlib import Path

from letter_v2 import advance, drive, observation, response, value

from executable_trug import rail
from executable_trug.pin import pin_graph

EXAMPLE = Path(__file__).resolve().parents[1] / "examples/faq-answer"
QUESTION = "How do I reset my password?"

__all__ = ["advance", "drive", "observation", "response", "start", "value"]


# AGENT developer SHALL IMPLEMENT FUNCTION start.
def start(tmp_path, question=QUESTION, *, edit=None, worker=None):
    root = tmp_path / "faq"
    shutil.copytree(EXAMPLE, root)
    graph = root / "faq-answer.trug.json"
    if edit:
        document = json.loads(graph.read_text())
        edit(document, root)
        graph.write_text(json.dumps(document))
        pin_graph(graph, root)
    run = tmp_path / "run"
    view = rail.start(
        graph, root, question, run, snapshot_store=tmp_path / "store", actions_v2=True
    )
    command = (
        worker
        if worker is not None
        else f"{sys.executable} {root}/workers/deterministic_worker.py"
    )
    return run, view, {"EXECUTABLE_TRUG_AGENT": command}, root
