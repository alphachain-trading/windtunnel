"""The run result and its row types (ADR 0006, Result tables).

Each result table is a tuple of frozen rows; Persistence alone knows the Arrow schema.
`fills` rows are `Fill`.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from windtunnel.kernel.market import Instrument, PriceField, Session
from windtunnel.kernel.orders import Fill
from windtunnel.kernel.run_config import RunConfig

type OrderStatus = Literal["filled", "expired"]


@dataclass(frozen=True, slots=True)
class Provenance:
    """Stage 1 subset of the provenance (ADR 0004); #63 completes it."""

    git_sha: str
    dirty: bool


@dataclass(frozen=True, slots=True)
class LedgerCashRow:
    session: Session
    cash: Decimal


@dataclass(frozen=True, slots=True)
class LedgerPositionRow:
    session: Session
    instrument: Instrument
    quantity: int
    mark_price: Decimal
    mark_stale: bool


@dataclass(frozen=True, slots=True)
class OrderRow:
    order_id: int
    decision_session: Session
    instrument: Instrument
    quantity: int
    fill_session: Session
    price_field: PriceField
    status: OrderStatus
    expiry_reason: str | None


@dataclass(frozen=True, slots=True)
class RunResult:
    """The deterministic part of a run result; Stage 1 tables as of #53."""

    run_id: str
    run_config_id: str
    run_config: RunConfig
    provenance: Provenance
    ledger_cash: tuple[LedgerCashRow, ...]
    ledger_positions: tuple[LedgerPositionRow, ...]
    orders: tuple[OrderRow, ...]
    fills: tuple[Fill, ...]

    @property
    def snapshot_id(self) -> str:
        return self.run_config.snapshot_id
