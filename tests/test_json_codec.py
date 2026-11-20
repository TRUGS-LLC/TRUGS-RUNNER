# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""The rail's JSON codec is byte-compatible and stack-independent."""

from __future__ import annotations

import json
import math
import sys
from contextlib import contextmanager

import pytest

from executable_trug.json_codec import clone, dumps, dumps_pretty, loads


@contextmanager
def _recursion_limit(limit: int):
    previous = sys.getrecursionlimit()
    sys.setrecursionlimit(limit)
    try:
        yield
    finally:
        sys.setrecursionlimit(previous)


# AGENT SHALL VALIDATE RECORD json SUBJECT_TO INTERFACE canonical_json.
def test_shallow_encoding_matches_the_standard_library() -> None:
    values = (
        None,
        True,
        False,
        0,
        -17,
        1.25,
        -0.0,
        math.inf,
        -math.inf,
        math.nan,
        "café 😀\n",
        [1, {"z": None, "a": "e\u0301"}],
        {"z": [False, 3.5], "a": {"key": "value"}},
        ("tuple", 2),
        {1: "integer key", None: "null key"},
    )
    for value in values:
        for sort_keys in (False, True):
            for ensure_ascii in (False, True):
                if (
                    sort_keys
                    and isinstance(value, dict)
                    and not all(isinstance(key, str) for key in value)
                ):
                    continue
                assert dumps(
                    value, sort_keys=sort_keys, ensure_ascii=ensure_ascii
                ) == json.dumps(
                    value,
                    sort_keys=sort_keys,
                    ensure_ascii=ensure_ascii,
                    separators=(",", ":"),
                )
    ordinary = {"z": [1, 2], "a": "value"}
    assert dumps_pretty(ordinary, sort_keys=True, ensure_ascii=False) == json.dumps(
        ordinary, indent=2, sort_keys=True, ensure_ascii=False
    )


# AGENT SHALL VALIDATE RECORD json SUBJECT_TO INTERFACE json_decoder.
def test_shallow_decoding_matches_the_standard_library() -> None:
    documents = (
        "null",
        "true",
        "false",
        "0",
        "-17",
        "1.25e+3",
        "NaN",
        "Infinity",
        "-Infinity",
        '"\\ud83d\\ude00"',
        '"\\ud800"',
        '{"duplicate":1,"duplicate":2}',
        '[1,{"escaped":"line\\nfeed"}]',
    )
    for document in documents:
        expected = json.loads(document)
        actual = loads(document)
        if isinstance(expected, float) and math.isnan(expected):
            assert math.isnan(actual)
        else:
            assert actual == expected


# AGENT SHALL VALIDATE RECORD invalid_json SUBJECT_TO INTERFACE json_decoder.
def test_malformed_documents_are_refused() -> None:
    documents = (
        "",
        "[",
        "[1,]",
        "[1 2]",
        "{",
        '{"key":}',
        '{"key":1,}',
        "{1:2}",
        "01",
        "1.",
        "true false",
        '"unterminated',
    )
    for document in documents:
        with pytest.raises(json.JSONDecodeError):
            loads(document)


# AGENT SHALL VALIDATE RECORD json SUBJECT_TO INTERFACE stack_independent_json.
def test_deep_round_trip_and_clone_ignore_the_ambient_recursion_limit() -> None:
    depth = 4_096
    value = "leaf"
    for _ in range(depth):
        value = [value]
    encoded = dumps(value)
    assert "\n" not in dumps_pretty(value)
    for limit in (200, 750):
        with _recursion_limit(limit):
            decoded = loads(encoded)
            copied = clone(decoded)
            assert dumps(copied) == encoded
    for _ in range(depth):
        copied = copied[0]
    assert copied == "leaf"


# AGENT SHALL VALIDATE RECORD json SUBJECT_TO INTERFACE canonical_json.
def test_cycles_reach_a_typed_encoding_failure() -> None:
    value: list[object] = []
    value.append(value)
    with pytest.raises(ValueError, match="Circular reference detected"):
        dumps(value)


# AGENT SHALL VALIDATE RECORD json SUBJECT_TO INTERFACE json_decoder.
def test_large_integer_round_trip_ignores_the_process_digit_limit() -> None:
    encoded = "1" * 5_000
    value = loads(encoded)
    assert dumps(value) == encoded


@pytest.mark.parametrize(
    "source",
    ['{"x":null,"x":2}', '{"x":{},"\\u0078":[]}', '[{"x":[{"a":1,"a":2}]}]'],
)
# AGENT SHALL VALIDATE RECORD duplicate_members SUBJECT_TO INTERFACE strict_json.
def test_strict_mode_refuses_duplicates_but_domain_mode_retains_last_value(source):
    loads(source)
    with pytest.raises(json.JSONDecodeError, match="Duplicate object member"):
        loads(source, reject_duplicates=True)


# AGENT SHALL VALIDATE RECORD deep_json SUBJECT_TO INTERFACE strict_json.
def test_strict_duplicate_check_ignores_the_ambient_recursion_limit():
    prefix = '[{"nested":' * 2048
    suffix = "}]" * 2048
    with _recursion_limit(200):
        loads(prefix + '"leaf"' + suffix, reject_duplicates=True)
        with pytest.raises(json.JSONDecodeError, match="Duplicate object member"):
            loads(prefix + '{"x":1,"x":2}' + suffix, reject_duplicates=True)
