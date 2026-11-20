# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Exact acceptance and finite choices over fresh person input."""

import json

from .interface import Case, File, Node, count_between, equals, schema_valid


# AGENT developer SHALL IMPLEMENT FUNCTION person_endpoint.
def person_endpoint(identity, prompt):
    declaration = {
        "action_id": identity,
        "action_kind": "person",
        "prompt": prompt,
        "response_contract": {
            "description": "Submit a JSON value for the declared gate."
        },
    }
    return File.text(
        identity + "-endpoint",
        "endpoints/" + identity + ".json",
        json.dumps(declaration, sort_keys=True, indent=2) + "\n",
    )


# AGENT developer SHALL IMPLEMENT FUNCTION approve.
def approve(
    identity, *, inputs, token="ACCEPT", denials=2, prompt="Review the bound input."
):
    """Allow exactly denials refusals, returning before the final refusal.

    The runner counts returns from zero, so two denials allow one return. A
    returning deny outcome must route to this action or to an earlier action.
    """
    if type(denials) is not int or denials < 1:
        raise ValueError("denials must be a positive integer")
    cases = [Case("accept", equals("person_input", token))]
    deny = schema_valid("person_input", {"not": {"const": token}})
    if denials > 1:
        cases.append(
            Case(
                "deny",
                {"all": [count_between(identity, 0, denials - 2), deny]},
                True,
            )
        )
    cases.append(
        Case(
            "limit", {"all": [count_between(identity, denials - 1, denials - 1), deny]}
        )
    )
    return Node(
        identity,
        "person",
        person_endpoint(identity, prompt),
        tuple(inputs),
        True,
        tuple(cases),
        properties={"bound": denials - 1} if denials > 1 else {},
    )


# AGENT developer SHALL IMPLEMENT FUNCTION choose.
def choose(identity, *, inputs, choices, prompt="Choose one declared value."):
    """Map outcome names to exact JSON values, with refused as the fallback."""
    if not choices or "refused" in choices:
        raise ValueError("choices must be nonempty and exclude refused")
    return Node(
        identity,
        "person",
        person_endpoint(identity, prompt),
        tuple(inputs),
        True,
        tuple(
            Case(name, equals("person_input", value)) for name, value in choices.items()
        )
        + (Case("refused", {"otherwise": True}),),
    )
