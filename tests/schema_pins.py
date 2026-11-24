"""Shared helpers of the schema pin tests (CODING_STANDARDS.md rule 16; #109).

A pin test asserts `(VERSION, schema_digest, reference_value)` against pinned literals,
through the real entry point of the stored format. A failure means the layout changed
without a version bump: bump the version constant named in the message, then update the
pins.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

import pyarrow as pa


def canonical_digest(declared: Any) -> str:
    """SHA-256 of the canonical JSON (sorted keys, no whitespace) of a declaration.

    Dates and instants, which JSON has no form for, enter as their `str`.
    """
    text = json.dumps(declared, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def arrow_columns(schema: pa.Schema) -> list[list[Any]]:
    """Each column as `[name, type, precision, scale, nullable]`."""
    return [
        [
            field.name,
            str(field.type),
            getattr(field.type, "precision", None),
            getattr(field.type, "scale", None),
            field.nullable,
        ]
        for field in schema
    ]


def pin_message(what: str, version_name: str, adr: str) -> str:
    """The failure message of a pin test."""
    return f"{what} changed: bump {version_name} ({adr}) and update the pins"
