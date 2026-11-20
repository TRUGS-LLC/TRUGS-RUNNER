# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Checks on the vocabulary derived from the installed toolchain."""

from __future__ import annotations

import pytest

from executable_trug import vocabulary


# AGENT SHALL VALIDATE RECORD vocabulary SUBJECT_TO INTERFACE specification.
def test_counts_match_the_published_specification() -> None:
    """The nine parts of speech carry the counts SPEC_vocabulary.md publishes."""

    expected = {
        "noun": 26,
        "verb": 80,
        "adjective": 39,
        "adverb": 19,
        "preposition": 18,
        "conjunction": 13,
        "article": 10,
        "pronoun": 7,
        "level_prefix": 21,
    }
    actual = {speech: len(vocabulary.words_of_speech(speech)) for speech in expected}
    assert actual == expected


# AGENT SHALL VALIDATE RECORD noun SUBJECT_TO INTERFACE subcategory.
def test_every_noun_carries_one_known_subcategory() -> None:
    """Each of the 26 nouns falls in exactly one of the five subcategories."""

    subcategories = (
        vocabulary.ACTORS,
        vocabulary.ARTIFACTS,
        vocabulary.CONTAINERS,
        vocabulary.BOUNDARIES,
        vocabulary.OUTCOMES,
    )
    partitioned: set[str] = set()
    for subcategory in subcategories:
        block = vocabulary.nouns_of_subcategory(subcategory)
        assert not (partitioned & block), f"{subcategory} overlaps another subcategory"
        partitioned |= block
    assert partitioned == vocabulary.words_of_speech("noun")


# AGENT SHALL VALIDATE ALL PARTY.
def test_actors_are_the_nouns_that_may_bear_a_modal() -> None:
    """PARTY, AGENT and PRINCIPAL are Actors; DATA and INTERFACE are not."""

    for actor in ("PARTY", "AGENT", "PRINCIPAL"):
        assert vocabulary.is_actor(actor)
    for other in ("DATA", "INTERFACE", "REMEDY"):
        assert not vocabulary.is_actor(other)


# AGENT SHALL VALIDATE RECORD preposition SUBJECT_TO INTERFACE relation.
def test_relations_this_system_relies_on_are_published_prepositions() -> None:
    """ROUTES, RETURNS_TO, BINDS, SUBJECT_TO, IMPLEMENTS, GOVERNS are prepositions."""

    prepositions = vocabulary.words_of_speech("preposition")
    for relation in (
        "ROUTES",
        "RETURNS_TO",
        "BINDS",
        "SUBJECT_TO",
        "IMPLEMENTS",
        "GOVERNS",
    ):
        assert relation in prepositions


# AGENT SHALL VALIDATE DATA subcategory OR RETURN ERROR.
def test_subcategory_of_a_non_noun_is_absent() -> None:
    """A verb and an invented word both resolve to no noun subcategory."""

    assert vocabulary.subcategory_of("DELEGATE") is None
    assert vocabulary.subcategory_of("NOT_A_WORD") is None


# AGENT SHALL VALIDATE RECORD speech OR THROW EXCEPTION.
def test_an_unknown_part_of_speech_fails_closed() -> None:
    """An unknown part of speech raises rather than returning an empty set."""

    with pytest.raises(vocabulary.VocabularyError):
        vocabulary.words_of_speech("preposition_typo")
