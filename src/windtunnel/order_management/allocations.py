"""Allocations (ADR 0003, Netting; GLOSSARY: Allocation)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from windtunnel.kernel import Instrument
from windtunnel.strategy_interface import IntentKey

type AllocationKind = Literal["market", "crossed"]


@dataclass(frozen=True, slots=True)
class Allocation:
    """One intent's signed share in the trading of one instrument from one decision.

    Stage 1 (#53) produces `market` only; #61 adds `crossed`.
    """

    intent: IntentKey
    instrument: Instrument
    quantity: int
    kind: AllocationKind
