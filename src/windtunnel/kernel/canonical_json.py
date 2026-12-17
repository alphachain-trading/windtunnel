"""The canonical JSON encoding of the stored manifests, run config, provenance, fingerprint and IDs.

Sorted keys, no whitespace, UTF-8, floats in their shortest round-trip form, NaN and
infinity refused (ADR 0004, Canonical form; ADR 0002, Identity; ADR 0006, Layout and
writing, Fingerprint; ADR 0008, kernel row).
"""

from __future__ import annotations

import json

# A JSON value as the canonical form writes it.
type JsonValue = bool | int | float | str | list[JsonValue] | dict[str, JsonValue] | None


def canonical_json(value: JsonValue) -> bytes:
    """`value` as canonical JSON bytes."""
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")
