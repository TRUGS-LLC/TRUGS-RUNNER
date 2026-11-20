# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""The TRUG/L vocabulary, derived from the installed toolchain.

This module retypes no word. Every legal noun, verb, preposition and modal is read
from the `language.trug.json` that `trugs_tools` ships — the opening TRUG in which
the language defines itself. A graph is therefore checked against the vocabulary of
the toolchain that is actually installed, not against a copy that can drift from it.

Fails closed: if `trugs_tools` is not importable, no vocabulary is available and
admission cannot proceed.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from functools import cache, lru_cache
from types import MappingProxyType

SPEECH_NOUN = "noun"
SPEECH_VERB = "verb"
SPEECH_PREPOSITION = "preposition"

ACTORS = "actors"
ARTIFACTS = "artifacts"
CONTAINERS = "containers"
BOUNDARIES = "boundaries"
OUTCOMES = "outcomes"


# AGENT developer SHALL DEFINE RECORD vocabulary_error.
class VocabularyError(Exception):
    """The TRUG/L vocabulary could not be loaded from the installed toolchain."""


# AGENT developer SHALL IMPLEMENT FUNCTION load_words.
@lru_cache(maxsize=1)
def load_words() -> tuple[Mapping[str, object], ...]:
    """Read every vocabulary word from the toolchain's own language TRUG."""

    try:
        from trugs_tools import trl
    except ImportError as exc:  # pragma: no cover - environment-dependent
        raise VocabularyError(
            f"trugs_tools is not importable; the vocabulary cannot be loaded: {exc}"
        ) from exc
    source = getattr(trl, "DEFAULT_LANGUAGE_TRUG", None)
    if source is None:
        raise VocabularyError("trugs_tools exposes no DEFAULT_LANGUAGE_TRUG")
    try:
        with open(source, encoding="utf-8") as handle:
            document = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        raise VocabularyError(
            f"language TRUG is unreadable at {source}: {exc}"
        ) from exc
    nodes = document.get("nodes")
    if not isinstance(nodes, list):
        raise VocabularyError("language TRUG contains no node array")
    words = tuple(
        MappingProxyType(dict(node["properties"]))
        for node in nodes
        if isinstance(node, dict)
        and isinstance(node.get("properties"), dict)
        and "word" in node["properties"]
    )
    if not words:
        raise VocabularyError("language TRUG declares no words")
    return words


# AGENT developer SHALL IMPLEMENT FUNCTION words_of_speech.
@cache
def words_of_speech(speech: str) -> frozenset[str]:
    """Return every word belonging to one part of speech."""

    found = frozenset(
        str(word["word"]) for word in load_words() if word.get("speech") == speech
    )
    if not found:
        raise VocabularyError(f"the vocabulary declares no {speech!r}")
    return found


# AGENT developer SHALL IMPLEMENT FUNCTION nouns_of_subcategory.
@cache
def nouns_of_subcategory(subcategory: str) -> frozenset[str]:
    """Return every noun in one subcategory, such as the Actors."""

    found = frozenset(
        str(word["word"])
        for word in load_words()
        if word.get("speech") == SPEECH_NOUN and word.get("subcategory") == subcategory
    )
    if not found:
        raise VocabularyError(f"the vocabulary declares no {subcategory!r} noun")
    return found


# AGENT developer SHALL IMPLEMENT FUNCTION subcategory_of.
def subcategory_of(noun: str) -> str | None:
    """Return the subcategory of one noun, or None when it is not a noun."""

    for word in load_words():
        if word.get("speech") == SPEECH_NOUN and word.get("word") == noun:
            value = word.get("subcategory")
            return str(value) if value is not None else None
    return None


# AGENT developer SHALL IMPLEMENT FUNCTION is_actor.
def is_actor(noun: str) -> bool:
    """Report whether one noun may bear an obligation or a permission."""

    return noun in nouns_of_subcategory(ACTORS)
