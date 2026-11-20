# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""A program worker proposes a member of a captured finite choice set."""

from .interface import Case, Node, operand, schema_valid


# AGENT developer SHALL IMPLEMENT FUNCTION worker.
def worker(identity, endpoint, *, inputs, output, choices, path=(), **declarations):
    """Route each declared proposal by membership; all other results refuse."""
    choices = tuple(choices)
    if not choices or len(set(choices)) != len(choices) or "refused" in choices:
        raise ValueError("choices must be unique and exclude refused")
    cases = tuple(
        Case(
            choice,
            {
                "all": [
                    schema_valid("result", output),
                    {
                        "in": {
                            "field": operand("result", *path),
                            "set": {"value": [choice]},
                        }
                    },
                ]
            },
        )
        for choice in choices
    ) + (Case("refused", {"otherwise": True}),)
    return Node(
        identity, "program", endpoint, tuple(inputs), output, cases, **declarations
    )
