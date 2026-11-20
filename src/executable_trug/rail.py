# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Public v2 execution and verified read-only state inspection."""

from .record import read_record
from .record_schema import RecordError
from .runner import continue_run, start

# Captured development definitions import this historical exception spelling.
# It names the sole structured record exception, with no mutable engine behind it.
RailError = RecordError

__all__ = [
    "RailError",
    "continue_run",
    "read_state",
    "start",
]


# AGENT developer SHALL IMPLEMENT FUNCTION read_state.
def read_state(run_dir, retained_head=None):
    """Materialize verified position and content without executing or appending."""
    view = read_record(run_dir, retained_head)
    return {
        "head": view.head,
        "position": view.position,
        "programme_state": view.state,
        "word": view.input,
        "status": view.status,
        "content_status": view.content_status,
        "content_evidence": view.content_evidence,
        "chain_integrity": view.chain_integrity,
    }
