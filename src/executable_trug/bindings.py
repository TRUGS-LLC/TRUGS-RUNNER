# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""PR4 supply from PR2's frozen BINDS grammar, without live file lookup."""

from functools import wraps

from .gates import MISSING, resolve_operand
from .json_codec import clone, loads


# AGENT developer SHALL DEFINE RECORD supply_error.
class SupplyError(ValueError):
    def __init__(self, declaration, cause):
        super().__init__(str(cause))
        self.reason = "supply_unresolved"
        self.evidence = {
            "declaration": declaration,
            "cause": {"type": type(cause).__name__, "message": str(cause)},
            "citations": [
                "SPEC/SPEC-261005-actions-gates-and-step-protocol.md §§5,8,11",
                "SPEC/SPEC-261002-driver-and-agent-views.md §§3–5",
            ],
        }
        if isinstance(cause, (UnicodeDecodeError, UnicodeEncodeError)):
            self.evidence["cause"].update(
                encoding=cause.encoding, start=cause.start, end=cause.end
            )


# AGENT developer SHALL IMPLEMENT FUNCTION supply_boundary.
def supply_boundary(declaration):
    """Retain causal evidence for every exception while constructing supply.

    Binding refusals already carry the exact edge and their own citations.
    Nested supply builders add declaration context without losing the cause.
    Process execution and capture are outside this boundary.
    """

    def decorate(function):
        @wraps(function)
        def checked(*args, **kwargs):
            try:
                return function(*args, **kwargs)
            except BindingError:
                raise
            except SupplyError as exc:
                exc.evidence["declaration"].update(declaration(*args, **kwargs))
                raise
            except Exception as exc:
                raise SupplyError(declaration(*args, **kwargs), exc) from exc

        return checked

    return decorate


# AGENT developer SHALL IMPLEMENT FUNCTION action_declaration.
def action_declaration(program, node, *args, **kwargs):
    return {
        "action": node.id,
        "endpoint": node.action.endpoint,
        "command_surface": clone(node.action.command_surface),
    }


# AGENT developer SHALL IMPLEMENT FUNCTION captured_text.
@supply_boundary(lambda action, identity: {"definition": identity})
def captured_text(action, identity):
    return action.definitions[identity].decode("utf-8")


# AGENT developer SHALL DEFINE RECORD binding_error.
class BindingError(ValueError):
    def __init__(self, binding, cause):
        super().__init__("binding_unresolved")
        self.reason = "binding_unresolved"
        self.evidence = {
            "binding": clone(binding),
            "cause": cause,
            "citations": [
                "SPEC/SPEC-261005-actions-gates-and-step-protocol.md §§5,8",
                "SPEC/SPEC-261002-driver-and-agent-views.md §5",
            ],
        }


# AGENT developer SHALL IMPLEMENT FUNCTION select_inputs.
@supply_boundary(
    lambda action, *args, **kwargs: {"bindings": clone(list(action.bindings))}
)
def select_inputs(action, run_input, pre_state, *, recorded=None):
    """Select named values, preserving null and refusing missing or invalid DATA.

    Definition bytes and verified recorded discussion values are the only artifacts.
    """
    selected = {}
    for edge in action.bindings:
        binding = edge["properties"]
        source = binding["source"]
        if source == "recorded":
            if recorded is None or binding["selector"] not in recorded:
                raise BindingError(edge, "verified recorded value unavailable")
            value = recorded[binding["selector"]]
        elif source == "data":
            try:
                value = loads(
                    action.definitions[edge["from_id"]].decode("utf-8"),
                    reject_duplicates=True,
                )
            except (KeyError, ValueError, UnicodeError) as exc:
                raise BindingError(
                    edge, "captured DATA unavailable or invalid JSON"
                ) from exc
        else:
            value = {"run_input": run_input, "state": pre_state}[source]
        value = resolve_operand(
            {"source": source, "path": binding["path"]}, {source: value}
        )
        if value is MISSING:
            raise BindingError(edge, "selected field missing or incompatible path")
        selected[binding["name"]] = clone(value)
    return selected
