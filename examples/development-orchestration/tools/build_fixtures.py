# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Render standalone requests and the four exact code-buildability fixtures."""

from __future__ import annotations

import json
import sys
from copy import deepcopy
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from capabilities.orchestration_runtime import (
    ROLES,
    initial_workflow,
    make_role_request,
    validate_project,
)
from capabilities.role_runtime import digest, run_role


def write(path: Path, document: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")


def reidentify(request: dict[str, Any]) -> dict[str, Any]:
    core = {key: value for key, value in request.items() if key != "request_id"}
    return {"request_id": digest(core), **core}


def main() -> None:
    project = validate_project(
        json.loads(
            (ROOT / "fixtures" / "project-valid.json").read_text(encoding="utf-8")
        )
    )
    workflow = initial_workflow(project)
    requests: dict[str, dict[str, Any]] = {}
    unicode_context = {
        "ascii": "plain",
        "bmp": "café Ελληνικά",
        "non_bmp": "😀 𝄞",
        "combining": "e\u0301",
        "literal_backslash_u": r"\ud800 \udfff \ud83d\ude00",
        "nested": [{"ключ": "значение"}],
    }
    for role in ROLES:
        request = make_role_request(role, workflow)
        requests[role] = request
        write(ROOT / "fixtures" / "requests" / f"{role}.json", request)
        unicode_request = deepcopy(request)
        unicode_request["context"].append(
            {
                "id": "unicode-policy",
                "kind": "json",
                "value": deepcopy(unicode_context),
            }
        )
        write(
            ROOT / "fixtures" / "unicode" / f"{role}.json",
            reidentify(unicode_request),
        )
        workflow["responses"][role] = run_role(request, role)

    code = requests["code"]
    variants: dict[str, dict[str, Any]] = {}

    contradictory = deepcopy(code)
    conflict = deepcopy(contradictory["input"]["contract"]["items"][0])
    conflict["id"] = "S-CONFLICT"
    conflict["check"]["expected"] = "different bytes\n"
    contradictory["input"]["contract"]["items"].append(conflict)
    variants["contradictory-specifications"] = reidentify(contradictory)

    unmeasurable = deepcopy(code)
    unmeasurable["input"]["contract"]["items"][0]["check"]["kind"] = "manual_review"
    variants["unmeasurable-specification"] = reidentify(unmeasurable)

    impossible = deepcopy(code)
    impossible["input"]["contract"]["items"][0]["requires"]["environment"].append(
        "air-gapped-gpu"
    )
    variants["impossible-frozen-environment"] = reidentify(impossible)

    unavailable = deepcopy(code)
    unavailable["input"]["contract"]["items"][0]["requires"]["capabilities"].append(
        "write-live-repository"
    )
    variants["unavailable-capability"] = reidentify(unavailable)

    unavailable_authority = deepcopy(code)
    unavailable_authority["input"]["contract"]["items"][0]["requires"][
        "authority"
    ].append("deploy-production")
    variants["unavailable-authority"] = reidentify(unavailable_authority)

    for name, request in variants.items():
        write(ROOT / "fixtures" / "buildability" / f"{name}.json", request)


if __name__ == "__main__":
    main()
