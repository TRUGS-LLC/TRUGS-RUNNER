"""One explicit start or continue, saving the returned current head."""

import argparse
import json
from pathlib import Path

from executable_trug import rail
from executable_trug.record_schema import RecordError


# AGENT developer SHALL IMPLEMENT FUNCTION main.
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--snapshot-store", type=Path)
    parser.add_argument("--schedule", default="first")
    parser.add_argument("--expected-head", type=Path)
    parser.add_argument("--head-file", type=Path, required=True)
    parser.add_argument("--person-input", type=Path, help="file holding one JSON value")
    args = parser.parse_args()
    if args.person_input is not None and args.expected_head is None:
        parser.error("--person-input requires --expected-head")
    try:
        if args.expected_head is None:
            root = Path(__file__).resolve().parent
            view = rail.start(
                root / "ladder.trug.json",
                root,
                {"schedule": args.schedule},
                args.run_dir,
                snapshot_store=args.snapshot_store,
                actions_v2=True,
            )
        else:
            view = rail.continue_run(
                args.run_dir,
                json.loads(args.expected_head.read_text()),
                **(
                    {
                        "person_input": {
                            "source": "person",
                            "value": json.loads(args.person_input.read_text()),
                        }
                    }
                    if args.person_input is not None
                    else {}
                ),
            )
        args.head_file.write_text(json.dumps(view["head"]) + "\n")
        if view.get("pending_person") is not None:
            view = {key: view[key] for key in ("head", "position", "pending_person")}
        print(json.dumps(view))
        return 0
    except RecordError as exc:
        print(json.dumps({"error": exc.reason, "evidence": exc.evidence}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
