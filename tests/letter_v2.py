# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Letter migration exercises only public v2 start/continue and verified content."""

import json
import shutil
import sys
from pathlib import Path

from executable_trug import rail
from executable_trug.pin import pin_graph
from executable_trug.record import read_record

EXAMPLE = Path(__file__).resolve().parents[1] / "examples/letter-classification"


# AGENT developer SHALL IMPLEMENT FUNCTION install.
def install(tmp_path, edit=None):
    root = tmp_path / "letter"
    shutil.copytree(EXAMPLE, root)
    graph = root / "letter-classification.trug.json"
    if edit:
        document = json.loads(graph.read_text())
        edit(document, root)
        graph.write_text(json.dumps(document))
        pin_graph(graph, root)
    return graph, root


# AGENT developer SHALL IMPLEMENT FUNCTION start.
def start(tmp_path, word="R", *, edit=None, worker=None):
    graph, root = install(tmp_path, edit)
    run = tmp_path / "run"
    result = rail.start(
        graph, root, word, run, snapshot_store=tmp_path / "store", actions_v2=True
    )
    command = (
        worker
        if worker is not None
        else f"{sys.executable} {root}/workers/deterministic_worker.py"
    )
    return run, result, {"EXECUTABLE_TRUG_AGENT": command}, root


# AGENT developer SHALL IMPLEMENT FUNCTION advance.
def advance(run, view, adapter, **kw):
    return rail.continue_run(run, view["head"], adapter_values=adapter, **kw)


# AGENT developer SHALL IMPLEMENT FUNCTION drive.
def drive(run, view, adapter, stop=None):
    for _ in range(1000):
        if (
            view["position"]["cursor"] == stop
            or view["position"]["phase"] != "running"
            or view.get("pending_person")
        ):
            return view
        view = advance(run, view, adapter)
    raise AssertionError("letter did not stop")


# AGENT developer SHALL IMPLEMENT FUNCTION value.
def value(view, ref):
    return view.values[
        (ref["object_id"], ref["codec"], ref["byte_length"], ref["media_type"])
    ]


# AGENT developer SHALL IMPLEMENT FUNCTION observation.
def observation(view, node):
    return next(
        e
        for e in reversed(view.entries)
        if e["kind"] == "observation" and e["data"]["node"] == node
    )


# AGENT developer SHALL IMPLEMENT FUNCTION response.
def response(view, node):
    return value(view, observation(view, node)["data"]["response_ref"])


class LetterOperations:
    """Test notation for one v2 continue per action, retaining every returned head.

    transition checks the already computed gate route; it never mutates a run.
    The legacy-shaped assertions remain readable without a v1 execution path.
    """

    # AGENT developer SHALL IMPLEMENT FUNCTION __init__.
    def __init__(self):
        self.views = {}
        self.adapters = {}
        self.outcomes = {}

    # AGENT developer SHALL IMPLEMENT FUNCTION start.
    def start(self, graph, root, word, run):
        import os

        self.views[run] = rail.start(
            graph,
            root,
            word,
            run,
            snapshot_store=Path(run).parent / "store",
            actions_v2=True,
        )
        self.adapters[run] = {
            "EXECUTABLE_TRUG_AGENT": os.environ.get("EXECUTABLE_TRUG_AGENT", "")
        }
        return self.views[run]

    # AGENT developer SHALL IMPLEMENT FUNCTION read_state.
    def read_state(self, run):
        from conftest import verified_state

        return verified_state(run)

    # AGENT developer SHALL IMPLEMENT FUNCTION execute.
    def execute(self, run):
        self.views[run] = advance(run, self.views[run], self.adapters[run])
        record = read_record(run, self.views[run]["head"])
        self.outcomes[run] = record.entries[-1]["data"].get("outcome")
        return self.views[run] | {"observed_outcome": self.outcomes[run]}

    # AGENT developer SHALL IMPLEMENT FUNCTION transition.
    def transition(self, run, outcome):
        assert outcome == self.outcomes[run]
        return self.views[run]

    # AGENT developer SHALL IMPLEMENT FUNCTION surface.
    def surface(self, run):
        view = self.views[run]
        return view | view["position"]

    # AGENT developer SHALL IMPLEMENT FUNCTION drive.
    def drive(self, run):
        self.views[run] = drive(run, self.views[run], self.adapters[run])
        return self.views[run]
