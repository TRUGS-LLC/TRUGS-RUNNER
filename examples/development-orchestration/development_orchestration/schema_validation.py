# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Stack-independent evaluation of the protocol's recursive Unicode schema."""

from __future__ import annotations

from typing import Any

from capabilities.role_runtime import RoleProtocolError, _validate_unicode_scalars
from jsonschema import Draft202012Validator, ValidationError, validators
from referencing import Resource
from referencing.jsonschema import DRAFT202012

_STANDARD_REF = Draft202012Validator.VALIDATORS["$ref"]
_UNICODE_SCALAR_JSON_REF = "#/$defs/unicodeScalarJson"


def _stack_independent_ref(validator: Any, reference: str, instance: Any, schema: Any):
    if reference != _UNICODE_SCALAR_JSON_REF:
        yield from _STANDARD_REF(validator, reference, instance, schema)
        return
    try:
        _validate_unicode_scalars(instance, "schema instance")
    except RoleProtocolError as exc:
        yield ValidationError(str(exc))


UnicodeScalarDraft202012Validator = validators.extend(
    Draft202012Validator,
    {"$ref": _stack_independent_ref},
)


# AGENT developer SHALL IMPLEMENT FUNCTION schema_resource.
def schema_resource(document: dict[str, Any]) -> Resource[Any]:
    """Register a Draft 2020-12 schema while retaining this validator subclass."""

    contents = dict(document)
    contents.pop("$schema", None)
    return Resource.from_contents(contents, default_specification=DRAFT202012)
