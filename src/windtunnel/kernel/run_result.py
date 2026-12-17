"""The run result and its result tables in memory (ADR 0006; decision 2 on #53).

One tuple of frozen row dataclasses per result table; only Persistence knows the Arrow
schema. The result tables of ADR 0006: `ledger_cash`, `ledger_positions`, `cost_lines`,
`orders`, `fills` (#53); the audit trail `audit_records`, `audit_legs`, `allocations`
(#59); `dividend_lines` (#58).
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


class FateKind(StrEnum):
    """The closed set of `audit_records.fate` (ADR 0005, Feedback; ADR 0006, Audit trail)."""

    PASSED = "passed"
    SCALED = "scaled"
    VETOED = "vetoed"
    REJECTED_UNSIZABLE = "rejected_unsizable"


class AllocationKind(StrEnum):
    """The closed set of `allocations.kind`."""

    MARKET = "market"
    CROSSED = "crossed"


class AllocationOutcome(StrEnum):
    """The closed set of `allocations.outcome` (ADR 0005, Feedback)."""

    FILLED = "filled"
    EXPIRED = "expired"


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
class DividendLineRow:
    """One row of `dividend_lines` (glossary: Dividend line), keyed by the ex-session.

    `quantity` is the position the dividend was booked on, `cash_per_share` at scale 6,
    `amount` at scale 2 and negative for a short position (ADR 0006).
    """

    session: Session
    instrument: Instrument
    quantity: int
    cash_per_share: Decimal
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
class AuditRecordRow:
    """One row of `audit_records`: a strategy record and its fate (ADR 0006, Audit trail).

    `strength` is None for a `close`; `strategy_reference` is set only on an `open` row;
    `factor` is set only for `scaled`; `reason` is None only for `passed`; `exit_reason`,
    the strategy's exit reason, is set only on a `close` row.
    """

    strategy_id: str
    intent_id: str
    session: Session
    lifecycle: Lifecycle
    strength: float | None
    strategy_reference: str | None
    fate: FateKind
    factor: float | None
    reason: str | None
    exit_reason: str | None


@dataclass(frozen=True, slots=True)
class AuditLegRow:
    """One row of `audit_legs`: one leg of a strategy record (ADR 0006, Audit trail).

    One row per leg in the union of the record's legs and the intent's legs with nonzero
    filled quantity. `weight` is None for a leg the record does not carry; `target` and
    `proposed_order` are None exactly for `rejected_unsizable`.
    """

    strategy_id: str
    intent_id: str
    session: Session
    instrument: Instrument
    weight: float | None
    target: int | None
    proposed_order: int | None
    end_state: int


@dataclass(frozen=True, slots=True)
class AllocationRow:
    """One row of `allocations` (ADR 0006, Audit trail; decision 3 on #59).

    `session` is the decision session. `order_id` is None for a crossed allocation;
    `fill_session` is None for a fill slot after the period end; `expiry_reason` is None
    exactly for `filled`. `price` is the fill price (or a cross's reference price) at
    scale 6, None when expired; `commission_share` is at scale 2, 0.00 when expired.
    """

    strategy_id: str
    intent_id: str
    session: Session
    instrument: Instrument
    kind: AllocationKind
    quantity: int
    order_id: int | None
    fill_session: Session | None
    outcome: AllocationOutcome
    expiry_reason: ExpiryReason | None
    price: Decimal | None
    commission_share: Decimal


@dataclass(frozen=True, slots=True)
class ResultTables:
    """The result tables of one run, rows in creation order."""

    ledger_cash: tuple[LedgerCashRow, ...]
    ledger_positions: tuple[LedgerPositionRow, ...]
    cost_lines: tuple[CostLineRow, ...]
    dividend_lines: tuple[DividendLineRow, ...]
    orders: tuple[OrderRow, ...]
    fills: tuple[FillRow, ...]
    audit_records: tuple[AuditRecordRow, ...]
    audit_legs: tuple[AuditLegRow, ...]
    allocations: tuple[AllocationRow, ...]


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
