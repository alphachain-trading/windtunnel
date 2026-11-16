"""Instrument (glossary: Instrument)."""

from __future__ import annotations

from typing import NewType

# An opaque identifier of one tradable security. Validated at the entry points (snapshot
# request, run config), not by a constructor (decision 1 on #53).
Instrument = NewType("Instrument", str)
