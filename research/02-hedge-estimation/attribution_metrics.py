"""Factor attribution of the hedge estimation runs: plain functions on stored run tables.

Post hoc and descriptive. The module does no I/O: callers pass the result tables, the
loadings that each intent's `open` record holds, and the snapshot's open and close prices.

Each intent's trading PnL is split, per leg and session, into three parts:

- **factor PnL**: the position value at the start of an interval times the leg's loadings
  times the factors' simple price returns over the same interval;
- **residual PnL**: the leg's trading PnL minus its factor PnL;
- **remainder**: the trading PnL of a leg and session whose intervals lack a price, which
  therefore cannot be attributed.

A leg's trading PnL in a session uses three intervals: previous close to close for the
quantity held through the session, previous close to the fill (the session's open) for the
quantity removed, and the fill to the close for the quantity added. The factor return of
each interval runs between the same two times, from the factors' open and close prices.
Over all sessions the three parts add up to the intent's realized plus unrealized PnL at
the last close, so over all intents to the run's trading PnL (commission is zero in these
runs). Quantities and prices are split-adjusted throughout, as the run tables hold them.
"""

from __future__ import annotations

import sys
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal
from pathlib import Path
from typing import Final

import numpy as np
import numpy.typing as npt

from windtunnel.kernel import (
    CASH_QUANTUM,
    AllocationKind,
    AllocationOutcome,
    Instrument,
    ResultTables,
    Session,
)

BREAKEVEN_DIR: Final = Path(__file__).resolve().parent.parent / "01-breakeven-cost"
if str(BREAKEVEN_DIR) not in sys.path:
    sys.path.insert(0, str(BREAKEVEN_DIR))

import breakeven_metrics as bm  # noqa: E402  # research 01's folder is put on the path above

FloatArray = npt.NDArray[np.float64]


@dataclass(frozen=True)
class Prices:
    """Open and close prices (sessions x instruments) of a data view, NaN where a bar is
    missing. `columns` gives each instrument's column."""

    sessions: tuple[Session, ...]
    columns: Mapping[Instrument, int]
    opens: FloatArray
    closes: FloatArray

    def marks(self) -> FloatArray:
        """The closes carried forward over missing bars: the mark of each session."""
        marks = self.closes.copy()
        for row in range(1, len(marks)):
            missing = np.isnan(marks[row])
            marks[row, missing] = marks[row - 1, missing]
        return marks


@dataclass(frozen=True)
class LegParts:
    """One leg's parts over the sessions `start` to `start + len(factor) - 1` (rows of
    `Prices.sessions`), and its position after each of those sessions."""

    start: int
    factor: FloatArray
    residual: FloatArray
    remainder: FloatArray
    position: FloatArray

    @property
    def pnl(self) -> FloatArray:
        """The leg's trading PnL per session: the sum of its three parts."""
        result: FloatArray = self.factor + self.residual + self.remainder
        return result


def factor_returns(
    prices: Prices, factors: Sequence[Instrument], rows: npt.NDArray[np.intp]
) -> tuple[FloatArray, FloatArray, FloatArray]:
    """The simple price returns (rows x factors) of `factors` in the sessions `rows`:
    previous close to close, previous close to open, open to close. NaN where a price is
    missing; the first session of the snapshot has no previous close."""
    columns = [prices.columns[f] for f in factors]
    close = prices.closes[:, columns]
    open_ = prices.opens[:, columns]
    previous = np.full_like(close, np.nan)
    previous[1:] = close[:-1]
    with np.errstate(invalid="ignore", divide="ignore"):
        close_close = close[rows] / previous[rows] - 1
        close_open = open_[rows] / previous[rows] - 1
        open_close = close[rows] / open_[rows] - 1
    return close_close, close_open, open_close


def leg_parts(
    prices: Prices,
    marks: FloatArray,
    instrument: Instrument,
    loadings: Mapping[Instrument, float],
    fills: Mapping[int, tuple[float, float]],
) -> LegParts:
    """The parts of one leg of an intent.

    `fills` maps a session row to the leg's filled quantity in that session and its value
    (sum of quantity x price over the session's filled allocations). `loadings` maps each
    factor of the leg to its loading. `marks` are `prices.marks()`. The leg's sessions run
    from its first fill to its last fill, or to the last session if it still holds a
    position there; the last session's mark values that position.
    """
    first, last_fill = min(fills), max(fills)
    still_held = sum(quantity for quantity, _ in fills.values()) != 0
    last = len(prices.sessions) - 1 if still_held else last_fill
    rows = np.arange(first, last + 1)
    dq = np.array([fills[r][0] if r in fills else 0.0 for r in range(first, last + 1)])
    value = np.array([fills[r][1] if r in fills else 0.0 for r in range(first, last + 1)])
    position = np.cumsum(dq)
    previous_position = np.concatenate([[0.0], position[:-1]])

    column = prices.columns[instrument]
    mark = marks[rows, column]
    previous_mark = marks[rows - 1, column] if first > 0 else np.r_[np.nan, mark[:-1]]
    close = prices.closes[rows, column]
    previous_close = prices.closes[rows - 1, column] if first > 0 else np.r_[np.nan, close[:-1]]
    held_move = np.where(previous_position != 0, previous_position * (mark - previous_mark), 0.0)
    price = held_move + dq * mark - value

    same_side = np.sign(previous_position) == np.sign(position)
    kept = np.where(
        same_side & (previous_position != 0),
        np.sign(position) * np.minimum(np.abs(previous_position), np.abs(position)),
        0.0,
    )
    removed = previous_position - kept
    added = position - kept
    with np.errstate(invalid="ignore", divide="ignore"):
        fill_price = np.where(dq != 0, value / np.where(dq != 0, dq, 1.0), np.nan)

    factors = list(loadings)
    beta = np.array([loadings[f] for f in factors])
    close_close, close_open, open_close = factor_returns(prices, factors, rows)
    factor_close = prices.closes[:, [prices.columns[f] for f in factors]]
    has_close = np.isfinite(factor_close[rows]).all(axis=1)
    has_previous_close = (
        np.isfinite(factor_close[rows - 1]).all(axis=1)
        if first > 0
        else np.r_[False, has_close[:-1]]
    )
    has_open = np.isfinite(prices.opens[rows][:, [prices.columns[f] for f in factors]]).all(axis=1)

    stock_close, stock_previous = np.isfinite(close), np.isfinite(previous_close)
    attributable = (
        ((kept == 0) | (stock_close & stock_previous & has_close & has_previous_close))
        & ((removed == 0) | (stock_previous & has_previous_close & has_open))
        & ((added == 0) | (stock_close & has_close & has_open))
    )
    with np.errstate(invalid="ignore"):
        factor = (
            np.where(kept != 0, kept * previous_close * (close_close @ beta), 0.0)
            + np.where(removed != 0, removed * previous_close * (close_open @ beta), 0.0)
            + np.where(added != 0, added * fill_price * (open_close @ beta), 0.0)
        )
    factor = np.where(attributable, factor, 0.0)
    remainder = np.where(attributable, 0.0, price)
    residual = price - factor - remainder
    return LegParts(int(first), factor, residual, remainder, position)


@dataclass(frozen=True)
class RunAttribution:
    """The parts of a run's trading PnL per session and group of intents (sessions x
    groups), and per session the net exposure to each factor and the gross exposure."""

    groups: tuple[str, ...]
    factor: FloatArray
    residual: FloatArray
    remainder: FloatArray
    factors: tuple[Instrument, ...]
    exposure: FloatArray
    gross: FloatArray


def attribute_run(
    tables: ResultTables,
    prices: Prices,
    loadings: Mapping[str, Mapping[Instrument, Mapping[Instrument, float]]],
    group_of: Mapping[str, str] | None = None,
) -> RunAttribution:
    """The factor attribution of every intent with a filled allocation, summed by group.

    `loadings` maps an intent ID to its legs, and each leg to its loading per factor, as
    the intent's `open` record holds them. `group_of` maps an intent ID to its group;
    without it each intent is its own group. Net factor exposure of a session = sum over
    intents and legs of position x mark x loading; gross exposure = sum over instruments of
    |net position| x mark, the portfolio's gross exposure.
    """
    row_of = {s: k for k, s in enumerate(prices.sessions)}
    fills: defaultdict[tuple[str, Instrument], dict[int, tuple[float, float]]] = defaultdict(dict)
    for a in tables.allocations:
        if a.outcome is not AllocationOutcome.FILLED:
            continue
        assert a.price is not None and a.fill_session is not None
        row = row_of[a.fill_session]
        legs = fills[(a.intent_id, a.instrument)]
        quantity, value = legs.get(row, (0.0, 0.0))
        legs[row] = (quantity + a.quantity, value + a.quantity * float(a.price))

    intents = sorted({intent for intent, _ in fills})
    group = {i: i for i in intents} if group_of is None else {i: group_of[i] for i in intents}
    groups = tuple(sorted(set(group.values())))
    column_of_group = {g: k for k, g in enumerate(groups)}
    factors = tuple(sorted({f for legs in loadings.values() for b in legs.values() for f in b}))
    factor_column = {f: k for k, f in enumerate(factors)}
    n = len(prices.sessions)
    factor = np.zeros((n, len(groups)))
    residual = np.zeros((n, len(groups)))
    remainder = np.zeros((n, len(groups)))
    exposure = np.zeros((n, len(factors)))
    net_position = np.zeros(prices.closes.shape)
    marks = prices.marks()
    for (intent, instrument), by_row in fills.items():
        if intent not in loadings or instrument not in loadings[intent]:
            raise ValueError(f"intent {intent}: no loadings for its leg {instrument}")
        beta = loadings[intent][instrument]
        parts = leg_parts(prices, marks, instrument, beta, by_row)
        rows = slice(parts.start, parts.start + len(parts.factor))
        k = column_of_group[group[intent]]
        factor[rows, k] += parts.factor
        residual[rows, k] += parts.residual
        remainder[rows, k] += parts.remainder
        column = prices.columns[instrument]
        net_position[rows, column] += parts.position
        leg_value = parts.position * marks[rows, column]
        for f, b in beta.items():
            exposure[rows, factor_column[f]] += leg_value * b
    with np.errstate(invalid="ignore"):
        gross = np.nansum(np.abs(net_position) * marks, axis=1)
    return RunAttribution(groups, factor, residual, remainder, factors, exposure, gross)


# --- monthly series and the statistics of the report -------------------------------------


def month_index(
    sessions: Sequence[Session], months: Sequence[str], month_of: Callable[[Session], str]
) -> npt.NDArray[np.intp]:
    """The position in `months` of each session's month; -1 for a session outside them."""
    position = {m: k for k, m in enumerate(months)}
    return np.array([position.get(month_of(s), -1) for s in sessions], dtype=np.intp)


def monthly(daily: FloatArray, months: npt.NDArray[np.intp], count: int) -> FloatArray:
    """The sums by month of a daily series (sessions, or sessions x columns summed over the
    columns). Fails if a session with a nonzero value lies outside the months."""
    values = daily if daily.ndim == 1 else daily.sum(axis=1)
    outside = months < 0
    if np.any(values[outside] != 0):
        raise ValueError("a nonzero value in a session outside the months")
    result = np.zeros(count)
    np.add.at(result, months[~outside], values[~outside])
    return result


def variance_share(part: FloatArray, total: FloatArray) -> float:
    """cov(part, total) / var(total): the part's share of the variance of the total. The
    shares of parts that add up to the total add up to 1."""
    return float(np.cov(part, total, ddof=1)[0, 1] / np.var(total, ddof=1))


def lines_by_month(
    lines: Sequence[tuple[Session, Decimal]],
    months: Sequence[str],
    month_of: Callable[[Session], str],
) -> tuple[Decimal, ...]:
    """The sums of dated amounts (session, amount) by month."""
    totals: defaultdict[str, Decimal] = defaultdict(Decimal)
    for session, amount in lines:
        totals[month_of(session)] += amount
    if set(totals) - set(months):
        raise ValueError("an amount in a month outside the months")
    return tuple(totals.get(m, Decimal(0)) for m in months)


def intent_notional_by_month(
    tables: ResultTables,
    marks: Mapping[Instrument, Decimal],
    months: Sequence[str],
    month_of: Callable[[Session], str],
) -> dict[str, FloatArray]:
    """Each intent's traded notional by month: |quantity| x price of its filled market
    allocations by the month of the fill session, plus |quantity| x mark of its position
    still open after the last session, in the last month. Crossed allocations carry no
    commission or slippage, so they are left out. The open positions are the intent's own,
    not netted per instrument as in N, so the intents' notionals can exceed N."""
    position_of = {m: k for k, m in enumerate(months)}
    result: defaultdict[str, FloatArray] = defaultdict(lambda: np.zeros(len(months)))
    position: defaultdict[tuple[str, Instrument], int] = defaultdict(int)
    for a in tables.allocations:
        if a.outcome is not AllocationOutcome.FILLED:
            continue
        assert a.price is not None and a.fill_session is not None
        position[(a.intent_id, a.instrument)] += a.quantity
        if a.kind is AllocationKind.MARKET:
            result[a.intent_id][position_of[month_of(a.fill_session)]] += float(
                bm.leg_notional(a.quantity, a.price)
            )
    for (intent, instrument), quantity in position.items():
        if quantity != 0:
            result[intent][-1] += float(bm.leg_notional(quantity, marks[instrument]))
    return dict(result)


def exposure_ratios(
    attribution: RunAttribution, market: Sequence[Instrument], sectors: Sequence[Instrument]
) -> tuple[FloatArray, FloatArray]:
    """Per session with a gross exposure: |net market exposure| / gross exposure, and the
    sum over the sector factors of |net exposure to each| / gross exposure, so that
    sectors do not offset each other. The market exposure sums the market factors' net
    exposures before the absolute value. A factor to which no intent of the run has a
    loading has no column and counts as zero exposure."""
    column = {f: k for k, f in enumerate(attribution.factors)}
    held = attribution.gross > 0
    gross = attribution.gross[held]
    exposure = attribution.exposure[held]
    market_columns = [column[f] for f in market if f in column]
    sector_columns = [column[f] for f in sectors if f in column]
    net_market = np.abs(exposure[:, market_columns].sum(axis=1)) / gross
    net_sector = np.abs(exposure[:, sector_columns]).sum(axis=1) / gross
    return net_market, net_sector


def cash_rounding(tables: ResultTables, sessions: Sequence[Session]) -> FloatArray:
    """Per session, the cash that Portfolio accounting's rounding of each fill's trade
    value to cents adds to trading PnL: quantity x fill price minus that value at scale 2.
    It belongs to no intent; the report counts it in the remainder."""
    row_of = {s: k for k, s in enumerate(sessions)}
    result = np.zeros(len(sessions))
    for f in tables.fills:
        exact = f.quantity * f.fill_price
        result[row_of[f.session]] += float(exact - exact.quantize(CASH_QUANTUM, ROUND_HALF_EVEN))
    return result
