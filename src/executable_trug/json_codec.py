# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Stack-independent JSON decoding, encoding, and copying.

The standard-library JSON implementation recursively descends containers.  This
module keeps the same JSON data model while representing descent explicitly, so
an admitted document's nesting is bounded by its bytes and available memory, not
by Python's ambient recursion limit.
"""

from __future__ import annotations

import json
import math
import re
from json.decoder import scanstring
from json.encoder import encode_basestring, encode_basestring_ascii
from typing import Any

_WHITESPACE = " \t\n\r"
_MISSING = object()
_NUMBER = re.compile(r"(-?(?:0|[1-9][0-9]*))(\.[0-9]+)?([eE][+-]?[0-9]+)?")
_PRETTY_DEPTH = 64


def _skip_whitespace(source: str, index: int) -> int:
    length = len(source)
    while index < length and source[index] in _WHITESPACE:
        index += 1
    return index


def _integer_from_text(source: str) -> int:
    """Parse an integer without the process-global decimal digit limit."""

    negative = source.startswith("-")
    digits = source[1:] if negative else source
    value = 0
    first = len(digits) % 9 or 9
    value = int(digits[:first])
    for index in range(first, len(digits), 9):
        value = value * 1_000_000_000 + int(digits[index : index + 9])
    return -value if negative else value


# AGENT developer SHALL IMPLEMENT FUNCTION loads.
def loads(source: str, *, reject_duplicates: bool = False) -> Any:
    """Decode JSON iteratively; boundaries can refuse duplicate object members."""

    if not isinstance(source, str):
        raise TypeError("JSON input must be str")

    root: Any = _MISSING
    stack: list[dict[str, Any]] = []
    index = 0

    def fail(message: str, position: int | None = None) -> None:
        raise json.JSONDecodeError(
            message, source, index if position is None else position
        )

    def attach(value: Any) -> None:
        nonlocal root
        if not stack:
            if root is not _MISSING:
                fail("Extra data")
            root = value
            return
        frame = stack[-1]
        if frame["kind"] == "array":
            frame["value"].append(value)
        else:
            frame["value"][frame["key"]] = value
            frame["key"] = None
        frame["state"] = "comma_or_end"

    def parse_value() -> None:
        nonlocal index
        index = _skip_whitespace(source, index)
        if index >= len(source):
            fail("Expecting value")
        character = source[index]
        if character == "{":
            value: dict[str, Any] = {}
            attach(value)
            stack.append(
                {"kind": "object", "value": value, "state": "first_key", "key": None}
            )
            index += 1
            return
        if character == "[":
            value_list: list[Any] = []
            attach(value_list)
            stack.append({"kind": "array", "value": value_list, "state": "first_value"})
            index += 1
            return
        if character == '"':
            value, index = scanstring(source, index + 1, True)
            attach(value)
            return
        constants = (("null", None), ("true", True), ("false", False))
        for spelling, value in constants:
            if source.startswith(spelling, index):
                index += len(spelling)
                attach(value)
                return
        non_finite = (
            ("-Infinity", -math.inf),
            ("Infinity", math.inf),
            ("NaN", math.nan),
        )
        for spelling, value in non_finite:
            if source.startswith(spelling, index):
                index += len(spelling)
                attach(value)
                return
        match = _NUMBER.match(source, index)
        if match is None:
            fail("Expecting value")
        integer, fraction, exponent = match.groups()
        token = match.group(0)
        value = float(token) if fraction or exponent else _integer_from_text(integer)
        index = match.end()
        attach(value)

    while True:
        if not stack:
            if root is _MISSING:
                parse_value()
                continue
            index = _skip_whitespace(source, index)
            if index != len(source):
                fail("Extra data")
            return root

        frame = stack[-1]
        index = _skip_whitespace(source, index)
        if frame["kind"] == "array":
            state = frame["state"]
            if state == "first_value":
                if index < len(source) and source[index] == "]":
                    stack.pop()
                    index += 1
                else:
                    frame["state"] = "value"
                    parse_value()
            elif state == "value":
                parse_value()
            else:
                if index >= len(source):
                    fail("Expecting ',' delimiter")
                if source[index] == "]":
                    stack.pop()
                    index += 1
                elif source[index] == ",":
                    frame["state"] = "value"
                    index += 1
                else:
                    fail("Expecting ',' delimiter")
            continue

        state = frame["state"]
        if state in {"first_key", "key"}:
            if state == "first_key" and index < len(source) and source[index] == "}":
                stack.pop()
                index += 1
                continue
            if index >= len(source) or source[index] != '"':
                fail("Expecting property name enclosed in double quotes")
            frame["key"], index = scanstring(source, index + 1, True)
            if reject_duplicates and frame["key"] in frame["value"]:
                fail(f"Duplicate object member {frame['key']!r}")
            frame["state"] = "colon"
        elif state == "colon":
            if index >= len(source) or source[index] != ":":
                fail("Expecting ':' delimiter")
            frame["state"] = "value"
            index += 1
        elif state == "value":
            parse_value()
        else:
            if index >= len(source):
                fail("Expecting ',' delimiter")
            if source[index] == "}":
                stack.pop()
                index += 1
            elif source[index] == ",":
                frame["state"] = "key"
                index += 1
            else:
                fail("Expecting ',' delimiter")


def _integer_text(value: int) -> str:
    """Render an integer without the process-global decimal digit limit."""

    if value == 0:
        return "0"
    negative = value < 0
    remaining = -value if negative else value
    chunks: list[int] = []
    while remaining:
        remaining, chunk = divmod(remaining, 1_000_000_000)
        chunks.append(chunk)
    rendered = str(chunks.pop()) + "".join(f"{chunk:09d}" for chunk in reversed(chunks))
    return "-" + rendered if negative else rendered


def _key_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, int):
        return _integer_text(value)
    if isinstance(value, float):
        return json.dumps(value)
    raise TypeError(
        f"keys must be str, int, float, bool or None, not {type(value).__name__}"
    )


# AGENT developer SHALL IMPLEMENT FUNCTION dumps.
def dumps(value: Any, *, sort_keys: bool = False, ensure_ascii: bool = True) -> str:
    """Encode one JSON value without recursively descending its containers."""

    quote = encode_basestring_ascii if ensure_ascii else encode_basestring
    chunks: list[str] = []
    active: set[int] = set()
    stack: list[tuple[Any, ...]] = [("value", value)]

    while stack:
        action = stack.pop()
        kind = action[0]
        if kind == "sequence":
            sequence, position, identity = action[1:]
            if position >= len(sequence):
                chunks.append("]")
                active.remove(identity)
                continue
            if position:
                chunks.append(",")
            stack.append(("sequence", sequence, position + 1, identity))
            stack.append(("value", sequence[position]))
            continue
        if kind == "mapping":
            mapping, keys, position, identity = action[1:]
            if position >= len(keys):
                chunks.append("}")
                active.remove(identity)
                continue
            if position:
                chunks.append(",")
            key = keys[position]
            chunks.append(quote(_key_text(key)))
            chunks.append(":")
            stack.append(("mapping", mapping, keys, position + 1, identity))
            stack.append(("value", mapping[key]))
            continue

        item = action[1]
        if item is None:
            chunks.append("null")
        elif item is True:
            chunks.append("true")
        elif item is False:
            chunks.append("false")
        elif isinstance(item, str):
            chunks.append(quote(item))
        elif isinstance(item, int):
            chunks.append(_integer_text(item))
        elif isinstance(item, float):
            chunks.append(json.dumps(item))
        elif isinstance(item, (list, tuple)):
            identity = id(item)
            if identity in active:
                raise ValueError("Circular reference detected")
            active.add(identity)
            chunks.append("[")
            stack.append(("sequence", item, 0, identity))
        elif isinstance(item, dict):
            identity = id(item)
            if identity in active:
                raise ValueError("Circular reference detected")
            active.add(identity)
            keys = list(item)
            if sort_keys:
                keys.sort()
            chunks.append("{")
            stack.append(("mapping", item, keys, 0, identity))
        else:
            raise TypeError(
                f"Object of type {type(item).__name__} is not JSON serializable"
            )
    return "".join(chunks)


def _is_shallow(value: Any) -> bool:
    pending = [(value, 0)]
    seen: set[int] = set()
    while pending:
        item, depth = pending.pop()
        if not isinstance(item, (dict, list, tuple)):
            continue
        identity = id(item)
        if identity in seen:
            continue
        seen.add(identity)
        if depth >= _PRETTY_DEPTH:
            return False
        nested = item.values() if isinstance(item, dict) else item
        pending.extend((child, depth + 1) for child in nested)
    return True


# AGENT developer SHALL IMPLEMENT FUNCTION dumps_pretty.
def dumps_pretty(
    value: Any, *, sort_keys: bool = False, ensure_ascii: bool = True
) -> str:
    """Preserve ordinary pretty output and normalize deep JSON compactly."""

    if _is_shallow(value):
        try:
            return json.dumps(
                value,
                indent=2,
                sort_keys=sort_keys,
                ensure_ascii=ensure_ascii,
            )
        except RecursionError:
            pass
    return dumps(value, sort_keys=sort_keys, ensure_ascii=ensure_ascii)


# AGENT developer SHALL IMPLEMENT FUNCTION clone.
def clone(value: Any) -> Any:
    """Copy one JSON value without using Python's recursive deepcopy protocol."""

    return loads(dumps(value, ensure_ascii=True))
