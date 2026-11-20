"""Offline replay of captured case layouts, including uncompleted case reports."""

import json
from pathlib import Path

from .layout import LAYOUT, inventory, read_bytes, require, restored
from .verifier import verify as shared_verify


# AGENT developer SHALL IMPLEMENT FUNCTION replay.
def replay(output, *, verify=None):
    verify = shared_verify if verify is None else verify
    output = Path(output).resolve()
    # Inventory first so discovery is bounded and accepts regular files only.
    rows = inventory(output, include_layout=True)
    layouts = [
        output / row["path"]
        for row in rows
        if row["kind"] == "file" and Path(row["path"]).name == LAYOUT
    ]
    reports = []
    for layout in layouts:
        source = layout.parent
        with restored(source) as target:
            expected = json.loads(read_bytes(target / "expectations.json"))
            result = verify(target, expected)
            result["case"] = source.relative_to(output).as_posix()
            reports.append(result)
    retained = (
        json.loads(read_bytes(output / "report.json"))
        if (output / "report.json").exists()
        else None
    )
    require(
        reports or retained is not None,
        "case layouts or explicit uncompleted report required",
    )
    incomplete = []
    if retained is not None:
        represented = {r["case"]: r for r in reports}
        for row in retained["results"]:
            if row["case"] in represented and row["status"] != "passed":
                result = represented[row["case"]]
                result["retained_status"] = row["status"]
                result["cause"] = row.get("cause", "retained case finding")
                if result["status"] == "passed":
                    result["status"] = row["status"]
            if row["case"] not in represented:
                require(
                    row["status"] != "passed", "passed case requires retained layout"
                )
                incomplete.append(
                    {
                        "case": row["case"],
                        "status": row["status"],
                        "cause": row.get("cause", "case evidence incomplete"),
                    }
                )
    return {
        "status": "passed"
        if reports and all(r["status"] == "passed" for r in reports) and not incomplete
        else "incomplete",
        "results": reports + incomplete,
    }
