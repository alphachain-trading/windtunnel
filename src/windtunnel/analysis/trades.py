"""Artifact kind `trades`, version 1 (ADR 0006, Artifacts, Trade list; #188).

One row per strategy ID and intent ID with at least one filled allocation: a trade is one
intent with its legs. Trading PnL is exact, from the allocations' prices and the last
session's marks; borrow and dividend lines are attributed to intents by their filled
quantities at the ledger session the line was booked on, apportioned in cents by the
largest-remainder method (ADR 0006, Attribution of borrow and dividends). The sum of the
trades' PnL reconciles with the total net PnL up to each fill's trade value rounded to
cents, checked exactly (ADR 0006, Reconciliation).

All arithmetic runs on `Fraction`s, so nothing is rounded except where the ADR says:
the shares of a line to the cent, the return to scale 12.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal
from fractions import Fraction
from pathlib import Path
from typing import Final, cast

from windtunnel.analysis.artifacts import read_current
from windtunnel.analysis.errors import AnalysisError
from windtunnel.analysis.performance_metrics import performance_metrics
from windtunnel.kernel import (
    CASH_QUANTUM,
    AllocationRow,
    CostKind,
    Instrument,
    Session,
)
from windtunnel.persistence import ArtifactColumnType, StoredRunResult

TRADES_KIND: Final = "trades"
TRADES_VERSION: Final = 1

COLUMNS: Final = (
    ("strategy_id", ArtifactColumnType.STRING),
    ("intent_id", ArtifactColumnType.STRING),
    ("entry_session", ArtifactColumnType.DATE32),
    ("exit_session", ArtifactColumnType.DATE32),
    ("open", ArtifactColumnType.BOOL),
    ("holding_sessions", ArtifactColumnType.INT64),
    ("gross_notional_at_entry", ArtifactColumnType.DECIMAL_SCALE_6),
    ("commission", ArtifactColumnType.DECIMAL_SCALE_2),
    ("dividends", ArtifactColumnType.DECIMAL_SCALE_2),
    ("borrow", ArtifactColumnType.DECIMAL_SCALE_2),
    ("pnl", ArtifactColumnType.DECIMAL_SCALE_6),
    ("return", ArtifactColumnType.DECIMAL_SCALE_12),
)

_RETURN_SCALE: Final = 12

IntentKey = tuple[str, str]
"""(strategy ID, intent ID)."""


@dataclass(frozen=True, slots=True)
class TradeRow:
    """One row of `trades` v1. `exit_session` is None for an open trade; `return_` is the
    column `return` (P5 on #188)."""

    strategy_id: str
    intent_id: str
    entry_session: Session
    exit_session: Session | None
    open: bool
    holding_sessions: int
    gross_notional_at_entry: Decimal
    commission: Decimal
    dividends: Decimal
    borrow: Decimal
    pnl: Decimal
    return_: Decimal


def _decimal(value: Fraction, scale: int) -> Decimal:
    """`value`, exact at `scale` by construction, as a `Decimal` at `scale`."""
    scaled = value * 10**scale
    assert scaled.denominator == 1, (value, scale)
    # The string form builds the Decimal exactly, without a context.
    return Decimal(f"{scaled.numerator}E-{scale}")


def _apportion_cents(total: Fraction, exact: Sequence[Fraction]) -> tuple[Fraction, ...]:
    """`total` (whole cents) split in cents along the `exact` shares by the largest-
    remainder method (ADR 0003, Netting): each share rounded down to the cent, the
    remaining cents one at a time to the largest fractional parts, ties in input order.

    The shares may be signed; their sum lies within half a cent of `total` (a dividend
    line is its exact amount rounded to the cent) or equals it (a borrow line), so between
    0 and len(exact) cents remain.
    """
    cents = [math.floor(share * 100) for share in exact]
    remaining = int(total * 100) - sum(cents)
    assert 0 <= remaining <= len(exact), (total, exact)
    by_rest = sorted(range(len(exact)), key=lambda i: (-(exact[i] * 100 - cents[i]), i))
    for i in by_rest[:remaining]:
        cents[i] += 1
    return tuple(Fraction(c, 100) for c in cents)


@dataclass(frozen=True, slots=True)
class _Line:
    """A borrow or dividend line to attribute: booked at `session` on the net positions
    of `basis`, the ledger session before it; a dividend line has its cash per share."""

    session: Session
    basis: Session
    instrument: Instrument
    amount: Fraction
    cash_per_share: Fraction | None


def _attribute(
    lines: Iterable[_Line], filled: Sequence[AllocationRow]
) -> tuple[dict[IntentKey, Fraction], dict[IntentKey, Fraction]]:
    """The dividend and borrow shares per intent, by the intents' filled quantities after
    every fill with a fill session up to each line's basis session."""
    dividends: defaultdict[IntentKey, Fraction] = defaultdict(Fraction)
    borrow: defaultdict[IntentKey, Fraction] = defaultdict(Fraction)
    by_instrument: defaultdict[Instrument, list[_Line]] = defaultdict(list)
    for line in lines:
        by_instrument[line.instrument].append(line)
    for instrument, instrument_lines in sorted(by_instrument.items()):
        fills = sorted(
            (a for a in filled if a.instrument == instrument),
            key=lambda a: cast(Session, a.fill_session),
        )
        holdings: defaultdict[IntentKey, int] = defaultdict(int)
        applied = 0
        for line in sorted(instrument_lines, key=lambda x: (x.basis, x.cash_per_share is None)):
            while applied < len(fills) and cast(Session, fills[applied].fill_session) <= line.basis:
                a = fills[applied]
                holdings[(a.strategy_id, a.intent_id)] += a.quantity
                applied += 1
            held = sorted((key, q) for key, q in holdings.items() if q != 0)
            if line.cash_per_share is not None:
                cash_per_share = line.cash_per_share
                weighted = [(key, q * cash_per_share) for key, q in held]
                target = dividends
            else:
                shorts = [(key, -q) for key, q in held if q < 0]
                short_total = sum(q for _, q in shorts)
                weighted = [(key, line.amount * q / short_total) for key, q in shorts]
                target = borrow
            shares = _apportion_cents(line.amount, [share for _, share in weighted])
            for (key, _), share in zip(weighted, shares, strict=True):
                target[key] += share
    return dict(dividends), dict(borrow)


def _check_passed_inputs(
    stored: StoredRunResult,
    run_dir: Path,
    last: Session,
    last_marks: Mapping[Instrument, Decimal],
    dividends: Mapping[tuple[Session, Instrument], Decimal],
) -> None:
    """The marks and dividends Run passes agree with the ledger's marks of the last session
    and with the dividend lines (ADR 0006, Reconciliation)."""
    for p in stored.tables.ledger_positions:
        if p.session == last and last_marks.get(p.instrument) != p.mark_price:
            raise AnalysisError(
                f"{run_dir}: the mark of {p.instrument} at {last} is {p.mark_price} in the "
                f"ledger, {last_marks.get(p.instrument)} as passed"
            )
    for d in stored.tables.dividend_lines:
        if dividends.get((d.session, d.instrument)) != d.cash_per_share:
            raise AnalysisError(
                f"{run_dir}: the dividend line of {d.instrument} at {d.session} has cash per "
                f"share {d.cash_per_share}, the passed dividend "
                f"{dividends.get((d.session, d.instrument))}"
            )


def trades(
    stored: StoredRunResult,
    run_dir: Path,
    last_marks: Mapping[Instrument, Decimal],
    dividends: Mapping[tuple[Session, Instrument], Decimal],
) -> tuple[TradeRow, ...]:
    """The rows of the stored run result read from `run_dir`, sorted by (strategy ID,
    intent ID).

    `last_marks` are the marks of the last session and `dividends` the cash per share of
    every dividend with an ex-session in the period, by (ex-session, instrument), both
    from the snapshot, passed by Run (ADR 0006, Trade list). Fails with `AnalysisError`
    if they disagree with the ledger and the dividend lines, or if the trades do not
    reconcile with the total net PnL."""
    tables = stored.tables
    sessions = sorted(row.session for row in tables.ledger_cash)
    index = {session: i for i, session in enumerate(sessions)}
    previous = dict(zip(sessions[1:], sessions, strict=False))
    last = sessions[-1]
    _check_passed_inputs(stored, run_dir, last, last_marks, dividends)

    filled = [a for a in tables.allocations if a.price is not None]
    by_intent: defaultdict[IntentKey, list[AllocationRow]] = defaultdict(list)
    for a in filled:
        by_intent[(a.strategy_id, a.intent_id)].append(a)

    lines = [
        _Line(c.session, previous[c.session], c.instrument, Fraction(c.amount), None)
        for c in tables.cost_lines
        if c.kind is CostKind.BORROW
    ] + [
        _Line(
            d.session,
            previous[d.session],
            d.instrument,
            Fraction(d.amount),
            Fraction(d.cash_per_share),
        )
        for d in tables.dividend_lines
    ]
    # A dividend without a line: the intents holding its instrument net to zero, so its
    # shares are split with a total of zero. One in the first session has no positions.
    booked = {(d.session, d.instrument) for d in tables.dividend_lines}
    lines += [
        _Line(session, previous[session], instrument, Fraction(0), Fraction(cash_per_share))
        for (session, instrument), cash_per_share in sorted(dividends.items())
        if (session, instrument) not in booked and session in previous
    ]
    dividend_shares, borrow_shares = _attribute(lines, filled)

    rows: list[TradeRow] = []
    for key, allocations in sorted(by_intent.items()):
        fill_sessions = [cast(Session, a.fill_session) for a in allocations]
        entry = min(fill_sessions)
        end_quantity: defaultdict[Instrument, int] = defaultdict(int)
        trading = Fraction(0)
        gross = Fraction(0)
        commission = Fraction(0)
        for a in allocations:
            price = Fraction(cast(Decimal, a.price))
            end_quantity[a.instrument] += a.quantity
            trading -= a.quantity * price
            commission += Fraction(a.commission_share)
            if a.fill_session == entry:
                gross += abs(a.quantity) * price
        for instrument, quantity in end_quantity.items():
            if quantity != 0:
                trading += quantity * Fraction(last_marks[instrument])
        is_open = any(q != 0 for q in end_quantity.values())
        exit_session = None if is_open else max(fill_sessions)
        dividend_share = dividend_shares.get(key, Fraction(0))
        borrow_share = borrow_shares.get(key, Fraction(0))
        pnl = trading - commission + dividend_share - borrow_share
        return_ = round(pnl / gross * 10**_RETURN_SCALE)  # half to even
        rows.append(
            TradeRow(
                strategy_id=key[0],
                intent_id=key[1],
                entry_session=entry,
                exit_session=exit_session,
                open=is_open,
                holding_sessions=index[exit_session or last] - index[entry],
                gross_notional_at_entry=_decimal(gross, 6),
                commission=_decimal(commission, 2),
                dividends=_decimal(dividend_share, 2),
                borrow=_decimal(borrow_share, 2),
                pnl=_decimal(pnl, 6),
                return_=Decimal(f"{return_}E-{_RETURN_SCALE}"),
            )
        )
    _reconcile(stored, run_dir, rows)
    return tuple(rows)


def _reconcile(stored: StoredRunResult, run_dir: Path, rows: Sequence[TradeRow]) -> None:
    """Σ pnl = total net PnL + Σ over fills (trade value rounded to cents - exact trade
    value), exactly (ADR 0006, Reconciliation)."""
    total_net_pnl = performance_metrics(stored, run_dir).total_net_pnl
    rounding = sum(
        (
            (f.fill_price * f.quantity).quantize(CASH_QUANTUM, rounding=ROUND_HALF_EVEN)
            - f.fill_price * f.quantity
            for f in stored.tables.fills
        ),
        Decimal(0),
    )
    trades_pnl = sum((row.pnl for row in rows), Decimal(0))
    if trades_pnl != total_net_pnl + rounding:
        raise AnalysisError(
            f"{run_dir}: the trades' PnL {trades_pnl} does not reconcile with the total net "
            f"PnL {total_net_pnl} plus the fills' rounding {rounding}: difference "
            f"{trades_pnl - total_net_pnl - rounding}"
        )


def to_artifact_rows(rows: Iterable[TradeRow]) -> tuple[dict[str, object], ...]:
    return tuple(
        {
            "strategy_id": r.strategy_id,
            "intent_id": r.intent_id,
            "entry_session": r.entry_session,
            "exit_session": r.exit_session,
            "open": r.open,
            "holding_sessions": r.holding_sessions,
            "gross_notional_at_entry": r.gross_notional_at_entry,
            "commission": r.commission,
            "dividends": r.dividends,
            "borrow": r.borrow,
            "pnl": r.pnl,
            "return": r.return_,
        }
        for r in rows
    )


def read_trades(run_dir: Path) -> tuple[TradeRow, ...]:
    """`trades` of the stored run in `run_dir`; a missing or stale version fails with
    `AnalysisError`."""
    rows = read_current(run_dir, TRADES_KIND, TRADES_VERSION, COLUMNS)
    return tuple(
        TradeRow(
            strategy_id=cast(str, row["strategy_id"]),
            intent_id=cast(str, row["intent_id"]),
            entry_session=Session(cast(date, row["entry_session"])),
            exit_session=None
            if row["exit_session"] is None
            else Session(cast(date, row["exit_session"])),
            open=cast(bool, row["open"]),
            holding_sessions=cast(int, row["holding_sessions"]),
            gross_notional_at_entry=cast(Decimal, row["gross_notional_at_entry"]),
            commission=cast(Decimal, row["commission"]),
            dividends=cast(Decimal, row["dividends"]),
            borrow=cast(Decimal, row["borrow"]),
            pnl=cast(Decimal, row["pnl"]),
            return_=cast(Decimal, row["return"]),
        )
        for row in rows
    )
