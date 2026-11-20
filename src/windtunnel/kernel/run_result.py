"""The run result and its result tables in memory (ADR 0006; decision 2 on #53).

One tuple of frozen row dataclasses per result table; only Persistence knows the Arrow
schema. Stage 1 subset (#53): `ledger_cash`, `ledger_positions`, `cost_lines`, `orders`,
`fills`.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

from windtunnel.kernel.fill_convention import PriceField
from windtunnel.kernel.instrument import Instrument
from windtunnel.kernel.run_config import RunConfig
from windtunnel.kernel.session import Session


class OrderStatus(StrEnum):
    """The closed set of `orders.status`."""

    FILLED = "filled"
    EXPIRED = "expired"


class ExpiryReason(StrEnum):
    """The closed set of `orders.expiry_reason` (ADR 0001, Orders; ADR 0004, Period)."""

    MISSING_PRICE = "missing price"
    AFTER_END_OF_PERIOD = "after end of period"


class CostKind(StrEnum):
    """The closed set of `cost_lines.kind` (ADR 0006, Cost lines and dividend lines).

    The first four are commission lines per fill, `borrow` is booked per instrument at
    the mark-to-market.
    """

    BROKERAGE = "brokerage"
    SEC_FEE = "sec_fee"
    FINRA_TAF = "finra_taf"
    CAT_FEE = "cat_fee"
    BORROW = "borrow"


@dataclass(frozen=True, slots=True)
class LedgerCashRow:
    """One row of `ledger_cash`: end-of-session cash, scale 2."""

    session: Session
    cash: Decimal


@dataclass(frozen=True, slots=True)
class LedgerPositionRow:
    """One row of `ledger_positions`: a nonzero position after the mark-to-market."""

    session: Session
    instrument: Instrument
    quantity: int
    mark_price: Decimal
    mark_stale: bool


@dataclass(frozen=True, slots=True)
class CostLineRow:
    """One row of `cost_lines`: a positive cost at scale 2.

    `fill_id` is the fill of a commission line and None exactly for borrow.
    """

    session: Session
    instrument: Instrument
    kind: CostKind
    fill_id: int | None
    amount: Decimal


@dataclass(frozen=True, slots=True)
class OrderRow:
    """One row of `orders`.

    `fill_session` is None only for an order whose fill slot lies after the period end;
    `expiry_reason` is None exactly for a filled order.
    """

    order_id: int
    decision_session: Session
    instrument: Instrument
    quantity: int
    fill_session: Session | None
    price_field: PriceField
    status: OrderStatus
    expiry_reason: ExpiryReason | None


@dataclass(frozen=True, slots=True)
class FillRow:
    """One row of `fills`; prices at scale 6."""

    fill_id: int
    order_id: int
    session: Session
    instrument: Instrument
    quantity: int
    reference_price: Decimal
    fill_price: Decimal


@dataclass(frozen=True, slots=True)
class ResultTables:
    """The result tables of one run, rows in creation order."""

    ledger_cash: tuple[LedgerCashRow, ...]
    ledger_positions: tuple[LedgerPositionRow, ...]
    cost_lines: tuple[CostLineRow, ...]
    orders: tuple[OrderRow, ...]
    fills: tuple[FillRow, ...]


@dataclass(frozen=True, slots=True)
class Provenance:
    """Partial provenance (decision 6 on #53): the git commit SHA and the dirty flag.

    The rest is #63.
    """

    git_commit: str
    dirty: bool


@dataclass(frozen=True, slots=True)
class RunResult:
    """The deterministic part of a run result (ADR 0006); run metadata is #64.

    The snapshot ID is `run_config.snapshot_id`.
    """

    run_config: RunConfig
    run_config_id: str
    run_id: str
    provenance: Provenance
    tables: ResultTables
