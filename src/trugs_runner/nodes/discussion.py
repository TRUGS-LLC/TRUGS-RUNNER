# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""The four actions of the runner's declared, bounded discussion form.

These factories author the existing gate declarations. The runner validates
the complete discussion, projects recorded inputs and counts its rounds.
"""

import json

from .interface import Case, File, Node, equals, schema_valid
from .person import person_endpoint


# AGENT developer SHALL IMPLEMENT FUNCTION model_node.
def _model_node(identity, inputs, output, model, prompt, files):
    descriptor = {
        "action_id": identity,
        "action_kind": "model",
        "prompt": prompt,
        "response_contract": {"result_schema": output},
    }
    return Node(
        identity,
        "model",
        File.text(
            identity + "-endpoint",
            "endpoints/" + identity + ".json",
            json.dumps(descriptor, sort_keys=True, indent=2) + "\n",
        ),
        tuple(inputs),
        output,
        (Case("review", {"otherwise": True}),),
        files=tuple(files),
        surface={"model": model},
    )


# AGENT developer SHALL IMPLEMENT FUNCTION discussion_model.
def discussion_model(
    identity,
    *,
    inputs,
    output,
    model,
    prompt="Draft from the reviewed input.",
    files=(),
):
    """Draft content for person review; bind recorded reviewed_input explicitly.

    That selector also supplies the reviewed summary after an explicit restart.
    The single review outcome must route to the declared discussion person.
    """
    return _model_node(identity, inputs, output, model, prompt, files)


# AGENT developer SHALL IMPLEMENT FUNCTION discussion_summary.
def discussion_summary(
    identity,
    *,
    inputs,
    output,
    model,
    prompt="Summarize the reviewed rounds.",
    files=(),
):
    """Summarize recorded reviewed_rounds, then route review to the person pause."""
    return _model_node(identity, inputs, output, model, prompt, files)


# AGENT developer SHALL IMPLEMENT FUNCTION discussion_person.
def discussion_person(
    identity, *, inputs, limit, token="ACCEPT", prompt="Evaluate the bound draft."
):
    """Review latest_result; at the limit both dispositions route to summary.

    Before the limit accept exits and deny returns to the draft. At the limit
    accept_limit and deny_limit both lead to the declared summary action.
    """
    if type(limit) is not int or limit < 1:
        raise ValueError("limit must be a positive integer")
    if not isinstance(token, str) or not token:
        raise ValueError("token must be a nonempty string")
    cases = []
    for at_limit in (False, True):
        rounds = schema_valid(
            "runner_evidence",
            {
                "type": "integer",
                "minimum": limit if at_limit else 1,
                "maximum": limit if at_limit else limit - 1,
            },
            ("completed_rounds",),
        )
        for deny in (False, True):
            disposition = "deny" if deny else "accept"
            cases.append(
                Case(
                    disposition + ("_limit" if at_limit else ""),
                    {
                        "all": [
                            rounds,
                            schema_valid(
                                "person_input",
                                {"not": {"const": token}} if deny else {"const": token},
                            ),
                        ]
                    },
                    returning=deny and not at_limit,
                )
            )
    return Node(
        identity,
        "person",
        person_endpoint(identity, prompt),
        tuple(inputs),
        True,
        tuple(cases),
    )


# AGENT developer SHALL IMPLEMENT FUNCTION discussion_pause.
def discussion_pause(
    identity,
    *,
    inputs,
    token="ACCEPT",
    command="DISCUSS",
    prompt="Review the summary; accept, discuss again or refuse.",
):
    """Review latest_result; restart returns to the draft with reviewed summary."""
    if (
        not isinstance(token, str)
        or not token
        or not isinstance(command, str)
        or not command
        or token == command
    ):
        raise ValueError("token and command must be distinct nonempty strings")
    return Node(
        identity,
        "person",
        person_endpoint(identity, prompt),
        tuple(inputs),
        True,
        (
            Case("accept", equals("person_input", token)),
            Case("restart", equals("person_input", command), True),
            Case("refuse", {"otherwise": True}),
        ),
    )
