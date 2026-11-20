# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""A tool's result-schema gate can return under a runner-observed bound."""

from .interface import Case, Node, count_between, schema_valid


# AGENT developer SHALL IMPLEMENT FUNCTION tool.
def tool(identity, endpoint, *, inputs, output, bound=None, **declarations):
    """A bound counts return traversals; at that count the tool takes limit."""
    valid = schema_valid("result", output)
    properties = dict(declarations.pop("properties", {}))
    if bound is None:
        cases = (Case("valid", valid),)
    else:
        if type(bound) is not int or bound < 1:
            raise ValueError("bound must be a positive integer")
        properties["bound"] = bound
        cases = (
            Case(
                "repeat", {"all": [count_between(identity, 0, bound - 1), valid]}, True
            ),
            Case("limit", {"all": [count_between(identity, bound, bound), valid]}),
        )
    return Node(
        identity,
        "tool",
        endpoint,
        tuple(inputs),
        output,
        cases
        + (
            Case(
                "invalid",
                {"otherwise": True}
                if bound is None
                else schema_valid("result", {"not": output}),
            ),
        ),
        properties=properties,
        **declarations,
    )
