# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Discussion declarations and verified history projections (Actions §§4,6,8,12).

No mutable counter or content cache is authoritative. First loop identity is the
start digest; a later identity is the explicit restarting person transition.
Only accepted person observations pair their exact input with the whole model
result delivered by their verified input binding. Summary and subsequent turns
receive these pairs, never an independent stream of raw model outputs.
New implementation from the specifications; no external source carry.
"""

from .admission import AdmissionError, AdmissionViolation
from .gates import json_equal
from .json_codec import clone

ROLES = ("model", "person", "summary", "pause")
FIELDS = set(ROLES) | {"restart", "acceptance", "command"}
SPEC = "SPEC/SPEC-261005-actions-gates-and-step-protocol.md §§4,6,8,12"


def refuse(location, observed):
    raise AdmissionError(
        "discussion_invalid at " + location,
        evidence=AdmissionViolation(
            "discussion_invalid",
            check="discussion_invalid",
            relative_path=location,
            expected="closed bounded discussion and verified reviewed-value transport",
            observed=observed,
            citations=(SPEC,),
        ),
    )


# AGENT developer SHALL IMPLEMENT FUNCTION declaration.
def declaration(properties):
    d = properties.get("discussion")
    if d is None:
        if "discussion" in properties or "discussion_limit" in properties:
            refuse("root/discussion", d)
        return None
    limit = properties.get("discussion_limit", 12)
    if (
        not isinstance(d, dict)
        or set(d) != FIELDS
        or any(not isinstance(d[k], str) or not d[k] for k in (*ROLES, "restart"))
        or len({d[k] for k in ROLES}) != 4
        or type(limit) is not int
        or limit < 1
        or any(not isinstance(d[k], str) or not d[k] for k in ("acceptance", "command"))
        or json_equal(d["acceptance"], d["command"])
    ):
        refuse("root/discussion", d)
    return clone(d) | {"limit": limit}


def role(action):
    return next(
        (r for r in ROLES if action.discussion and action.discussion[r] == action.id),
        None,
    )


# AGENT developer SHALL IMPLEMENT FUNCTION validate_selector.
def validate_selector(d, identity, edge):
    b = edge["properties"]
    allowed = {
        "person": "latest_result",
        "pause": "latest_result",
        "summary": "reviewed_rounds",
        "model": "reviewed_input",
    }
    r = next((r for r in ROLES if d and d[r] == identity), None)
    if r is None or b["selector"] != allowed[r] or b["path"] != []:
        refuse(identity + "/binding", edge)


def whole_transport(action, origin):
    d = action.discussion
    if not d:
        return False
    expected = d["model"] if role(action) == "person" else d["summary"]
    return origin == expected and any(
        b["properties"]["source"] == "recorded"
        and b["properties"].get("selector") == "latest_result"
        and b["properties"]["path"] == []
        for b in action.bindings
    )


def field(source, path=()):
    return {"source": source, "path": list(path)}


def person_rule(token, *, deny=False):
    schema = {"const": token}
    return {
        "schema_valid": {
            "field": field("person_input"),
            "schema": {"value": {"not": schema} if deny else schema},
        }
    }


def round_rule(low, high):
    return {
        "schema_valid": {
            "field": field("runner_evidence", ["completed_rounds"]),
            "schema": {"value": {"type": "integer", "minimum": low, "maximum": high}},
        }
    }


# AGENT developer SHALL IMPLEMENT FUNCTION validate_discussion.
def validate_discussion(nodes, actions, routes):
    ds = [a.discussion for a in actions.values() if a.discussion]
    if not ds:
        return set()
    d = ds[0]
    if any(d[k] not in actions for k in ROLES):
        refuse("roles", d)
    for r in ROLES:
        a = actions[d[r]]
        if a.kind != ("model" if r in {"model", "summary"} else "person"):
            refuse(r, a.kind)
        if r in {"model", "summary"} and not any(
            b["properties"]["source"] == "recorded" for b in a.bindings
        ):
            refuse(r + "/transport", a.bindings)
        # A reviewed pair may proceed, but model-written state cannot secretly
        # travel beside it into a later model. Persons still receive bound state.
        if r in {"model", "summary"} and any(
            b["properties"]["source"] == "state" for b in a.bindings
        ):
            refuse(r + "/provenance", "independent state transport not proved")
    guarded = set()
    for r, target in (("model", "person"), ("summary", "pause")):
        a, es = actions[d[r]], routes[d[r]]
        if (
            len(es) != 1
            or es[0]["to_id"] != d[target]
            or es[0]["relation"] != "ROUTES"
            or a.gate["cases"][0]["predicate"] != {"otherwise": True}
        ):
            refuse(r + "/continuation", es)
    # A closed canonical four-way partition proves *all* JSON person inputs,
    # with no sampling and no enumeration proportional to the declared limit.
    a, es = actions[d["person"]], routes[d["person"]]
    expected = []
    for at_limit in (False, True):
        for deny in (False, True):
            expected.append(
                {
                    "all": [
                        round_rule(
                            d["limit"] if at_limit else 1,
                            d["limit"] if at_limit else d["limit"] - 1,
                        ),
                        person_rule(d["acceptance"], deny=deny),
                    ]
                }
            )
    cases = a.gate["cases"]
    if len(cases) != 4 or not json_equal([c["predicate"] for c in cases], expected):
        refuse("person/partition", cases)
    edge_map = {e["id"]: e for e in es}
    for i, c in enumerate(cases):
        e = edge_map[c["edge"]]
        target = nodes[e["to_id"]]
        if i >= 2:
            valid = e["to_id"] == d["summary"] and e["relation"] == "ROUTES"
        elif i == 1:
            valid = e["to_id"] == d["model"] and e["relation"] == "RETURNS_TO"
            guarded.add(e["id"])
        else:
            valid = (
                target["properties"].get("kind") == "terminal"
                and e["relation"] == "ROUTES"
            )
        if not valid:
            refuse("person/path", e)
    a = actions[d["pause"]]
    expected_pause = [
        {
            "equals": {
                "field": field("person_input"),
                "constant": {"value": d["acceptance"]},
            }
        },
        {
            "equals": {
                "field": field("person_input"),
                "constant": {"value": d["command"]},
            }
        },
        {"otherwise": True},
    ]
    if not json_equal([c["predicate"] for c in a.gate["cases"]], expected_pause):
        refuse("pause/choices", a.gate)
    edge_map = {e["id"]: e for e in routes[d["pause"]]}
    for i, c in enumerate(a.gate["cases"]):
        e = edge_map[c["edge"]]
        valid = (
            e["id"] == d["restart"]
            and e["to_id"] == d["model"]
            and e["relation"] == "RETURNS_TO"
            if i == 1
            else nodes[e["to_id"]]["properties"].get("kind") == "terminal"
            and e["relation"] == "ROUTES"
        )
        if not valid:
            refuse("pause/path", e)
    guarded.add(d["restart"])
    # External incoming paths could bypass review or enter summary early.
    allowed = {
        d["model"]: {d["person"], d["pause"]},
        d["person"]: {d["model"]},
        d["summary"]: {d["person"]},
        d["pause"]: {d["summary"]},
    }
    root = next(n for n in nodes.values() if "entry" in n["properties"])
    entry = root["properties"]["entry"]
    if entry != d["model"] and (
        entry not in actions or actions[entry].kind not in {"tool", "program"}
    ):
        refuse("entry", entry)
    for source, edges in routes.items():
        for e in edges:
            ordinary_entry = e["to_id"] == d["model"] and actions[source].kind in {
                "tool",
                "program",
            }
            if (
                e["to_id"] in allowed
                and source not in allowed[e["to_id"]]
                and not ordinary_entry
            ):
                refuse("incoming", e)
    return guarded


# AGENT developer SHALL IMPLEMENT FUNCTION recorded_values.
def recorded_values(action, entries, value):
    """Pure projection of an already verified prefix; value resolves content refs."""
    if not action.discussion:
        return None
    from .actions_record import NAMESPACE

    d = action.discussion
    loop_id = entries[0]["digest"]
    completed = 0
    pairs = []
    reviewed_input = []
    latest_result = None
    for e in entries[1:]:
        data = e["data"]
        if (
            e["kind"] == "transition"
            and data["from"] == d["pause"]
            and e["extensions"][NAMESPACE]["selected_edge"] == d["restart"]
        ):
            loop_id = e["digest"]
            completed = 0
            pairs = []
        if e["kind"] != "observation":
            continue
        member = e["extensions"][NAMESPACE]
        identity = data["node"]
        if identity in {d["model"], d["summary"]}:
            latest_result = value(member["output_ref"])
        if identity in {d["person"], d["pause"]}:
            a_role = "person" if identity == d["person"] else "pause"
            # Captured input_ref is checked against latest_result at its intent
            # by the reader, before this observation can enter this projection.
            reviewed_input = {
                "person_input": value(member["output_ref"]),
                "content": clone(latest_result),
            }
            if a_role == "person":
                completed += 1
                pairs.append(clone(reviewed_input))
    return {
        "latest_result": clone(latest_result),
        "reviewed_rounds": pairs,
        "reviewed_input": clone(reviewed_input),
        "context": {"loop_id": loop_id, "completed_rounds": completed},
    }


def context_position(position, recorded):
    if recorded is None:
        return position
    return clone(position) | {"discussion": clone(recorded["context"])}


def prospective(action, position):
    context = position.get("discussion", {"loop_id": None, "completed_rounds": 0})
    return {
        "loop_id": context["loop_id"],
        "completed_rounds": context["completed_rounds"]
        + int(role(action) == "person" and position.get("pending_observation") is None),
    }


def observed_evidence(action, position, recorded):
    result = {"return_counts": dict(position["returns"])}
    result["return_counts"].setdefault(action.id, 0)
    if action.discussion:
        result.update(prospective(action, context_position(position, recorded)))
    return result


def view_recorded(action, view):
    from .person import retained_person_value

    def value(ref):
        return retained_person_value(view.values, ref)

    return recorded_values(action, view.entries, value)
