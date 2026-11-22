"""Artifact kind `per_intent_pnl`, version 1 (ADR 0006, Artifacts, Per-intent PnL).

Per strategy ID, intent ID and instrument with at least one filled allocation: filled
quantity, average entry price, realized PnL and commission, replayed from the stored
`allocations` with the intent book's arithmetic (`windtunnel.intent_pnl`; D1, D8 on #65).
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Final, cast

from windtunnel.analysis.artifacts import read_current
from windtunnel.intent_pnl import replay
from windtunnel.kernel import AllocationRow, Instrument
from windtunnel.persistence import ArtifactColumnType

PER_INTENT_PNL_KIND: Final = "per_intent_pnl"
PER_INTENT_PNL_VERSION: Final = 1

COLUMNS: Final = (
    ("strategy_id", ArtifactColumnType.STRING),
    ("intent_id", ArtifactColumnType.STRING),
    ("instrument", ArtifactColumnType.STRING),
    ("filled_quantity", ArtifactColumnType.INT64),
    ("average_entry_price", ArtifactColumnType.DECIMAL_SCALE_6),
    ("realized_pnl", ArtifactColumnType.DECIMAL_SCALE_2),
    ("commission", ArtifactColumnType.DECIMAL_SCALE_2),
)


@dataclass(frozen=True, slots=True)
class PerIntentPnlRow:
    """One row of `per_intent_pnl` v1; `average_entry_price` is None at zero filled
    quantity (a leg filled and later closed keeps its row)."""

    strategy_id: str
    intent_id: str
    instrument: Instrument
    filled_quantity: int
    average_entry_price: Decimal | None
    realized_pnl: Decimal
    commission: Decimal


def per_intent_pnl(allocations: Iterable[AllocationRow]) -> tuple[PerIntentPnlRow, ...]:
    """The rows, sorted by (strategy ID, intent ID, instrument)."""
    return tuple(
        PerIntentPnlRow(
            strategy_id=key[0],
            intent_id=key[1],
            instrument=key[2],
            filled_quantity=leg.position.quantity,
            average_entry_price=leg.position.average_entry_price,
            realized_pnl=leg.position.realized_pnl,
            commission=leg.commission,
        )
        for key, leg in sorted(replay(allocations).items())
    )


def to_artifact_rows(rows: Iterable[PerIntentPnlRow]) -> tuple[dict[str, object], ...]:
    return tuple(dataclasses.asdict(row) for row in rows)


def read_per_intent_pnl(run_dir: Path) -> tuple[PerIntentPnlRow, ...]:
    """`per_intent_pnl` of the stored run in `run_dir`; a missing or stale version fails
    with `AnalysisError`."""
    rows = read_current(run_dir, PER_INTENT_PNL_KIND, PER_INTENT_PNL_VERSION, COLUMNS)
    return tuple(
        PerIntentPnlRow(
            strategy_id=cast(str, row["strategy_id"]),
            intent_id=cast(str, row["intent_id"]),
            instrument=Instrument(cast(str, row["instrument"])),
            filled_quantity=cast(int, row["filled_quantity"]),
            average_entry_price=cast(Decimal | None, row["average_entry_price"]),
            realized_pnl=cast(Decimal, row["realized_pnl"]),
            commission=cast(Decimal, row["commission"]),
        )
        for row in rows
    )
