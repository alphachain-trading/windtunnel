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
    """`value` as a `Decimal` at `scale`; it must be exact at that scale."""
    scaled = value * 10**scale
    if scaled.denominator != 1:
        raise AnalysisError(f"{value} is not exact at scale {scale}")
    # The string form builds the Decimal exactly, without a context.
    return Decimal(f"{scaled.numerator}E-{scale}")


def _apportion_cents(total: Fraction, exact: Sequence[Fraction]) -> tuple[Fraction, ...]:
    """`total` (whole cents) split in cents along the `exact` shares by the largest-
    remainder method (ADR 0003, Netting): each share rounded down to the cent, the
    remaining cents one at a time to the largest fractional parts, ties in input order.

    The shares may be signed; their sum must lie within half a cent of `total` (a dividend
    line is the rounded sum of its exact shares) or equal it (a borrow line), so between
    0 and len(exact) cents remain.
    """
    cents = [math.floor(share * 100) for share in exact]
    total_cents = total * 100
    remaining = total_cents.numerator - sum(cents)
    if total_cents.denominator != 1 or not 0 <= remaining <= len(exact):
        raise AnalysisError(
            f"a line of {float(total)} does not match the sum of its exact shares "
            f"{float(sum(exact))}"
        )
    by_rest = sorted(range(len(exact)), key=lambda i: (-(exact[i] * 100 - cents[i]), i))
    for i in by_rest[:remaining]:
        cents[i] += 1
    return tuple(Fraction(c, 100) for c in cents)


@dataclass(frozen=True, slots=True)
class _Line:
    """A borrow or dividend line to attribute: booked at `session` on the net positions
    of `basis`, the ledger session before it."""

    session: Session
    basis: Session
    instrument: Instrument
    is_dividend: bool
    amount: Fraction
    cash_per_share: Fraction | None
    quantity: int | None


def _attribute(
    lines: Iterable[_Line],
    filled: Sequence[AllocationRow],
    ledger_quantity: Mapping[tuple[Session, Instrument], int],
) -> tuple[dict[IntentKey, Fraction], dict[IntentKey, Fraction]]:
    """The dividend and borrow shares per intent."""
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
        for line in sorted(instrument_lines, key=lambda x: (x.basis, x.is_dividend)):
            while applied < len(fills) and cast(Session, fills[applied].fill_session) <= line.basis:
                a = fills[applied]
                holdings[(a.strategy_id, a.intent_id)] += a.quantity
                applied += 1
            held = sorted((key, q) for key, q in holdings.items() if q != 0)
            net = ledger_quantity.get((line.basis, instrument), 0)
            if sum(q for _, q in held) != net or (
                line.quantity is not None and line.quantity != net
            ):
                raise AnalysisError(
                    f"{'dividend' if line.is_dividend else 'borrow'} line of {instrument} at "
                    f"{line.session}: the intents hold {sum(q for _, q in held)} at "
                    f"{line.basis}, the ledger {net}"
                )
            if line.is_dividend:
                assert line.cash_per_share is not None
                keys = [key for key, _ in held]
                exact = [q * line.cash_per_share for _, q in held]
                target = dividends
            else:
                shorts = [(key, -q) for key, q in held if q < 0]
                short_total = sum(q for _, q in shorts)
                if not shorts:
                    raise AnalysisError(
                        f"borrow line of {instrument} at {line.session}: no intent is short "
                        f"at {line.basis}"
                    )
                keys = [key for key, _ in shorts]
                exact = [line.amount * q / short_total for _, q in shorts]
                target = borrow
            for key, share in zip(keys, _apportion_cents(line.amount, exact), strict=True):
                target[key] += share
    return dict(dividends), dict(borrow)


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
    if not sessions:
        raise AnalysisError(f"{run_dir}: ledger_cash is empty")
    index = {session: i for i, session in enumerate(sessions)}
    previous = dict(zip(sessions[1:], sessions, strict=False))
    last = sessions[-1]
    ledger_quantity = {(p.session, p.instrument): p.quantity for p in tables.ledger_positions}
    for p in tables.ledger_positions:
        if p.session == last and last_marks.get(p.instrument) != p.mark_price:
            raise AnalysisError(
                f"{run_dir}: the mark of {p.instrument} at {last} is {p.mark_price} in the "
                f"ledger, {last_marks.get(p.instrument)} as passed"
            )
    last_mark = {instrument: Fraction(mark) for instrument, mark in last_marks.items()}

    filled = [a for a in tables.allocations if a.price is not None]
    by_intent: defaultdict[IntentKey, list[AllocationRow]] = defaultdict(list)
    for a in filled:
        if a.fill_session is None:
            raise AnalysisError(
                f"{run_dir}: filled allocation of {a.strategy_id}/{a.intent_id} on "
                f"{a.instrument} at {a.session} has no fill session"
            )
        by_intent[(a.strategy_id, a.intent_id)].append(a)

    def basis(session: Session) -> Session:
        if session not in previous:
            raise AnalysisError(f"{run_dir}: a line at {session} has no earlier ledger session")
        return previous[session]

    lines = [
        _Line(c.session, basis(c.session), c.instrument, False, Fraction(c.amount), None, None)
        for c in tables.cost_lines
        if c.kind is CostKind.BORROW
    ] + [
        _Line(
            d.session,
            basis(d.session),
            d.instrument,
            True,
            Fraction(d.amount),
            Fraction(d.cash_per_share),
            d.quantity,
        )
        for d in tables.dividend_lines
    ]
    booked = {(d.session, d.instrument): d.cash_per_share for d in tables.dividend_lines}
    for (session, instrument), cash_per_share in sorted(booked.items()):
        if dividends.get((session, instrument)) != cash_per_share:
            raise AnalysisError(
                f"{run_dir}: the dividend line of {instrument} at {session} has cash per "
                f"share {cash_per_share}, the passed dividend "
                f"{dividends.get((session, instrument))}"
            )
    # A dividend without a line: the intents holding its instrument net to zero, so its
    # shares are split with a total of zero. One in the first session has no positions.
    lines += [
        _Line(session, previous[session], instrument, True, Fraction(0), Fraction(cps), None)
        for (session, instrument), cps in sorted(dividends.items())
        if (session, instrument) not in booked and session in previous
    ]
    dividend_shares, borrow = _attribute(lines, filled, ledger_quantity)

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
        is_open = any(q != 0 for q in end_quantity.values())
        for instrument, quantity in sorted(end_quantity.items()):
            if quantity == 0:
                continue
            if instrument not in last_mark:
                raise AnalysisError(
                    f"{run_dir}: open trade {key[0]}/{key[1]} holds {quantity} {instrument} "
                    f"at {last}, which has no passed mark"
                )
            trading += quantity * last_mark[instrument]
        exit_session = None if is_open else max(fill_sessions)
        dividend = dividend_shares.get(key, Fraction(0))
        borrowed = borrow.get(key, Fraction(0))
        pnl = trading - commission + dividend - borrowed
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
                dividends=_decimal(dividend, 2),
                borrow=_decimal(borrowed, 2),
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
