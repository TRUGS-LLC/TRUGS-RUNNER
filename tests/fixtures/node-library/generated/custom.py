import json
import sys

r = json.load(sys.stdin)
s = {
    "step_protocol_version": 2,
    "invocation_token": r["invocation_token"],
    "result": r["input"]["task"],
    "evidence_refs": {},
}
print(
    json.dumps(
        {
            "step_protocol_version": 2,
            "invocation_token": r["invocation_token"],
            "sequence": 0,
            "kind": "final",
            "response": s,
        }
    )
)
