# Copyright 2026 TRUGS LLC
# SPDX-License-Identifier: Apache-2.0

"""Rail parsing and the three distinct identities defined by snapshot §1."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any

from trugs_tools import digest as sdk

from .json_codec import dumps, loads


# AGENT developer SHALL DEFINE RECORD identity_error.
class IdentityError(ValueError):
    """Rail parsing or SDK identity verification failed."""


# AGENT developer SHALL DEFINE RECORD rail_identity.
@dataclass(frozen=True)
class RailIdentity:
    rail_id: str
    rail_l1: str
    rail_bytes_sha256: str


# AGENT developer SHALL IMPLEMENT FUNCTION refuse_derived.
def refuse_derived(document: Any) -> None:
    """Walk every object and array without relying on Python's call stack."""

    pending = [(document, "$")]
    while pending:
        item, location = pending.pop()
        if isinstance(item, dict):
            if "_derived" in item:
                raise IdentityError(
                    f'_derived member refused at {location}["_derived"]'
                )
            pending.extend(
                (value, f"{location}[{dumps(key)}]") for key, value in item.items()
            )
        elif isinstance(item, list):
            pending.extend(
                (value, f"{location}[{index}]") for index, value in enumerate(item)
            )


# AGENT developer SHALL IMPLEMENT FUNCTION parse_rail.
def parse_rail(source: bytes) -> dict[str, Any]:
    """Parse the selected byte buffer unambiguously, before any SDK projection."""

    try:
        document = loads(source.decode("utf-8"), reject_duplicates=True)
    except (UnicodeError, ValueError) as exc:
        raise IdentityError(f"rail is not UTF-8 JSON: {exc}") from exc
    if not isinstance(document, dict):
        raise IdentityError("rail root must be an object")
    refuse_derived(document)
    return document


# AGENT developer SHALL IMPLEMENT FUNCTION rail_identity.
def rail_identity(document: dict[str, Any], byte_digest: str) -> RailIdentity:
    """Use the published SDK and explicitly inspect verify's match result."""

    refuse_derived(document)
    try:
        rail_id = sdk.content_address(document)
        rail_l1 = sdk.digest(document, layer="L1")
        verification = sdk.verify(document, rail_l1, layer="L1")
    except (ValueError, TypeError, RecursionError, OverflowError) as exc:
        raise IdentityError(f"SDK rail identity failed: {exc}") from exc
    if not isinstance(verification, dict) or verification.get("match") is not True:
        raise IdentityError("SDK rail L1 verification failed: match is not true")
    return RailIdentity(rail_id, rail_l1, byte_digest)


# AGENT developer SHALL IMPLEMENT FUNCTION bytes_sha256.
def bytes_sha256(source: bytes) -> str:
    return "sha256:" + hashlib.sha256(source).hexdigest()
