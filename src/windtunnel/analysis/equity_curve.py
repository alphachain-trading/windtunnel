"""Artifact kind `equity_curve`, version 1 (ADR 0006, Artifacts, Equity curve).

One row per session of `ledger_cash`: `equity` = cash + sum(quantity * mark price) of that
session's `ledger_positions` rows, stale marks included, exact; `daily_return` = equity /
previous equity - 1 at scale 12, the first session against the initial capital, null
where the previous equity is <= 0 (no margin model, so Run does not stop at ruin).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import Final, cast

from windtunnel.analysis.artifacts import read_current
from windtunnel.analysis.errors import AnalysisError
from windtunnel.kernel import Session
from windtunnel.persistence import ArtifactColumnType, StoredRunResult

EQUITY_CURVE_KIND: Final = "equity_curve"
EQUITY_CURVE_VERSION: Final = 1

COLUMNS: Final = (
    ("session", ArtifactColumnType.DATE32),
    ("equity", ArtifactColumnType.DECIMAL_SCALE_6),
    ("daily_return", ArtifactColumnType.DECIMAL_SCALE_12),
)

_RETURN_SCALE: Final = 12


@dataclass(frozen=True, slots=True)
class EquityCurveRow:
    """One row of `equity_curve` v1; `daily_return` is None where the previous equity is
    <= 0, so every consumer of the returns handles that case explicitly."""

    session: Session
    equity: Decimal
    daily_return: Decimal | None


def initial_capital(stored: StoredRunResult, run_dir: Path) -> Decimal:
    """`initial_capital.amount` of the stored run config."""
    capital = stored.run_config["initial_capital"]
    amount = capital.get("amount") if isinstance(capital, dict) else None
    if not isinstance(amount, str):
        raise AnalysisError(f"{run_dir}: run_config.json has no initial capital amount")
    return Decimal(amount)


def daily_return(equity: Decimal, previous: Decimal) -> Decimal | None:
    """`equity / previous - 1`, exact as a fraction and rounded once to scale 12 half to
    even; None where `previous` is <= 0."""
    if previous <= 0:
        return None
    # round() on a Fraction rounds half to even. The string form builds the Decimal
    # exactly; Decimal.scaleb would round to the context precision (28 digits).
    n = round((Fraction(equity) / Fraction(previous) - 1) * 10**_RETURN_SCALE)
    return Decimal(f"{n}E-{_RETURN_SCALE}")


def equity_curve(stored: StoredRunResult, run_dir: Path) -> tuple[EquityCurveRow, ...]:
    """The rows of the stored run result read from `run_dir`, sorted by session."""
    market_value: defaultdict[Session, Decimal] = defaultdict(Decimal)
    for position in stored.tables.ledger_positions:
        market_value[position.session] += position.quantity * position.mark_price
    previous = initial_capital(stored, run_dir)
    rows: list[EquityCurveRow] = []
    for row in sorted(stored.tables.ledger_cash, key=lambda r: r.session):
        equity = row.cash + market_value[row.session]
        rows.append(EquityCurveRow(row.session, equity, daily_return(equity, previous)))
        previous = equity
    return tuple(rows)


def to_artifact_rows(rows: tuple[EquityCurveRow, ...]) -> tuple[dict[str, object], ...]:
    return tuple(
        {"session": r.session, "equity": r.equity, "daily_return": r.daily_return} for r in rows
    )


def read_equity_curve(run_dir: Path) -> tuple[EquityCurveRow, ...]:
    """`equity_curve` of the stored run in `run_dir`; a missing or stale version fails
    with `AnalysisError`."""
    rows = read_current(run_dir, EQUITY_CURVE_KIND, EQUITY_CURVE_VERSION, COLUMNS)
    return tuple(
        EquityCurveRow(
            session=Session(cast(date, row["session"])),
            equity=cast(Decimal, row["equity"]),
            daily_return=cast(Decimal | None, row["daily_return"]),
        )
        for row in rows
    )
