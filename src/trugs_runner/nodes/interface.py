# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""The shared declaration form for library nodes and application nodes.

These objects describe JSON and captured files. They never execute an action or
interpret a gate; the TRUGS runner supplies those operations.
"""

from dataclasses import dataclass, field
from typing import Any


# AGENT developer SHALL DEFINE RECORD file.
@dataclass(frozen=True)
class File:
    """A captured definition, identified within a rail, with exact endpoint bytes."""

    id: str
    path: str
    content: bytes

    # AGENT developer SHALL IMPLEMENT FUNCTION text.
    @classmethod
    def text(cls, identity, path, content):
        return cls(identity, path, content.encode("utf-8"))


# AGENT developer SHALL DEFINE RECORD binding.
@dataclass(frozen=True)
class Binding:
    """One BINDS selection; definition names a File for a data-source binding."""

    name: str
    source: str
    path: tuple = ()
    definition: str | None = None
    selector: str | None = None

    # AGENT developer SHALL IMPLEMENT FUNCTION properties.
    def properties(self):
        result = {"name": self.name, "source": self.source, "path": list(self.path)}
        if self.selector is not None:
            result["selector"] = self.selector
        return result


# AGENT developer SHALL DEFINE RECORD case.
@dataclass(frozen=True)
class Case:
    """An existing gate predicate and outcome, with an optional bounded return."""

    outcome: str
    predicate: dict
    returning: bool = False


# AGENT developer SHALL DEFINE RECORD node.
@dataclass(frozen=True)
class Node:
    """One action, its gate and endpoint, and its input and output declarations.

    Application nodes use this same object. Properties and surface select existing
    runner declarations, including state rules, writable files and pinned prompts.
    Output is a result schema declaration; only a gate's schema_valid checks it.
    """

    id: str
    action_kind: str
    endpoint: File
    inputs: tuple[Binding, ...]
    output: dict | bool
    cases: tuple[Case, ...]
    files: tuple[File, ...] = ()
    surface: dict[str, Any] = field(default_factory=dict)
    properties: dict[str, Any] = field(default_factory=dict)


# AGENT developer SHALL IMPLEMENT FUNCTION operand.
def operand(source, *path):
    return {"source": source, "path": list(path)}


# AGENT developer SHALL IMPLEMENT FUNCTION schema_valid.
def schema_valid(source, schema, path=()):
    return {
        "schema_valid": {
            "field": operand(source, *path),
            "schema": {"value": schema},
        }
    }


# AGENT developer SHALL IMPLEMENT FUNCTION equals.
def equals(source, value, path=()):
    return {"equals": {"field": operand(source, *path), "constant": {"value": value}}}


# AGENT developer SHALL IMPLEMENT FUNCTION count_between.
def count_between(identity, low, high):
    return schema_valid(
        "runner_evidence",
        {"type": "integer", "minimum": low, "maximum": high},
        ("return_counts", identity),
    )
