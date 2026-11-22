"""The canonical JSON of Persistence: sorted keys, no whitespace, UTF-8, NaN refused.

One encoding for the manifests, the provenance, the run metadata and the fingerprint
(ADR 0006, Layout and writing, Fingerprint).
"""

from __future__ import annotations

import json


def canonical_json(value: object) -> bytes:
    """`value` as canonical JSON bytes."""
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")
