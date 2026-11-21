"""The run result and its result tables in memory (ADR 0006; decision 2 on #53).

One tuple of frozen row dataclasses per result table; only Persistence knows the Arrow
schema. Stage 1 subset (#53): `ledger_cash`, `ledger_positions`, `cost_lines`, `orders`,
`fills`.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

from windtunnel.kernel.fill_convention import PriceField
from windtunnel.kernel.instrument import Instrument
from windtunnel.kernel.provenance import Provenance
from windtunnel.kernel.run_config import RunConfig
from windtunnel.kernel.session import Session


class Lifecycle(StrEnum):
    """The lifecycle of a strategy's record about an intent (glossary: Lifecycle).

    The closed set of `audit_records.lifecycle`; each value is one record type (ADR 0005).
    """

    OPEN = "open"
    UPDATE = "update"
    CLOSE = "close"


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


class RunOutcome(StrEnum):
    """What a run reports about its run result (glossary: Run outcome; ADR 0006, Repeat runs)."""

    NEW = "new"
    REPRODUCED = "reproduced"
    SKIPPED = "skipped"


_STARTED_AT = re.compile(r"\d{8}T\d{6}\.\d{6}Z")


@dataclass(frozen=True, slots=True)
class RunMetadata:
    """The documentary part of a run result (ADR 0006, Deterministic part and run metadata).

    `started_at` is the compact UTC form with microseconds (`%Y%m%dT%H%M%S.%fZ`) that also
    names the run log and the mismatch directory; `os_kernel_release` is for diagnosis
    only. Part of no ID, of the provenance or of the fingerprint.
    """

    started_at: str
    duration_seconds: float
    hostname: str
    os_kernel_release: str

    def __post_init__(self) -> None:
        if not _STARTED_AT.fullmatch(self.started_at):
            raise ValueError(
                f"started_at {self.started_at!r} is not in the form YYYYMMDDTHHMMSS.ffffffZ"
            )
        if not math.isfinite(self.duration_seconds) or self.duration_seconds < 0:
            raise ValueError(f"duration_seconds {self.duration_seconds!r} is not a duration")


@dataclass(frozen=True, slots=True)
class RunResult:
    """A run result (ADR 0006): its deterministic part and its run metadata.

    The snapshot ID is `run_config.snapshot_id`.
    """

    run_config: RunConfig
    run_config_id: str
    run_id: str
    provenance: Provenance
    tables: ResultTables
    run_metadata: RunMetadata
