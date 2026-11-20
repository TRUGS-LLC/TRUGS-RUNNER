"""Bound values, fixture identities and final-frame transport."""

import base64
import hashlib
import json
from pathlib import Path


# AGENT developer SHALL IMPLEMENT FUNCTION equal.
def equal(left, right):
    pending = [(left, right)]
    while pending:
        a, b = pending.pop()
        if type(a) is not type(b):
            return False
        if isinstance(a, dict):
            if a.keys() != b.keys():
                return False
            pending.extend((a[k], b[k]) for k in a)
        elif isinstance(a, list):
            if len(a) != len(b):
                return False
            pending.extend(zip(a, b))
        elif a != b:
            return False
    return True


# AGENT developer SHALL IMPLEMENT FUNCTION decode.
def decode(item):
    raw = base64.b64decode(item["base64"], validate=True)
    if hashlib.sha256(raw).hexdigest() != item["sha256"] or len(raw) != item["length"]:
        raise ValueError("byte identity mismatch")
    return raw


# AGENT developer SHALL IMPLEMENT FUNCTION check_sources.
def check_sources(root):
    root = Path(root)
    pack = json.loads((root / "fixture-pack.json").read_text())
    catalogue = json.loads((root / "candidates.json").read_text())
    manifest = json.loads((root / "fixtures/manifest.json").read_text())
    if set(pack["files"]) != {f["path"] for f in manifest["files"]}:
        raise ValueError("fixture inventory mismatch")
    for item in manifest["files"]:
        captured = pack["files"][item["path"]]
        raw = decode(captured)
        if (
            raw != (root / "fixtures" / item["path"]).read_bytes()
            or len(raw) != item["length"]
            or captured["sha256"] != item["sha256"]
        ):
            raise ValueError("fixture source mismatch")
    source = decode(pack["files"]["tictactoe.py"])
    variants = {
        "P": source,
        "T": source.replace(b'TITLE = "ThreeToe"', b'TITLE = "ThreeToe-BROKEN"'),
        "N": source.replace(b" + (next_player,)", b""),
    }
    for name, raw in variants.items():
        if decode(catalogue["entries"][name]) != raw:
            raise ValueError("candidate source mismatch")
    return pack, catalogue


# AGENT developer SHALL IMPLEMENT FUNCTION cycle.
def cycle(value):
    if type(value) is not int or value < 1:
        raise ValueError("current cycle must be an integer")
    return value


# AGENT developer SHALL IMPLEMENT FUNCTION packet.
def packet(catalogue, schedule, number):
    cycle(number)
    entries = catalogue["schedules"][schedule]
    if number > len(entries):
        raise ValueError("schedule has no entry for this cycle")
    return prepared(catalogue["entries"][entries[number - 1]], number)


# AGENT developer SHALL IMPLEMENT FUNCTION prepared.
def prepared(entry, number):
    identity = {key: entry[key] for key in ("name", "sha256", "length")}
    return dict(entry, cycle=number, identity=dict(identity, cycle=number))


# AGENT developer SHALL IMPLEMENT FUNCTION candidate_guard.
def candidate_guard(candidate, number, catalogue):
    cycle(number)
    if (
        type(candidate) is not dict
        or type(candidate.get("cycle")) is not int
        or candidate["cycle"] != number
    ):
        raise ValueError("candidate current cycle mismatch")
    expected = prepared(catalogue["entries"][candidate["name"]], number)
    if not equal(candidate, expected):
        raise ValueError("candidate identity mismatch")
    decode(candidate)


# AGENT developer SHALL IMPLEMENT FUNCTION previous_guard.
def previous_guard(previous, number, catalogue, schedule):
    expected = packet(catalogue, schedule, number - 1)
    if (
        not equal(previous["candidate"], expected)
        or type(previous["cycle"]) is not int
        or previous["cycle"] != number - 1
    ):
        raise ValueError("immediate predecessor mismatch")
    if (
        not equal(
            previous["report"]["summary"], catalogue["summaries"][expected["name"]]
        )
        or expected["name"] == "P"
    ):
        raise ValueError("predecessor checks inconsistent")


# AGENT developer SHALL IMPLEMENT FUNCTION emit.
def emit(request, result, state_patch=None, *, evidence_refs=None):
    response = {
        "step_protocol_version": 2,
        "invocation_token": request["invocation_token"],
        "result": result,
        "evidence_refs": {} if evidence_refs is None else evidence_refs,
    }
    if state_patch is not None:
        response["state_patch"] = state_patch
    print(
        json.dumps(
            {
                "step_protocol_version": 2,
                "invocation_token": request["invocation_token"],
                "sequence": 0,
                "kind": "final",
                "response": response,
            }
        )
    )


# AGENT developer SHALL IMPLEMENT FUNCTION feasibility_report.
def feasibility_report(audits):
    return {
        "audits": audits,
        "findings": {
            name: {
                "candidate": report["candidate"]["identity"],
                "failed_tests": report["report"]["summary"]["failures"],
            }
            for name, report in audits.items()
        },
    }


# AGENT developer SHALL IMPLEMENT FUNCTION feasibility_guard.
def feasibility_guard(report):
    audits = report["audits"]
    if not audits or set(audits) != {f"audit{i}" for i in range(1, len(audits) + 1)}:
        raise ValueError("feasibility input names mismatch")
    for number in range(1, len(audits) + 1):
        audit = audits[f"audit{number}"]
        if not equal(audit["cycle"], number) or not equal(
            audit["candidate"]["cycle"], number
        ):
            raise ValueError("feasibility current cycle mismatch")
    if not equal(report, feasibility_report(audits)):
        raise ValueError("feasibility complete report mismatch")
