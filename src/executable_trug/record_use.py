# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Read recorded positions and requested values for an open runner call."""

from collections.abc import Sequence
from pathlib import Path

from .content import decode_content
from .json_codec import loads
from .record_schema import CODECS, FORMAT, PROFILE, VERSION, RecordError


# AGENT developer SHALL DEFINE RECORD run_entries.
class RunEntries(Sequence):
    """Load an entry only when current work asks for it; retain it within the call."""

    def __init__(self, directory):
        self.paths = sorted(directory.iterdir())
        self.cache = {}

    def __len__(self):
        return len(self.paths)

    def __getitem__(self, index):
        if isinstance(index, slice):
            return [self[i] for i in range(*index.indices(len(self)))]
        if index < 0:
            index += len(self)
        if not 0 <= index < len(self):
            raise IndexError(index)
        if index not in self.cache:
            try:
                self.cache[index] = loads(self.paths[index].read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise RecordError(
                    "record_unusable", detail=str(exc), recorded=False
                ) from exc
        return self.cache[index]

    def append(self, entry):
        self.cache[len(self)] = entry
        self.paths.append(None)


# AGENT developer SHALL DEFINE RECORD run_values.
class RunValues(dict):
    def __init__(self, run, head, position):
        super().__init__()
        self.run = Path(run)
        self.head, self.position = head, position

    # AGENT developer SHALL IMPLEMENT FUNCTION missing_value.
    def __missing__(self, key):
        if key[1] not in CODECS:
            raise RecordError(
                "unsupported_record_format",
                encountered={"codec": key[1]},
                supported={"codec": list(CODECS)},
                recorded=False,
            )
        try:
            source = (
                self.run / "content" / "objects" / (key[0] + ".blob")
            ).read_bytes()
            value = decode_content(source, key[1])
        except RecordError:
            raise
        except (OSError, ValueError, TypeError) as exc:
            replay = self.position and self.position["pending_observation"] is not None
            raise RecordError(
                "gate_replay_unavailable" if replay else "content_lost",
                object_id=key[0],
                detail=str(exc),
                recorded=False,
                head=self.head,
                position=self.position,
                citations=[
                    "SPEC/SPEC-261005-actions-gates-and-step-protocol.md §§2,11"
                ],
            ) from exc
        self[key] = value
        return value


# AGENT developer SHALL IMPLEMENT FUNCTION read_for_use.
def read_for_use(run, expected_head=...):
    """Read positions and history without hashing or replaying earlier entries."""
    from .record import VerifiedRecord, head_of, resolved_position, same_head

    run = Path(run)
    try:
        entries = RunEntries(run / "record" / "entries")
        if not entries:
            raise RecordError("incomplete_record", recorded=False)
        for entry in (entries[0], entries[-1]):
            constants = {
                "format": FORMAT,
                "record_version": VERSION,
                "identity_profile": PROFILE,
            }
            if any(entry.get(k) != v for k, v in constants.items()):
                raise RecordError(
                    "unsupported_record_format",
                    encountered={k: entry.get(k) for k in constants},
                    supported=constants,
                    recorded=False,
                )
        head = head_of(entries[-1])
        if expected_head is not ... and not same_head(expected_head, head):
            raise RecordError(
                "stale_head", expected=expected_head, observed=head, recorded=False
            )
        position = next(
            (
                resolved_position(e)
                for e in reversed(entries)
                if "position" in e["data"]
            ),
            None,
        )
        failed = entries[0]["kind"] == "failed_start"
        latest = next(
            (e for e in reversed(entries) if "position" in e["data"]), entries[0]
        )
        erasure = latest if latest["kind"] in {"erased", "erasure_requested"} else None
        content_status = (
            "available"
            if erasure is None
            else "content_erased"
            if erasure["kind"] == "erased"
            else "erasure_pending"
        )
        values = RunValues(run, head, position)

        def value(ref):
            return values[
                (ref["object_id"], ref["codec"], ref["byte_length"], ref["media_type"])
            ]

        return VerifiedRecord(
            head,
            entries,
            position,
            "failed_start" if failed else position["phase"],
            content_status,
            {},
            None if failed or erasure else value(entries[0]["data"]["input_ref"]),
            None if failed or erasure else value(position["state_ref"]),
            {},
            values,
            tuple(sorted(p.name for p in (run / "record" / "staging").iterdir())),
            chain_integrity=None,
        )
    except RecordError:
        raise
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        StopIteration,
    ) as exc:
        raise RecordError("record_unusable", detail=str(exc), recorded=False) from exc
