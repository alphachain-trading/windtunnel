"""Price basis (glossary: Price basis; ADR 0002)."""

from __future__ import annotations

from enum import StrEnum


class PriceBasis(StrEnum):
    """How a snapshot's prices treat corporate actions."""

    SPLIT_ADJUSTED = "split_adjusted"
    RAW = "raw"
